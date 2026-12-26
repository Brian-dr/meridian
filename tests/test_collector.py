import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from collector import (  # noqa: E402
    Collector,
    HistoryStore,
    parse_ping_output,
    parse_ts_ms,
)
from host_metrics import HostMetricsCollector  # noqa: E402


FAKE_STATUS = {
    "BackendState": "Running",
    "MagicDNSSuffix": "example.ts.net",
    "Self": {
        "HostName": "radxa-test",
        "TailscaleIPs": ["100.64.0.99"],
        "OS": "linux",
    },
    "Peer": {
        "k1": {
            "HostName": "direct-node",
            "DNSName": "direct-node.example.ts.net.",
            "TailscaleIPs": ["100.64.0.1"],
            "OS": "linux",
            "Online": True,
            "Tags": ["tag:vps"],
            "Relay": "sin",
            "LastSeen": "0001-01-01T00:00:00Z",
            "RxBytes": 1000,
            "TxBytes": 2000,
        },
        "k2": {
            "HostName": "derp-node",
            "DNSName": "derp-node.example.ts.net.",
            "TailscaleIPs": ["100.64.0.2"],
            "OS": "linux",
            "Online": True,
            "Tags": ["tag:vps"],
            "Relay": "hkg",
            "LastSeen": "0001-01-01T00:00:00Z",
        },
        "k3": {
            "HostName": "degraded-node",
            "DNSName": "degraded-node.example.ts.net.",
            "TailscaleIPs": ["100.64.0.3"],
            "OS": "linux",
            "Online": True,
            "Tags": ["tag:vps"],
            "Relay": "fra",
            "LastSeen": "0001-01-01T00:00:00Z",
        },
        "k4": {
            "HostName": "offline-node",
            "DNSName": "offline-node.example.ts.net.",
            "TailscaleIPs": ["100.64.0.4"],
            "OS": "windows",
            "Online": False,
            "Tags": ["tag:vps"],
            "Relay": "par",
            "LastSeen": "2026-12-24T14:59:59.1Z",
        },
        "k5": {
            "HostName": "home-laptop",
            "DNSName": "home-laptop.example.ts.net.",
            "TailscaleIPs": ["100.64.0.5"],
            "OS": "macOS",
            "Online": True,
            "Tags": ["tag:home"],
        },
    },
}


FAKE_TAILSCALE = r'''#!/usr/bin/env python3
import json, sys
status = json.loads(sys.argv[0] if False else open(__file__ + ".status").read())
if len(sys.argv) > 1 and sys.argv[1] == "status":
    print(json.dumps(status))
    raise SystemExit(0)
if len(sys.argv) > 1 and sys.argv[1] == "ping":
    ip = sys.argv[-1]
    if ip == "100.64.0.1":
        print("pong from direct-node (100.64.0.1) via 203.0.113.10:41641 in 23ms")
        raise SystemExit(0)
    if ip == "100.64.0.2":
        print("pong from derp-node (100.64.0.2) via DERP(sin) in 1.2s")
        raise SystemExit(0)
    print("no reply")
    raise SystemExit(1)
print("unexpected fake tailscale invocation", sys.argv, file=sys.stderr)
raise SystemExit(2)
'''


def make_seed():
    return {
        "collector": {
            "display_name": "Test Collector",
            "city": "Shanghai",
            "country_code": "CN",
            "lat": 31.0,
            "lon": 121.4,
            "public_ip": "203.0.113.99",
            "provider": "Test ISP",
        },
        "nodes": {
            "100.64.0.1": {
                "display_name": "Direct Node",
                "city": "Singapore",
                "country_code": "SG",
                "country_name": "Singapore",
                "lat": 1.3,
                "lon": 103.8,
                "public_ip": "203.0.113.1",
                "provider": "Test",
            },
            "100.64.0.2": {
                "display_name": "DERP Node",
                "city": "Hong Kong",
                "country_code": "HK",
                "country_name": "Hong Kong",
                "lat": 22.3,
                "lon": 114.1,
                "public_ip": "203.0.113.2",
                "provider": "Test",
            },
            "100.64.0.3": {
                "display_name": "Degraded Node",
                "city": "Paris",
                "country_code": "FR",
                "country_name": "France",
                "lat": 48.8,
                "lon": 2.3,
                "public_ip": "203.0.113.3",
                "provider": "Test",
            },
            "100.64.0.4": {
                "display_name": "Offline Node",
                "city": "Melbourne",
                "country_code": "AU",
                "country_name": "Australia",
                "lat": -37.7,
                "lon": 144.7,
                "public_ip": "203.0.113.4",
                "provider": "Test",
            },
        },
    }


