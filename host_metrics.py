"""Host-level CPU, memory, disk and NIC-throughput collection over SSH.

The collector runs from the Meridian host and only uses the standard library.  Each
sample is a short, read-only command that reads Linux's ``/proc`` and
``statvfs``.  The remote command never runs sudo and never changes a host.

Two consecutive samples are needed for CPU fraction and network throughput.
The in-memory previous sample is deliberately only kept for process lifetime:
after a restart the first cycle reports those rates as unavailable rather than
making up an average.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import subprocess
import time
from typing import Any, Dict, Optional


LOG = logging.getLogger("meridian.host_metrics")

KEY_TYPE_ORDER = (
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "ssh-rsa",
)


class HostKeyScanError(RuntimeError):
    """Raised when a host key cannot be retrieved or understood."""


def _key_sort_key(key: Dict[str, Any]):
    kind = key.get("type") or ""
    try:
        return (KEY_TYPE_ORDER.index(kind), kind)
    except ValueError:
        return (len(KEY_TYPE_ORDER), kind)


def known_hosts_target(address: str, port: int) -> str:
    """OpenSSH's known_hosts spelling for a host at a non-standard port."""
    if int(port) == 22:
        return address
    return "[%s]:%d" % (address, int(port))


def fingerprint_public_key(blob: str) -> str:
    """Return the OpenSSH-style SHA256 fingerprint for a base64 key blob."""
    try:
        raw = base64.b64decode(blob, validate=True)
    except (ValueError, TypeError) as exc:
        raise HostKeyScanError("host key is not valid base64") from exc
    if not raw:
        raise HostKeyScanError("host key is empty")
    digest = base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")
    return "SHA256:" + digest


