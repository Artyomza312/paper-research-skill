# Vendored Third-Party Skills

This directory contains third-party agent skills kept strictly separate from
`paper-research-skill`'s own code and skill definitions.

## `vendor/demolab/`

- **Source repository:** <https://github.com/google-gemini/demolab>
- **Upstream author / attribution:** Google Gemini (`google-gemini/demolab`)
- **Upstream commit vendored:** `19edd061dae1c4d792928177b7b8a16f0de8e7b6` (`plugin.json` version `1.3.0`)
- **License:** Apache License, Version 2.0 (Apache-2.0) — preserved in
  [`demolab/LICENSE`](demolab/LICENSE). The upstream repository does not include
  a separate `NOTICE` file.
- **Included skills:**
  - `skills/deep-research`
  - `skills/gemini-frontend-design`
  - `skills/nano-banana-parallax`
  - `skills/research-visuals` (including `references/nano-banana-3.md` and `scripts/nb3.py`)
- **Excluded from vendor copy:** `.git/` history directory.

## Why It Is Vendored

`paper-research-skill` exposes the [`research-visualize`](../skills/research-visualize/SKILL.md)
command, which gathers verified paper data from our SQLite store and delegates
visual and slide design directly to
[`demolab/skills/research-visuals/SKILL.md`](demolab/skills/research-visuals/SKILL.md).
Vendoring keeps that exact skill available locally and offline with a pinned,
auditable copy and preserved license terms.

## Separation Policy

- **Do not edit files inside `vendor/demolab/`.** Keep upstream files unmodified
  so license compliance and future upgrades remain straightforward.
- **Do not mix vendor files into our own folders** (`pra.py`, `ranking.py`,
  `figures.py`, `visuals.py`, `slides.py`, `skills/paper-*`,
  `skills/research-visualize`).
- Our own code and skill files reference `vendor/demolab/` explicitly by path
  rather than copying or renaming its files into project directories.