class ParseTests(unittest.TestCase):
    def test_parse_direct_ping(self):
        result = parse_ping_output(
            "pong from direct-node (100.64.0.1) via 203.0.113.10:41641 in 564ms"
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["latency_ms"], 564.0)
        self.assertEqual(result["path"], "direct")

    def test_parse_derp_ping_and_seconds(self):
        result = parse_ping_output(
            "pong from derp-node (100.64.0.2) via DERP(sin) in 1.2s"
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["latency_ms"], 1200.0)
        self.assertEqual(result["path"], "derp:sin")

    def test_parse_failed_ping(self):
        result = parse_ping_output("no reply\n")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["latency_ms"])
        self.assertEqual(result["error"], "no reply")

    def test_parse_tailscale_timestamp_with_one_fraction_digit(self):
        ms = parse_ts_ms("2026-12-24T14:59:59.1Z")
        self.assertIsNotNone(ms)
        self.assertIsNone(parse_ts_ms("0001-01-01T00:00:00Z"))


class HistoryTests(unittest.TestCase):
    def test_bucket_history_and_success_stats(self):
        with tempfile.TemporaryDirectory() as td:
            store = HistoryStore(Path(td) / "history.db")
            base = 1800000000000
            for i in range(3):
                state = "online" if i < 2 else "degraded"
                store.record(
                    base + i * 1000,
                    [
                        {
                            "id": "node-a",
                            "online": True,
                            "reachable": i < 2,
                            "status": state,
                            "latency_ms": 10.0 if i < 2 else None,
                        }
                    ],
                )
            history = store.history(base + 5000, ["node-a"])
            values = [entry for entry in history["node-a"] if entry]
            self.assertEqual(len(values), 1)
            self.assertEqual(values[0]["state"], "degraded")
            stats = store.success_stats(["node-a"], limit=20)
            self.assertEqual(stats["node-a"], {"ok": 2, "total": 3, "rate": 0.6667})
            # A new HistoryStore instance sees the same persisted rows.
            again = HistoryStore(Path(td) / "history.db")
            self.assertEqual(again.success_stats(["node-a"])["node-a"]["total"], 3)


class HostMetricsTests(unittest.TestCase):
    @staticmethod
    def _raw(second=False):
        if not second:
            ticks = {"user": 100, "nice": 0, "system": 50, "idle": 600,
                     "iowait": 150, "irq": 50, "softirq": 50, "steal": 0}
            rx, tx = 1000, 2000
        else:
            ticks = {"user": 600, "nice": 0, "system": 300, "idle": 800,
                     "iowait": 200, "irq": 50, "softirq": 50, "steal": 0}
            rx, tx = 6000, 4000
        return {
            "hostname": "node-a",
            "kernel": "6.1.0-test",
            "threads": 8,
            "cpu_ticks": ticks,
            "load1": 0.42,
            "uptime_seconds": 86400.0,
            "memory": {"total_bytes": 8 * 1024 ** 3,
                       "available_bytes": 2 * 1024 ** 3},
            "disk": {"total_bytes": 1000, "used_bytes": 250,
                     "available_bytes": 750, "mount": "/"},
            "network": {"rx_bytes": rx, "tx_bytes": tx,
                        "interfaces": ["eth0", "tailscale0"]},
        }

    def test_cpu_and_network_use_adjacent_samples(self):
        collector = HostMetricsCollector({
            "enabled": True,
            "identity_file": "/fake/key",
            "nodes": {"node-a": {"username": "ubuntu"}},
        })
        first = SimpleNamespace(
            returncode=0, stderr="", stdout=json.dumps(self._raw(False))
        )
        second = SimpleNamespace(
            returncode=0, stderr="", stdout=json.dumps(self._raw(True))
        )
        with mock.patch("host_metrics.subprocess.run", return_value=first):
            with mock.patch("host_metrics.time.time", return_value=100.0):
                one = collector.collect_one("node-a")
        self.assertTrue(one["ok"])
        self.assertIsNone(one["cpu"]["usage_pct"])
        self.assertIsNone(one["network"]["total_bps"])
        self.assertEqual(one["memory"]["usage_pct"], 75.0)
        self.assertEqual(one["disk"]["usage_pct"], 25.0)
        self.assertEqual(one["cpu"]["threads"], 8)

        with mock.patch("host_metrics.subprocess.run", return_value=second):
            with mock.patch("host_metrics.time.time", return_value=120.0):
                two = collector.collect_one("node-a")
        self.assertTrue(two["ok"])
        self.assertEqual(two["cpu"]["usage_pct"], 75.0)
        self.assertEqual(two["network"]["rx_bps"], 2000.0)
        self.assertEqual(two["network"]["tx_bps"], 800.0)
        self.assertEqual(two["network"]["total_bps"], 2800.0)

    def test_ssh_failure_is_reported_without_fake_numbers(self):
        collector = HostMetricsCollector({
            "enabled": True,
            "identity_file": "/fake/key",
            "nodes": {"node-a": {"username": "ubuntu"}},
        })
        failed = SimpleNamespace(
            returncode=255, stdout="",
            stderr="ssh: connect to host node-a port 22: Connection timed out\n",
        )
        with mock.patch("host_metrics.subprocess.run", return_value=failed):
            result = collector.collect_one("node-a")
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "error")
        self.assertIn("timed out", result["error"])
        self.assertNotIn("memory", result)


