# Optional Sci-Hub Stub (Isolated)

This folder contains `scihub_paper_client.py`, moved from
`paperdl/modules/engines/scihub_paper_client.py`.

## Default Status & Isolation

- **Empty upstream stub (0 bytes).** In `CharlesPikachu/paperdl` at commit
  `ed97d27850eb968db1df5838e7987837755a2188`, this file is completely empty and
  was never imported or registered in `paperdl/modules/engines/__init__.py`.
- **Off by default.** Normal imports and runtime paths of `paperdl` never
  reference this directory.
- **Deleting this folder removes it completely** with zero impact on `paperdl`.
- **No Google Scholar module** exists in `paperdl` at the vendored commit
  (only a historical mention in `docs/Changelog.md`).

## Opt-In Policy

If a Sci-Hub implementation is ever added locally in the future, it must remain
behind an explicit opt-in environment variable (`PAPERDL_ENABLE_SCIHUB=1`) and
never be imported or registered in the default client path.
