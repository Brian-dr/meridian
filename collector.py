#!/usr/bin/env python3
"""Meridian: Tailscale-native VPS fleet collector.

The collector reads the local tailnet control-plane view from ``tailscale
status --json`` and adds independent, active data-plane probes from the
collector host.  When host-metrics SSH credentials are configured, it also reads
CPU, memory, root-disk and NIC counters directly from each Linux host's
``/proc`` via a read-only SSH command; unavailable values are left null.
"""

from __future__ import annotations

import concurrent.futures
import copy
import ipaddress
import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from host_metrics import HostMetricsCollector
from registry import Registry


LOG = logging.getLogger("meridian.collector")
VPS_TAG = "tag:vps"
BUCKET_MS = 30 * 60 * 1000
HISTORY_BUCKETS = 48
HISTORY_RETENTION_MS = 7 * 24 * 60 * 60 * 1000
SSH_RECHECK_MS = 180_000


def now_ms() -> int:
    return int(time.time() * 1000)


def parse_ts_ms(value: Optional[str]) -> Optional[int]:
    """Parse Tailscale's RFC3339 timestamps, including 1-digit fractions."""
    if not value or str(value).startswith("0001-01-01"):
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    s = re.sub(
        r"\.(\d+)(?=[+-]\d\d:\d\d$)",
        lambda m: "." + (m.group(1) + "000000")[:6],
        s,
    )
    if not re.search(r"[+-]\d\d:\d\d$", s):
        s += "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _short_org(org: Optional[str]) -> str:
    text = org or ""
    text = re.sub(r"^AS\d+\s+", "", text).strip()
    return text or "Unknown provider"


def _endpoint_host(endpoint: str) -> Optional[str]:
    ep = endpoint.strip()
    if ep.startswith("["):
        end = ep.find("]")
        return ep[1:end] if end > 0 else None
    if ep.count(":") == 1:
        return ep.rsplit(":", 1)[0]
    return ep


def first_global_endpoint(endpoints: Iterable[str]) -> Optional[str]:
    for ep in endpoints or []:
        host = _endpoint_host(ep)
        if not host:
            continue
        try:
            if ipaddress.ip_address(host).is_global:
                return host
        except ValueError:
            continue
    return None


def peerapi_port(peer: Dict[str, Any]) -> Optional[int]:
    """Return the peer's IPv4 Tailscale PeerAPI port, if advertised."""
    for url in peer.get("PeerAPIURL") or []:
        try:
            parsed = urlsplit(str(url))
            if parsed.hostname and ":" not in parsed.hostname and parsed.port:
                return int(parsed.port)
        except (TypeError, ValueError):
            continue
    return None


def _parse_duration(number: str, unit: str) -> float:
    value = float(number)
    unit = unit.lower()
    if unit == "ns":
        return value / 1_000_000.0
    if unit in ("us", "µs"):
        return value / 1000.0
    if unit == "ms":
        return value
    return value * 1000.0


def parse_ping_output(raw: Optional[str]) -> Dict[str, Any]:
    """Parse ``tailscale ping -c 1`` output into a small, stable structure."""
    text = (raw or "").strip()
    if "pong from" not in text:
        low = text.lower()
        if "direct connection not established" in low:
            error = "direct connection not established"
        elif "no reply" in low:
            error = "no reply"
        elif "timed out" in low or "timeout" in low:
            error = "timeout"
        else:
            error = "no response"
        return {"ok": False, "latency_ms": None, "path": None, "error": error}

    line = text.split("pong from", 1)[1].splitlines()[0]
    match = re.search(r"\bin\s+([0-9.]+)\s*(ns|us|µs|ms|s)\b", line)
    if not match:
        return {
            "ok": True,
            "latency_ms": None,
            "path": "direct",
            "error": None,
        }
    latency = _parse_duration(match.group(1), match.group(2))
    derp = re.search(r"\bvia\s+DERP\(([^)]*)\)", line, re.IGNORECASE)
    if derp:
        path = "derp:" + (derp.group(1).strip().lower() or "unknown")
    elif re.search(r"\bvia\s+DERP\b", line, re.IGNORECASE):
        path = "derp:unknown"
    else:
        path = "direct"
    return {
        "ok": True,
        "latency_ms": round(latency, 1),
        "path": path,
        "error": None,
    }