class CollectorTests(unittest.TestCase):
    def _run(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        base = Path(td.name)
        fake = base / "fake_tailscale.py"
        fake.write_text(FAKE_TAILSCALE, encoding="utf-8")
        # The impl reads its status from the adjacent ".status" file.
        Path(str(fake) + ".status").write_text(
            json.dumps(FAKE_STATUS), encoding="utf-8"
        )
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        collector = Collector(
            seed=make_seed(),
            data_dir=base / "data",
            tailscale_bin=str(fake),
            interval=20,
            ping_timeout=0.4,
            ssh_probe=False,
            peerapi_probe=False,
        )
        snapshot = collector.collect_once()
        return collector, snapshot, base

    def test_cycle_classifies_nodes_and_builds_links(self):
        collector, snap, _ = self._run()
        self.assertTrue(snap["ready"])
        self.assertIsNone(snap["health"]["last_error"])
        self.assertEqual(snap["summary"]["total"], 4)
        self.assertEqual(snap["summary"]["tailnet_online"], 3)
        self.assertEqual(snap["summary"]["reachable"], 2)
        self.assertEqual(snap["summary"]["degraded"], 1)
        self.assertEqual(snap["summary"]["offline"], 1)
        by_id = {n["id"]: n for n in snap["nodes"]}
        self.assertEqual(by_id["100.64.0.1"]["status"], "online")
        self.assertEqual(by_id["100.64.0.1"]["path"], "direct")
        self.assertEqual(by_id["100.64.0.1"]["latency_ms"], 23.0)
        self.assertEqual(by_id["100.64.0.2"]["path"], "derp:sin")
        self.assertEqual(by_id["100.64.0.2"]["latency_ms"], 1200.0)
        self.assertEqual(by_id["100.64.0.3"]["status"], "degraded")
        self.assertFalse(by_id["100.64.0.3"]["reachable"])
        self.assertEqual(by_id["100.64.0.4"]["status"], "offline")
        self.assertIsNotNone(by_id["100.64.0.4"]["last_seen_ms"])
        # home-tagged peer is not part of the VPS fleet
        self.assertEqual(len(snap["nodes"]), 4)
        self.assertEqual(len(snap["links"]), 3)
        self.assertEqual(
            {link["target"] for link in snap["links"] if link["reachable"]},
            {"100.64.0.1", "100.64.0.2"},
        )
        self.assertEqual(snap["collector"]["city"], "Shanghai")
        for node in snap["nodes"]:
            self.assertEqual(len(node["history"]), 48)
            self.assertIsNotNone(node["probe"]["checked_at_ms"])

    def test_history_accumulates_between_cycles(self):
        collector, first, _ = self._run()
        second = collector.collect_once()
        by_id = {n["id"]: n for n in second["nodes"]}
        self.assertEqual(by_id["100.64.0.1"]["probe_success"]["total"], 2)
        self.assertEqual(by_id["100.64.0.1"]["probe_success"]["ok"], 2)
        self.assertEqual(by_id["100.64.0.1"]["probe_success"]["rate"], 1.0)
        self.assertEqual(by_id["100.64.0.3"]["probe_success"]["ok"], 0)
        self.assertEqual(by_id["100.64.0.4"]["probe_success"]["total"], 2)
        # History write is persistent.
        self.assertTrue((Path(collector.data_dir) / "meridian.db").exists())

    def test_traffic_rate_handles_delta_and_reset(self):
        previous = {}
        first = Collector._traffic_for("n", 1000, 2000, 10000, previous)
        previous["n"] = (10000, 1000, 2000)
        second = Collector._traffic_for("n", 3000, 4000, 15000, previous)
        # (2000 * 8) / 5s = 3200 bps for each direction
        self.assertEqual(second["rx_bps"], 3200.0)
        self.assertEqual(second["tx_bps"], 3200.0)
        previous["n"] = (15000, 3000, 4000)
        reset = Collector._traffic_for("n", 0, 0, 20000, previous)
        self.assertEqual(reset["total_bps"], 0.0)


if __name__ == "__main__":
    unittest.main()
