# Third-party notices

Meridian's own source code is released under the MIT License (see `LICENSE`).
The following third-party assets are included or derived from upstream
projects and remain under their own licenses.

## Natural Earth / world-atlas

- **Data:** Natural Earth, 1:110m admin-0 countries — public domain.
  <https://www.naturalearthdata.com/>
- **Packaging and conversion:** `world-atlas` 2.x (ISC License),
  Copyright 2013–2019 Michael Bostock.
  <https://github.com/topojson/world-atlas>
- Files in this repository: `tools/world-atlas-countries-110m.json` and the
  derived `static/world.json`.
- The original Natural Earth data is public domain; the ISC notice for the
  world-atlas package is reproduced in `licenses/world-atlas-LICENSE.txt`.

## Fonts

Both font files are redistributed unmodified as `/static/fonts/*.woff2` and
are licensed under the **SIL Open Font License, Version 1.1**; the full text
is in `licenses/OFL-1.1.txt`.

- **Manrope** — Copyright 2018 The Manrope Project Authors
  (<https://github.com/googlefonts/manrope>), via Fontsource.
- **JetBrains Mono** — Copyright 2020 The JetBrains Mono Project Authors
  (<https://github.com/JetBrains/JetBrainsMono>), via Fontsource.

## Runtime tools (not redistributed)

Meridian invokes the operating system's `tailscale`, `ssh`, `ssh-keyscan` and
`python3` when those features are enabled. They remain under their respective
licenses and are not bundled in this repository or the Docker image except
for the `openssh-client` package installed by the Dockerfile.
