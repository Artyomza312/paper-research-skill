# Optional Google Scholar Scraper (Isolated)

This folder contains the upstream Google Scholar HTML scraper
(`google_scholar.py`, originally at
`paper_search_mcp/academic_platforms/google_scholar.py`).

## Default Status & Isolation

- **Off by default.** Normal imports and normal runtime paths of
  `paper-search-mcp` never import `google_scholar.py` and do not include
  `"google_scholar"` in `ALL_SOURCES` (so `sources="all"` never queries it).
- **Not cached by default.** `"google_scholar"` was also removed from
  `search_cache._PUBLIC_CONNECTORS`.
- **Deleting this folder removes the capability completely.** Neither
  `paper_search_mcp/server.py` nor `paper_search_mcp/cli.py` requires this
  directory to exist.

## Explicit Opt-In

To enable this module at runtime, set:

```bash
export PAPER_SEARCH_MCP_ENABLE_SCHOLAR=1
```

Accepted truthy values: `1`, `true`, `yes`, `on` (case-insensitive).
When unset or any other value, `search_google_scholar` and CLI
`--sources google_scholar` refuse to load this module.

## Local Changes Made During Isolation

Because `google_scholar.py` was moved out of
`paper_search_mcp/academic_platforms/`, its 4 relative imports were rewritten
to absolute package imports so lazy `importlib` loading works when opted in:

- `from ..paper import Paper` -> `from paper_search_mcp.paper import Paper`
- `from ..utils import extract_doi` -> `from paper_search_mcp.utils import extract_doi`
- `from ..config import get_env` -> `from paper_search_mcp.config import get_env`
- `from .base import PaperSource` -> `from paper_search_mcp.academic_platforms.base import PaperSource`
