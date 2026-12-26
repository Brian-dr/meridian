# Configuration

Meridian reads three kinds of configuration:

1. **`sites.json`** — optional display name/coordinates for the collector host
   and cached location overrides for Tailscale-discovered peers. Copy
   `sites.example.json` to `sites.json` and adjust the collector latitude and
   longitude if you want the map links to be drawn. Missing values are shown
   as unknown rather than invented.
2. **`host_metrics.json`** — file-based SSH settings for automatically
   discovered Tailscale nodes. Copy `host_metrics.example.json` to
   `host_metrics.json` when you want to use the Tailscale path. Manual nodes
   added in the web UI do not require editing this file; their SSH username,
   port, optional identity path and pinned host key are stored separately in
   `data/nodes.json`.
3. **Environment variables** — listen address/port, admin password and paths
   (see the main README).

`sites.json` and `host_metrics.json` are intentionally ignored by git because
they normally contain real infrastructure details. The `.example.json` files
are safe to commit. Never commit `data/`.

## Host metrics SSH key

The metrics command is read-only and needs `python3` on the target. The SSH
user only needs to read `/proc/stat`, `/proc/meminfo`, `/proc/net/dev` and
call `statvfs("/")`; `sudo` is not used.

For file-based Tailscale nodes:

```sh
ssh-keygen -t ed25519 -f /opt/meridian/data/ssh/id_ed25519 -N ''
# Append the public key to ~/.ssh/authorized_keys on each target (as the
# selected SSH username), preferably with restrict,from=... options.
```

Then set `identity_file` in `host_metrics.json`. Individual entries under
`nodes` may also set their own `identity_file`, `address`, `port`,
`username`, `known_hosts_file` and `strict_host_key`.

For nodes added in **Manage → Manual nodes**, the SSH identity path is an
optional per-node override. Leave it empty to use the global
`identity_file`. Host keys are scanned with `ssh-keyscan`, shown as SHA256
fingerprints, and only written to a per-node known-hosts file after you
explicitly confirm them.
