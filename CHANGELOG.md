# Changelog

## 0.2.0 — 2026-12-26

### Added

- Single-administrator login with an in-memory session cookie, CSRF-protected
  write APIs and basic failed-login throttling.
- Manual nodes that do not need Tailscale: add, edit, delete, enable/disable,
  location fields, optional per-node SSH identity path and optional custom port.
- SSH connection test that scans host keys with `ssh-keyscan`, displays SHA256
  fingerprints, authenticates with a read-only metrics command, and pins the
  confirmed key in a per-node `known_hosts` file.
- Runtime settings for sampling interval (5–3600 s) and history retention
  (1–365 days).
- Dockerfile, Compose file, env example, generic systemd installer and CI.
- Clean example configuration; real configs, screenshots containing customer
  details and user data are excluded from git.

### Changed

- Tailscale is now optional: when the CLI is missing, manual nodes still
  collect and the cause is surfaced as a warning.
- The dashboard headline now uses `summary.online` (Tailnet control-plane
  online + manually reachable nodes); `summary.tailnet_online` remains for
  compatibility.
- Manual nodes show a `MANUAL` badge, use their configured SSH port in labels
  and do not claim to have Tailnet byte counters.
- `HostMetricsCollector` accepts per-node `identity_file`, `address` and
  `known_hosts_file` overrides.
- Settings changed in the UI wake the collector loop immediately instead of
  waiting for the old interval to elapse.

### Security

- Host-key pinning for manual nodes uses `StrictHostKeyChecking=yes`.
- Write endpoints require the session cookie and a CSRF header; mutating a
  node's address/port requires new fingerprint confirmation.
- Private keys are never accepted through or returned by the browser API;
  only an absolute path on the Meridian host is stored.
- No remote shell, deployment or restart functionality is part of this release.

## 0.1.0

- Initial Tailnet-first monitoring dashboard: Tailscale discovery, active
  reachability probes, world map, host metrics over read-only SSH, 24-hour
  history and a dependency-free static frontend.
