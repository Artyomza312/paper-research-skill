"""Lazy opt-in loaders for isolated upstream modules.

Sci-Hub and Google Scholar modules are moved out of the package into
``optional-scihub/`` and ``optional-scholar/`` at the vendor root. They are
disabled by default, never imported in normal paths, and deleting either folder
removes its capability without affecting the rest of ``paper_search_mcp``.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

ENABLE_SCIHUB_ENV = "PAPER_SEARCH_MCP_ENABLE_SCIHUB"
ENABLE_SCHOLAR_ENV = "PAPER_SEARCH_MCP_ENABLE_SCHOLAR"

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_VENDOR_ROOT = Path(__file__).resolve().parent.parent
_SCIHUB_PATH = _VENDOR_ROOT / "optional-scihub" / "sci_hub.py"
_SCHOLAR_PATH = _VENDOR_ROOT / "optional-scholar" / "google_scholar.py"

_scihub_module: Optional[ModuleType] = None
_scholar_module: Optional[ModuleType] = None


def is_opt_in_enabled(env_var: str) -> bool:
    """Return True only when ``env_var`` is explicitly set to a truthy value."""
    return os.getenv(env_var, "").strip().lower() in _TRUTHY


def _load_module_from_path(module_name: str, path: Path) -> ModuleType:
    if not path.is_file():
        raise RuntimeError(
            f"Optional module not installed ({path.parent.name}/{path.name} is missing)."
        )
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not create module spec for {path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def optional_scihub_available() -> bool:
    return is_opt_in_enabled(ENABLE_SCIHUB_ENV) and _SCIHUB_PATH.is_file()


def optional_scholar_available() -> bool:
    return is_opt_in_enabled(ENABLE_SCHOLAR_ENV) and _SCHOLAR_PATH.is_file()


def load_optional_scihub_fetcher() -> Any:
    """Return ``SciHubFetcher`` only after explicit opt-in, else raise."""
    global _scihub_module
    if not is_opt_in_enabled(ENABLE_SCIHUB_ENV):
        raise RuntimeError(
            f"Sci-Hub support is isolated and disabled by default. "
            f"Set {ENABLE_SCIHUB_ENV}=1 to opt in (see optional-scihub/README.md)."
        )
    if _scihub_module is None:
        _scihub_module = _load_module_from_path(
            "paper_search_mcp_optional_scihub", _SCIHUB_PATH
        )
    return _scihub_module.SciHubFetcher


def load_optional_scholar_classes() -> tuple[Any, Any]:
    """Return ``(GoogleScholarSearcher, GoogleScholarSearchError)`` if opted in."""
    global _scholar_module
    if not is_opt_in_enabled(ENABLE_SCHOLAR_ENV):
        raise RuntimeError(
            f"Google Scholar support is isolated and disabled by default. "
            f"Set {ENABLE_SCHOLAR_ENV}=1 to opt in (see optional-scholar/README.md)."
        )
    if _scholar_module is None:
        _scholar_module = _load_module_from_path(
            "paper_search_mcp_optional_scholar", _SCHOLAR_PATH
        )
    return (
        _scholar_module.GoogleScholarSearcher,
        _scholar_module.GoogleScholarSearchError,
    )
