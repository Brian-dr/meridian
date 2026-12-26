#!/usr/bin/env python3
"""Meridian web server.

The app is intentionally dependency-free: Python 3.9's standard library and
the local ``tailscale`` CLI are all it needs.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import tempfile
import threading
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import unquote, urlsplit

from auth import AdminAuth, COOKIE_NAME, SESSION_TTL_SECONDS, from_environment
from collector import Collector
from host_metrics import HostKeyScanError, HostMetricsCollector, scan_host_keys
from registry import (
    INTERVAL_MAX_SECONDS,
    INTERVAL_MIN_SECONDS,
    RETENTION_MAX_DAYS,
    RETENTION_MIN_DAYS,
    Registry,
    RegistryError,
    validate_address,
    validate_fingerprints,
    validate_identity_file,
    validate_node_fields,
    validate_port,
    validate_username,
)


LOG = logging.getLogger("meridian.server")
VERSION = "0.2.0"
MAX_API_BODY_BYTES = 64 * 1024

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; "
    "script-src 'self'; font-src 'self'; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)


def _safe_static_file(static_dir: Path, request_path: str) -> Optional[Path]:
    """Resolve a URL path beneath static_dir, or return None for invalid paths."""
    try:
        decoded = unquote(request_path)
    except Exception:
        return None
    if "\x00" in decoded or "\\" in decoded:
        return None
    rel = decoded.lstrip("/")
    if rel == "":
        rel = "index.html"
    if any(part in ("", ".", "..") for part in Path(rel).parts):
        return None
    root = static_dir.resolve()
    candidate = (root / rel).resolve()
    if os.path.commonpath([str(root), str(candidate)]) != str(root):
        return None
    if not candidate.is_file():
        return None
    return candidate


class MeridianHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        handler_class,
        collector: Collector,
        static_dir: Path,
        registry: Registry,
        auth: AdminAuth,
    ):
        self.collector = collector
        self.static_dir = static_dir
        self.registry = registry
        self.auth = auth
        self.refresh_lock = threading.Lock()
        super().__init__(server_address, handler_class)


class MeridianHandler(BaseHTTPRequestHandler):
    server_version = "Meridian/" + VERSION
    protocol_version = "HTTP/1.1"

    # The handler instance is created with a reference to MeridianHTTPServer.
    # Type checkers see a plain BaseHTTPRequestHandler here; the runtime object
    # is always MeridianHTTPServer.
    server: MeridianHTTPServer

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        cache_control: str = "no-store",
        send_body: bool = True,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self._security_headers()
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def _send_json(
        self,
        payload: Any,
        status: int = 200,
        send_body: bool = True,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        body = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        self._send_bytes(
            status,
            body,
            "application/json; charset=utf-8",
            "no-store",
            send_body,
            extra_headers,
        )

    def _read_json_object(self) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_json({"ok": False, "error": "invalid Content-Length"}, 400)
            self.close_connection = True
            return None
        if length < 0 or length > MAX_API_BODY_BYTES:
            self._send_json({"ok": False, "error": "request body too large"}, 413)
            self.close_connection = True
            return None
        raw = self.rfile.read(length) if length else b""
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type and content_type != "application/json":
            self._send_json({"ok": False, "error": "Content-Type must be application/json"}, 415)
            return None
        try:
            payload = json.loads((raw or b"{}").decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json({"ok": False, "error": "invalid JSON body"}, 400)
            return None
        if not isinstance(payload, dict):
            self._send_json({"ok": False, "error": "JSON body must be an object"}, 400)
            return None
        return payload

    def _session_token(self) -> Optional[str]:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return None
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def _current_session(self) -> Optional[Dict[str, Any]]:
        return self.server.auth.session(self._session_token())

    def _auth_payload(self) -> Dict[str, Any]:
        session = self._current_session()
        return {
            "ok": True,
            "configured": self.server.auth.configured,
            "authenticated": bool(session),
            "csrf": session["csrf"] if session else None,
            "version": VERSION,
        }

    def _require_admin(self, csrf_required: bool = True) -> Optional[Dict[str, Any]]:
        session = self._current_session()
        if not session:
            self._send_json(
                {"ok": False, "error": "administrator login required"}, 401
            )
            return None
        if csrf_required and not AdminAuth.csrf_valid(
            session, self.headers.get("X-Meridian-CSRF")
        ):
            self._send_json({"ok": False, "error": "invalid CSRF token"}, 403)
            return None
        return session

    def _admin_payload(self) -> Dict[str, Any]:
        host_metrics = self.server.collector.host_metrics
        return {
            "ok": True,
            "version": VERSION,
            "nodes": self.server.registry.list_nodes(),
            "settings": self.server.registry.settings(),
            "limits": {
                "interval_seconds": [INTERVAL_MIN_SECONDS, INTERVAL_MAX_SECONDS],
                "history_retention_days": [RETENTION_MIN_DAYS, RETENTION_MAX_DAYS],
            },
            "ssh": {
                "identity_file": host_metrics.key_file,
                "ssh_bin": host_metrics.ssh_bin,
                "ssh_keyscan_bin": host_metrics.ssh_keyscan_bin,
                "connect_timeout_seconds": host_metrics.connect_timeout,
                "global_known_hosts_file": host_metrics.known_hosts_file,
            },
        }

    @staticmethod
    def _session_cookie(token: str, max_age: int) -> str:
        parts = [
            "%s=%s" % (COOKIE_NAME, token),
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
            "Max-Age=%d" % max(0, int(max_age)),
        ]
        if os.environ.get("MERIDIAN_COOKIE_SECURE") == "1":
            parts.append("Secure")
        return "; ".join(parts)

    def _handle_read(self, send_body: bool) -> None:
        path = urlsplit(self.path).path
        if path == "/api/auth":
            self._send_json(self._auth_payload(), send_body=send_body)
            return
        if path == "/api/admin":
            if not self._current_session():
                self._send_json(
                    {"ok": False, "error": "administrator login required"},
                    401,
                    send_body,
                )
                return
            self._send_json(self._admin_payload(), send_body=send_body)
            return
        if path == "/api/state":
            self._send_json(self.server.collector.snapshot(), send_body=send_body)
            return
        if path == "/api/health":
            health = self.server.collector.health()
            self._send_json(
                health, 200 if health.get("ready") else 503, send_body=send_body
            )
            return
        if path.startswith("/api/"):
            self._send_json({"ok": False, "error": "not found"}, 404, send_body)
            return
        candidate = _safe_static_file(self.server.static_dir, path)
        if candidate is None:
            self._send_bytes(
                404,
                b"Not found\n",
                "text/plain; charset=utf-8",
                send_body=send_body,
            )
            return
        try:
            body = candidate.read_bytes()
        except OSError:
            self._send_bytes(
                404,
                b"Not found\n",
                "text/plain; charset=utf-8",
                send_body=send_body,
            )
            return
        suffix = candidate.suffix.lower()
        content_type = CONTENT_TYPES.get(suffix, "application/octet-stream")
        if suffix == ".woff2":
            cache = "public, max-age=604800, immutable"
        elif suffix in (".css", ".js", ".json", ".html", ".svg"):
            cache = "no-cache"
        else:
            cache = "public, max-age=3600"
        self._send_bytes(200, body, content_type, cache, send_body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler name
        self._handle_read(True)

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib handler name
        self._handle_read(False)

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler name
        path = urlsplit(self.path).path
        if path == "/api/auth/login":
            body = self._read_json_object()
            if body is None:
                return
            if not self.server.auth.configured:
                self._send_json(
                    {
                        "ok": False,
                        "error": "admin login is disabled; set MERIDIAN_ADMIN_PASSWORD on the server",
                    },
                    403,
                )
                return
            session = self.server.auth.login(body.get("password"))
            if not session:
                self._send_json(
                    {"ok": False, "error": "invalid password or too many attempts"},
                    401,
                )
                return
            old_token = self._session_token()
            if old_token:
                self.server.auth.logout(old_token)
            self._send_json(
                {
                    "ok": True,
                    "authenticated": True,
                    "csrf": session["csrf"],
                    "expires_in": session["expires_in"],
                },
                extra_headers={
                    "Set-Cookie": self._session_cookie(
                        session["token"], session["expires_in"]
                    )
                },
            )
            return

        body = self._read_json_object()
        if body is None:
            return
        if path == "/api/refresh":
            self._handle_refresh()
            return
        if path == "/api/auth/logout":
            if not self._require_admin():
                return
            self.server.auth.logout(self._session_token())
            self._send_json(
                {"ok": True},
                extra_headers={"Set-Cookie": self._session_cookie("", 0)},
            )
            return
        if path in ("/api/nodes/test", "/api/nodes", "/api/settings"):
            if not self._require_admin():
                return
            if path == "/api/nodes/test":
                self._handle_node_test(body)
            elif path == "/api/nodes":
                self._handle_node_create(body)
            else:
                self._handle_settings_update(body)
            return
        self._send_json({"ok": False, "error": "not found"}, 404)

    def do_PATCH(self) -> None:  # noqa: N802 - stdlib handler name
        body = self._read_json_object()
        if body is None:
            return
        node_id = self._node_id_from_path(urlsplit(self.path).path)
        if node_id is None:
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        if not self._require_admin():
            return
        self._handle_node_update(node_id, body)

    def do_DELETE(self) -> None:  # noqa: N802 - stdlib handler name
        body = self._read_json_object()
        if body is None:
            return
        node_id = self._node_id_from_path(urlsplit(self.path).path)
        if node_id is None:
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        if not self._require_admin():
            return
        if not self.server.registry.get_node(node_id):
            self._send_json({"ok": False, "error": "node not found"}, 404)
            return
        self.server.registry.delete_node(node_id)
        self.server.collector.reload_managed_nodes()
        self.server.collector.wake()
        self._send_json({"ok": True})

    @staticmethod
    def _node_id_from_path(path: str) -> Optional[str]:
        prefix = "/api/nodes/"
        if not path.startswith(prefix):
            return None
        node_id = unquote(path[len(prefix):])
        if "/" in node_id or not node_id.startswith("manual-"):
            return None
        if len(node_id) > 80:
            return None
        return node_id

    def _handle_refresh(self) -> None:
        if not self.server.refresh_lock.acquire(blocking=False):
            self._send_json(
                {"ok": False, "error": "refresh already in progress"}, 409
            )
            return
        try:
            state = self.server.collector.collect_once(manual=True)
            self._send_json({"ok": True, "state": state}, 200)
        except Exception as exc:
            LOG.exception("manual refresh failed")
            self.server.collector.note_failure(exc)
            self._send_json(
                {"ok": False, "error": "%s: %s" % (exc.__class__.__name__, exc)},
                502,
            )
        finally:
            self.server.refresh_lock.release()

    @staticmethod
    def _connection_fields(body: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "address": validate_address(body.get("address")),
            "port": validate_port(body.get("port", 22)),
            "username": validate_username(body.get("username")),
            "identity_file": validate_identity_file(body.get("identity_file", "")),
        }

    def _handle_node_test(self, body: Dict[str, Any]) -> None:
        try:
            fields = self._connection_fields(body)
        except RegistryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        host_metrics = self.server.collector.host_metrics
        try:
            scan = scan_host_keys(
                fields["address"],
                fields["port"],
                host_metrics.ssh_keyscan_bin,
                timeout=min(8.0, max(2.0, host_metrics.connect_timeout)),
            )
        except HostKeyScanError as exc:
            self._send_json(
                {"ok": False, "error": "host key scan failed: %s" % exc}, 502
            )
            return
        with tempfile.TemporaryDirectory(prefix="meridian-probe-") as tmp_dir:
            known_hosts = Path(tmp_dir) / "known_hosts"
            known_hosts.write_text(
                "\n".join(scan["known_hosts_lines"]) + "\n", encoding="utf-8"
            )
            config = {
                "enabled": True,
                "ssh_bin": host_metrics.ssh_bin,
                "ssh_keyscan_bin": host_metrics.ssh_keyscan_bin,
                "identity_file": fields["identity_file"] or host_metrics.key_file,
                "known_hosts_file": str(known_hosts),
                "connect_timeout_seconds": host_metrics.connect_timeout,
                "command_timeout_seconds": host_metrics.command_timeout,
                "nodes": {
                    "probe": {
                        "username": fields["username"],
                        "port": fields["port"],
                        "address": fields["address"],
                        "strict_host_key": True,
                    }
                },
            }
            result = HostMetricsCollector(config).collect_one("probe")
        authenticated = bool(result.get("ok"))
        self._send_json(
            {
                "ok": True,
                "authenticated": authenticated,
                "address": fields["address"],
                "port": fields["port"],
                "username": fields["username"],
                "host_keys": scan["host_keys"],
                "fingerprints": scan["fingerprints"],
                "hostname": result.get("hostname") if authenticated else None,
                "kernel": result.get("kernel") if authenticated else None,
                "duration_ms": result.get("duration_ms"),
                "error": None
                if authenticated
                else (result.get("error") or result.get("state") or "ssh failed"),
            }
        )

    def _scan_and_check_fingerprints(
        self, address: str, port: int, fingerprints: Optional[list]
    ) -> Optional[Dict[str, Any]]:
        """Scan again for the write path and compare with the confirmed list."""
        host_metrics = self.server.collector.host_metrics
        try:
            scan = scan_host_keys(
                address,
                port,
                host_metrics.ssh_keyscan_bin,
                timeout=min(8.0, max(2.0, host_metrics.connect_timeout)),
            )
        except HostKeyScanError as exc:
            self._send_json(
                {"ok": False, "error": "host key scan failed: %s" % exc}, 502
            )
            return None
        if fingerprints is not None and sorted(scan["fingerprints"]) != sorted(fingerprints):
            self._send_json(
                {
                    "ok": False,
                    "error": "host key changed since the connection test; review the new fingerprints",
                    "host_keys": scan["host_keys"],
                    "fingerprints": scan["fingerprints"],
                },
                409,
            )
            return None
        return scan

    def _handle_node_create(self, body: Dict[str, Any]) -> None:
        try:
            validate_node_fields(body)
            fingerprints = validate_fingerprints(body.get("host_key_fingerprints"))
            fields = self._connection_fields(body)
        except RegistryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        scan = self._scan_and_check_fingerprints(
            fields["address"], fields["port"], fingerprints
        )
        if scan is None:
            return
        try:
            record = self.server.registry.add_node(body, fingerprints)
        except RegistryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        try:
            self.server.registry.write_known_hosts(
                record["id"], scan["known_hosts_lines"]
            )
        except OSError as exc:
            self.server.registry.delete_node(record["id"])
            self._send_json({"ok": False, "error": "cannot write known_hosts: %s" % exc}, 500)
            return
        self.server.collector.reload_managed_nodes()
        self.server.collector.wake()
        self._send_json({"ok": True, "node": record})

    def _handle_node_update(self, node_id: str, body: Dict[str, Any]) -> None:
        current = self.server.registry.get_node(node_id)
        if current is None:
            self._send_json({"ok": False, "error": "node not found"}, 404)
            return
        candidate = dict(current)
        candidate.update(body)
        try:
            validate_node_fields(candidate)
            address = validate_address(body.get("address", current.get("address")))
            port = validate_port(body.get("port", current.get("port", 22)))
            fingerprints = (
                validate_fingerprints(body.get("host_key_fingerprints"))
                if "host_key_fingerprints" in body
                else None
            )
        except RegistryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        endpoint_changed = (
            address != current.get("address") or port != current.get("port")
        )
        scan = None
        if endpoint_changed and fingerprints is None:
            self._send_json(
                {
                    "ok": False,
                    "error": "changing address or port requires a new connection test and host-key confirmation",
                },
                400,
            )
            return
        if fingerprints is not None:
            scan = self._scan_and_check_fingerprints(address, port, fingerprints)
            if scan is None:
                return
        try:
            record = self.server.registry.update_node(
                node_id, body, fingerprints if fingerprints is not None else None
            )
        except KeyError:
            self._send_json({"ok": False, "error": "node not found"}, 404)
            return
        except RegistryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        if scan is not None:
            try:
                self.server.registry.write_known_hosts(
                    node_id, scan["known_hosts_lines"]
                )
            except OSError as exc:
                self._send_json(
                    {"ok": False, "error": "cannot write known_hosts: %s" % exc}, 500
                )
                return
        self.server.collector.reload_managed_nodes()
        self.server.collector.wake()
        self._send_json({"ok": True, "node": record})

    def _handle_settings_update(self, body: Dict[str, Any]) -> None:
        try:
            settings = self.server.registry.update_settings(body)
        except RegistryError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        self.server.collector.apply_settings(settings)
        self._send_json({"ok": True, "settings": settings})

    def log_message(self, fmt: str, *args) -> None:
        # Polling /api/state every 10 seconds would otherwise flood the journal.
        LOG.debug("%s - %s", self.address_string(), fmt % args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Meridian server operations dashboard")
    parser.add_argument("--version", action="version", version="meridian " + VERSION)
    parser.add_argument("--host", default=os.environ.get("MERIDIAN_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("MERIDIAN_PORT", "8799"))
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=float(os.environ.get("MERIDIAN_INTERVAL", "20")),
        help="seconds between collector cycles",
    )
    parser.add_argument(
        "--tailscale-bin",
        default=os.environ.get("MERIDIAN_TAILSCALE_BIN", "tailscale"),
    )
    parser.add_argument(
        "--host-metrics-config",
        default=os.environ.get(
            "MERIDIAN_HOST_METRICS_CONFIG", ""
        ),
        help="path to the read-only host metrics config (default: config/host_metrics.json)",
    )
    parser.add_argument("--log-level", default=os.environ.get("MERIDIAN_LOG_LEVEL", "INFO"))
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app_dir = Path(__file__).resolve().parent
    config_path = Path(
        os.environ.get("MERIDIAN_SITES_CONFIG", str(app_dir / "config" / "sites.json"))
    )
    if not config_path.is_file():
        example_path = config_path.with_name(
            config_path.stem + ".example" + config_path.suffix
        )
        if example_path.is_file():
            LOG.warning("site config %s missing; using %s", config_path, example_path)
            config_path = example_path
    host_metrics_path = (
        Path(args.host_metrics_config)
        if args.host_metrics_config
        else app_dir / "config" / "host_metrics.json"
    )
    data_dir = Path(os.environ.get("MERIDIAN_DATA_DIR", str(app_dir / "data")))
    static_dir = app_dir / "static"
    try:
        with open(config_path, "r", encoding="utf-8") as fh:
            seed = json.load(fh)
    except (OSError, ValueError) as exc:
        LOG.error("cannot load site seed %s: %s", config_path, exc)
        return 2
    host_metrics_config = {"enabled": False, "nodes": {}}
    if host_metrics_path.is_file():
        try:
            with open(host_metrics_path, "r", encoding="utf-8") as fh:
                host_metrics_config = json.load(fh)
        except (OSError, ValueError) as exc:
            LOG.error("cannot load host metrics config %s: %s", host_metrics_path, exc)
            return 2
    if not (static_dir / "index.html").is_file():
        LOG.error("static frontend missing at %s", static_dir)
        return 2

    registry = Registry(data_dir, default_interval=args.interval)
    auth = from_environment()
    collector = Collector(
        seed=seed,
        data_dir=data_dir,
        tailscale_bin=args.tailscale_bin,
        interval=args.interval,
        host_metrics_config=host_metrics_config,
        registry=registry,
    )
    try:
        collector.collect_once()
    except Exception as exc:
        LOG.exception("initial collector cycle failed; web UI will start degraded")
        collector.note_failure(exc)
    try:
        server = MeridianHTTPServer(
            (args.host, args.port),
            MeridianHandler,
            collector,
            static_dir,
            registry,
            auth,
        )
    except OSError as exc:
        LOG.error("cannot bind %s:%s: %s", args.host, args.port, exc)
        return 1
    collector.start(wait_first=True)

    def _request_shutdown(signum, _frame):
        LOG.info("received signal %s; shutting down", signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _request_shutdown)
        except (ValueError, OSError):
            pass
    LOG.info(
        "Meridian v%s listening on http://%s:%s (collector=%s, interval=%ss, admin=%s)",
        VERSION,
        args.host,
        args.port,
        args.tailscale_bin,
        collector.interval,
        "enabled" if auth.configured else "disabled",
    )
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        collector.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
