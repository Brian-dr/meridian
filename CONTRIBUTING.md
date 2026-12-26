# Contributing

Meridian intentionally has no Python dependencies outside the standard
library and no JavaScript build step.

## Development

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
python3 -m compileall -q app.py collector.py host_metrics.py registry.py auth.py
```

Python 3.9 is the minimum supported version. The GitHub Actions workflow also
tests Python 3.12.

## Design constraints

- Do not commit real node addresses, host names, screenshots containing them,
  SSH keys, cookies, database files, or `data/`.
- Keep read endpoints read-only. Any new write action needs an authenticated
  session, CSRF protection, input validation, and tests.
- Prefer explicit errors and `null` values over invented telemetry.
- Add a unittest for parser, validation, or security changes.
- Keep the browser UI dependency-free and respect the existing dark visual
  language, keyboard access and reduced-motion support.
