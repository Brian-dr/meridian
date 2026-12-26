import base64
import http.client
import json
import string
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import collector as collector_module  # noqa: E402
from app import MeridianHandler, MeridianHTTPServer  # noqa: E402
from auth import AdminAuth  # noqa: E402
from collector import Collector  # noqa: E402
from host_metrics import (  # noqa: E402
    HostKeyScanError,
    fingerprint_public_key,
    known_hosts_target,
    scan_host_keys,
)
from registry import (  # noqa: E402
    Registry,
    RegistryError,
    validate_fingerprints,
)


def valid_fingerprint(letter="A"):
    return "SHA256:" + letter * 43


def node_fields(**overrides):
    fields = {
        "display_name": "Manual smoke node",
        "address": "127.0.0.1",
        "port": 2222,
        "username": "ubuntu",
        "identity_file": "",
        "city": "Frankfurt",
        "country_code": "de",
        "provider": "Fake Cloud",
        "lat": 50.11,
        "lon": 8.68,
        "enabled": True,
    }
    fields.update(overrides)
    return fields


def tiny_seed():
    return {
        "collector": {
            "display_name": "Test Collector",
            "city": "Shanghai",
            "country_code": "CN",
            "lat": 31.22,
            "lon": 121.46,
            "ip": "127.0.0.1",
        },
        "nodes": {},
    }


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = Registry(Path(self.tmp.name))

    def test_add_update_delete_and_persistence(self):
        created = self.registry.add_node(
            node_fields(), [valid_fingerprint("A"), valid_fingerprint("B")]
        )
        self.assertTrue(created["id"].startswith("manual-"))
        self.assertEqual(created["country_code"], "DE")
        self.assertEqual(created["port"], 2222)
        self.assertEqual(
            created["host_key_fingerprints"],
            [valid_fingerprint("A"), valid_fingerprint("B")],
        )
        self.assertEqual(len(self.registry.list_nodes()), 1)

        path = self.registry.known_hosts_path(created["id"])
        self.registry.write_known_hosts(created["id"], ["127.0.0.1 ssh-ed25519 AAAA"])
        self.assertTrue(path.exists())

        renamed = self.registry.update_node(created["id"], {"display_name": "Renamed"})
        self.assertEqual(renamed["display_name"], "Renamed")
        self.assertEqual(renamed["address"], "127.0.0.1")
        with self.assertRaises(RegistryError):
            self.registry.update_node(created["id"], {"port": 2223})
        changed = self.registry.update_node(
            created["id"], {"port": 2223}, [valid_fingerprint("C")]
        )
        self.assertEqual(changed["port"], 2223)
        self.assertEqual(changed["host_key_fingerprints"], [valid_fingerprint("C")])

        again = Registry(Path(self.tmp.name))
        self.assertEqual(again.list_nodes()[0]["display_name"], "Renamed")
        self.assertTrue(again.delete_node(created["id"]))
        self.assertFalse(path.exists())
        self.assertFalse(again.delete_node(created["id"]))
        self.assertEqual(Registry(Path(self.tmp.name)).list_nodes(), [])

    def test_validation_rejects_bad_values(self):
        cases = [
            node_fields(address="-oProxyCommand=bad"),
            node_fields(address="host name"),
            node_fields(port=22.5),
            node_fields(port=0),
            node_fields(username="-root"),
            node_fields(identity_file="relative/key"),
            node_fields(lat=50.0, lon=None),
            node_fields(country_code="DEU"),
            node_fields(enabled="yes"),
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                with self.assertRaises(RegistryError):
                    self.registry.add_node(fields, [valid_fingerprint()])
        with self.assertRaises(RegistryError):
            self.registry.add_node(node_fields(), [])
        with self.assertRaises(RegistryError):
            self.registry.add_node(node_fields(), ["not-a-fingerprint"])
        with self.assertRaises(RegistryError):
            validate_fingerprints(
                [valid_fingerprint(ch) for ch in string.ascii_letters[:17]]
            )

    def test_settings_are_validated_and_persisted(self):
        self.assertEqual(
            self.registry.settings(),
            {"interval_seconds": 20, "history_retention_days": 7},
        )
        updated = self.registry.update_settings(
            {"interval_seconds": 33, "history_retention_days": 14}
        )
        self.assertEqual(updated["interval_seconds"], 33)
        self.assertEqual(updated["history_retention_days"], 14)
        self.assertEqual(
            Registry(Path(self.tmp.name)).settings()["history_retention_days"], 14
        )
        for invalid in (
            {"interval_seconds": 4},
            {"interval_seconds": 3601},
            {"history_retention_days": 0},
            {"history_retention_days": "seven"},
            {"unknown": 1},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(RegistryError):
                    self.registry.update_settings(invalid)
        self.assertEqual(self.registry.settings()["interval_seconds"], 33)


class AuthTests(unittest.TestCase):
    def test_login_session_csrf_and_logout(self):
        auth = AdminAuth("correct horse")
        self.assertTrue(auth.configured)
        self.assertIsNone(auth.login("wrong"))
        session = auth.login("correct horse")
        self.assertIsNotNone(session)
        stored = auth.session(session["token"])
        self.assertIsNotNone(stored)
        self.assertTrue(AdminAuth.csrf_valid(stored, session["csrf"]))
        self.assertFalse(AdminAuth.csrf_valid(stored, "wrong"))
        auth.logout(session["token"])
        self.assertIsNone(auth.session(session["token"]))

    def test_unconfigured_auth_and_attempt_throttle(self):
        unconfigured = AdminAuth(None)
        self.assertFalse(unconfigured.configured)
        self.assertIsNone(unconfigured.login("anything"))
        auth = AdminAuth("pw")
        for _ in range(8):
            self.assertIsNone(auth.login("wrong"))
        self.assertIsNone(auth.login("pw"))
        self.assertIsNotNone(AdminAuth("pw").login("pw"))


class HostKeyTests(unittest.TestCase):
    def test_fingerprint_matches_openssh_sha256_shape(self):
        blob = base64.b64encode(b"meridian-test-key").decode("ascii")
        fingerprint = fingerprint_public_key(blob)
        self.assertTrue(fingerprint.startswith("SHA256:"))
        self.assertEqual(len(fingerprint), len("SHA256:") + 43)
        self.assertEqual(known_hosts_target("example.com", 22), "example.com")
        self.assertEqual(
            known_hosts_target("example.com", 2222), "[example.com]:2222"
        )

    def test_scan_parses_keys_and_constructs_pinned_lines(self):
        ed = base64.b64encode(b"ed-key").decode("ascii")
        rsa = base64.b64encode(b"rsa-key").decode("ascii")
        raw = "\n".join(
            [
                "# comment",
                "[127.0.0.1]:2222 ssh-rsa " + rsa,
                "[127.0.0.1]:2222 ssh-ed25519 " + ed,
                "[127.0.0.1]:2222 ssh-ed25519 " + ed,
                "garbage",
            ]
        )
        proc = SimpleNamespace(returncode=0, stdout=raw, stderr="")
        with mock.patch("host_metrics.subprocess.run", return_value=proc):
            result = scan_host_keys("127.0.0.1", 2222, "ssh-keyscan", timeout=1)
        self.assertEqual(result["host_keys"][0]["type"], "ssh-ed25519")
        self.assertEqual(len(result["host_keys"]), 2)
        self.assertEqual(len(result["fingerprints"]), 2)
        self.assertEqual(result["fingerprints"], sorted(result["fingerprints"]))
        self.assertTrue(
            all(
                line.startswith("[127.0.0.1]:2222 ")
                for line in result["known_hosts_lines"]
            )
        )

    def test_scan_failure_raises_clear_error(self):
        proc = SimpleNamespace(returncode=1, stdout="", stderr="Connection refused")
        with mock.patch("host_metrics.subprocess.run", return_value=proc):
            with self.assertRaises(HostKeyScanError):
                scan_host_keys("127.0.0.1", 2222, "ssh-keyscan", timeout=1)


class ManualCollectorTests(unittest.TestCase):
    def test_manual_node_is_merged_without_tailscale(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        registry = Registry(root / "data", default_interval=20)
        record = registry.add_node(node_fields(), [valid_fingerprint()])
        registry.write_known_hosts(record["id"], ["127.0.0.1 ssh-ed25519 AAAA"])

        collector = Collector(
            seed=tiny_seed(),
            data_dir=root / "data",
            tailscale_bin=str(root / "no-tailscale"),
            interval=20,
            ssh_probe=False,
            peerapi_probe=False,
            host_metrics_config={"enabled": False, "nodes": {}},
            registry=registry,
        )
        entry = collector.host_metrics.nodes[record["id"]]
        self.assertEqual(entry["address"], "127.0.0.1")
        self.assertEqual(entry["port"], 2222)
        self.assertTrue(entry["strict_host_key"])
        self.assertTrue(entry["known_hosts_file"].endswith(".known_hosts"))

        metrics = {
            "ok": True,
            "state": "ok",
            "hostname": "manual-host",
            "collected_at_ms": 1800000000000,
            "cpu": {"usage_pct": None, "threads": 2, "load1": 0.1},
        }
        probe = {"ok": True, "latency_ms": 12.5, "error": None}
        with mock.patch.object(
            collector.host_metrics, "collect_one", return_value=metrics
        ), mock.patch.object(collector_module, "tcp_probe", return_value=probe):
            snap = collector.collect_once()
        self.assertTrue(snap["ready"])
        self.assertEqual(snap["summary"]["total"], 1)
        self.assertEqual(snap["summary"]["manual_total"], 1)
        self.assertEqual(snap["summary"]["manual_online"], 1)
        self.assertEqual(snap["summary"]["online"], 1)
        self.assertEqual(snap["summary"]["tailnet_online"], 0)
        self.assertIn("Tailscale status unavailable", snap["warnings"][0])
        node = snap["nodes"][0]
        self.assertEqual(node["source"], "manual")
        self.assertEqual(node["status"], "online")
        self.assertEqual(node["path"], "ssh-tcp")
        self.assertEqual(node["latency_ms"], 12.5)
        self.assertEqual(node["host_name"], "manual-host")
        self.assertTrue(node["ssh"]["open"])
        self.assertEqual(node["host_metrics"]["state"], "ok")

        disabled = registry.update_node(record["id"], {"enabled": False})
        self.assertFalse(disabled["enabled"])
        collector.reload_managed_nodes()
        self.assertNotIn(record["id"], collector.host_metrics.nodes)
        with mock.patch.object(collector_module, "tcp_probe", return_value=probe):
            snap2 = collector.collect_once()
        self.assertEqual(snap2["summary"]["total"], 0)


class ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.registry = Registry(self.data, default_interval=20)
        self.auth = AdminAuth("api-secret")
        self.collector = Collector(
            seed=tiny_seed(),
            data_dir=self.data,
            tailscale_bin="/nonexistent/no-tailscale",
            ssh_probe=False,
            peerapi_probe=False,
            host_metrics_config={"enabled": False, "nodes": {}},
            registry=self.registry,
        )
        self.server = MeridianHTTPServer(
            ("127.0.0.1", 0),
            MeridianHandler,
            self.collector,
            ROOT / "static",
            self.registry,
            self.auth,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, cookie=None, csrf=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-Meridian-CSRF"] = csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        result = (response.status, response.getheaders(), json.loads(raw) if raw else {})
        connection.close()
        return result

    @staticmethod
    def header(headers, name):
        for key, value in headers:
            if key.lower() == name.lower():
                return value
        return None

    def login(self):
        status, headers, payload = self.request(
            "POST", "/api/auth/login", {"password": "api-secret"}
        )
        self.assertEqual(status, 200)
        cookie = self.header(headers, "Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";", 1)[0], payload["csrf"]

    def test_admin_requires_login_and_csrf(self):
        status, _, payload = self.request("GET", "/api/auth")
        self.assertEqual(status, 200)
        self.assertFalse(payload["authenticated"])
        self.assertEqual(self.request("GET", "/api/admin")[0], 401)
        self.assertEqual(
            self.request("POST", "/api/auth/login", {"password": "wrong"})[0], 401
        )
        cookie, csrf = self.login()
        self.assertEqual(self.request("GET", "/api/admin", cookie=cookie)[0], 200)

        status, _, payload = self.request(
            "POST", "/api/settings", {"interval_seconds": 30}, cookie=cookie
        )
        self.assertEqual(status, 403)
        self.assertIn("CSRF", payload["error"])
        status, _, payload = self.request(
            "POST",
            "/api/settings",
            {"interval_seconds": 30, "history_retention_days": 5},
            cookie=cookie,
            csrf=csrf,
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["settings"]["interval_seconds"], 30)
        self.assertEqual(self.collector.interval, 30.0)

        self.assertEqual(self.request("POST", "/api/nodes", {}, cookie=cookie)[0], 403)
        self.assertEqual(
            self.request("POST", "/api/auth/logout", {}, cookie=cookie, csrf=csrf)[0],
            200,
        )
        self.assertEqual(self.request("GET", "/api/admin", cookie=cookie)[0], 401)

    def test_admin_payload_lists_manual_nodes_without_state_leak(self):
        record = self.registry.add_node(node_fields(), [valid_fingerprint()])
        cookie, _ = self.login()
        status, _, payload = self.request("GET", "/api/admin", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload["nodes"][0]["id"], record["id"])
        self.assertIn("host_key_fingerprints", payload["nodes"][0])
        with mock.patch.object(
            self.collector.host_metrics,
            "collect_one",
            return_value={"ok": False, "state": "error", "error": "test"},
        ), mock.patch.object(
            collector_module,
            "tcp_probe",
            return_value={"ok": False, "latency_ms": None, "error": "refused"},
        ):
            snap = self.collector.collect_once()
        self.assertEqual(len(snap["nodes"]), 1)
        self.assertNotIn("identity_file", snap["nodes"][0])
        self.assertNotIn("host_key_fingerprints", snap["nodes"][0])
        self.assertNotIn("known_hosts_file", snap["nodes"][0])

    def test_node_test_create_flow_uses_confirmed_fingerprints(self):
        fingerprint = valid_fingerprint("A")
        scan = {
            "host_keys": [{"type": "ssh-ed25519", "fingerprint": fingerprint}],
            "fingerprints": [fingerprint],
            "known_hosts_lines": ["127.0.0.1 ssh-ed25519 AAAA"],
        }

        class FakeMetrics:
            def __init__(self, config):
                self.config = config

            def collect_one(self, node_id):
                return {
                    "ok": True,
                    "hostname": "demo",
                    "kernel": "6.1",
                    "duration_ms": 4,
                }

        cookie, csrf = self.login()
        fields = node_fields(display_name="New manual", address="127.0.0.1", port=2222)
        with mock.patch("app.scan_host_keys", return_value=scan) as scanned, mock.patch(
            "app.HostMetricsCollector", FakeMetrics
        ):
            status, _, probe = self.request(
                "POST", "/api/nodes/test", fields, cookie=cookie, csrf=csrf
            )
            self.assertEqual(status, 200)
            self.assertTrue(probe["authenticated"])
            self.assertEqual(probe["fingerprints"], [fingerprint])
            self.assertEqual(scanned.call_count, 1)

            created = dict(fields, host_key_fingerprints=[fingerprint])
            status, _, payload = self.request(
                "POST", "/api/nodes", created, cookie=cookie, csrf=csrf
            )
            self.assertEqual(status, 200)
            node_id = payload["node"]["id"]
            self.assertTrue(self.registry.known_hosts_path(node_id).exists())
            self.assertIn(node_id, self.collector.host_metrics.nodes)
            self.assertEqual(scanned.call_count, 2)

            changed = dict(fields, port=2223)
            status, _, payload = self.request(
                "PATCH",
                "/api/nodes/" + node_id,
                changed,
                cookie=cookie,
                csrf=csrf,
            )
            self.assertEqual(status, 400)
            self.assertIn("connection test", payload["error"])


if __name__ == "__main__":
    unittest.main()
