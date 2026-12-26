"""Persistent state for Meridian's managed nodes and runtime settings.

Everything in this module is dependency-free and lives under the writable
``data`` directory.  Manual nodes are deliberately separate from Tailscale
discovery: the former are defined by the administrator, while Tailscale peers
remain the automatic inventory.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


LOG = logging.getLogger("meridian.registry")

INTERVAL_MIN_SECONDS = 5
INTERVAL_MAX_SECONDS = 3600
RETENTION_MIN_DAYS = 1
RETENTION_MAX_DAYS = 365
DEFAULT_RETENTION_DAYS = 7

ADDRESS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,252}$")
USERNAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
FINGERPRINT_RE = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")


class RegistryError(ValueError):
    """Invalid user input for a managed node or setting."""


def now_ms() -> int:
    return int(time.time() * 1000)


def _read_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        LOG.warning("could not read %s: %s", path, exc)
        return default


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _text(value: Any, name: str, max_length: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise RegistryError("%s must be a string" % name)
    value = value.strip()
    if "\n" in value or "\r" in value or "\x00" in value:
        raise RegistryError("%s contains control characters" % name)
    if len(value) > max_length:
        raise RegistryError("%s is too long" % name)
    if required and not value:
        raise RegistryError("%s is required" % name)
    return value


def validate_address(value: Any) -> str:
    address = _text(value, "address", 253, required=True)
    if not ADDRESS_RE.fullmatch(address):
        raise RegistryError(
            "address must be a hostname or an IPv4/IPv6 address without spaces or brackets"
        )
    return address


def validate_port(value: Any) -> int:
    if isinstance(value, bool):
        raise RegistryError("port must be an integer between 1 and 65535")
    if isinstance(value, float):
        if not value.is_integer():
            raise RegistryError("port must be an integer between 1 and 65535")
        port = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"\d+", text):
            raise RegistryError("port must be an integer between 1 and 65535")
        port = int(text)
    elif isinstance(value, int):
        port = value
    else:
        raise RegistryError("port must be an integer between 1 and 65535")
    if not 1 <= port <= 65535:
        raise RegistryError("port must be an integer between 1 and 65535")
    return port


def validate_username(value: Any) -> str:
    username = _text(value, "username", 64, required=True)
    if not USERNAME_RE.fullmatch(username):
        raise RegistryError("username contains unsupported characters")
    return username


def validate_identity_file(value: Any) -> str:
    path = _text(value, "identity_file", 512)
    if not path:
        return ""
    if not os.path.isabs(path):
        raise RegistryError("identity_file must be an absolute path on the Meridian host")
    return path


def _optional_number(value: Any, name: str, lower: float, upper: float) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise RegistryError("%s must be a number" % name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise RegistryError("%s must be a number" % name)
    if number != number or number in (float("inf"), float("-inf")):
        raise RegistryError("%s must be a finite number" % name)
    if not lower <= number <= upper:
        raise RegistryError("%s must be between %s and %s" % (name, lower, upper))
    return number


def _normalize_node_fields(payload: Dict[str, Any]) -> Dict[str, Any]:
    display_name = _text(payload.get("display_name"), "display_name", 80, required=True)
    address = validate_address(payload.get("address"))
    username = validate_username(payload.get("username"))
    port = validate_port(payload.get("port", 22))
    identity_file = validate_identity_file(payload.get("identity_file", ""))

    city = _text(payload.get("city"), "city", 80)
    country_code = _text(payload.get("country_code"), "country_code", 2).upper()
    if country_code and not re.fullmatch(r"[A-Z]{2}", country_code):
        raise RegistryError("country_code must be two letters (for example SG)")
    provider = _text(payload.get("provider"), "provider", 80) or "Manual"
    lat = _optional_number(payload.get("lat"), "lat", -90, 90)
    lon = _optional_number(payload.get("lon"), "lon", -180, 180)
    if (lat is None) != (lon is None):
        raise RegistryError("lat and lon must be provided together")

    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        raise RegistryError("enabled must be true or false")

    return {
        "display_name": display_name,
        "address": address,
        "port": port,
        "username": username,
        "identity_file": identity_file,
        "city": city,
        "country_code": country_code,
        "provider": provider,
        "lat": lat,
        "lon": lon,
        "enabled": enabled,
    }


def validate_fingerprints(value: Any) -> List[str]:
    if not isinstance(value, list) or not value:
        raise RegistryError("host_key_fingerprints must be a non-empty list")
    fingerprints: List[str] = []
    for item in value:
        if not isinstance(item, str) or not FINGERPRINT_RE.fullmatch(item):
            raise RegistryError("host key fingerprints must look like SHA256:...")
        if item not in fingerprints:
            fingerprints.append(item)
    if len(fingerprints) > 16:
        raise RegistryError("too many host key fingerprints")
    return sorted(fingerprints)


def validate_node_fields(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Public validator used by the HTTP layer before any host probe."""
    if not isinstance(payload, dict):
        raise RegistryError("request body must be a JSON object")
    return _normalize_node_fields(payload)


