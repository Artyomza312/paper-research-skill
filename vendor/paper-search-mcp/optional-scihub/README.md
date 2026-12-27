# Optional Sci-Hub Module (Isolated)

This folder contains the unmodified upstream Sci-Hub downloader
(`sci_hub.py`, originally at `paper_search_mcp/academic_platforms/sci_hub.py`).

## Default Status & Isolation

- **Off by default.** Normal imports and normal runtime paths of
  `paper-search-mcp` never import `sci_hub.py`.
- **Disabled even when `use_scihub=True` is passed** to
  `download_with_fallback` unless the explicit opt-in environment variable is
  also set.
- **Deleting this folder removes the capability completely.** Neither
  `paper_search_mcp/server.py` nor `paper_search_mcp/cli.py` requires this
  directory to exist.

## Explicit Opt-In (Not Recommended Without Legal Review)

To enable this module at runtime, set:

```bash
export PAPER_SEARCH_MCP_ENABLE_SCIHUB=1
```

Accepted truthy values: `1`, `true`, `yes`, `on` (case-insensitive).
When unset or any other value, `download_scihub` and the Sci-Hub branch of
`download_with_fallback` refuse to load this module.

## Security Audit Note

`sci_hub.py` passes `verify=False` to `requests.Session.get()` (lines 55 and
87), disabling TLS certificate verification. It has been kept unmodified inside
this isolated directory so upstream provenance remains intact.