def scan_host_keys(
    address: str,
    port: int,
    ssh_keyscan_bin: str = "ssh-keyscan",
    timeout: float = 6.0,
) -> Dict[str, Any]:
    """Ask the host for its public key(s); never modifies trust files.

    Returns ``host_keys`` (safe metadata to display to the administrator),
    ``fingerprints`` and the ``known_hosts_lines`` that can be pinned only
    after the administrator confirms the fingerprints.  No private material
    is involved and SSH authentication is not attempted here.
    """
    started = time.monotonic()
    target = known_hosts_target(address, port)
    try:
        proc = subprocess.run(
            [
                ssh_keyscan_bin,
                "-T",
                str(max(1, int(round(timeout)))),
                "-p",
                str(int(port)),
                address,
            ],
            capture_output=True,
            text=True,
            timeout=timeout + 4.0,
        )
    except subprocess.TimeoutExpired:
        raise HostKeyScanError("ssh-keyscan timed out")
    except OSError as exc:
        raise HostKeyScanError("cannot run ssh-keyscan: %s" % exc)
    if proc.returncode not in (0, 1):
        # ssh-keyscan uses exit code 1 when one or more hosts could not be
        # reached even if it has partial output.  Anything else is fatal.
        detail = " ".join((proc.stderr or proc.stdout or "").split())
        raise HostKeyScanError(detail[:160] or "ssh-keyscan failed")

    keys_by_identity = {}
    for raw_line in (proc.stdout or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        _reported_host, key_type, blob = parts[0], parts[1], parts[2]
        if not re.fullmatch(r"[A-Za-z0-9._@+-]+", key_type):
            continue
        try:
            fingerprint = fingerprint_public_key(blob)
        except HostKeyScanError:
            continue
        identity = (key_type, fingerprint)
        if identity in keys_by_identity:
            continue
        keys_by_identity[identity] = {
            "type": key_type,
            "fingerprint": fingerprint,
            "line": "%s %s %s" % (target, key_type, blob),
        }

    keys = sorted(keys_by_identity.values(), key=_key_sort_key)
    if not keys:
        detail = " ".join((proc.stderr or "").split()) or "no host keys returned"
        raise HostKeyScanError(detail[:160])
    return {
        "host_keys": [
            {"type": key["type"], "fingerprint": key["fingerprint"]} for key in keys
        ],
        "fingerprints": sorted(key["fingerprint"] for key in keys),
        "known_hosts_lines": [key["line"] for key in keys],
        "duration_ms": int(round((time.monotonic() - started) * 1000)),
    }


REMOTE_PYTHON = r'''
import json
import os

def read_text(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()

cpu = {}
threads = 0
for line in read_text("/proc/stat").splitlines():
    if line.startswith("cpu "):
        parts = line.split()
        cpu = {
            "user": int(parts[1]), "nice": int(parts[2]),
            "system": int(parts[3]), "idle": int(parts[4]),
            "iowait": int(parts[5]), "irq": int(parts[6]),
            "softirq": int(parts[7]), "steal": int(parts[8]),
        }
    elif line.startswith("cpu") and line[3:4].isdigit():
        threads += 1

mem = {}
for line in read_text("/proc/meminfo").splitlines():
    key, _, rest = line.partition(":")
    if key in ("MemTotal", "MemAvailable", "MemFree", "Buffers", "Cached"):
        fields = rest.split()
        if len(fields) >= 2:
            mem[key] = int(fields[0]) * 1024
mem_total = mem.get("MemTotal", 0)
mem_available = mem.get("MemAvailable")
if mem_available is None:
    mem_available = (mem.get("MemFree", 0) + mem.get("Buffers", 0)
                     + mem.get("Cached", 0))

nets = {}
for line in read_text("/proc/net/dev").splitlines()[2:]:
    if ":" not in line:
        continue
    name, fields = line.split(":", 1)
    parts = fields.split()
    if len(parts) >= 16 and name.strip() != "lo":
        nets[name.strip()] = {
            "rx_bytes": int(parts[0]), "tx_bytes": int(parts[8])
        }

st = os.statvfs("/")
disk_total = st.f_frsize * st.f_blocks
disk_free = st.f_bfree * st.f_frsize
disk_available = st.f_bavail * st.f_frsize
uptime = float(read_text("/proc/uptime").split()[0])
load1 = float(read_text("/proc/loadavg").split()[0])

print(json.dumps({
    "hostname": os.uname()[1],
    "kernel": os.uname()[2],
    "threads": threads,
    "cpu_ticks": cpu,
    "load1": load1,
    "uptime_seconds": uptime,
    "memory": {"total_bytes": mem_total, "available_bytes": mem_available},
    "disk": {"total_bytes": disk_total, "used_bytes": disk_total - disk_free,
             "available_bytes": disk_available, "mount": "/"},
    "network": {
        "rx_bytes": sum(v["rx_bytes"] for v in nets.values()),
        "tx_bytes": sum(v["tx_bytes"] for v in nets.values()),
        "interfaces": sorted(nets),
    },
}, separators=(",", ":")))
'''.strip()


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _int(value: Any) -> Optional[int]:
    number = _number(value)
    if number is None:
        return None
    return int(number)


def _ratio(used: Optional[float], total: Optional[float]) -> Optional[float]:
    if used is None or not total or total <= 0:
        return None
    return round(max(0.0, min(100.0, used / total * 100.0)), 1)


def _public_error(text: str) -> str:
    """Return a short, safe diagnostic that never includes command output."""
    clean = " ".join(str(text or "").split())
    for phrase in (
        "Connection timed out",
        "Connection refused",
        "Permission denied",
        "No route to host",
        "Network is unreachable",
        "Host key verification failed",
        "Could not resolve hostname",
    ):
        if phrase.lower() in clean.lower():
            return phrase.lower()
    return clean[:140] or "ssh failed"


class HostMetricsCollector:
    """Pull /proc-based host metrics through the dedicated monitoring SSH key."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        config = config or {}
        self.config = config
        self.enabled = bool(config.get("enabled")) and bool(config.get("nodes"))
        self.ssh_bin = config.get("ssh_bin") or "/usr/bin/ssh"
        self.ssh_keyscan_bin = config.get("ssh_keyscan_bin") or "ssh-keyscan"
        self.key_file = config.get("identity_file") or ""
        self.known_hosts_file = config.get("known_hosts_file") or ""
        self.connect_timeout = float(config.get("connect_timeout_seconds") or 8)
        self.command_timeout = float(config.get("command_timeout_seconds") or 14)
        self.control_path = config.get("control_path") or ""
        self.control_persist = int(config.get("control_persist_seconds") or 0)
        self.nodes: Dict[str, Dict[str, Any]] = config.get("nodes") or {}
        self._previous: Dict[str, Dict[str, Any]] = {}

    def update_config(self, config: Dict[str, Any]) -> None:
        """Replace configuration while retaining previous CPU/NIC counters."""
        fresh = HostMetricsCollector(config)
        self.__dict__["config"] = config
        self.enabled = fresh.enabled
        self.ssh_bin = fresh.ssh_bin
        self.ssh_keyscan_bin = fresh.ssh_keyscan_bin
        self.key_file = fresh.key_file
        self.known_hosts_file = fresh.known_hosts_file
        self.connect_timeout = fresh.connect_timeout
        self.command_timeout = fresh.command_timeout
        self.control_path = fresh.control_path
        self.control_persist = fresh.control_persist
        self.nodes = fresh.nodes

    def configured_for(self, node_id: str) -> bool:
        return bool(self.enabled and self._entry(node_id))

    def _entry(self, node_id: str) -> Optional[Dict[str, Any]]:
        entry = self.nodes.get(node_id)
        if entry is None or not entry.get("username"):
            return None
        return entry

    def unavailable(self, state: str, error: Optional[str] = None) -> Dict[str, Any]:
        return {
            "ok": False,
            "state": state,
            "source": "ssh-procfs",
            "collected_at_ms": None,
            "error": error,
        }

    def not_configured(self, node_id: str) -> Dict[str, Any]:
        if not self.enabled:
            return self.unavailable("not_configured", "host metrics are not configured")
        if not self._entry(node_id):
            return self.unavailable("not_configured", "no SSH username is configured")
        return self.unavailable("not_configured")

    def collect_one(self, node_id: str) -> Dict[str, Any]:
        entry = self._entry(node_id)
        if entry is None:
            return self.not_configured(node_id)
        key_file = entry.get("identity_file") or self.key_file
        if not key_file:
            return self.unavailable("not_configured", "identity_file is missing")

        started = time.monotonic()
        now = int(time.time() * 1000)
        args = [
            self.ssh_bin,
            "-i",
            key_file,
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "BatchMode=yes",
            "-o",
            "PasswordAuthentication=no",
            "-o",
            "ConnectTimeout=%g" % self.connect_timeout,
            "-o",
            "ServerAliveInterval=4",
            "-o",
            "ServerAliveCountMax=1",
        ]
        known_hosts_file = entry.get("known_hosts_file") or self.known_hosts_file
        strict = bool(entry.get("strict_host_key"))
        if strict:
            args += ["-o", "StrictHostKeyChecking=yes"]
        else:
            args += ["-o", "StrictHostKeyChecking=accept-new"]
        if known_hosts_file:
            args += ["-o", "UserKnownHostsFile=" + known_hosts_file]
        if self.control_path:
            # Reuse one authenticated SSH transport per host.  The first cycle
            # (or a reconnect after a path drops) pays the handshake; steady
            # state cycles only open a multiplexed channel.
            args += [
                "-o",
                "ControlMaster=auto",
                "-o",
                "ControlPath=" + self.control_path,
                "-o",
                "ControlPersist=%d" % max(1, self.control_persist),
            ]
        args += [
            "-p",
            str(int(entry.get("port") or 22)),
            "%s@%s" % (entry["username"], entry.get("address") or node_id),
            "python3 -",
        ]
        try:
            proc = subprocess.run(
                args,
                input=REMOTE_PYTHON,
                capture_output=True,
                text=True,
                timeout=self.command_timeout,
                start_new_session=True,
            )
        except subprocess.TimeoutExpired:
            return self.unavailable("error", "ssh command timed out")
        except OSError as exc:
            return self.unavailable("error", "cannot run ssh: %s" % exc)

        if proc.returncode != 0:
            return self.unavailable(
                "error",
                _public_error((proc.stderr or "").strip().splitlines()[-1]
                              if (proc.stderr or "").strip() else "ssh failed"),
            )
        raw: Optional[Dict[str, Any]] = None
        for candidate in reversed((proc.stdout or "").splitlines()):
            candidate = candidate.strip()
            if not candidate.startswith("{"):
                continue
            try:
                parsed = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                raw = parsed
                break
        if raw is None:
            return self.unavailable("error", "host returned no JSON metrics")

        cpu_ticks = raw.get("cpu_ticks") or {}
        total_ticks = (
            int(cpu_ticks.get("user") or 0)
            + int(cpu_ticks.get("nice") or 0)
            + int(cpu_ticks.get("system") or 0)
            + int(cpu_ticks.get("idle") or 0)
            + int(cpu_ticks.get("iowait") or 0)
            + int(cpu_ticks.get("irq") or 0)
            + int(cpu_ticks.get("softirq") or 0)
            + int(cpu_ticks.get("steal") or 0)
        )
        idle_ticks = int(cpu_ticks.get("idle") or 0) + int(cpu_ticks.get("iowait") or 0)
        if total_ticks <= 0:
            return self.unavailable("error", "host returned no CPU counters")

        rx = int((raw.get("network") or {}).get("rx_bytes") or 0)
        tx = int((raw.get("network") or {}).get("tx_bytes") or 0)
        prev = self._previous.get(node_id)
        cpu_pct: Optional[float] = None
        rx_bps: Optional[float] = None
        tx_bps: Optional[float] = None
        if prev:
            dt = (now - int(prev["at_ms"])) / 1000.0
            d_total = total_ticks - int(prev["total_ticks"])
            d_idle = idle_ticks - int(prev["idle_ticks"])
            if dt > 0 and d_total > 0 and d_idle >= 0:
                cpu_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)
            if dt > 0:
                if rx >= int(prev["rx_bytes"]):
                    rx_bps = round((rx - int(prev["rx_bytes"])) * 8.0 / dt, 1)
                if tx >= int(prev["tx_bytes"]):
                    tx_bps = round((tx - int(prev["tx_bytes"])) * 8.0 / dt, 1)
        self._previous[node_id] = {
            "at_ms": now,
            "total_ticks": total_ticks,
            "idle_ticks": idle_ticks,
            "rx_bytes": rx,
            "tx_bytes": tx,
        }

        memory = raw.get("memory") or {}
        mem_total = max(0, int(memory.get("total_bytes") or 0))
        mem_available = max(0, int(memory.get("available_bytes") or 0))
        mem_used = max(0, mem_total - mem_available)
        disk = raw.get("disk") or {}
        disk_total = max(0, int(disk.get("total_bytes") or 0))
        disk_used = max(0, int(disk.get("used_bytes") or 0))
        network_total = None
        if rx_bps is not None or tx_bps is not None:
            network_total = round((rx_bps or 0.0) + (tx_bps or 0.0), 1)
        return {
            "ok": True,
            "state": "ok",
            "source": "ssh-procfs",
            "collected_at_ms": now,
            "duration_ms": int(round((time.monotonic() - started) * 1000)),
            "hostname": raw.get("hostname") or "",
            "kernel": raw.get("kernel") or "",
            "uptime_seconds": _number(raw.get("uptime_seconds")),
            "cpu": {
                "usage_pct": cpu_pct,
                "threads": max(0, int(raw.get("threads") or 0)),
                "load1": _number(raw.get("load1")),
            },
            "memory": {
                "used_bytes": mem_used,
                "total_bytes": mem_total,
                "usage_pct": _ratio(mem_used, mem_total),
            },
            "disk": {
                "used_bytes": disk_used,
                "total_bytes": disk_total,
                "usage_pct": _ratio(disk_used, disk_total),
                "mount": "/",
            },
            "network": {
                "rx_bytes": rx,
                "tx_bytes": tx,
                "rx_bps": rx_bps,
                "tx_bps": tx_bps,
                "total_bps": network_total,
                "interfaces": list((raw.get("network") or {}).get("interfaces") or []),
            },
            "error": None,
        }

    def collect_many(self, node_ids) -> Dict[str, Dict[str, Any]]:
        results: Dict[str, Dict[str, Any]] = {}
        for node_id in node_ids:
            results[node_id] = self.collect_one(node_id)
        return results