class Registry:
    """Thread-safe JSON store for manual nodes and runtime settings."""

    def __init__(self, data_dir: Path, default_interval: float = 20.0):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.nodes_path = self.data_dir / "nodes.json"
        self.settings_path = self.data_dir / "settings.json"
        self.ssh_dir = self.data_dir / "ssh" / "nodes"
        self._lock = threading.RLock()
        self._nodes: List[Dict[str, Any]] = self._load_nodes()
        self._settings: Dict[str, Any] = self._load_settings(default_interval)

    # -- loading and saving ------------------------------------------------

    def _load_nodes(self) -> List[Dict[str, Any]]:
        raw = _read_json(self.nodes_path, {"version": 1, "nodes": []})
        records = raw.get("nodes") if isinstance(raw, dict) else None
        if not isinstance(records, list):
            LOG.warning("ignoring malformed %s", self.nodes_path)
            return []
        valid: List[Dict[str, Any]] = []
        seen = set()
        for record in records:
            if not isinstance(record, dict):
                continue
            node_id = record.get("id")
            if not isinstance(node_id, str) or not node_id.startswith("manual-"):
                continue
            if node_id in seen:
                continue
            seen.add(node_id)
            valid.append(record)
        return valid

    def _load_settings(self, default_interval: float) -> Dict[str, Any]:
        defaults = {
            "interval_seconds": max(
                INTERVAL_MIN_SECONDS,
                min(INTERVAL_MAX_SECONDS, int(round(float(default_interval)))),
            ),
            "history_retention_days": DEFAULT_RETENTION_DAYS,
        }
        raw = _read_json(self.settings_path, {})
        stored = raw.get("settings") if isinstance(raw, dict) else None
        if not isinstance(stored, dict):
            return defaults
        settings = dict(defaults)
        try:
            settings.update(self._validate_settings_patch(stored, defaults))
        except RegistryError as exc:
            LOG.warning("ignoring invalid settings in %s: %s", self.settings_path, exc)
        return settings

    def _persist_nodes(self, nodes: List[Dict[str, Any]]) -> None:
        _write_json_atomic(self.nodes_path, {"version": 1, "nodes": nodes})

    def _persist_settings(self, settings: Dict[str, Any]) -> None:
        _write_json_atomic(
            self.settings_path, {"version": 1, "settings": settings}
        )

    # -- querying ----------------------------------------------------------

    def list_nodes(self) -> List[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._nodes)

    def get_node(self, node_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for node in self._nodes:
                if node["id"] == node_id:
                    return copy.deepcopy(node)
        return None

    def settings(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._settings)

    def known_hosts_path(self, node_id: str) -> Path:
        return self.ssh_dir / ("%s.known_hosts" % node_id)

    # -- mutations ---------------------------------------------------------

    def add_node(
        self, fields: Dict[str, Any], host_key_fingerprints: List[str]
    ) -> Dict[str, Any]:
        if not isinstance(fields, dict):
            raise RegistryError("request body must be a JSON object")
        clean = _normalize_node_fields(fields)
        fingerprints = validate_fingerprints(host_key_fingerprints)
        with self._lock:
            existing = {node["id"] for node in self._nodes}
            node_id = "manual-" + secrets.token_hex(6)
            while node_id in existing:
                node_id = "manual-" + secrets.token_hex(6)
            at_ms = now_ms()
            record = dict(clean)
            record.update(
                {
                    "id": node_id,
                    "host_key_fingerprints": fingerprints,
                    "created_at_ms": at_ms,
                    "updated_at_ms": at_ms,
                }
            )
            nodes = copy.deepcopy(self._nodes) + [record]
            self._persist_nodes(nodes)
            self._nodes = nodes
            return copy.deepcopy(record)

    def update_node(
        self,
        node_id: str,
        patch: Dict[str, Any],
        host_key_fingerprints: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if not isinstance(patch, dict):
            raise RegistryError("request body must be a JSON object")
        with self._lock:
            index = next(
                (i for i, node in enumerate(self._nodes) if node["id"] == node_id),
                None,
            )
            if index is None:
                raise KeyError(node_id)
            current = self._nodes[index]
            candidate = copy.deepcopy(current)
            for key in (
                "display_name",
                "address",
                "port",
                "username",
                "identity_file",
                "city",
                "country_code",
                "provider",
                "lat",
                "lon",
                "enabled",
            ):
                if key in patch:
                    candidate[key] = patch[key]
            clean = _normalize_node_fields(candidate)

            changed_endpoint = (
                clean["address"] != current.get("address")
                or clean["port"] != current.get("port")
            )
            if changed_endpoint:
                if host_key_fingerprints is None:
                    raise RegistryError(
                        "host key must be confirmed again after changing address or port"
                    )
                fingerprints = validate_fingerprints(host_key_fingerprints)
            elif host_key_fingerprints is not None:
                fingerprints = validate_fingerprints(host_key_fingerprints)
            else:
                fingerprints = list(current.get("host_key_fingerprints") or [])

            record = dict(clean)
            record.update(
                {
                    "id": node_id,
                    "host_key_fingerprints": fingerprints,
                    "created_at_ms": current.get("created_at_ms") or now_ms(),
                    "updated_at_ms": now_ms(),
                }
            )
            nodes = copy.deepcopy(self._nodes)
            nodes[index] = record
            self._persist_nodes(nodes)
            self._nodes = nodes
            return copy.deepcopy(record)

    def delete_node(self, node_id: str) -> bool:
        with self._lock:
            remaining = [node for node in self._nodes if node["id"] != node_id]
            if len(remaining) == len(self._nodes):
                return False
            self._persist_nodes(remaining)
            self._nodes = remaining
        try:
            self.known_hosts_path(node_id).unlink(missing_ok=True)
        except OSError as exc:
            LOG.warning("could not remove known_hosts for %s: %s", node_id, exc)
        return True

    def write_known_hosts(self, node_id: str, lines: List[str]) -> None:
        path = self.known_hosts_path(node_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)

    def _validate_settings_patch(
        self, patch: Dict[str, Any], base: Dict[str, Any]
    ) -> Dict[str, Any]:
        result = dict(base)
        if "interval_seconds" in patch:
            value = patch["interval_seconds"]
            if isinstance(value, bool):
                raise RegistryError("interval_seconds must be an integer")
            try:
                number = int(value)
                if float(value) != number:
                    raise ValueError
            except (TypeError, ValueError):
                raise RegistryError("interval_seconds must be an integer")
            if not INTERVAL_MIN_SECONDS <= number <= INTERVAL_MAX_SECONDS:
                raise RegistryError(
                    "interval_seconds must be between %s and %s"
                    % (INTERVAL_MIN_SECONDS, INTERVAL_MAX_SECONDS)
                )
            result["interval_seconds"] = number
        if "history_retention_days" in patch:
            value = patch["history_retention_days"]
            if isinstance(value, bool):
                raise RegistryError("history_retention_days must be an integer")
            try:
                number = int(value)
                if float(value) != number:
                    raise ValueError
            except (TypeError, ValueError):
                raise RegistryError("history_retention_days must be an integer")
            if not RETENTION_MIN_DAYS <= number <= RETENTION_MAX_DAYS:
                raise RegistryError(
                    "history_retention_days must be between %s and %s"
                    % (RETENTION_MIN_DAYS, RETENTION_MAX_DAYS)
                )
            result["history_retention_days"] = number
        allowed = {"interval_seconds", "history_retention_days"}
        if set(patch) - allowed:
            raise RegistryError("unknown setting(s): %s" % ", ".join(sorted(set(patch) - allowed)))
        return result

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(patch, dict):
            raise RegistryError("request body must be a JSON object")
        with self._lock:
            updated = self._validate_settings_patch(patch, self._settings)
            self._persist_settings(updated)
            self._settings = updated
            return dict(updated)