def _socket_error(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    if isinstance(exc, ConnectionResetError):
        return "reset"
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 113:
        return "unreachable"
    return exc.__class__.__name__


def tcp_probe(host: str, port: int, timeout: float = 2.5) -> Dict[str, Any]:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            elapsed = (time.perf_counter() - started) * 1000.0
            return {"ok": True, "latency_ms": round(elapsed, 1), "error": None}
    except OSError as exc:
        return {"ok": False, "latency_ms": None, "error": _socket_error(exc)}


class SiteDirectory:
    """Location metadata: seeded sites first, with ipinfo discovery for new nodes."""

    def __init__(self, seed: Dict[str, Any], cache_path: Path, tailscale_bin: str):
        self.seed_nodes: Dict[str, Any] = dict(seed.get("nodes") or {})
        self.seed_collector: Dict[str, Any] = dict(seed.get("collector") or {})
        self.cache_path = Path(cache_path)
        self.tailscale_bin = tailscale_bin
        self.cache: Dict[str, Any] = _read_json(self.cache_path, {})
        if not isinstance(self.cache, dict):
            self.cache = {}
        self._lock = threading.Lock()

    def for_collector(self, self_info: Dict[str, Any]) -> Dict[str, Any]:
        site = dict(self.seed_collector)
        site.setdefault("display_name", self_info.get("HostName") or "Collector")
        site.setdefault("city", "Unknown")
        site.setdefault("country_code", "")
        site.setdefault("lat", None)
        site.setdefault("lon", None)
        site.setdefault("ip", (self_info.get("TailscaleIPs") or [""])[0])
        return site

    def for_node(self, ip: str, peer: Dict[str, Any]) -> Dict[str, Any]:
        site = self.seed_nodes.get(ip) or self.cache.get(ip)
        if site:
            return dict(site)
        return self._discover(ip, peer)

    def _run_whois(self, ip: str) -> Optional[Dict[str, Any]]:
        try:
            proc = subprocess.run(
                [self.tailscale_bin, "whois", "--json", ip],
                capture_output=True,
                text=True,
                timeout=8,
                env=tool_env(),
            )
            if proc.returncode == 0:
                return json.loads(proc.stdout).get("Node") or {}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        return None

    def _discover(self, ip: str, peer: Dict[str, Any]) -> Dict[str, Any]:
        fallback = {
            "display_name": (peer.get("DNSName") or peer.get("HostName") or ip)
            .split(".")[0],
            "city": "Unknown",
            "region": "",
            "country_code": "",
            "country_name": "",
            "lat": None,
            "lon": None,
            "public_ip": None,
            "provider": "Unknown provider",
            "public_org": "",
            "geo_source": "unresolved",
            "geo_checked_at": datetime.now(timezone.utc).date().isoformat(),
        }
        whois_node = self._run_whois(ip)
        if not whois_node:
            return fallback
        public_ip = first_global_endpoint(whois_node.get("Endpoints") or [])
        if not public_ip:
            return fallback
        try:
            req = Request(
                "https://ipinfo.io/%s/json" % public_ip,
                headers={"User-Agent": "meridian-dashboard/1.0"},
            )
            with urlopen(req, timeout=7) as response:
                geo = json.loads(response.read().decode("utf-8"))
            loc = str(geo.get("loc") or "").split(",")
            if len(loc) != 2:
                return fallback
            site = {
                "display_name": fallback["display_name"],
                "city": geo.get("city") or geo.get("region") or geo.get("country") or "Unknown",
                "region": geo.get("region") or "",
                "country_code": geo.get("country") or "",
                "country_name": geo.get("country") or "",
                "lat": float(loc[0]),
                "lon": float(loc[1]),
                "public_ip": public_ip,
                "provider": _short_org(geo.get("org")),
                "public_org": geo.get("org") or "",
                "geo_source": "ipinfo.io",
                "geo_checked_at": datetime.now(timezone.utc).date().isoformat(),
            }
        except Exception as exc:  # network and JSON failures must not kill a cycle
            LOG.warning("geolocation failed for %s / %s: %s", ip, public_ip, exc)
            return dict(fallback, public_ip=public_ip)
        with self._lock:
            self.cache[ip] = site
            try:
                _write_json_atomic(self.cache_path, self.cache)
            except OSError as exc:
                LOG.warning("could not persist site cache: %s", exc)
        return site


class HistoryStore:
    """Small SQLite ring of per-cycle probe outcomes and throughput."""

    def __init__(self, path: Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS samples (
                    ts_ms INTEGER NOT NULL,
                    node_id TEXT NOT NULL,
                    online INTEGER NOT NULL,
                    reachable INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    latency_ms REAL,
                    rx_bps REAL NOT NULL DEFAULT 0,
                    tx_bps REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (ts_ms, node_id)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_samples_node_ts "
                "ON samples(node_id, ts_ms DESC)"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def record(self, ts_ms: int, nodes: List[Dict[str, Any]]) -> None:
        rows = [
            (
                ts_ms,
                n["id"],
                1 if n.get("online") else 0,
                1 if n.get("reachable") else 0,
                n.get("status") or "offline",
                n.get("latency_ms"),
                float((n.get("traffic") or {}).get("rx_bps") or 0),
                float((n.get("traffic") or {}).get("tx_bps") or 0),
            )
            for n in nodes
        ]
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO samples "
                "(ts_ms,node_id,online,reachable,status,latency_ms,rx_bps,tx_bps) "
                "VALUES (?,?,?,?,?,?,?,?)",
                rows,
            )

    def history(
        self, current_ms: int, node_ids: Iterable[str]
    ) -> Dict[str, List[Dict[str, Any]]]:
        bucket_now = (current_ms // BUCKET_MS) * BUCKET_MS
        first_bucket = bucket_now - (HISTORY_BUCKETS - 1) * BUCKET_MS
        result: Dict[str, List[Dict[str, Any]]] = {
            node_id: [None] * HISTORY_BUCKETS for node_id in node_ids
        }
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT (ts_ms / ?) * ? AS bucket, node_id,
                       MIN(CASE WHEN online = 1 AND reachable = 1 THEN 2
                                WHEN online = 1 THEN 1 ELSE 0 END) AS state
                FROM samples
                WHERE ts_ms >= ? AND ts_ms < ?
                GROUP BY bucket, node_id
                """,
                (BUCKET_MS, BUCKET_MS, first_bucket, bucket_now + BUCKET_MS),
            ).fetchall()
        state_names = {2: "online", 1: "degraded", 0: "offline"}
        for bucket, node_id, state in rows:
            if node_id not in result:
                continue
            idx = int((int(bucket) - first_bucket) // BUCKET_MS)
            if 0 <= idx < HISTORY_BUCKETS:
                result[node_id][idx] = {
                    "bucket_ms": int(bucket),
                    "state": state_names.get(int(state), "offline"),
                }
        return result

    def success_stats(
        self, node_ids: Iterable[str], limit: int = 20
    ) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        with self._connect() as conn:
            for node_id in node_ids:
                rows = conn.execute(
                    "SELECT reachable FROM samples WHERE node_id = ? "
                    "ORDER BY ts_ms DESC LIMIT ?",
                    (node_id, limit),
                ).fetchall()
                total = len(rows)
                ok = sum(1 for (reachable,) in rows if reachable)
                result[node_id] = {
                    "ok": ok,
                    "total": total,
                    "rate": round(ok / total, 4) if total else None,
                }
        return result

    def prune(self, current_ms: int, retention_ms: Optional[int] = None) -> None:
        if retention_ms is None:
            retention_ms = HISTORY_RETENTION_MS
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM samples WHERE ts_ms < ?",
                (current_ms - int(retention_ms),),
            )


def tool_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    return env


class Collector:
    def __init__(
        self,
        seed: Dict[str, Any],
        data_dir: Path,
        tailscale_bin: str = "tailscale",
        interval: float = 20.0,
        ping_timeout: float = 3.0,
        ssh_probe: bool = True,
        peerapi_probe: bool = True,
        host_metrics_config: Optional[Dict[str, Any]] = None,
        registry: Optional[Registry] = None,
    ):
        self.interval = float(interval)
        self.ping_timeout = float(ping_timeout)
        self.tailscale_bin = tailscale_bin
        self.ssh_probe = bool(ssh_probe)
        self.peerapi_probe = bool(peerapi_probe)
        self.registry = registry
        self._host_metrics_base_config = copy.deepcopy(host_metrics_config or {})
        self.host_metrics = HostMetricsCollector(self._merged_host_metrics_config())
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.sites = SiteDirectory(
            seed, self.data_dir / "sites.cache.json", self.tailscale_bin
        )
        self.store = HistoryStore(self.data_dir / "meridian.db")
        self._state: Dict[str, Any] = {
            "ready": False,
            "generated_at_ms": now_ms(),
            "nodes": [],
            "links": [],
        }
        self._state_lock = threading.RLock()
        self._cycle_lock = threading.Lock()
        self._last_attempt_ms: Optional[int] = None
        self._last_error: Optional[str] = None
        self._previous_traffic: Dict[str, Tuple[int, int, int]] = {}
        self._ssh_cache: Dict[str, Dict[str, Any]] = {}
        self._host_metrics_last_good: Dict[str, Dict[str, Any]] = {}
        self._last_prune_ms = 0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.history_retention_days = 7
        if self.registry is not None:
            settings = self.registry.settings()
            self.interval = float(settings["interval_seconds"])
            self.history_retention_days = int(settings["history_retention_days"])

    def _merged_host_metrics_config(self) -> Dict[str, Any]:
        """Merge file-based settings with UI-managed nodes.

        Managed nodes use a per-node known_hosts file.  Their host key is only
        written after the administrator confirms it through the UI.
        """
        config = copy.deepcopy(self._host_metrics_base_config)
        nodes = dict(config.get("nodes") or {})
        manual_added = False
        if self.registry is not None:
            for record in self.registry.list_nodes():
                if not record.get("enabled", True):
                    continue
                nodes[record["id"]] = {
                    "username": record["username"],
                    "port": record.get("port", 22),
                    "address": record["address"],
                    "identity_file": record.get("identity_file") or "",
                    "known_hosts_file": str(
                        self.registry.known_hosts_path(record["id"])
                    ),
                    "strict_host_key": True,
                }
                manual_added = True
        config["nodes"] = nodes
        if manual_added:
            config["enabled"] = True
        return config

    def reload_managed_nodes(self) -> None:
        """Apply node edits without losing CPU/NIC delta state."""
        self.host_metrics.update_config(self._merged_host_metrics_config())

    def wake(self) -> None:
        """Ask the collector loop to start its next cycle now."""
        self._wake.set()

    def apply_settings(self, settings: Dict[str, Any]) -> None:
        """Apply runtime settings that have already been validated and saved."""
        self.interval = float(settings.get("interval_seconds", self.interval))
        self.history_retention_days = int(
            settings.get("history_retention_days", self.history_retention_days)
        )
        self._last_prune_ms = 0
        self._wake.set()

    def snapshot(self) -> Dict[str, Any]:
        with self._state_lock:
            result = copy.deepcopy(self._state)
            result["health"] = {
                "last_attempt_ms": self._last_attempt_ms,
                "last_error": self._last_error,
            }
            return result

    def health(self) -> Dict[str, Any]:
        with self._state_lock:
            state = self._state
            return {
                "ready": bool(state.get("ready")),
                "generated_at_ms": state.get("generated_at_ms"),
                "last_attempt_ms": self._last_attempt_ms,
                "last_error": self._last_error,
            }

    def note_failure(self, error: object) -> None:
        with self._state_lock:
            self._last_error = "%s: %s" % (error.__class__.__name__, error)

    def start(self, wait_first: bool = True) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, kwargs={"wait_first": wait_first}, daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=6)

    def _loop(self, wait_first: bool) -> None:
        if wait_first:
            self._wake.wait(self.interval)
            self._wake.clear()
        while not self._stop.is_set():
            cycle_started = time.monotonic()
            try:
                self.collect_once()
            except Exception as exc:
                LOG.exception("collector cycle failed")
                self.note_failure(exc)
            # Keep start-to-start cadence when a cycle is slow, rather than
            # sleeping a full interval after every cycle.
            elapsed = time.monotonic() - cycle_started
            self._wake.wait(max(0.5, self.interval - elapsed))
            self._wake.clear()

    def _run_status(self) -> Dict[str, Any]:
        proc = subprocess.run(
            [self.tailscale_bin, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=10,
            env=tool_env(),
        )
        if proc.returncode != 0:
            raise RuntimeError(
                "tailscale status failed (rc=%s): %s"
                % (proc.returncode, (proc.stderr or proc.stdout or "").strip()[:300])
            )
        try:
            return json.loads(proc.stdout)
        except ValueError as exc:
            raise RuntimeError("tailscale status returned invalid JSON: %s" % exc)

    def _probe_ping(self, ip: str) -> Dict[str, Any]:
        cmd = [
            self.tailscale_bin,
            "ping",
            "-c",
            "1",
            "--timeout",
            "%.1fs" % self.ping_timeout,
            ip,
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.ping_timeout + 3.0,
                env=tool_env(),
            )
            raw = (proc.stdout or "") + "\n" + (proc.stderr or "")
            return parse_ping_output(raw.strip())
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "latency_ms": None,
                "path": None,
                "error": "ping process timeout",
            }
        except OSError as exc:
            return {
                "ok": False,
                "latency_ms": None,
                "path": None,
                "error": "cannot run tailscale: %s" % exc,
            }

    @staticmethod
    def _traffic_for(
        node_id: str,
        rx_bytes: int,
        tx_bytes: int,
        current_ms: int,
        previous: Dict[str, Tuple[int, int, int]],
    ) -> Dict[str, Any]:
        prev = previous.get(node_id)
        rx_bps = 0.0
        tx_bps = 0.0
        if prev:
            dt = (current_ms - prev[0]) / 1000.0
            if dt > 0:
                # Counter resets happen when Tailscale reconnects. Treat a
                # decrease as a reset rather than a huge negative rate.
                if rx_bytes >= prev[1]:
                    rx_bps = (rx_bytes - prev[1]) * 8.0 / dt
                if tx_bytes >= prev[2]:
                    tx_bps = (tx_bytes - prev[2]) * 8.0 / dt
        return {
            "rx_bytes": int(rx_bytes),
            "tx_bytes": int(tx_bytes),
            "rx_bps": round(rx_bps, 1),
            "tx_bps": round(tx_bps, 1),
            "total_bps": round(rx_bps + tx_bps, 1),
        }

    def _base_node(
        self, peer: Dict[str, Any], site: Dict[str, Any]
    ) -> Dict[str, Any]:
        ips = peer.get("TailscaleIPs") or []
        ipv4 = next((ip for ip in ips if ":" not in ip), None)
        if not ipv4:
            ipv4 = next((ip for ip in ips if ":" not in ip), None)
        if not ipv4:
            ipv4 = (peer.get("DNSName") or peer.get("HostName") or "unknown").rstrip(".")
        ipv6 = next((ip for ip in ips if ":" in ip), None)
        dns_name = (peer.get("DNSName") or "").rstrip(".")
        return {
            "id": ipv4,
            "source": "tailnet",
            "display_name": site.get("display_name")
            or (dns_name.split(".")[0] if dns_name else peer.get("HostName") or ipv4),
            "host_name": peer.get("HostName") or "",
            "dns_name": dns_name,
            "os": peer.get("OS") or "unknown",
            "ipv4": ipv4,
            "ipv6": ipv6,
            "public_ip": site.get("public_ip"),
            "city": site.get("city") or "Unknown",
            "region": site.get("region") or "",
            "country_code": site.get("country_code") or "",
            "country_name": site.get("country_name") or "",
            "lat": site.get("lat"),
            "lon": site.get("lon"),
            "provider": site.get("provider") or "Unknown provider",
            "public_org": site.get("public_org") or "",
            "geo_source": site.get("geo_source") or "unresolved",
            "geo_checked_at": site.get("geo_checked_at"),
            "online": bool(peer.get("Online")),
            "reachable": False,
            "status": "offline",
            "latency_ms": None,
            "latency_source": None,
            "path": None,
            "relay": peer.get("Relay") or None,
            "last_seen_ms": parse_ts_ms(peer.get("LastSeen")),
            "probe": {
                "checked_at_ms": None,
                "ping": {
                    "ok": False,
                    "latency_ms": None,
                    "path": None,
                    "error": "not probed yet",
                },
                "peerapi": {
                    "ok": False,
                    "latency_ms": None,
                    "port": peerapi_port(peer),
                    "error": "not probed yet",
                },
            },
            "ssh": {
                "open": None,
                "checked_at_ms": None,
                "latency_ms": None,
                "error": None,
            },
            "traffic": {
                "rx_bytes": 0,
                "tx_bytes": 0,
                "rx_bps": 0.0,
                "tx_bps": 0.0,
                "total_bps": 0.0,
            },
            "probe_success": {"ok": 0, "total": 0, "rate": None},
            "history": [None] * HISTORY_BUCKETS,
            "host_metrics": (
                self.host_metrics.unavailable("pending")
                if self.host_metrics.configured_for(ipv4)
                else self.host_metrics.not_configured(ipv4)
            ),
        }

    def _manual_node(self, record: Dict[str, Any]) -> Dict[str, Any]:
        """Build the same node shape for an administrator-managed server."""
        node_id = record["id"]
        port = int(record.get("port") or 22)
        cell = self.host_metrics.unavailable(
            "pending" if self.host_metrics.configured_for(node_id) else "not_configured"
        )
        return {
            "id": node_id,
            "source": "manual",
            "display_name": record.get("display_name") or node_id,
            "host_name": "",
            "dns_name": "",
            "os": "linux",
            "ipv4": record["address"],
            "ipv6": None,
            "address": record["address"],
            "ssh_port": port,
            "public_ip": None,
            "city": record.get("city") or "Unknown",
            "region": "",
            "country_code": record.get("country_code") or "",
            "country_name": record.get("country_code") or "",
            "lat": record.get("lat"),
            "lon": record.get("lon"),
            "provider": record.get("provider") or "Manual",
            "public_org": "managed node",
            "geo_source": "manual",
            "geo_checked_at": None,
            # Treat it as a probe candidate until this cycle proves otherwise.
            "online": True,
            "reachable": False,
            "status": "offline",
            "latency_ms": None,
            "latency_source": None,
            "path": None,
            "relay": None,
            "last_seen_ms": None,
            "probe": {
                "checked_at_ms": None,
                "ping": {
                    "ok": False,
                    "latency_ms": None,
                    "path": None,
                    "error": "manual node: Tailscale ping is not applicable",
                },
                "peerapi": {
                    "ok": False,
                    "latency_ms": None,
                    "port": None,
                    "error": "manual node: PeerAPI is not applicable",
                },
            },
            "ssh": {
                "open": None,
                "checked_at_ms": None,
                "latency_ms": None,
                "error": None,
            },
            "traffic": {
                "rx_bytes": 0,
                "tx_bytes": 0,
                "rx_bps": 0.0,
                "tx_bps": 0.0,
                "total_bps": 0.0,
            },
            "probe_success": {"ok": 0, "total": 0, "rate": None},
            "history": [None] * HISTORY_BUCKETS,
            "host_metrics": cell,
        }

    def collect_once(self, manual: bool = False) -> Dict[str, Any]:
        with self._cycle_lock:
            return self._collect_once(manual=manual)

    def _collect_once(self, manual: bool = False) -> Dict[str, Any]:
        started_ms = now_ms()
        with self._state_lock:
            self._last_attempt_ms = started_ms

        warnings: List[str] = []
        try:
            status = self._run_status()
        except Exception as exc:
            # Tailscale is optional in v0.2: a standalone deployment can use
            # only manually managed nodes.  Its absence is a warning, not a
            # failed collection cycle.
            LOG.warning("tailscale status unavailable: %s", exc)
            warnings.append(
                "Tailscale status unavailable: %s"
                % (str(exc)[:200] or exc.__class__.__name__)
            )
            status = {}
        peers = status.get("Peer") or {}
        current_ms = now_ms()
        nodes: List[Dict[str, Any]] = []
        peer_by_id: Dict[str, Dict[str, Any]] = {}

        for _key, peer in peers.items():
            if VPS_TAG not in (peer.get("Tags") or []):
                continue
            ips = peer.get("TailscaleIPs") or []
            ipv4 = next((ip for ip in ips if ":" not in ip), None)
            if not ipv4:
                ipv4 = (peer.get("HostName") or "unknown").strip()
            site = self.sites.for_node(ipv4, peer)
            if site.get("lat") is None or site.get("lon") is None:
                warnings.append("%s has no geolocation" % ipv4)
            node = self._base_node(peer, site)
            peer_by_id[node["id"]] = peer
            rx = int(peer.get("RxBytes") or 0)
            tx = int(peer.get("TxBytes") or 0)
            node["traffic"] = self._traffic_for(
                node["id"], rx, tx, current_ms, self._previous_traffic
            )
            self._previous_traffic[node["id"]] = (current_ms, rx, tx)
            nodes.append(node)

        if self.registry is not None:
            for record in self.registry.list_nodes():
                if not record.get("enabled", True):
                    continue
                node = self._manual_node(record)
                if node.get("lat") is None or node.get("lon") is None:
                    warnings.append("%s has no map coordinates" % node["id"])
                nodes.append(node)

        nodes.sort(key=lambda n: (n.get("display_name") or "").lower())
        online_nodes = [n for n in nodes if n["online"]]

        ping_results: Dict[str, Dict[str, Any]] = {}
        peerapi_results: Dict[str, Dict[str, Any]] = {}
        ssh_results: Dict[str, Dict[str, Any]] = {}
        host_metrics_results: Dict[str, Dict[str, Any]] = {}
        for node in nodes:
            node_id = node["id"]
            if node.get("source") == "manual":
                continue
            if node["online"]:
                port = peerapi_port(peer_by_id.get(node_id) or {})
                node["probe"]["peerapi"]["port"] = port
                node["probe"]["peerapi"]["error"] = "not probed"
                if self.ssh_probe and node_id in self._ssh_cache:
                    node["ssh"] = dict(self._ssh_cache[node_id])

        # Ping, PeerAPI and SSH checks are independent; run them together so
        # a slow path on one host does not delay every other card.
        # Host-metrics SSH jobs are also I/O wait; overlap them with the
        # Tailscale/TCP probes so telemetry does not add a full timeout to each
        # 20-second cycle.
        worker_count = min(32, max(4, len(online_nodes) * 4))
        futures: Dict[concurrent.futures.Future, Tuple[str, str]] = {}
        if online_nodes:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=worker_count, thread_name_prefix="meridian-probe"
            ) as pool:
                for node in online_nodes:
                    node_id = node["id"]
                    if node.get("source") == "manual":
                        # Tailscale ping and PeerAPI do not exist for a
                        # manually managed host.  Its configured SSH port is
                        # the active data-plane probe.
                        fut = pool.submit(
                            tcp_probe,
                            node.get("address") or "",
                            int(node.get("ssh_port") or 22),
                            2.0,
                        )
                        futures[fut] = ("ssh", node_id)
                    else:
                        futures[pool.submit(self._probe_ping, node_id)] = (
                            "ping",
                            node_id,
                        )
                        port = peerapi_port(peer_by_id.get(node_id) or {})
                        if self.peerapi_probe and port:
                            fut = pool.submit(tcp_probe, node_id, port, 2.5)
                            futures[fut] = ("peerapi", node_id)
                        cached = self._ssh_cache.get(node_id)
                        need_ssh = self.ssh_probe and (
                            manual
                            or not cached
                            or (current_ms - int(cached.get("checked_at_ms") or 0))
                            >= SSH_RECHECK_MS
                        )
                        if need_ssh:
                            fut = pool.submit(tcp_probe, node_id, 22, 2.0)
                            futures[fut] = ("ssh", node_id)
                    if self.host_metrics.configured_for(node_id):
                        fut = pool.submit(self.host_metrics.collect_one, node_id)
                        futures[fut] = ("host_metrics", node_id)
                for future in concurrent.futures.as_completed(futures):
                    kind, node_id = futures[future]
                    try:
                        result = future.result()
                    except Exception as exc:
                        result = {"ok": False, "latency_ms": None, "error": str(exc)}
                    if kind == "ping":
                        ping_results[node_id] = result
                    elif kind == "peerapi":
                        peerapi_results[node_id] = result
                    elif kind == "ssh":
                        ssh_results[node_id] = result
                    else:
                        host_metrics_results[node_id] = result

        for node in nodes:
            node_id = node["id"]
            if not node["online"]:
                node["host_metrics"] = self.host_metrics.unavailable(
                    "offline", "node offline"
                )
            elif self.host_metrics.configured_for(node_id):
                host_metrics = host_metrics_results.get(node_id) or (
                    self.host_metrics.unavailable(
                        "error", "no host metrics result this cycle"
                    )
                )
                if host_metrics.get("ok"):
                    self._host_metrics_last_good[node_id] = copy.deepcopy(host_metrics)
                else:
                    last_good = self._host_metrics_last_good.get(node_id)
                    if last_good and (
                        now_ms() - int(last_good.get("collected_at_ms") or 0) <= 5 * 60 * 1000
                    ):
                        host_metrics = dict(host_metrics)
                        host_metrics["last_good"] = copy.deepcopy(last_good)
                node["host_metrics"] = host_metrics
            else:
                node["host_metrics"] = self.host_metrics.not_configured(node_id)

            if node.get("source") == "manual":
                ssh_result = ssh_results.get(node_id) or {
                    "ok": False,
                    "latency_ms": None,
                    "error": "no SSH probe result this cycle",
                }
                self._ssh_cache[node_id] = {
                    "open": bool(ssh_result.get("ok")),
                    "checked_at_ms": now_ms(),
                    "latency_ms": ssh_result.get("latency_ms"),
                    "error": ssh_result.get("error"),
                }
                node["ssh"] = dict(self._ssh_cache[node_id])
                host_metrics = node.get("host_metrics") or {}
                metrics_ok = bool(host_metrics.get("ok"))
                reachable = bool(ssh_result.get("ok")) or metrics_ok
                if metrics_ok:
                    # The read-only metrics command authenticated over SSH;
                    # a simultaneous plain TCP probe can still lose the race.
                    node["ssh"]["open"] = True
                    node["ssh"]["error"] = None
                node["online"] = reachable
                node["reachable"] = reachable
                node["status"] = "online" if reachable else "offline"
                if metrics_ok:
                    hostname = host_metrics.get("hostname")
                    if hostname:
                        node["host_name"] = str(hostname)
                if reachable:
                    node["latency_ms"] = ssh_result.get("latency_ms")
                    node["latency_source"] = "SSH TCP"
                    node["path"] = "ssh-tcp"
                else:
                    node["latency_ms"] = None
                    node["latency_source"] = None
                    node["path"] = None
                    if not node["ssh"].get("error"):
                        node["ssh"]["error"] = "ssh port unreachable"
                node["probe"]["checked_at_ms"] = now_ms()
                continue

            if not node["online"]:
                node["status"] = "offline"
                node["reachable"] = False
                node["probe"]["checked_at_ms"] = current_ms
                node["probe"]["ping"]["error"] = "node offline"
                node["probe"]["peerapi"]["error"] = "node offline"
                node["ssh"] = {
                    "open": None,
                    "checked_at_ms": None,
                    "latency_ms": None,
                    "error": "node offline",
                }
                continue

            ping = ping_results.get(node_id) or {
                "ok": False,
                "latency_ms": None,
                "path": None,
                "error": "no result",
            }
            node["probe"]["ping"] = ping
            if node_id in peerapi_results:
                node["probe"]["peerapi"].update(peerapi_results[node_id])
            if node_id in ssh_results:
                self._ssh_cache[node_id] = {
                    "open": bool(ssh_results[node_id].get("ok")),
                    "checked_at_ms": now_ms(),
                    "latency_ms": ssh_results[node_id].get("latency_ms"),
                    "error": ssh_results[node_id].get("error"),
                }
            if node_id in self._ssh_cache:
                node["ssh"] = dict(self._ssh_cache[node_id])
            if (node.get("host_metrics") or {}).get("ok"):
                # The metrics command itself authenticated over SSH 22.  The
                # cheap TCP probe can lose a race on a flaky path; don't show
                # the contradictory "SSH unavailable" beside fresh metrics.
                previous_ssh = node.get("ssh") or {}
                self._ssh_cache[node_id] = {
                    "open": True,
                    "checked_at_ms": now_ms(),
                    "latency_ms": previous_ssh.get("latency_ms")
                    if previous_ssh.get("open") is True
                    else None,
                    "error": None,
                }
                node["ssh"] = dict(self._ssh_cache[node_id])

            peerapi = node["probe"]["peerapi"]
            ssh_open = bool(node["ssh"].get("open"))
            reachable = bool(ping.get("ok") or peerapi.get("ok") or ssh_open)
            node["reachable"] = reachable
            node["status"] = "online" if reachable else "degraded"

            if ping.get("ok"):
                node["latency_ms"] = ping.get("latency_ms")
                node["latency_source"] = "tailscale ping"
                node["path"] = ping.get("path")
            elif peerapi.get("ok"):
                node["latency_ms"] = peerapi.get("latency_ms")
                node["latency_source"] = "PeerAPI TCP"
                node["path"] = "tcp"
            elif ssh_open:
                node["latency_ms"] = node["ssh"].get("latency_ms")
                node["latency_source"] = "SSH TCP"
                node["path"] = "tcp"
            else:
                node["latency_ms"] = None
                node["latency_source"] = None
                node["path"] = None
            node["probe"]["checked_at_ms"] = now_ms()

        # Persist this cycle then enrich nodes with history and recent success.
        self.store.record(current_ms, nodes)
        node_ids = [n["id"] for n in nodes]
        history = self.store.history(current_ms, node_ids)
        stats = self.store.success_stats(node_ids, limit=20)
        for node in nodes:
            node["history"] = history.get(node["id"]) or [None] * HISTORY_BUCKETS
            node["probe_success"] = stats.get(
                node["id"], {"ok": 0, "total": 0, "rate": None}
            )
        if current_ms - self._last_prune_ms > 60 * 60 * 1000:
            try:
                self.store.prune(current_ms, self.history_retention_days * 86_400_000)
            except sqlite3.Error as exc:
                LOG.warning("history prune failed: %s", exc)
            self._last_prune_ms = current_ms

        self_info = status.get("Self") or {}
        collector_site = self.sites.for_collector(self_info)
        online_reachable = [n for n in nodes if n["status"] == "online"]
        degraded = [n for n in nodes if n["status"] == "degraded"]
        offline = [n for n in nodes if n["status"] == "offline"]
        latencies = [
            float(n["latency_ms"])
            for n in online_reachable
            if n.get("latency_ms") is not None
        ]
        locations = {
            (n.get("city"), n.get("country_code"))
            for n in nodes
            if n.get("city") and n.get("city") != "Unknown"
        }
        countries = {n.get("country_code") for n in nodes if n.get("country_code")}
        total_bps = round(
            sum(float((n.get("traffic") or {}).get("total_bps") or 0) for n in nodes),
            1,
        )
        host_metrics_ok = sum(
            1 for n in nodes if bool((n.get("host_metrics") or {}).get("ok"))
        )
        reachable_total = len(online_reachable)
        tailnet_nodes = [n for n in nodes if n.get("source") == "tailnet"]
        manual_nodes = [n for n in nodes if n.get("source") == "manual"]
        tailnet_online = sum(1 for n in tailnet_nodes if n.get("online"))
        manual_online = sum(1 for n in manual_nodes if n.get("online"))
        summary = {
            "total": len(nodes),
            "online": tailnet_online + manual_online,
            "tailnet_online": tailnet_online,
            "tailnet_total": len(tailnet_nodes),
            "manual_total": len(manual_nodes),
            "manual_online": manual_online,
            "reachable": reachable_total,
            "degraded": len(degraded),
            "offline": len(offline),
            "locations": len(locations),
            "countries": len(countries),
            "avg_latency_ms": round(sum(latencies) / len(latencies), 1)
            if latencies
            else None,
            "total_bps": total_bps,
            "host_metrics_ok": host_metrics_ok,
        }
        collector_info = {
            "name": self_info.get("HostName") or "collector",
            "display_name": collector_site.get("display_name") or "Collector",
            "city": collector_site.get("city") or "Unknown",
            "region": collector_site.get("region") or "",
            "country_code": collector_site.get("country_code") or "",
            "lat": collector_site.get("lat"),
            "lon": collector_site.get("lon"),
            "ip": (self_info.get("TailscaleIPs") or [""])[0]
            or collector_site.get("ip"),
            "public_ip": collector_site.get("public_ip"),
            "provider": collector_site.get("provider") or "",
            "os": (self_info.get("OS") or "").lower() or "linux",
        }
        links = []
        for node in nodes:
            if not node.get("online"):
                continue
            links.append(
                {
                    "source": "collector",
                    "target": node["id"],
                    "online": True,
                    "reachable": bool(node.get("reachable")),
                    "latency_ms": node.get("latency_ms"),
                    "path": node.get("path"),
                    "rate_bps": float((node.get("traffic") or {}).get("total_bps") or 0),
                }
            )
        finished_ms = now_ms()
        snapshot = {
            "ready": True,
            "generated_at_ms": finished_ms,
            "cycle_started_at_ms": started_ms,
            "cycle_duration_ms": finished_ms - started_ms,
            "interval_seconds": self.interval,
            "timezone": "Asia/Shanghai",
            "backend_state": status.get("BackendState"),
            "tailnet_suffix": status.get("MagicDNSSuffix") or "",
            "collector": collector_info,
            "summary": summary,
            "nodes": nodes,
            "links": links,
            "warnings": warnings,
            "probe_spec": {
                "interval_seconds": self.interval,
                "ping_timeout_seconds": self.ping_timeout,
                "ssh_recheck_seconds": SSH_RECHECK_MS / 1000,
                "history_buckets": HISTORY_BUCKETS,
                "history_bucket_minutes": BUCKET_MS / 60000,
                "history_retention_days": self.history_retention_days,
                "active_flow_threshold_bps": 5000,
                "host_metrics_source": "ssh /proc + statvfs (read-only)",
                "note": (
                    "Tailnet nodes: reachable = tailscale ping OR PeerAPI OR SSH TCP. "
                    "Manual nodes: reachable = SSH TCP on the configured port."
                ),
            },
        }
        with self._state_lock:
            self._state = snapshot
            self._last_error = None
        LOG.info(
            "cycle: %s nodes, %s reachable, %s degraded, %s offline, %sms",
            summary["total"],
            summary["reachable"],
            summary["degraded"],
            summary["offline"],
            snapshot["cycle_duration_ms"],
        )
        return self.snapshot()
