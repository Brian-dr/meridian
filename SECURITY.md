# Security policy

Meridian is a self-hosted, single-administrator operations dashboard.

## Supported version

Security fixes are provided for the latest released minor version (currently
0.2.x).

## Reporting a vulnerability

Please use GitHub's **Security → Report a vulnerability** private advisory on
the repository instead of opening a public issue. Include reproduction steps,
affected version, and whether the issue needs a configured admin password or
an existing authenticated session. Do not send real private keys, session
cookies or production IP lists.

## Deployment basics

- `/api/state`, `/api/health` and the dashboard are readable without login.
  Keep Meridian behind Tailscale, an authenticated reverse proxy, or an
  otherwise trusted network. Do not expose it directly to the public internet.
- Always set `MERIDIAN_ADMIN_PASSWORD` (or `_FILE`) to use the management
  console. Without it, management writes are disabled.
- Use TLS at a reverse proxy and set `MERIDIAN_COOKIE_SECURE=1` when the
  browser connects over HTTPS.
- Prefer running the service as an unprivileged user. The included systemd
  unit applies `NoNewPrivileges`, `ProtectSystem=strict` and restricts writes
  to the data directory.
- The SSH private key path entered in the UI is read on the Meridian host and
  never sent to the browser. Host keys for manually added nodes are pinned
  per node after explicit fingerprint confirmation.
- Meridian does not execute arbitrary remote commands or restart hosts in
  v0.2. Do not add a web shell without its own authentication, authorization,
  confirmation and audit design.
