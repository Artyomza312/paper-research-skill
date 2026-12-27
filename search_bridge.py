#!/usr/bin/env python3
"""Paper-search automation bridge and adapter for paper-research-skill (search_bridge.py).

Stdlib-first (plus PyMuPDF, already a project dependency) adapter sitting between
OA-first scholarly search sources / vendored helpers and ``pra.py``.

Key design guarantees (fail-closed):
- OA-first sources: OpenAlex, Semantic Scholar, Crossref, arXiv; Unpaywall and CORE
  are fallback-only.
- Vendored reuse: drives pure-stdlib ``vendor/paper-lookup/scripts/arxiv_atom.py``
  and ``openalex_abstract.py`` via subprocess JSON exchange when present (with
  built-in stdlib fallbacks if absent). Heavy-dependency vendored repos
  (``paper-search-mcp``, ``arxiv-mcp-server``, ``paperdl``) are intentionally NOT
  imported on normal paths (see vendor/README.md for dependency, import-time .env,
  and TLS verify=False findings).
- Optional Sci-Hub / Google Scholar isolation: NEVER imported or enabled unless
  ``PAPER_SEARCH_ENABLE_SCIHUB=1`` / ``PAPER_SEARCH_ENABLE_SCHOLAR=1`` is explicitly
  set; deleting optional vendor folders breaks nothing.
- Credentials strictly from environment variables (``OPENALEX_API_KEY``,
  ``SEMANTIC_SCHOLAR_API_KEY``, ``CORE_API_KEY``, ``UNPAYWALL_EMAIL``,
  ``CROSSREF_MAILTO``) and never logged or persisted in URLs/manifests/DB rows.
- Per-field provenance (source + retrieved_at) with explicit conflict flagging on
  title/year/doi/venue (never silently merged).
- Deterministic deduplication: normalized DOI -> bare arXiv ID (version kept
  separately) -> Semantic Scholar / OpenAlex ID. Title+year+first-author only
  flags similarity without auto-merging.
- Resumable SQLite download queue (``bridge_candidates``, ``bridge_queue``,
  ``bridge_runs``, ``bridge_ingested_hashes``) coexisting with ``pra.py`` tables.
- Per-source rate limiting (arXiv >=3s single connection, Semantic Scholar <=1 req/s,
  Crossref polite pool), exponential backoff with jitter, Retry-After honoring,
  SSRF validation, size cap, timeout, and atomic ``.part`` -> rename staging.
- Fail-closed PDF verification (``%PDF-`` magic, HTML/login/CAPTCHA detection,
  PyMuPDF open + page_count >= 1, normalized title or DOI match in first pages,
  SHA-256 deduplication) before handoff to ``pra.ingest_source``.
- Only ``verified`` papers are ingested with ``access_level="full"``.
  ``abstract_only`` and ``metadata_only`` / ``paywalled_no_oa`` papers are strictly
  labelled and blocked from producing full-text claims.
"""

from __future__ import annotations

import argparse
import dataclasses
import email.utils
import hashlib
import ipaddress
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

try:
    import pymupdf as _pymupdf  # type: ignore
except ImportError:  # pragma: no cover
    try:
        import fitz as _pymupdf  # type: ignore
    except ImportError:
        _pymupdf = None  # type: ignore

import pra

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

VERSION = "0.1.0"
MANIFEST_VERSION = "1.0"
USER_AGENT_BASE = f"paper-research-skill-bridge/{VERSION} (OA-first local research tool)"

REPO_ROOT = Path(__file__).resolve().parent
VENDOR_PAPER_LOOKUP_SCRIPTS = REPO_ROOT / "vendor" / "paper-lookup" / "scripts"
ARXIV_ATOM_SCRIPT = VENDOR_PAPER_LOOKUP_SCRIPTS / "arxiv_atom.py"
OPENALEX_ABSTRACT_SCRIPT = VENDOR_PAPER_LOOKUP_SCRIPTS / "openalex_abstract.py"

DEFAULT_SOURCES: tuple[str, ...] = ("openalex", "semantic_scholar", "crossref", "arxiv")
ALL_OA_SOURCES: tuple[str, ...] = (
    "openalex",
    "semantic_scholar",
    "crossref",
    "arxiv",
    "unpaywall",
    "core",
)
OPTIONAL_GATED_SOURCES: dict[str, str] = {
    "scihub": "PAPER_SEARCH_ENABLE_SCIHUB",
    "sci_hub": "PAPER_SEARCH_ENABLE_SCIHUB",
    "optional-scihub": "PAPER_SEARCH_ENABLE_SCIHUB",
    "google_scholar": "PAPER_SEARCH_ENABLE_SCHOLAR",
    "scholar": "PAPER_SEARCH_ENABLE_SCHOLAR",
    "optional-scholar": "PAPER_SEARCH_ENABLE_SCHOLAR",
}

SECRET_ENV_VARS: tuple[str, ...] = (
    "OPENALEX_API_KEY",
    "SEMANTIC_SCHOLAR_API_KEY",
    "CORE_API_KEY",
    "UNPAYWALL_EMAIL",
    "CROSSREF_MAILTO",
)

REDACTED_QUERY_PARAMS = frozenset(
    {"api_key", "apikey", "key", "email", "mailto", "tool", "token", "access_token", "auth"}
)
REDACTION_MARKER = "REDACTED"

# Per-source minimum spacing (seconds) between consecutive requests.
DEFAULT_SOURCE_INTERVALS: dict[str, float] = {
    "arxiv": 3.0,              # >= 3s between requests, single connection
    "semantic_scholar": 1.0,   # <= 1 req/s
    "crossref": 0.2,           # polite pool
    "openalex": 0.1,
    "unpaywall": 0.2,          # fallback only
    "core": 1.0,               # optional fallback only
    "download": 0.5,
}

# Deterministic source priority for primary display value (conflicts still kept/flagged).
SOURCE_PRIORITY: dict[str, int] = {
    "crossref": 0,
    "openalex": 1,
    "semantic_scholar": 2,
    "unpaywall": 3,
    "arxiv": 4,
    "core": 5,
}

CONFLICT_FIELDS: tuple[str, ...] = ("title", "year", "doi", "venue")

QUEUE_STATES: tuple[str, ...] = (
    "discovered",
    "queued",
    "downloading",
    "downloaded",
    "verified",
    "ingested",
    "abstract_only",
    "metadata_only",
    "failed",
    "quarantined",
    "paywalled_no_oa",
)
TERMINAL_SKIP_STATES: frozenset[str] = frozenset(
    {"ingested", "quarantined", "paywalled_no_oa", "abstract_only", "metadata_only"}
)

DEFAULT_HTTP_TIMEOUT = 30
DEFAULT_DOWNLOAD_TIMEOUT = 60
DEFAULT_MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE = 1.0
DEFAULT_BACKOFF_CAP = 60.0
DEFAULT_VERIFY_PAGES = 3
MAX_REDIRECTS = 5

# HTML / login / CAPTCHA / paywall gate markers (lowercase substrings).
HTML_OR_GATE_MARKERS: tuple[str, ...] = (
    "<!doctype html",
    "<html",
    "<head",
    "<body",
    "cf-challenge",
    "just a moment...",
    "verify you are human",
    "are you a robot",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "captcha",
    "access denied",
    "sign in to",
    "log in to access",
    "login required",
    "institutional login",
    "purchase pdf",
    "buy this article",
    "subscribe to view",
    "paywall",
)

PDF_TEXT_GATE_MARKERS: tuple[str, ...] = (
    "verify you are human",
    "are you a robot",
    "cloudflare",
    "captcha",
    "institutional login required",
    "sign in to view",
    "purchase this article",
    "please enable javascript",
)

_DOI_PREFIX_RE = re.compile(
    r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE
)
_ARXIV_URL_RE = re.compile(
    r"^(?:https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf)/|arxiv:\s*)",
    re.IGNORECASE,
)
_ARXIV_VERSION_RE = re.compile(r"^(.*?)v(\d+)$", re.IGNORECASE)
_OPENALEX_ID_RE = re.compile(r"^(?:https?://openalex\.org/)?(w\d+)$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
}

# ---------------------------------------------------------------------------
# SQLite Schema (coexists with pra.py tables)
# ---------------------------------------------------------------------------

BRIDGE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS bridge_candidates (
    candidate_id TEXT PRIMARY KEY,
    run_id TEXT,
    query TEXT,
    doi TEXT,
    arxiv_id TEXT,
    arxiv_version TEXT,
    s2_id TEXT,
    openalex_id TEXT,
    title TEXT,
    authors_json TEXT NOT NULL DEFAULT '[]',
    year INTEGER,
    venue TEXT,
    abstract TEXT,
    license TEXT,
    oa_status TEXT,
    is_oa INTEGER,
    landing_url TEXT,
    pdf_urls_json TEXT NOT NULL DEFAULT '[]',
    sources_json TEXT NOT NULL DEFAULT '[]',
    provenance_json TEXT NOT NULL DEFAULT '{}',
    conflicts_json TEXT NOT NULL DEFAULT '{}',
    similarity_flags_json TEXT NOT NULL DEFAULT '[]',
    access_label TEXT NOT NULL DEFAULT 'unknown',
    pra_paper_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bridge_queue (
    candidate_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK(state IN (
        'discovered','queued','downloading','downloaded','verified',
        'ingested','abstract_only','metadata_only','failed','quarantined','paywalled_no_oa'
    )),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    last_error TEXT,
    next_attempt_at TEXT,
    staging_path TEXT,
    sha256 TEXT,
    source_url TEXT,
    version_type TEXT,
    license TEXT,
    verification_json TEXT,
    status_reason TEXT,
    run_id TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(candidate_id) REFERENCES bridge_candidates(candidate_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bridge_runs (
    run_id TEXT PRIMARY KEY,
    query TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    sources_queried_json TEXT NOT NULL DEFAULT '[]',
    counts_json TEXT NOT NULL DEFAULT '{}',
    manifest_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS bridge_ingested_hashes (
    sha256 TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    pra_paper_id TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_bridge_candidates_doi ON bridge_candidates(doi);
CREATE INDEX IF NOT EXISTS idx_bridge_candidates_arxiv ON bridge_candidates(arxiv_id);
CREATE INDEX IF NOT EXISTS idx_bridge_queue_state ON bridge_queue(state);
"""


# ---------------------------------------------------------------------------
# Time, text, secret redaction, and env helpers
# ---------------------------------------------------------------------------


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _collapse_ws(text: str | None) -> str:
    if not text:
        return ""
    return _WS_RE.sub(" ", _CTRL_RE.sub("", str(text))).strip()


def _normalize_match_text(text: str | None) -> str:
    if not text:
        return ""
    norm = unicodedata.normalize("NFKC", pra.normalize_unicode_text(str(text)))
    norm = norm.lower().replace("-", " ").replace("–", " ").replace("—", " ")
    norm = _NON_ALNUM_RE.sub(" ", norm)
    return _WS_RE.sub(" ", norm).strip()


def _normalize_doi_for_match(doi: str | None) -> str:
    d = normalize_doi(doi)
    return d or ""


def get_env_config(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Read optional API keys/email strictly from environment variables."""
    src = os.environ if env is None else env
    out: dict[str, str] = {}
    for name in SECRET_ENV_VARS:
        val = (src.get(name) or "").strip()
        if val:
            out[name] = val
    return out


def is_optional_enabled(name: str, env: Mapping[str, str] | None = None) -> bool:
    """Return True strictly when the opt-in env flag for an optional scraper is '1'."""
    src = os.environ if env is None else env
    key = name.strip().lower()
    env_var = OPTIONAL_GATED_SOURCES.get(key)
    if env_var is None:
        return False
    return src.get(env_var) == "1"


def redact_url(url: str | None) -> str:
    """Strip credential/contact query parameter values from a URL before logging/persisting."""
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    if not parts.query:
        return url
    pairs = [
        (k, REDACTION_MARKER if k.lower() in REDACTED_QUERY_PARAMS else v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(pairs)))


def redact_secrets(text: str, env: Mapping[str, str] | None = None) -> str:
    """Scrub any active secret/email env var values and sensitive URL params from text."""
    if not text:
        return ""
    out = text
    cfg = get_env_config(env)
    for val in cfg.values():
        if len(val) >= 4:
            out = out.replace(val, REDACTION_MARKER)
            out = out.replace(urllib.parse.quote(val, safe=""), REDACTION_MARKER)
    # Also redact inline query strings like api_key=XYZ
    out = re.sub(
        r"([?&](?:api_key|apikey|key|email|mailto|tool|token|access_token|auth)=)([^&\s'\"<>]+)",
        rf"\1{REDACTION_MARKER}",
        out,
        flags=re.IGNORECASE,
    )
    return out


def _user_agent(env: Mapping[str, str] | None = None) -> str:
    cfg = get_env_config(env)
    mailto = cfg.get("CROSSREF_MAILTO") or cfg.get("UNPAYWALL_EMAIL")
    # Note: mailto is sent only in outbound HTTP User-Agent for Crossref polite pool,
    # never logged or persisted.
    if mailto:
        return f"{USER_AGENT_BASE} (mailto:{mailto})"
    return USER_AGENT_BASE


def _minimal_subprocess_env() -> dict[str, str]:
    """Build a minimal sanitized environment for vendored helper subprocesses."""
    env: dict[str, str] = {"PATH": os.environ.get("PATH", "")}
    for k in ("SYSTEMROOT", "LANG", "LC_ALL"):
        if k in os.environ:
            env[k] = os.environ[k]
    return env


# ---------------------------------------------------------------------------
# Identifier normalization & deduplication
# ---------------------------------------------------------------------------


def normalize_doi(raw: str | None) -> str | None:
    """Normalize a DOI to lowercase bare form (e.g. '10.1000/xyz123')."""
    if not raw:
        return None
    s = _collapse_ws(raw)
    s = _DOI_PREFIX_RE.sub("", s).strip()
    s = s.rstrip(".,;)")
    # Decode URL-encoded slashes if present (e.g. 10.1000%2Fxyz)
    if "%2f" in s.lower() or "%2F" in s:
        s = urllib.parse.unquote(s)
    s = s.strip().lower()
    if not s or not re.match(r"^10\.\d{4,9}/\S+$", s):
        return None
    return s


def split_arxiv_id(raw: str | None) -> tuple[str | None, str | None, str | None]:
    """Parse an arXiv ID/URL into ``(bare_id, version, versioned_id)``.

    Version suffix (e.g. ``v2``) is preserved separately so ``2301.12345v1`` and
    ``2301.12345v2`` deduplicate on bare ID ``2301.12345``.
    """
    if not raw:
        return None, None, None
    s = _collapse_ws(raw)
    s = _ARXIV_URL_RE.sub("", s).strip()
    s = s.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if s.lower().endswith(".pdf"):
        s = s[:-4]
    if not s:
        return None, None, None
    # Strip leading slash if any
    s = s.lstrip("/")
    m = _ARXIV_VERSION_RE.match(s)
    if m and m.group(1):
        bare = m.group(1).lower()
        ver = m.group(2)
        versioned = f"{bare}v{ver}"
    else:
        bare = s.lower()
        ver = None
        versioned = bare
    # Accept modern (YYMM.NNNNN) or legacy (cat/NNNNNNN) arXiv identifiers.
    if not (re.match(r"^\d{4}\.\d{4,5}$", bare) or re.match(r"^[a-z\-]+(?:\.[a-z\-]+)?/\d{7}$", bare)):
        return None, None, None
    return bare, ver, versioned


def normalize_arxiv_id(raw: str | None) -> str | None:
    bare, _ver, _versioned = split_arxiv_id(raw)
    return bare


def normalize_openalex_id(raw: str | None) -> str | None:
    if not raw:
        return None
    s = _collapse_ws(raw)
    m = _OPENALEX_ID_RE.match(s)
    if m:
        return m.group(1).upper()
    return None


def normalize_s2_id(raw: str | None) -> str | None:
    if not raw:
        return None
    s = _collapse_ws(raw).lower()
    if re.fullmatch(r"[0-9a-f]{20,64}", s):
        return s
    return s or None


def _normalize_year(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 1000 <= raw <= 2100 else None
    s = str(raw).strip()
    m = re.search(r"\b(1[5-9]\d{2}|20\d{2}|2100)\b", s)
    return int(m.group(1)) if m else None


def _first_author_key(authors: Sequence[str] | None) -> str:
    if not authors:
        return ""
    first = _collapse_ws(authors[0])
    if not first:
        return ""
    # Extract surname heuristic: "Doe, John" -> "doe"; "John Doe" -> "doe".
    if "," in first:
        surname = first.split(",", 1)[0]
    else:
        parts = first.split()
        surname = parts[-1] if parts else first
    return _normalize_match_text(surname)


def _conflict_norm(field_name: str, value: Any) -> str:
    if value is None:
        return ""
    if field_name == "doi":
        return normalize_doi(str(value)) or str(value).strip().lower()
    if field_name == "year":
        y = _normalize_year(value)
        return str(y) if y is not None else str(value).strip()
    return _normalize_match_text(str(value))


def _derive_candidate_id(rec: Mapping[str, Any]) -> str:
    doi = normalize_doi(rec.get("doi"))
    if doi:
        slug = re.sub(r"[^a-z0-9._-]+", "_", doi).strip("_")
        if len(slug) <= 64:
            return f"doi-{slug}"
        return f"doi-{hashlib.sha256(doi.encode('utf-8')).hexdigest()[:16]}"
    arxiv_id = normalize_arxiv_id(rec.get("arxiv_id"))
    if arxiv_id:
        slug = re.sub(r"[^a-z0-9._-]+", "_", arxiv_id).strip("_")
        return f"arxiv-{slug}"
    ext = rec.get("external_ids") or {}
    if ext.get("s2"):
        return f"s2-{ext['s2'][:16]}"
    if ext.get("openalex"):
        return f"oa-{ext['openalex'].lower()}"
    seed = json.dumps(
        {
            "title": _normalize_match_text(rec.get("title")),
            "year": rec.get("year"),
            "first_author": _first_author_key(rec.get("authors")),
            "sources": sorted(rec.get("sources") or []),
        },
        sort_keys=True,
    )
    return f"cand-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:16]}"


def make_candidate(
    *,
    source: str,
    retrieved_at: str | None = None,
    title: str | None = None,
    authors: Sequence[str] | None = None,
    year: Any = None,
    doi: str | None = None,
    arxiv_id: str | None = None,
    arxiv_version: str | None = None,
    s2_id: str | None = None,
    openalex_id: str | None = None,
    core_id: str | None = None,
    pmid: str | None = None,
    venue: str | None = None,
    abstract: str | None = None,
    license_str: str | None = None,
    oa_status: str | None = None,
    is_oa: bool | None = None,
    pdf_urls: Sequence[Mapping[str, Any]] | None = None,
    landing_url: str | None = None,
) -> dict[str, Any]:
    """Construct a normalized candidate record with per-field provenance."""
    ts = retrieved_at or _utc_now()
    norm_doi = normalize_doi(doi)
    bare_arxiv, parsed_ver, versioned_arxiv = split_arxiv_id(arxiv_id)
    final_ver = str(arxiv_version) if arxiv_version is not None else parsed_ver
    if bare_arxiv and final_ver:
        versioned_arxiv = f"{bare_arxiv}v{final_ver}"
    norm_oa = normalize_openalex_id(openalex_id)
    norm_s2 = normalize_s2_id(s2_id)
    norm_year = _normalize_year(year)
    clean_title = _collapse_ws(title) or None
    clean_venue = _collapse_ws(venue) or None
    clean_abstract = _collapse_ws(abstract) or None
    clean_authors = [_collapse_ws(a) for a in (authors or []) if _collapse_ws(a)]
    clean_license = _collapse_ws(license_str) or None
    clean_oa_status = _collapse_ws(oa_status).lower() or None
    clean_landing = redact_url(landing_url) if landing_url else None

    clean_pdfs: list[dict[str, Any]] = []
    seen_pdf_urls: set[str] = set()
    for entry in pdf_urls or []:
        u = (entry.get("url") or "").strip()
        if not u:
            continue
        red = redact_url(u)
        if red in seen_pdf_urls:
            continue
        seen_pdf_urls.add(red)
        clean_pdfs.append(
            {
                "url": u,
                "url_redacted": red,
                "source": entry.get("source") or source,
                "version_type": entry.get("version_type") or "unknown",
                "license": _collapse_ws(entry.get("license")) or clean_license,
                "retrieved_at": entry.get("retrieved_at") or ts,
            }
        )

    provenance: dict[str, list[dict[str, Any]]] = {}

    def _prov(field_name: str, val: Any) -> None:
        if val is None or val == "" or val == []:
            return
        provenance[field_name] = [
            {"value": val, "source": source, "retrieved_at": ts}
        ]

    _prov("title", clean_title)
    _prov("authors", clean_authors)
    _prov("year", norm_year)
    _prov("doi", norm_doi)
    _prov("doi_raw", _collapse_ws(doi) or None)
    _prov("arxiv_id", bare_arxiv)
    _prov("arxiv_version", final_ver)
    _prov("venue", clean_venue)
    _prov("abstract", clean_abstract)
    _prov("license", clean_license)
    _prov("oa_status", clean_oa_status)
    _prov("is_oa", is_oa)
    _prov("landing_url", clean_landing)

    rec: dict[str, Any] = {
        "candidate_id": "",
        "title": clean_title,
        "authors": clean_authors,
        "year": norm_year,
        "doi": norm_doi,
        "doi_raw": _collapse_ws(doi) or None,
        "arxiv_id": bare_arxiv,
        "arxiv_version": final_ver,
        "arxiv_id_versioned": versioned_arxiv,
        "arxiv_versions": [final_ver] if final_ver else [],
        "venue": clean_venue,
        "abstract": clean_abstract,
        "license": clean_license,
        "oa_status": clean_oa_status,
        "is_oa": is_oa,
        "pdf_urls": clean_pdfs,
        "landing_url": clean_landing,
        "external_ids": {
            "doi": norm_doi,
            "arxiv": bare_arxiv,
            "s2": norm_s2,
            "openalex": norm_oa,
            "core": _collapse_ws(core_id) or None,
            "pmid": _collapse_ws(pmid) or None,
        },
        "sources": [source],
        "provenance": provenance,
        "conflicts": {},
        "similarity_flags": [],
        "status": "discovered",
        "status_reason": None,
    }
    rec["candidate_id"] = _derive_candidate_id(rec)
    return rec


def _pick_preferred_entry(entries: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return sorted(
        entries,
        key=lambda e: (
            SOURCE_PRIORITY.get(str(e.get("source", "")), 99),
            str(e.get("retrieved_at", "")),
        ),
    )[0]


def merge_candidates(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Merge exact-ID duplicate records while keeping ALL provenance and flagging conflicts."""
    if not records:
        raise ValueError("Cannot merge empty record list.")
    if len(records) == 1:
        single = json.loads(json.dumps(records[0]))
        single["candidate_id"] = _derive_candidate_id(single)
        return single

    sources: list[str] = []
    for r in records:
        for s in r.get("sources") or []:
            if s not in sources:
                sources.append(s)

    provenance: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        for field_name, entries in (r.get("provenance") or {}).items():
            bucket = provenance.setdefault(field_name, [])
            for entry in entries:
                key = (json.dumps(entry.get("value"), sort_keys=True), entry.get("source"))
                if not any(
                    (json.dumps(e.get("value"), sort_keys=True), e.get("source")) == key
                    for e in bucket
                ):
                    bucket.append(json.loads(json.dumps(entry)))

    conflicts: dict[str, list[dict[str, Any]]] = {}
    merged: dict[str, Any] = {}

    # Scalar/list fields chosen by source priority; conflicts recorded explicitly.
    for field_name in (
        "title",
        "authors",
        "year",
        "doi",
        "doi_raw",
        "arxiv_id",
        "venue",
        "abstract",
        "license",
        "oa_status",
        "is_oa",
        "landing_url",
    ):
        entries = provenance.get(field_name) or []
        if not entries:
            merged[field_name] = [] if field_name == "authors" else None
            continue
        preferred = _pick_preferred_entry(entries)
        merged[field_name] = preferred["value"]

        if field_name in CONFLICT_FIELDS:
            distinct_by_norm: dict[str, dict[str, Any]] = {}
            for e in entries:
                nv = _conflict_norm(field_name, e.get("value"))
                if not nv:
                    continue
                if nv not in distinct_by_norm:
                    distinct_by_norm[nv] = {
                        "value": e.get("value"),
                        "normalized": nv,
                        "source": e.get("source"),
                        "retrieved_at": e.get("retrieved_at"),
                    }
            if len(distinct_by_norm) > 1:
                conflicts[field_name] = list(distinct_by_norm.values())

    # arXiv versions kept separately (track all seen versions; highest numeric as primary).
    versions: list[str] = []
    for r in records:
        for v in r.get("arxiv_versions") or []:
            if v is not None and str(v) not in versions:
                versions.append(str(v))
        if r.get("arxiv_version") is not None and str(r["arxiv_version"]) not in versions:
            versions.append(str(r["arxiv_version"]))
    versions_sorted = sorted(versions, key=lambda v: int(v) if v.isdigit() else 0)
    latest_ver = versions_sorted[-1] if versions_sorted else None
    merged["arxiv_version"] = latest_ver
    merged["arxiv_versions"] = versions_sorted
    if merged.get("arxiv_id") and latest_ver:
        merged["arxiv_id_versioned"] = f"{merged['arxiv_id']}v{latest_ver}"
    else:
        merged["arxiv_id_versioned"] = merged.get("arxiv_id")

    # External IDs union
    ext: dict[str, str | None] = {
        "doi": merged.get("doi"),
        "arxiv": merged.get("arxiv_id"),
        "s2": None,
        "openalex": None,
        "core": None,
        "pmid": None,
    }
    for r in records:
        rext = r.get("external_ids") or {}
        for k in ext:
            if not ext[k] and rext.get(k):
                ext[k] = rext[k]
    merged["external_ids"] = ext

    # OA PDF URLs union (preserve version_type, license, source)
    pdf_urls: list[dict[str, Any]] = []
    seen_pdfs: set[str] = set()
    for r in records:
        for p in r.get("pdf_urls") or []:
            u = (p.get("url") or "").strip()
            if not u:
                continue
            red = p.get("url_redacted") or redact_url(u)
            if red in seen_pdfs:
                continue
            seen_pdfs.add(red)
            pdf_urls.append(dict(p, url_redacted=red))
    # Sort OA PDFs preferring published/accepted/submitted from authoritative sources.
    version_rank = {"published": 0, "accepted": 1, "submitted": 2, "preprint": 2, "unknown": 3}
    pdf_urls.sort(
        key=lambda p: (
            version_rank.get(str(p.get("version_type", "unknown")).lower(), 3),
            SOURCE_PRIORITY.get(str(p.get("source", "")), 99),
        )
    )
    merged["pdf_urls"] = pdf_urls

    # If any source confirmed is_oa=True and we have a PDF URL, reflect OA truthfully.
    oa_vals = [e.get("value") for e in provenance.get("is_oa") or [] if e.get("value") is not None]
    if True in oa_vals:
        merged["is_oa"] = True
    elif False in oa_vals and not pdf_urls:
        merged["is_oa"] = False

    merged["sources"] = sources
    merged["provenance"] = provenance
    merged["conflicts"] = conflicts
    merged["similarity_flags"] = []
    merged["status"] = "discovered"
    merged["status_reason"] = None
    merged["candidate_id"] = _derive_candidate_id(merged)
    return merged


def deduplicate_candidates(
    candidates: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deduplicate candidates strictly by exact IDs using Union-Find.

    Priority order of exact merge keys:
      1. Normalized DOI
      2. Bare arXiv ID (version suffix kept separately)
      3. Semantic Scholar ID
      4. OpenAlex ID

    Normalized ``(title, year, first_author)`` NEVER auto-merges; it only adds
    ``similarity_flags`` entries on both records.

    Returns ``(deduped_candidates, similarity_pairs)``.
    """
    n = len(candidates)
    if n == 0:
        return [], []

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    doi_map: dict[str, int] = {}
    arxiv_map: dict[str, int] = {}
    s2_map: dict[str, int] = {}
    oa_map: dict[str, int] = {}

    for i, c in enumerate(candidates):
        ext = c.get("external_ids") or {}
        d = normalize_doi(c.get("doi") or ext.get("doi"))
        if d:
            if d in doi_map:
                union(doi_map[d], i)
            else:
                doi_map[d] = i
        a = normalize_arxiv_id(c.get("arxiv_id") or ext.get("arxiv"))
        if a:
            if a in arxiv_map:
                union(arxiv_map[a], i)
            else:
                arxiv_map[a] = i
        s2 = normalize_s2_id(ext.get("s2"))
        if s2:
            if s2 in s2_map:
                union(s2_map[s2], i)
            else:
                s2_map[s2] = i
        oa = normalize_openalex_id(ext.get("openalex"))
        if oa:
            if oa in oa_map:
                union(oa_map[oa], i)
            else:
                oa_map[oa] = i

    groups: dict[int, list[dict[str, Any]]] = {}
    for i, c in enumerate(candidates):
        groups.setdefault(find(i), []).append(c)

    deduped = [merge_candidates(groups[k]) for k in sorted(groups)]

    # Flag similar (title, year, first_author) WITHOUT auto-merging.
    sim_index: dict[tuple[str, int, str], list[int]] = {}
    for idx, c in enumerate(deduped):
        nt = _normalize_match_text(c.get("title"))
        yr = _normalize_year(c.get("year"))
        fa = _first_author_key(c.get("authors"))
        if nt and yr is not None and fa:
            sim_index.setdefault((nt, yr, fa), []).append(idx)

    similarity_pairs: list[dict[str, Any]] = []
    for (nt, yr, fa), idxs in sim_index.items():
        if len(idxs) < 2:
            continue
        for pos_a in range(len(idxs)):
            for pos_b in range(pos_a + 1, len(idxs)):
                ia, ib = idxs[pos_a], idxs[pos_b]
                ca, cb = deduped[ia], deduped[ib]
                flag_a = {
                    "match_type": "title_year_first_author",
                    "other_candidate_id": cb["candidate_id"],
                    "key": f"{nt}|{yr}|{fa}",
                    "auto_merged": False,
                }
                flag_b = {
                    "match_type": "title_year_first_author",
                    "other_candidate_id": ca["candidate_id"],
                    "key": f"{nt}|{yr}|{fa}",
                    "auto_merged": False,
                }
                ca["similarity_flags"].append(flag_a)
                cb["similarity_flags"].append(flag_b)
                similarity_pairs.append(
                    {
                        "candidate_a": ca["candidate_id"],
                        "candidate_b": cb["candidate_id"],
                        "match_type": "title_year_first_author",
                        "key": f"{nt}|{yr}|{fa}",
                        "auto_merged": False,
                    }
                )

    return deduped, similarity_pairs


# ---------------------------------------------------------------------------
# Rate limiter & HTTP client (Retry-After, exponential backoff + jitter)
# ---------------------------------------------------------------------------


class RateLimiter:
    """Thread-safe per-source request spacing limiter (single connection per source)."""

    def __init__(
        self,
        intervals: Mapping[str, float] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.intervals = dict(DEFAULT_SOURCE_INTERVALS)
        if intervals:
            for k, v in intervals.items():
                self.intervals[k] = float(v)
        self._clock = clock
        self._sleeper = sleeper
        self._last_call: dict[str, float] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._meta_lock = threading.Lock()

    def _source_lock(self, source: str) -> threading.Lock:
        with self._meta_lock:
            lock = self._locks.get(source)
            if lock is None:
                lock = threading.Lock()
                self._locks[source] = lock
            return lock

    def wait(self, source: str) -> float:
        """Wait until the minimum interval for ``source`` has elapsed; returns seconds slept."""
        interval = self.intervals.get(source, 0.2)
        lock = self._source_lock(source)
        with lock:
            now = self._clock()
            last = self._last_call.get(source)
            slept = 0.0
            if last is not None:
                remaining = interval - (now - last)
                if remaining > 0.0:
                    self._sleeper(remaining)
                    slept = remaining
                    now = self._clock()
            self._last_call[source] = now
            return slept

    def acquire_lock(self, source: str) -> threading.Lock:
        """Return the per-source lock (e.g. to enforce single-connection arXiv calls)."""
        return self._source_lock(source)


def parse_retry_after(value: str | None, *, now_epoch: float | None = None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date) into delay seconds."""
    if not value:
        return None
    s = value.strip()
    if not s:
        return None
    try:
        secs = float(s)
        return max(0.0, secs)
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now = time.time() if now_epoch is None else now_epoch
        return max(0.0, dt.timestamp() - now)
    except (TypeError, ValueError, OverflowError):
        return None


def compute_backoff_delay(
    attempt: int,
    *,
    retry_after: str | None = None,
    base: float = DEFAULT_BACKOFF_BASE,
    cap: float = DEFAULT_BACKOFF_CAP,
    rng: Callable[[], float] = random.random,
) -> float:
    """Compute retry delay honoring Retry-After or exponential backoff with jitter."""
    ra = parse_retry_after(retry_after)
    if ra is not None:
        return min(cap, max(0.0, ra))
    raw = min(cap, base * (2 ** max(0, attempt)))
    # Full-range jitter in [0.5 * raw, 1.0 * raw] to avoid thundering herd
    return raw * (0.5 + 0.5 * float(rng()))


@dataclass
class HttpResponse:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes


class HttpError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retry_after: str | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.retryable = retryable


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def _default_transport(
    url: str,
    headers: Mapping[str, str],
    timeout: float,
    max_bytes: int,
    dest_part_path: Path | None = None,
) -> HttpResponse:
    """SSRF-checked stdlib urllib transport with redirect validation and size cap."""
    current_url = url.strip()
    opener = urllib.request.build_opener(_NoRedirectHandler())

    for _hop in range(MAX_REDIRECTS + 1):
        pra._validate_public_http_url(current_url)
        req = urllib.request.Request(current_url, headers=dict(headers), method="GET")
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                loc = exc.headers.get("Location") if exc.headers else None
                if not loc:
                    raise HttpError(
                        f"Redirect HTTP {exc.code} missing Location header for {redact_url(current_url)}",
                        status=exc.code,
                    ) from exc
                current_url = urllib.parse.urljoin(current_url, loc)
                continue
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            retryable = exc.code in (429, 500, 502, 503, 504)
            raise HttpError(
                f"HTTP {exc.code} for {redact_url(current_url)}: {exc.reason}",
                status=exc.code,
                retry_after=retry_after,
                retryable=retryable,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HttpError(
                f"Network error for {redact_url(current_url)}: {redact_secrets(str(exc))}",
                retryable=True,
            ) from exc

        with resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            cl = resp_headers.get("content-length")
            if cl:
                try:
                    if int(cl) > max_bytes:
                        raise HttpError(
                            f"Response exceeds size cap ({max_bytes} bytes; Content-Length={cl})"
                        )
                except ValueError:
                    pass

            if dest_part_path is not None:
                dest_part_path.parent.mkdir(parents=True, exist_ok=True)
                total = 0
                try:
                    with dest_part_path.open("wb") as fh:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > max_bytes:
                                raise HttpError(
                                    f"Download aborted: exceeded size cap ({max_bytes} bytes)"
                                )
                            fh.write(chunk)
                        fh.flush()
                        os.fsync(fh.fileno())
                except Exception:
                    if dest_part_path.exists():
                        try:
                            dest_part_path.unlink()
                        except OSError:
                            pass
                    raise
                return HttpResponse(
                    url=current_url,
                    status=int(getattr(resp, "status", 200)),
                    headers=resp_headers,
                    body=b"",
                )

            buf = bytearray()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise HttpError(
                        f"Response exceeds size cap ({max_bytes} bytes)"
                    )
            return HttpResponse(
                url=current_url,
                status=int(getattr(resp, "status", 200)),
                headers=resp_headers,
                body=bytes(buf),
            )

    raise HttpError(f"Too many redirects (>{MAX_REDIRECTS}) for {redact_url(url)}")


TransportFn = Callable[..., HttpResponse]


class HttpClient:
    """Rate-limited, retrying HTTP client with secret redaction."""

    def __init__(
        self,
        *,
        rate_limiter: RateLimiter | None = None,
        transport: TransportFn | None = None,
        max_retries: int = 3,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        backoff_cap: float = DEFAULT_BACKOFF_CAP,
        sleeper: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.rate_limiter = rate_limiter or RateLimiter(sleeper=sleeper)
        self._transport = transport or _default_transport
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self._sleeper = sleeper
        self._rng = rng
        self.env = env

    def get(
        self,
        source: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
        max_bytes: int = 16 * 1024 * 1024,
        dest_part_path: Path | None = None,
    ) -> HttpResponse:
        req_headers = {"User-Agent": _user_agent(self.env)}
        if headers:
            req_headers.update(headers)

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self.rate_limiter.wait(source)
            try:
                resp = self._transport(
                    url,
                    req_headers,
                    timeout,
                    max_bytes,
                    dest_part_path,
                )
                # Handle mock transports that return 429/5xx without raising
                if resp.status in (429, 500, 502, 503, 504):
                    ra = resp.headers.get("retry-after") or resp.headers.get("Retry-After")
                    raise HttpError(
                        f"HTTP {resp.status} for {redact_url(url)}",
                        status=resp.status,
                        retry_after=ra,
                        retryable=True,
                    )
                if resp.status >= 400:
                    raise HttpError(
                        f"HTTP {resp.status} for {redact_url(url)}",
                        status=resp.status,
                        retryable=False,
                    )
                return resp
            except HttpError as exc:
                last_exc = exc
                if not exc.retryable or attempt >= self.max_retries:
                    raise HttpError(
                        redact_secrets(str(exc), self.env),
                        status=exc.status,
                        retry_after=exc.retry_after,
                        retryable=exc.retryable,
                    ) from exc
                delay = compute_backoff_delay(
                    attempt,
                    retry_after=exc.retry_after,
                    base=self.backoff_base,
                    cap=self.backoff_cap,
                    rng=self._rng,
                )
                self._sleeper(delay)
        raise HttpError(redact_secrets(str(last_exc), self.env))

    def get_json(
        self,
        source: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> Any:
        hdrs = {"Accept": "application/json"}
        if headers:
            hdrs.update(headers)
        resp = self.get(source, url, headers=hdrs, timeout=timeout)
        try:
            return json.loads(resp.body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise HttpError(
                f"Invalid JSON from {source} ({redact_url(url)}): {exc}"
            ) from exc

    def download_to_file(
        self,
        url: str,
        final_path: Path,
        *,
        timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
        max_bytes: int = DEFAULT_MAX_PDF_BYTES,
        source_bucket: str = "download",
    ) -> Path:
        """Download URL to ``<final_path>.part`` and atomically rename to ``final_path``."""
        final_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = final_path.with_name(final_path.name + ".part")
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        try:
            resp = self.get(
                source_bucket,
                url,
                headers={"Accept": "application/pdf,application/octet-stream;q=0.8,*/*;q=0.1"},
                timeout=timeout,
                max_bytes=max_bytes,
                dest_part_path=part_path,
            )
            # Mock transports may return bytes in body instead of writing dest_part_path directly
            if not part_path.exists() and resp.body:
                if len(resp.body) > max_bytes:
                    raise HttpError(f"Download aborted: exceeded size cap ({max_bytes} bytes)")
                with part_path.open("wb") as fh:
                    fh.write(resp.body)
                    fh.flush()
                    os.fsync(fh.fileno())
            if not part_path.exists() or part_path.stat().st_size == 0:
                raise HttpError(f"Downloaded empty response from {redact_url(url)}")
            os.replace(part_path, final_path)
            return final_path
        except Exception:
            if part_path.exists():
                try:
                    part_path.unlink()
                except OSError:
                    pass
            raise


# ---------------------------------------------------------------------------
# Vendored pure-stdlib script adapters (with stdlib fallbacks)
# ---------------------------------------------------------------------------


def _run_vendor_json_script(
    script_path: Path, payload: bytes, *, timeout: float = 15.0
) -> tuple[int, str, str] | None:
    """Invoke a vendored pure-stdlib script via subprocess exchanging stdin -> JSON stdout.

    Returns ``None`` if the script file does not exist (caller falls back to stdlib).
    """
    if not script_path.is_file():
        return None
    proc = subprocess.run(
        [sys.executable, str(script_path), "-"],
        input=payload,
        capture_output=True,
        timeout=timeout,
        env=_minimal_subprocess_env(),
    )
    return (
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )


def _reconstruct_openalex_abstract_fallback(inverted_index: dict[str, list[int]]) -> str:
    """Pure-stdlib fallback matching vendor/paper-lookup/scripts/openalex_abstract.py."""
    buckets: dict[int, list[str]] = {}
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and not isinstance(pos, bool) and pos >= 0:
                buckets.setdefault(pos, []).append(str(word))
    if not buckets:
        return ""
    return _collapse_ws(" ".join(" ".join(buckets[p]) for p in sorted(buckets)))


def reconstruct_openalex_abstracts(works: Sequence[dict[str, Any]]) -> list[str | None]:
    """Reconstruct OpenAlex abstracts via vendored ``openalex_abstract.py`` (or fallback)."""
    if not works:
        return []
    need_any = any(isinstance(w.get("abstract_inverted_index"), dict) for w in works)
    if not need_any:
        return [None] * len(works)
    payload = json.dumps({"results": list(works)}).encode("utf-8")
    res = _run_vendor_json_script(OPENALEX_ABSTRACT_SCRIPT, payload)
    if res is not None and res[0] == 0:
        try:
            data = json.loads(res[1])
            parsed_works = data.get("works") or []
            if len(parsed_works) == len(works):
                return [w.get("abstract") for w in parsed_works]
        except json.JSONDecodeError:
            pass
    out: list[str | None] = []
    for w in works:
        idx = w.get("abstract_inverted_index")
        if isinstance(idx, dict) and idx:
            out.append(_reconstruct_openalex_abstract_fallback(idx) or None)
        else:
            out.append(None)
    return out


def _parse_arxiv_atom_fallback(xml_text: str) -> list[dict[str, Any]]:
    """Pure-stdlib fallback matching vendor/paper-lookup/scripts/arxiv_atom.py."""
    if xml_text.strip().startswith("Rate exceeded"):
        raise HttpError("arXiv throttling: Rate exceeded.", status=429, retryable=True)
    feed = ET.fromstring(xml_text)
    if feed.tag != f"{{{_ATOM_NS['atom']}}}feed":
        raise HttpError("Response is not an arXiv Atom feed.")
    entries = feed.findall("atom:entry", _ATOM_NS)
    records: list[dict[str, Any]] = []
    for entry in entries:
        title = _collapse_ws(entry.findtext("atom:title", namespaces=_ATOM_NS))
        if title == "Error":
            reason = _collapse_ws(entry.findtext("atom:summary", namespaces=_ATOM_NS))
            raise HttpError(f"arXiv error feed: {reason or 'unknown'}")
        raw_id = _collapse_ws(entry.findtext("atom:id", namespaces=_ATOM_NS))
        bare, ver, versioned = split_arxiv_id(raw_id)
        authors = [
            _collapse_ws(a.findtext("atom:name", namespaces=_ATOM_NS))
            for a in entry.findall("atom:author", _ATOM_NS)
        ]
        abs_url = None
        pdf_url = None
        for link in entry.findall("atom:link", _ATOM_NS):
            rel = link.get("rel")
            mime = link.get("type")
            if rel == "alternate" and mime == "text/html":
                abs_url = link.get("href")
            elif rel == "related" and mime == "application/pdf":
                pdf_url = link.get("href")
        records.append(
            {
                "arxiv_id": bare,
                "arxiv_id_versioned": versioned,
                "version": ver,
                "title": title,
                "abstract": _collapse_ws(entry.findtext("atom:summary", namespaces=_ATOM_NS)),
                "authors": [a for a in authors if a],
                "published": _collapse_ws(entry.findtext("atom:published", namespaces=_ATOM_NS)) or None,
                "doi": _collapse_ws(entry.findtext("arxiv:doi", namespaces=_ATOM_NS)) or None,
                "journal_ref": _collapse_ws(entry.findtext("arxiv:journal_ref", namespaces=_ATOM_NS)) or None,
                "abstract_url": abs_url,
                "pdf_url": pdf_url,
            }
        )
    return records


def parse_arxiv_atom(xml_bytes: bytes) -> list[dict[str, Any]]:
    """Parse arXiv Atom XML via vendored ``arxiv_atom.py`` subprocess (or fallback)."""
    res = _run_vendor_json_script(ARXIV_ATOM_SCRIPT, xml_bytes)
    if res is not None:
        rc, out, err = res
        if rc == 5:
            raise HttpError("arXiv throttling: Rate exceeded.", status=429, retryable=True)
        if rc == 3:
            raise HttpError(f"arXiv error feed: {_collapse_ws(err)}")
        if rc == 0:
            try:
                data = json.loads(out)
                return list(data.get("entries") or [])
            except json.JSONDecodeError:
                pass
    return _parse_arxiv_atom_fallback(xml_bytes.decode("utf-8", errors="replace"))


# ---------------------------------------------------------------------------
# Public OA API adapters (OpenAlex, Semantic Scholar, Crossref, arXiv, Unpaywall, CORE)
# ---------------------------------------------------------------------------


def _search_openalex(
    client: HttpClient, query: str, limit: int, env: Mapping[str, str] | None
) -> list[dict[str, Any]]:
    cfg = get_env_config(env)
    params: dict[str, str] = {"search": query, "per-page": str(max(1, min(limit, 50)))}
    if cfg.get("CROSSREF_MAILTO"):
        params["mailto"] = cfg["CROSSREF_MAILTO"]
    elif cfg.get("UNPAYWALL_EMAIL"):
        params["mailto"] = cfg["UNPAYWALL_EMAIL"]
    if cfg.get("OPENALEX_API_KEY"):
        params["api_key"] = cfg["OPENALEX_API_KEY"]
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    data = client.get_json("openalex", url)
    works = data.get("results") or [] if isinstance(data, dict) else []
    abstracts = reconstruct_openalex_abstracts(works)
    ts = _utc_now()
    out: list[dict[str, Any]] = []
    for work, abstract in zip(works, abstracts):
        if not isinstance(work, dict):
            continue
        out.append(_openalex_work_to_candidate(work, abstract, ts))
    return out[:limit]


def _openalex_work_to_candidate(
    work: dict[str, Any], abstract: str | None, ts: str
) -> dict[str, Any]:
    authors = [
        (a.get("author") or {}).get("display_name", "")
        for a in (work.get("authorships") or [])
        if isinstance(a, dict)
    ]
    ids = work.get("ids") or {}
    primary_loc = work.get("primary_location") or {}
    src_obj = primary_loc.get("source") or {}
    oa = work.get("open_access") or {}
    best_oa = work.get("best_oa_location") or {}
    pdf_urls: list[dict[str, Any]] = []
    for loc in (best_oa, primary_loc, *(work.get("locations") or [])):
        if not isinstance(loc, dict):
            continue
        purl = loc.get("pdf_url")
        if purl:
            pdf_urls.append(
                {
                    "url": purl,
                    "source": "openalex",
                    "version_type": loc.get("version") or "unknown",
                    "license": loc.get("license"),
                }
            )
    if oa.get("oa_url") and str(oa["oa_url"]).lower().endswith(".pdf"):
        pdf_urls.append(
            {"url": oa["oa_url"], "source": "openalex", "version_type": "unknown", "license": None}
        )
    return make_candidate(
        source="openalex",
        retrieved_at=ts,
        title=work.get("title") or work.get("display_name"),
        authors=authors,
        year=work.get("publication_year"),
        doi=work.get("doi") or ids.get("doi"),
        arxiv_id=ids.get("arxiv"),
        openalex_id=work.get("id") or ids.get("openalex"),
        pmid=ids.get("pmid"),
        venue=src_obj.get("display_name"),
        abstract=abstract,
        license_str=best_oa.get("license") or primary_loc.get("license"),
        oa_status=oa.get("oa_status"),
        is_oa=oa.get("is_oa"),
        pdf_urls=pdf_urls,
        landing_url=primary_loc.get("landing_page_url") or work.get("id"),
    )


def _search_semantic_scholar(
    client: HttpClient, query: str, limit: int, env: Mapping[str, str] | None
) -> list[dict[str, Any]]:
    cfg = get_env_config(env)
    fields = "paperId,externalIds,title,authors,year,venue,abstract,isOpenAccess,openAccessPdf,url"
    params = {"query": query, "limit": str(max(1, min(limit, 100))), "fields": fields}
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(params)
    hdrs: dict[str, str] = {}
    if cfg.get("SEMANTIC_SCHOLAR_API_KEY"):
        hdrs["x-api-key"] = cfg["SEMANTIC_SCHOLAR_API_KEY"]
    data = client.get_json("semantic_scholar", url, headers=hdrs)
    items = data.get("data") or [] if isinstance(data, dict) else []
    ts = _utc_now()
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        out.append(_s2_item_to_candidate(item, ts))
    return out[:limit]


def _s2_item_to_candidate(item: dict[str, Any], ts: str) -> dict[str, Any]:
    ext = item.get("externalIds") or {}
    authors = [
        a.get("name", "") for a in (item.get("authors") or []) if isinstance(a, dict)
    ]
    oa_pdf = item.get("openAccessPdf") or {}
    pdf_urls: list[dict[str, Any]] = []
    if isinstance(oa_pdf, dict) and oa_pdf.get("url"):
        pdf_urls.append(
            {
                "url": oa_pdf["url"],
                "source": "semantic_scholar",
                "version_type": str(oa_pdf.get("status") or "unknown").lower(),
                "license": oa_pdf.get("license"),
            }
        )
    is_oa = item.get("isOpenAccess")
    oa_status = str(oa_pdf.get("status") or "").lower() if isinstance(oa_pdf, dict) else None
    if not oa_status:
        oa_status = "open" if is_oa else ("closed" if is_oa is False else None)
    return make_candidate(
        source="semantic_scholar",
        retrieved_at=ts,
        title=item.get("title"),
        authors=authors,
        year=item.get("year"),
        doi=ext.get("DOI"),
        arxiv_id=ext.get("ArXiv"),
        s2_id=item.get("paperId"),
        pmid=ext.get("PubMed"),
        venue=item.get("venue"),
        abstract=item.get("abstract"),
        license_str=oa_pdf.get("license") if isinstance(oa_pdf, dict) else None,
        oa_status=oa_status,
        is_oa=is_oa,
        pdf_urls=pdf_urls,
        landing_url=item.get("url"),
    )


def _crossref_item_to_candidate(item: dict[str, Any], ts: str) -> dict[str, Any]:
    titles = item.get("title") or []
    title = titles[0] if isinstance(titles, list) and titles else (titles if isinstance(titles, str) else None)
    authors: list[str] = []
    for a in item.get("author") or []:
        if not isinstance(a, dict):
            continue
        given = _collapse_ws(a.get("given"))
        family = _collapse_ws(a.get("family"))
        name = _collapse_ws(f"{given} {family}") or _collapse_ws(a.get("name"))
        if name:
            authors.append(name)
    year = None
    for date_key in ("published-print", "published-online", "issued", "created"):
        parts = (item.get(date_key) or {}).get("date-parts") or []
        if parts and isinstance(parts[0], list) and parts[0]:
            year = parts[0][0]
            break
    venues = item.get("container-title") or []
    venue = venues[0] if isinstance(venues, list) and venues else (venues if isinstance(venues, str) else None)
    lic_list = item.get("license") or []
    lic = lic_list[0].get("URL") if lic_list and isinstance(lic_list[0], dict) else None
    pdf_urls: list[dict[str, Any]] = []
    for link in item.get("link") or []:
        if isinstance(link, dict) and link.get("URL"):
            ctype = str(link.get("content-type") or "").lower()
            if "pdf" in ctype or str(link["URL"]).lower().endswith(".pdf"):
                pdf_urls.append(
                    {
                        "url": link["URL"],
                        "source": "crossref",
                        "version_type": str(link.get("content-version") or "unknown").lower(),
                        "license": lic,
                    }
                )
    raw_abs = item.get("abstract")
    clean_abs = re.sub(r"<[^>]+>", " ", raw_abs) if isinstance(raw_abs, str) else None
    return make_candidate(
        source="crossref",
        retrieved_at=ts,
        title=title,
        authors=authors,
        year=year,
        doi=item.get("DOI"),
        venue=venue,
        abstract=clean_abs,
        license_str=lic,
        oa_status=None,
        is_oa=None,
        pdf_urls=pdf_urls,
        landing_url=item.get("URL"),
    )


def _search_crossref(
    client: HttpClient, query: str, limit: int, env: Mapping[str, str] | None
) -> list[dict[str, Any]]:
    cfg = get_env_config(env)
    params: dict[str, str] = {"query": query, "rows": str(max(1, min(limit, 50)))}
    if cfg.get("CROSSREF_MAILTO"):
        params["mailto"] = cfg["CROSSREF_MAILTO"]
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    data = client.get_json("crossref", url)
    items = ((data.get("message") or {}).get("items") or []) if isinstance(data, dict) else []
    ts = _utc_now()
    return [_crossref_item_to_candidate(it, ts) for it in items if isinstance(it, dict)][:limit]


_ARXIV_FIELD_OR_BOOL_RE = re.compile(
    r"(?:^|[\s(])(?:ti|au|abs|co|jr|cat|rn|all):|\s(?:AND|OR|ANDNOT)\s",
)
_ARXIV_QUOTED_PHRASE_RE = re.compile(r'"([^"]+)"')
_ARXIV_TERM_RE = re.compile(r"[^\s()\":]+")
_ARXIV_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "not",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "by",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "this",
        "that",
        "these",
        "those",
        "using",
        "via",
    }
)


def build_arxiv_query(query: str) -> str:
    """Build a field-scoped arXiv ``search_query`` string from free-text input.

    Free-text queries are converted into an ``AND`` of significant terms (and
    quoted phrases) scoped to title/abstract (``ti:`` / ``abs:``) so arXiv does
    not treat spaces in ``all:`` queries as broad implicit OR matches. Queries
    that already contain arXiv field prefixes or explicit boolean operators
    (``AND``, ``OR``, ``ANDNOT``) are preserved verbatim.
    """
    cleaned = _collapse_ws(query)
    if not cleaned:
        raise ValueError("arXiv query must be non-empty.")

    if _ARXIV_FIELD_OR_BOOL_RE.search(cleaned):
        return cleaned

    phrases: list[str] = []
    for m in _ARXIV_QUOTED_PHRASE_RE.finditer(cleaned):
        ph = _collapse_ws(re.sub(r'[():"]+', " ", m.group(1)))
        if ph:
            phrases.append(ph)

    remainder = _ARXIV_QUOTED_PHRASE_RE.sub(" ", cleaned)
    raw_terms: list[str] = []
    for tok in _ARXIV_TERM_RE.findall(remainder):
        t = tok.strip(".,;!?[]{}/\\'`")
        if t:
            raw_terms.append(t)

    sig_terms = [t for t in raw_terms if t.lower() not in _ARXIV_STOPWORDS and len(t) > 1]
    if not sig_terms and not phrases:
        sig_terms = [t for t in raw_terms if t]

    seen: set[str] = set()
    clauses: list[str] = []
    for ph in phrases:
        key = f'"{ph.lower()}"'
        if key not in seen:
            seen.add(key)
            clauses.append(f'(ti:"{ph}" OR abs:"{ph}")')
    for term in sig_terms:
        key = term.lower()
        if key not in seen:
            seen.add(key)
            if "-" in term:
                clauses.append(f'(ti:"{term}" OR abs:"{term}")')
            else:
                clauses.append(f"(ti:{term} OR abs:{term})")

    if not clauses:
        return f'(ti:"{cleaned}" OR abs:"{cleaned}")'
    return " AND ".join(clauses)


def _search_arxiv(
    client: HttpClient, query: str, limit: int, env: Mapping[str, str] | None
) -> list[dict[str, Any]]:
    params = {
        "search_query": build_arxiv_query(query),
        "start": "0",
        "max_results": str(max(1, min(limit, 50))),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
    resp = client.get("arxiv", url, headers={"Accept": "application/atom+xml,application/xml"})
    entries = parse_arxiv_atom(resp.body)
    ts = _utc_now()
    out: list[dict[str, Any]] = []
    for e in entries:
        pdf_urls = []
        if e.get("pdf_url"):
            pdf_urls.append(
                {
                    "url": e["pdf_url"],
                    "source": "arxiv",
                    "version_type": "preprint",
                    "license": None,
                }
            )
        out.append(
            make_candidate(
                source="arxiv",
                retrieved_at=ts,
                title=e.get("title"),
                authors=e.get("authors"),
                year=e.get("published"),
                doi=e.get("doi"),
                arxiv_id=e.get("arxiv_id_versioned") or e.get("arxiv_id"),
                arxiv_version=e.get("version"),
                venue=e.get("journal_ref") or "arXiv",
                abstract=e.get("abstract"),
                oa_status="green",
                is_oa=True,
                pdf_urls=pdf_urls,
                landing_url=e.get("abstract_url"),
            )
        )
    return out[:limit]


def _resolve_unpaywall(
    client: HttpClient, doi: str, env: Mapping[str, str] | None
) -> dict[str, Any] | None:
    cfg = get_env_config(env)
    email = cfg.get("UNPAYWALL_EMAIL")
    if not email:
        return None
    norm = normalize_doi(doi)
    if not norm:
        return None
    url = (
        f"https://api.unpaywall.org/v2/{urllib.parse.quote(norm, safe='')}"
        f"?email={urllib.parse.quote(email, safe='')}"
    )
    data = client.get_json("unpaywall", url)
    if not isinstance(data, dict):
        return None
    ts = _utc_now()
    pdf_urls: list[dict[str, Any]] = []
    best = data.get("best_oa_location") or {}
    for loc in (best, *(data.get("oa_locations") or [])):
        if isinstance(loc, dict) and loc.get("url_for_pdf"):
            pdf_urls.append(
                {
                    "url": loc["url_for_pdf"],
                    "source": "unpaywall",
                    "version_type": loc.get("version") or "unknown",
                    "license": loc.get("license"),
                }
            )
    return make_candidate(
        source="unpaywall",
        retrieved_at=ts,
        title=data.get("title"),
        year=data.get("year"),
        doi=data.get("doi") or norm,
        venue=data.get("journal_name"),
        license_str=best.get("license") if isinstance(best, dict) else None,
        oa_status=data.get("oa_status"),
        is_oa=data.get("is_oa"),
        pdf_urls=pdf_urls,
        landing_url=best.get("url_for_landing_page") if isinstance(best, dict) else None,
    )


def _search_core(
    client: HttpClient, query: str, limit: int, env: Mapping[str, str] | None
) -> list[dict[str, Any]]:
    cfg = get_env_config(env)
    api_key = cfg.get("CORE_API_KEY")
    if not api_key:
        return []
    params = {"q": query, "limit": str(max(1, min(limit, 50)))}
    url = "https://api.core.ac.uk/v3/search/works?" + urllib.parse.urlencode(params)
    data = client.get_json("core", url, headers={"Authorization": f"Bearer {api_key}"})
    results = data.get("results") or [] if isinstance(data, dict) else []
    ts = _utc_now()
    out: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        authors = [
            a.get("name", "") if isinstance(a, dict) else str(a)
            for a in (item.get("authors") or [])
        ]
        dl = item.get("downloadUrl")
        pdf_urls = (
            [{"url": dl, "source": "core", "version_type": "unknown", "license": None}]
            if dl
            else []
        )
        out.append(
            make_candidate(
                source="core",
                retrieved_at=ts,
                title=item.get("title"),
                authors=authors,
                year=item.get("yearPublished"),
                doi=item.get("doi"),
                core_id=str(item.get("id")) if item.get("id") is not None else None,
                venue=item.get("publisher"),
                abstract=item.get("abstract"),
                oa_status="open" if dl else None,
                is_oa=True if dl else None,
                pdf_urls=pdf_urls,
                landing_url=(item.get("sourceFulltextUrls") or [None])[0]
                if isinstance(item.get("sourceFulltextUrls"), list)
                else None,
            )
        )
    return out[:limit]


def _validate_requested_sources(
    sources: Sequence[str] | None, env: Mapping[str, str] | None = None
) -> list[str]:
    if sources is None:
        return list(DEFAULT_SOURCES)
    validated: list[str] = []
    for raw in sources:
        s = raw.strip().lower()
        if not s:
            continue
        if s in OPTIONAL_GATED_SOURCES:
            env_var = OPTIONAL_GATED_SOURCES[s]
            if not is_optional_enabled(s, env):
                raise PermissionError(
                    f"Source '{s}' is isolated and disabled by default. "
                    f"Set {env_var}=1 explicitly to acknowledge opt-in gating."
                )
            raise RuntimeError(
                f"Source '{s}' is not automatically invoked by the OA-first bridge "
                f"(even with {env_var}=1; see vendor/README.md TLS/isolation notes)."
            )
        if s not in ALL_OA_SOURCES:
            raise ValueError(
                f"Unknown source '{s}'. Allowed OA sources: {', '.join(ALL_OA_SOURCES)}."
            )
        if s not in validated:
            validated.append(s)
    return validated


# ---------------------------------------------------------------------------
# Public search & DOI resolution operations
# ---------------------------------------------------------------------------


def search_topic_with_report(
    query: str,
    limit: int = 10,
    sources: Sequence[str] | None = None,
    *,
    client: HttpClient | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Search OA-first sources, normalize with per-field provenance, and deduplicate."""
    if not query or not query.strip():
        raise ValueError("Search query must be non-empty.")
    if limit <= 0:
        raise ValueError("limit must be positive.")
    selected_sources = _validate_requested_sources(sources, env)
    http = client or HttpClient(env=env)
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    started_at = _utc_now()

    raw_candidates: list[dict[str, Any]] = []
    source_errors: dict[str, str] = {}
    sources_queried: list[str] = []

    handlers: dict[str, Callable[[HttpClient, str, int, Mapping[str, str] | None], list[dict[str, Any]]]] = {
        "openalex": _search_openalex,
        "semantic_scholar": _search_semantic_scholar,
        "crossref": _search_crossref,
        "arxiv": _search_arxiv,
        "core": _search_core,
    }

    for src in selected_sources:
        if src == "unpaywall":
            # Unpaywall is DOI-lookup only (fallback during resolve_doi/download).
            continue
        if src == "core" and not get_env_config(env).get("CORE_API_KEY"):
            source_errors[src] = "skipped: CORE_API_KEY not set in environment"
            continue
        sources_queried.append(src)
        try:
            items = handlers[src](http, query.strip(), limit, env)
            raw_candidates.extend(items)
        except Exception as exc:
            source_errors[src] = redact_secrets(str(exc), env)

    deduped, sim_pairs = deduplicate_candidates(raw_candidates)
    finished_at = _utc_now()
    return {
        "run_id": run_id,
        "query": query.strip(),
        "started_at": started_at,
        "finished_at": finished_at,
        "sources_queried": sources_queried,
        "source_errors": source_errors,
        "raw_count": len(raw_candidates),
        "deduped_count": len(deduped),
        "similarity_pairs": sim_pairs,
        "candidates": deduped,
    }


def search_topic(
    query: str,
    limit: int = 10,
    sources: Sequence[str] | None = None,
    *,
    client: HttpClient | None = None,
    env: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Search topic across OA-first sources and return normalized, deduplicated candidates."""
    report = search_topic_with_report(query, limit=limit, sources=sources, client=client, env=env)
    return report["candidates"]


def resolve_doi(
    doi: str,
    *,
    client: HttpClient | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Resolve a single DOI across Crossref, OpenAlex, Semantic Scholar, and Unpaywall fallback."""
    norm = normalize_doi(doi)
    if not norm:
        raise ValueError(f"Invalid DOI: {doi!r}")
    http = client or HttpClient(env=env)
    cfg = get_env_config(env)
    ts = _utc_now()
    records: list[dict[str, Any]] = []
    errors: dict[str, str] = {}

    # 1. Crossref
    try:
        params: dict[str, str] = {}
        if cfg.get("CROSSREF_MAILTO"):
            params["mailto"] = cfg["CROSSREF_MAILTO"]
        url = f"https://api.crossref.org/works/{urllib.parse.quote(norm, safe='')}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = http.get_json("crossref", url)
        if isinstance(data, dict) and isinstance(data.get("message"), dict):
            records.append(_crossref_item_to_candidate(data["message"], ts))
    except Exception as exc:
        errors["crossref"] = redact_secrets(str(exc), env)

    # 2. OpenAlex
    try:
        params = {}
        if cfg.get("CROSSREF_MAILTO"):
            params["mailto"] = cfg["CROSSREF_MAILTO"]
        if cfg.get("OPENALEX_API_KEY"):
            params["api_key"] = cfg["OPENALEX_API_KEY"]
        url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(norm, safe='')}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        work = http.get_json("openalex", url)
        if isinstance(work, dict) and work.get("id"):
            abstracts = reconstruct_openalex_abstracts([work])
            records.append(_openalex_work_to_candidate(work, abstracts[0] if abstracts else None, ts))
    except Exception as exc:
        errors["openalex"] = redact_secrets(str(exc), env)

    # 3. Semantic Scholar
    try:
        fields = "paperId,externalIds,title,authors,year,venue,abstract,isOpenAccess,openAccessPdf,url"
        url = (
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{urllib.parse.quote(norm, safe='')}"
            f"?fields={fields}"
        )
        hdrs = {"x-api-key": cfg["SEMANTIC_SCHOLAR_API_KEY"]} if cfg.get("SEMANTIC_SCHOLAR_API_KEY") else {}
        item = http.get_json("semantic_scholar", url, headers=hdrs)
        if isinstance(item, dict) and (item.get("paperId") or item.get("title")):
            records.append(_s2_item_to_candidate(item, ts))
    except Exception as exc:
        errors["semantic_scholar"] = redact_secrets(str(exc), env)

    # 4. Unpaywall fallback if no OA PDF yet and email configured
    has_pdf = any(r.get("pdf_urls") for r in records)
    if not has_pdf and cfg.get("UNPAYWALL_EMAIL"):
        try:
            uw = _resolve_unpaywall(http, norm, env)
            if uw is not None:
                records.append(uw)
        except Exception as exc:
            errors["unpaywall"] = redact_secrets(str(exc), env)

    # 5. CORE optional fallback if still no PDF and CORE_API_KEY set
    has_pdf = any(r.get("pdf_urls") for r in records)
    if not has_pdf and cfg.get("CORE_API_KEY"):
        try:
            core_hits = _search_core(http, f'doi:"{norm}"', 1, env)
            for ch in core_hits:
                if normalize_doi(ch.get("doi")) == norm:
                    records.append(ch)
        except Exception as exc:
            errors["core"] = redact_secrets(str(exc), env)

    if not records:
        raise LookupError(
            f"Could not resolve DOI '{norm}' from any OA source: {errors}"
        )

    merged = merge_candidates(records)
    if not merged.get("pdf_urls"):
        if merged.get("is_oa") is False or merged.get("oa_status") == "closed":
            merged["status"] = "paywalled_no_oa"
            merged["status_reason"] = "No open-access PDF found; closed/paywalled record."
        elif merged.get("abstract"):
            merged["status"] = "abstract_only"
            merged["status_reason"] = "No open-access PDF found; abstract available."
        else:
            merged["status"] = "metadata_only"
            merged["status_reason"] = "No open-access PDF or abstract found."
    if errors:
        merged["resolver_errors"] = errors
    return merged


# ---------------------------------------------------------------------------
# PDF verification (fail-closed)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PdfVerificationResult:
    ok: bool
    status: str  # "verified" or "quarantined"
    reason: str
    sha256: str | None = None
    page_count: int = 0
    matched_by: str | None = None  # "doi", "title", "doi+title"
    title_overlap: float = 0.0
    byte_size: int = 0

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _detect_html_or_gate(raw_head: bytes) -> str | None:
    text = raw_head.decode("latin-1", errors="ignore").lower()
    for marker in HTML_OR_GATE_MARKERS:
        if marker in text:
            return marker
    return None


def _title_matches(expected_title: str, page_text_norm: str) -> tuple[bool, float]:
    exp_norm = _normalize_match_text(expected_title)
    if not exp_norm or not page_text_norm:
        return False, 0.0
    if len(exp_norm) >= 10 and exp_norm in page_text_norm:
        return True, 1.0
    exp_tokens = [t for t in exp_norm.split() if len(t) > 2 or t.isdigit()]
    if not exp_tokens:
        exp_tokens = exp_norm.split()
    if not exp_tokens:
        return False, 0.0
    text_tokens = set(page_text_norm.split())
    hits = sum(1 for t in exp_tokens if t in text_tokens)
    overlap = hits / len(exp_tokens)
    min_hits = min(3, len(exp_tokens))
    return (overlap >= 0.70 and hits >= min_hits), round(overlap, 4)


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def verify_pdf(
    pdf_path: str | Path,
    *,
    expected_title: str | None = None,
    expected_doi: str | None = None,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    first_pages: int = DEFAULT_VERIFY_PAGES,
) -> PdfVerificationResult:
    """Verify a staged PDF strictly before ingest (fail-closed)."""
    path = Path(pdf_path)
    if not path.is_file():
        return PdfVerificationResult(False, "quarantined", "file_missing")
    size = path.stat().st_size
    if size == 0:
        return PdfVerificationResult(False, "quarantined", "empty_file", byte_size=0)
    if size > max_bytes:
        return PdfVerificationResult(
            False, "quarantined", f"exceeds_max_bytes:{size}>{max_bytes}", byte_size=size
        )

    sha = compute_sha256(path)
    with path.open("rb") as fh:
        head = fh.read(8192)

    # Check HTML / login / CAPTCHA signature BEFORE magic check for precise reason.
    if not head.startswith(b"%PDF-"):
        gate = _detect_html_or_gate(head)
        if gate:
            return PdfVerificationResult(
                False,
                "quarantined",
                f"html_or_gate_page_not_pdf:{gate}",
                sha256=sha,
                byte_size=size,
            )
        return PdfVerificationResult(
            False, "quarantined", "missing_pdf_magic", sha256=sha, byte_size=size
        )

    if _pymupdf is None:
        return PdfVerificationResult(
            False, "quarantined", "pymupdf_unavailable", sha256=sha, byte_size=size
        )

    try:
        doc = _pymupdf.open(str(path))
    except Exception as exc:
        return PdfVerificationResult(
            False,
            "quarantined",
            f"pymupdf_open_failed:{type(exc).__name__}",
            sha256=sha,
            byte_size=size,
        )

    try:
        if getattr(doc, "is_encrypted", False):
            return PdfVerificationResult(
                False, "quarantined", "pdf_encrypted", sha256=sha, byte_size=size
            )
        page_count = int(len(doc))
        if page_count < 1:
            return PdfVerificationResult(
                False, "quarantined", "pdf_zero_pages", sha256=sha, page_count=0, byte_size=size
            )
        extracted_parts: list[str] = []
        for idx in range(min(page_count, max(1, first_pages))):
            try:
                extracted_parts.append(doc[idx].get_text("text") or "")
            except Exception as exc:
                return PdfVerificationResult(
                    False,
                    "quarantined",
                    f"pdf_page_read_failed:{type(exc).__name__}",
                    sha256=sha,
                    page_count=page_count,
                    byte_size=size,
                )
    finally:
        doc.close()

    raw_first = "\n".join(extracted_parts)
    if not raw_first.strip():
        return PdfVerificationResult(
            False,
            "quarantined",
            "pdf_no_extractable_text",
            sha256=sha,
            page_count=page_count,
            byte_size=size,
        )

    # Check if a PDF wrapper itself is just a CAPTCHA / login / paywall notice.
    low_first = raw_first.lower()
    if len(low_first.strip()) < 1500:
        for marker in PDF_TEXT_GATE_MARKERS:
            if marker in low_first:
                return PdfVerificationResult(
                    False,
                    "quarantined",
                    f"pdf_contains_gate_text:{marker}",
                    sha256=sha,
                    page_count=page_count,
                    byte_size=size,
                )

    norm_text = _normalize_match_text(raw_first)
    norm_doi = _normalize_doi_for_match(expected_doi)
    has_doi = bool(norm_doi)
    has_title = bool(expected_title and _normalize_match_text(expected_title))

    if not has_doi and not has_title:
        return PdfVerificationResult(
            False,
            "quarantined",
            "missing_expected_title_and_doi",
            sha256=sha,
            page_count=page_count,
            byte_size=size,
        )

    doi_matched = False
    if has_doi:
        doi_norm_text = _normalize_match_text(norm_doi)
        raw_doi_low = unicodedata.normalize("NFKC", raw_first).lower()
        doi_matched = (norm_doi in raw_doi_low) or (
            bool(doi_norm_text) and doi_norm_text in norm_text
        )

    title_matched, overlap = (False, 0.0)
    if has_title and expected_title:
        title_matched, overlap = _title_matches(expected_title, norm_text)

    if doi_matched or title_matched:
        matched_by = (
            "doi+title"
            if (doi_matched and title_matched)
            else ("doi" if doi_matched else "title")
        )
        return PdfVerificationResult(
            True,
            "verified",
            f"verified_match:{matched_by}",
            sha256=sha,
            page_count=page_count,
            matched_by=matched_by,
            title_overlap=overlap,
            byte_size=size,
        )

    return PdfVerificationResult(
        False,
        "quarantined",
        f"wrong_paper_mismatch:title_overlap={overlap:.2f}",
        sha256=sha,
        page_count=page_count,
        title_overlap=overlap,
        byte_size=size,
    )


# ---------------------------------------------------------------------------
# SQLite helpers (bridge tables coexisting with pra.py)
# ---------------------------------------------------------------------------


def connect_bridge_db(db_path: str | Path) -> sqlite3.Connection:
    """Open SQLite DB using ``pra.connect_db`` and ensure bridge tables exist."""
    conn = pra.connect_db(db_path)
    conn.executescript(BRIDGE_SCHEMA_SQL)
    conn.commit()
    return conn


def _upsert_candidate(
    conn: sqlite3.Connection,
    candidate: dict[str, Any],
    *,
    run_id: str | None = None,
    query: str | None = None,
    initial_state: str = "queued",
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    enqueue_if_terminal: bool = False,
) -> str:
    cid = candidate.get("candidate_id") or _derive_candidate_id(candidate)
    now = _utc_now()
    ext = candidate.get("external_ids") or {}
    norm_doi = normalize_doi(candidate.get("doi") or ext.get("doi"))
    bare_arxiv, ver, _ = split_arxiv_id(candidate.get("arxiv_id") or ext.get("arxiv"))
    if candidate.get("arxiv_version") is not None:
        ver = str(candidate["arxiv_version"])

    # Scrub any secrets in URLs/provenance before persisting.
    safe_pdfs = []
    for p in candidate.get("pdf_urls") or []:
        u = (p.get("url") or "").strip()
        if not u:
            continue
        safe_pdfs.append(
            {
                "url": redact_url(u),
                "source": p.get("source"),
                "version_type": p.get("version_type") or "unknown",
                "license": p.get("license"),
            }
        )
    # Keep raw unredacted URL only in memory during download; never persist credentials.
    # For public PDFs (no secret params), redact_url(u) == u.

    existing = conn.execute(
        "SELECT candidate_id, created_at FROM bridge_candidates WHERE candidate_id = ?",
        (cid,),
    ).fetchone()
    created_at = existing["created_at"] if existing else now

    conn.execute(
        """
        INSERT INTO bridge_candidates (
            candidate_id, run_id, query, doi, arxiv_id, arxiv_version, s2_id, openalex_id,
            title, authors_json, year, venue, abstract, license, oa_status, is_oa,
            landing_url, pdf_urls_json, sources_json, provenance_json, conflicts_json,
            similarity_flags_json, access_label, pra_paper_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(candidate_id) DO UPDATE SET
            run_id = COALESCE(excluded.run_id, bridge_candidates.run_id),
            query = COALESCE(excluded.query, bridge_candidates.query),
            doi = COALESCE(excluded.doi, bridge_candidates.doi),
            arxiv_id = COALESCE(excluded.arxiv_id, bridge_candidates.arxiv_id),
            arxiv_version = COALESCE(excluded.arxiv_version, bridge_candidates.arxiv_version),
            s2_id = COALESCE(excluded.s2_id, bridge_candidates.s2_id),
            openalex_id = COALESCE(excluded.openalex_id, bridge_candidates.openalex_id),
            title = COALESCE(excluded.title, bridge_candidates.title),
            authors_json = excluded.authors_json,
            year = COALESCE(excluded.year, bridge_candidates.year),
            venue = COALESCE(excluded.venue, bridge_candidates.venue),
            abstract = COALESCE(excluded.abstract, bridge_candidates.abstract),
            license = COALESCE(excluded.license, bridge_candidates.license),
            oa_status = COALESCE(excluded.oa_status, bridge_candidates.oa_status),
            is_oa = COALESCE(excluded.is_oa, bridge_candidates.is_oa),
            landing_url = COALESCE(excluded.landing_url, bridge_candidates.landing_url),
            pdf_urls_json = excluded.pdf_urls_json,
            sources_json = excluded.sources_json,
            provenance_json = excluded.provenance_json,
            conflicts_json = excluded.conflicts_json,
            similarity_flags_json = excluded.similarity_flags_json,
            updated_at = excluded.updated_at
        """,
        (
            cid,
            run_id,
            query,
            norm_doi,
            bare_arxiv,
            ver,
            ext.get("s2"),
            ext.get("openalex"),
            candidate.get("title"),
            json.dumps(candidate.get("authors") or [], ensure_ascii=False),
            _normalize_year(candidate.get("year")),
            candidate.get("venue"),
            candidate.get("abstract"),
            candidate.get("license"),
            candidate.get("oa_status"),
            None if candidate.get("is_oa") is None else (1 if candidate.get("is_oa") else 0),
            redact_url(candidate.get("landing_url")),
            json.dumps(safe_pdfs, ensure_ascii=False),
            json.dumps(candidate.get("sources") or [], ensure_ascii=False),
            json.dumps(candidate.get("provenance") or {}, ensure_ascii=False),
            json.dumps(candidate.get("conflicts") or {}, ensure_ascii=False),
            json.dumps(candidate.get("similarity_flags") or [], ensure_ascii=False),
            candidate.get("access_label") or "unknown",
            candidate.get("pra_paper_id"),
            created_at,
            now,
        ),
    )

    qrow = conn.execute(
        "SELECT state FROM bridge_queue WHERE candidate_id = ?", (cid,)
    ).fetchone()
    if qrow is None:
        conn.execute(
            """
            INSERT INTO bridge_queue (
                candidate_id, state, attempts, max_attempts, license, run_id, updated_at
            ) VALUES (?, ?, 0, ?, ?, ?, ?)
            """,
            (cid, initial_state, int(max_attempts), candidate.get("license"), run_id, now),
        )
    elif enqueue_if_terminal and qrow["state"] in TERMINAL_SKIP_STATES:
        conn.execute(
            """
            UPDATE bridge_queue
            SET state = ?, next_attempt_at = NULL, run_id = COALESCE(?, run_id), updated_at = ?
            WHERE candidate_id = ?
            """,
            (initial_state, run_id, now, cid),
        )
    return cid


def _set_queue_state(
    conn: sqlite3.Connection,
    candidate_id: str,
    state: str,
    **fields: Any,
) -> None:
    if state not in QUEUE_STATES:
        raise ValueError(f"Invalid queue state: {state!r}")
    cols = ["state = ?", "updated_at = ?"]
    vals: list[Any] = [state, _utc_now()]
    allowed = {
        "attempts",
        "max_attempts",
        "last_error",
        "next_attempt_at",
        "staging_path",
        "sha256",
        "source_url",
        "version_type",
        "license",
        "verification_json",
        "status_reason",
        "run_id",
    }
    for k, v in fields.items():
        if k not in allowed:
            raise ValueError(f"Unknown bridge_queue column: {k}")
        if k == "source_url" and v is not None:
            v = redact_url(str(v))
        if k == "last_error" and v is not None:
            v = redact_secrets(str(v))
        cols.append(f"{k} = ?")
        vals.append(v)
    vals.append(candidate_id)
    conn.execute(
        f"UPDATE bridge_queue SET {', '.join(cols)} WHERE candidate_id = ?",
        vals,
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Strict pra.py handoff & access-level guard
# ---------------------------------------------------------------------------


def assert_full_text_allowed(db_path: str | Path, paper_ref: str) -> None:
    """Fail-closed guard ensuring abstract/metadata-only papers cannot produce full-text claims."""
    with connect_bridge_db(db_path) as conn:
        paper = pra.find_paper(conn, paper_ref)
        if paper is None:
            raise LookupError(f"Paper not found in pra.py DB: {paper_ref}")
        if paper["access_level"] != "full":
            raise PermissionError(
                f"Paper '{paper['paper_id']}' has access_level='{paper['access_level']}'; "
                "full-text claims are prohibited."
            )
        brow = conn.execute(
            """
            SELECT q.state, q.sha256
            FROM bridge_candidates c
            JOIN bridge_queue q ON q.candidate_id = c.candidate_id
            WHERE c.pra_paper_id = ?
            """,
            (paper["paper_id"],),
        ).fetchone()
        if brow is not None and brow["state"] not in ("verified", "ingested"):
            raise PermissionError(
                f"Paper '{paper['paper_id']}' bridge state is '{brow['state']}'; "
                "only verified/ingested papers may produce full-text claims."
            )


def _ingest_verified_to_pra(
    db_path: str | Path,
    cand_row: sqlite3.Row,
    staging_path: Path,
    sha256: str,
    verification: dict[str, Any],
) -> str:
    """Hand off ONLY a verified PDF to ``pra.ingest_source`` with ``access_level='full'``."""
    if not verification.get("ok"):
        raise PermissionError("Refusing to ingest unverified PDF as full text.")
    doi = cand_row["doi"]
    authors_list = json.loads(cand_row["authors_json"] or "[]")
    authors_str = ", ".join(authors_list) if authors_list else None
    year_str = str(cand_row["year"]) if cand_row["year"] is not None else None
    doi_verified = bool(doi and "doi" in str(verification.get("matched_by") or ""))

    pid, _chunks, _extractor, _emb_model, _emb_kind, _note = pra.ingest_source(
        db_path=db_path,
        source=str(staging_path),
        access_level="full",
        title=cand_row["title"],
        doi=doi,
        doi_verified=doi_verified,
        paper_id=cand_row["candidate_id"],
        authors=authors_str,
        year=year_str,
        venue=cand_row["venue"],
        embedder_choice="none",
    )
    now = _utc_now()
    with connect_bridge_db(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO bridge_ingested_hashes (sha256, candidate_id, pra_paper_id, ingested_at)
            VALUES (?, ?, ?, ?)
            """,
            (sha256, cand_row["candidate_id"], pid, now),
        )
        conn.execute(
            "UPDATE bridge_candidates SET access_label = 'full', pra_paper_id = ?, updated_at = ? WHERE candidate_id = ?",
            (pid, now, cand_row["candidate_id"]),
        )
        conn.commit()
    return pid


def _store_labelled_non_fulltext(
    db_path: str | Path,
    staging_dir: Path,
    cand_row: sqlite3.Row,
    *,
    access_level: str,
) -> str:
    """Persist an abstract-only or metadata-only paper in pra.py with strict access labelling."""
    if access_level not in ("abstract", "metadata"):
        raise ValueError(f"Non-fulltext handoff requires 'abstract' or 'metadata', got {access_level!r}")
    cid = cand_row["candidate_id"]
    staging_dir.mkdir(parents=True, exist_ok=True)
    note_path = staging_dir / f"{cid}.{access_level}.txt"
    if access_level == "abstract":
        body = (cand_row["abstract"] or "").strip()
        if not body:
            raise ValueError(f"Cannot store abstract-only record for {cid}: abstract is empty.")
        content = f"Abstract\n\n{body}\n"
    else:
        content = (
            f"Metadata Only Record\n\n"
            f"Title: {cand_row['title'] or pra.NOT_STATED}\n"
            f"DOI: {cand_row['doi'] or pra.NOT_STATED}\n"
            f"Year: {cand_row['year'] or pra.NOT_STATED}\n"
            f"Venue: {cand_row['venue'] or pra.NOT_STATED}\n"
            f"Access level: metadata (no OA full text available; full-text claims prohibited)\n"
        )
    note_path.write_text(content, encoding="utf-8")

    authors_list = json.loads(cand_row["authors_json"] or "[]")
    pid, *_ = pra.ingest_source(
        db_path=db_path,
        source=str(note_path),
        access_level=access_level,
        title=cand_row["title"],
        doi=cand_row["doi"],
        doi_verified=False,
        paper_id=cid,
        authors=", ".join(authors_list) if authors_list else None,
        year=str(cand_row["year"]) if cand_row["year"] is not None else None,
        venue=cand_row["venue"],
        embedder_choice="none",
    )
    now = _utc_now()
    with connect_bridge_db(db_path) as conn:
        conn.execute(
            "UPDATE bridge_candidates SET access_label = ?, pra_paper_id = ?, updated_at = ? WHERE candidate_id = ?",
            (access_level, pid, now, cid),
        )
        conn.commit()
    return pid


# ---------------------------------------------------------------------------
# Resumable download queue runner
# ---------------------------------------------------------------------------


def _safe_staging_filename(candidate_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", candidate_id).strip("_")
    return f"{slug[:100]}.pdf"


def _classify_no_oa_state(cand_row: sqlite3.Row) -> tuple[str, str, str]:
    """Return ``(queue_state, access_label, status_reason)`` when no OA PDF URL exists."""
    oa_status = (cand_row["oa_status"] or "").lower()
    is_oa = cand_row["is_oa"]
    has_abstract = bool((cand_row["abstract"] or "").strip())
    has_doi = bool(cand_row["doi"])
    if is_oa == 0 or oa_status == "closed":
        label = "abstract" if has_abstract else "metadata"
        return (
            "paywalled_no_oa",
            label,
            "No open-access PDF available; source indicates closed/paywalled access.",
        )
    if has_abstract:
        return (
            "abstract_only",
            "abstract",
            "No open-access PDF URL found; abstract available (never usable for full-text claims).",
        )
    if has_doi:
        return (
            "paywalled_no_oa",
            "metadata",
            "No open-access PDF URL or abstract found for DOI.",
        )
    return (
        "metadata_only",
        "metadata",
        "No open-access PDF URL or abstract found; metadata only.",
    )


def _run_queue(
    db_path: str | Path,
    staging_dir: str | Path,
    *,
    selected_ids: Sequence[str] | None = None,
    run_id: str | None = None,
    query: str | None = None,
    sources_queried: Sequence[str] | None = None,
    source_errors: Mapping[str, str] | None = None,
    raw_count: int | None = None,
    deduped_count: int | None = None,
    started_at: str | None = None,
    client: HttpClient | None = None,
    env: Mapping[str, str] | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    do_ingest: bool = True,
    store_abstracts: bool = False,
    store_metadata: bool = False,
    ignore_backoff: bool = False,
    raw_pdf_url_map: Mapping[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    stage = Path(staging_dir)
    stage.mkdir(parents=True, exist_ok=True)
    http = client or HttpClient(env=env)
    rid = run_id or f"run-{uuid.uuid4().hex[:12]}"
    t_start = started_at or _utc_now()
    now_epoch = time.time()

    with connect_bridge_db(db_path) as conn:
        if selected_ids is not None:
            id_set = {s.strip() for s in selected_ids if s.strip()}
            rows = conn.execute(
                """
                SELECT q.*, c.doi, c.arxiv_id, c.arxiv_version, c.s2_id, c.openalex_id,
                       c.title, c.authors_json, c.year, c.venue, c.abstract, c.license AS cand_license,
                       c.oa_status, c.is_oa, c.pdf_urls_json, c.sources_json,
                       c.provenance_json, c.conflicts_json, c.similarity_flags_json,
                       c.access_label, c.pra_paper_id
                FROM bridge_queue q
                JOIN bridge_candidates c ON c.candidate_id = q.candidate_id
                ORDER BY q.updated_at ASC
                """
            ).fetchall()
            targets = [
                r
                for r in rows
                if r["candidate_id"] in id_set
                or (r["doi"] and normalize_doi(r["doi"]) in {normalize_doi(x) for x in id_set})
                or (r["arxiv_id"] and normalize_arxiv_id(r["arxiv_id"]) in {normalize_arxiv_id(x) for x in id_set})
            ]
        else:
            targets = conn.execute(
                """
                SELECT q.*, c.doi, c.arxiv_id, c.arxiv_version, c.s2_id, c.openalex_id,
                       c.title, c.authors_json, c.year, c.venue, c.abstract, c.license AS cand_license,
                       c.oa_status, c.is_oa, c.pdf_urls_json, c.sources_json,
                       c.provenance_json, c.conflicts_json, c.similarity_flags_json,
                       c.access_label, c.pra_paper_id
                FROM bridge_queue q
                JOIN bridge_candidates c ON c.candidate_id = q.candidate_id
                WHERE q.state IN ('queued', 'downloading', 'downloaded', 'verified', 'failed')
                ORDER BY q.updated_at ASC
                """
            ).fetchall()

    processed_ids: list[str] = []
    for row in targets:
        cid = row["candidate_id"]
        state = row["state"]
        attempts = int(row["attempts"])
        row_max = int(row["max_attempts"] or max_attempts)

        if state in TERMINAL_SKIP_STATES:
            processed_ids.append(cid)
            continue

        if state == "failed":
            if attempts >= row_max:
                processed_ids.append(cid)
                continue
            next_ts = _parse_iso(row["next_attempt_at"])
            if not ignore_backoff and next_ts is not None and next_ts > now_epoch:
                processed_ids.append(cid)
                continue

        processed_ids.append(cid)
        final_pdf = stage / _safe_staging_filename(cid)

        # Resume path 1: already verified -> jump straight to ingest
        if state == "verified":
            with connect_bridge_db(db_path) as conn:
                ver_dict = json.loads(row["verification_json"] or "{}")
                cand_fresh = conn.execute(
                    "SELECT * FROM bridge_candidates WHERE candidate_id = ?", (cid,)
                ).fetchone()
                stg = Path(row["staging_path"]) if row["staging_path"] else final_pdf
                sha = row["sha256"] or (compute_sha256(stg) if stg.is_file() else None)
                dup_row = (
                    conn.execute(
                        "SELECT pra_paper_id FROM bridge_ingested_hashes WHERE sha256 = ?",
                        (sha,),
                    ).fetchone()
                    if (do_ingest and cand_fresh is not None and sha and stg.is_file())
                    else None
                )
                if dup_row is not None:
                    _set_queue_state(
                        conn,
                        cid,
                        "quarantined",
                        sha256=sha,
                        status_reason=f"duplicate_sha256_already_ingested:{dup_row['pra_paper_id']}",
                        run_id=rid,
                    )
                    continue
            if do_ingest and cand_fresh is not None and sha and stg.is_file():
                pid = _ingest_verified_to_pra(db_path, cand_fresh, stg, sha, ver_dict)
                with connect_bridge_db(db_path) as conn:
                    _set_queue_state(
                        conn,
                        cid,
                        "ingested",
                        sha256=sha,
                        staging_path=str(stg),
                        status_reason=f"ingested_as:{pid}",
                        run_id=rid,
                    )
            continue

        # Resume path 2: already downloaded -> jump straight to verify (+ ingest)
        stg_existing = Path(row["staging_path"]) if row["staging_path"] else final_pdf
        if state == "downloaded" and stg_existing.is_file() and stg_existing.stat().st_size > 0:
            _verify_and_maybe_ingest(
                db_path,
                cid,
                stg_existing,
                rid,
                max_bytes=max_bytes,
                do_ingest=do_ingest,
            )
            continue

        # Gather OA PDF URLs (prefer unredacted in-memory URLs if provided).
        if raw_pdf_url_map and cid in raw_pdf_url_map:
            pdf_urls = list(raw_pdf_url_map[cid])
        else:
            pdf_urls = json.loads(row["pdf_urls_json"] or "[]")

        # Fallback OA discovery via Unpaywall if DOI exists and no PDF URLs yet.
        if not pdf_urls and row["doi"] and get_env_config(env).get("UNPAYWALL_EMAIL"):
            try:
                uw = _resolve_unpaywall(http, row["doi"], env)
                if uw and uw.get("pdf_urls"):
                    pdf_urls = uw["pdf_urls"]
            except Exception:
                pass

        if not pdf_urls:
            no_oa_state, access_label, reason = _classify_no_oa_state(row)
            with connect_bridge_db(db_path) as conn:
                conn.execute(
                    "UPDATE bridge_candidates SET access_label = ?, updated_at = ? WHERE candidate_id = ?",
                    (access_label, _utc_now(), cid),
                )
                _set_queue_state(
                    conn,
                    cid,
                    no_oa_state,
                    status_reason=reason,
                    run_id=rid,
                )
                cand_fresh = conn.execute(
                    "SELECT * FROM bridge_candidates WHERE candidate_id = ?", (cid,)
                ).fetchone()
            if cand_fresh is not None:
                if access_label == "abstract" and store_abstracts:
                    _store_labelled_non_fulltext(db_path, stage, cand_fresh, access_level="abstract")
                elif access_label == "metadata" and store_metadata:
                    _store_labelled_non_fulltext(db_path, stage, cand_fresh, access_level="metadata")
            continue

        # Attempt download across OA URLs in priority order.
        downloaded_ok = False
        last_err: str | None = None
        used_url: str | None = None
        used_version_type: str | None = None
        used_license: str | None = None
        new_attempts = attempts + 1

        with connect_bridge_db(db_path) as conn:
            _set_queue_state(
                conn,
                cid,
                "downloading",
                attempts=new_attempts,
                next_attempt_at=None,
                run_id=rid,
            )

        for entry in pdf_urls:
            u = (entry.get("url") or "").strip()
            if not u:
                continue
            used_url = u
            used_version_type = entry.get("version_type") or "unknown"
            used_license = entry.get("license") or row["cand_license"]
            bucket = entry.get("source") if entry.get("source") in DEFAULT_SOURCE_INTERVALS else "download"
            try:
                http.download_to_file(
                    u,
                    final_pdf,
                    timeout=timeout,
                    max_bytes=max_bytes,
                    source_bucket=bucket,
                )
                downloaded_ok = True
                break
            except Exception as exc:
                last_err = redact_secrets(str(exc), env)

        if not downloaded_ok:
            delay = compute_backoff_delay(new_attempts - 1, base=DEFAULT_BACKOFF_BASE, cap=DEFAULT_BACKOFF_CAP)
            next_at = datetime.fromtimestamp(time.time() + delay, tz=timezone.utc).isoformat(timespec="seconds")
            with connect_bridge_db(db_path) as conn:
                _set_queue_state(
                    conn,
                    cid,
                    "failed",
                    last_error=last_err or "download_failed",
                    next_attempt_at=next_at if new_attempts < row_max else None,
                    source_url=used_url,
                    version_type=used_version_type,
                    license=used_license,
                    status_reason=(
                        "max_attempts_exhausted" if new_attempts >= row_max else "download_failed_retryable"
                    ),
                    run_id=rid,
                )
            continue

        with connect_bridge_db(db_path) as conn:
            _set_queue_state(
                conn,
                cid,
                "downloaded",
                staging_path=str(final_pdf),
                source_url=used_url,
                version_type=used_version_type,
                license=used_license,
                last_error=None,
                next_attempt_at=None,
                status_reason="downloaded_pending_verification",
                run_id=rid,
            )

        _verify_and_maybe_ingest(
            db_path,
            cid,
            final_pdf,
            rid,
            max_bytes=max_bytes,
            do_ingest=do_ingest,
        )

    manifest = build_manifest(
        db_path,
        run_id=rid,
        query=query,
        started_at=t_start,
        finished_at=_utc_now(),
        sources_queried=list(sources_queried or []),
        source_errors=dict(source_errors or {}),
        raw_count=raw_count,
        deduped_count=deduped_count,
        selected_count=len(processed_ids),
        candidate_ids=processed_ids if selected_ids is not None else None,
        persist=True,
    )
    return manifest


def _verify_and_maybe_ingest(
    db_path: str | Path,
    cid: str,
    pdf_path: Path,
    run_id: str,
    *,
    max_bytes: int,
    do_ingest: bool,
) -> None:
    with connect_bridge_db(db_path) as conn:
        cand = conn.execute(
            "SELECT * FROM bridge_candidates WHERE candidate_id = ?", (cid,)
        ).fetchone()
    if cand is None:
        return

    vr = verify_pdf(
        pdf_path,
        expected_title=cand["title"],
        expected_doi=cand["doi"],
        max_bytes=max_bytes,
    )
    if not vr.ok:
        with connect_bridge_db(db_path) as conn:
            _set_queue_state(
                conn,
                cid,
                "quarantined",
                staging_path=str(pdf_path),
                sha256=vr.sha256,
                verification_json=json.dumps(vr.as_dict()),
                status_reason=vr.reason,
                run_id=run_id,
            )
        return

    # Check duplicate SHA-256 BEFORE ingest (never ingest same SHA twice).
    with connect_bridge_db(db_path) as conn:
        dup = conn.execute(
            "SELECT candidate_id, pra_paper_id FROM bridge_ingested_hashes WHERE sha256 = ?",
            (vr.sha256,),
        ).fetchone()
        if dup is not None and dup["candidate_id"] != cid:
            _set_queue_state(
                conn,
                cid,
                "quarantined",
                staging_path=str(pdf_path),
                sha256=vr.sha256,
                verification_json=json.dumps(vr.as_dict()),
                status_reason=f"duplicate_sha256_already_ingested:{dup['pra_paper_id']}",
                run_id=run_id,
            )
            return

        _set_queue_state(
            conn,
            cid,
            "verified",
            staging_path=str(pdf_path),
            sha256=vr.sha256,
            verification_json=json.dumps(vr.as_dict()),
            status_reason=vr.reason,
            run_id=run_id,
        )

    if do_ingest:
        try:
            pid = _ingest_verified_to_pra(db_path, cand, pdf_path, vr.sha256 or "", vr.as_dict())
            with connect_bridge_db(db_path) as conn:
                _set_queue_state(
                    conn,
                    cid,
                    "ingested",
                    staging_path=str(pdf_path),
                    sha256=vr.sha256,
                    status_reason=f"ingested_as:{pid}",
                    run_id=run_id,
                )
        except Exception as exc:
            with connect_bridge_db(db_path) as conn:
                _set_queue_state(
                    conn,
                    cid,
                    "quarantined",
                    staging_path=str(pdf_path),
                    sha256=vr.sha256,
                    last_error=redact_secrets(str(exc)),
                    status_reason=f"ingest_failed:{type(exc).__name__}",
                    run_id=run_id,
                )


# ---------------------------------------------------------------------------
# Public queue & manifest operations
# ---------------------------------------------------------------------------


def download_candidates(
    candidates: Sequence[dict[str, Any]],
    db_path: str | Path,
    staging_dir: str | Path,
    *,
    query: str | None = None,
    sources_queried: Sequence[str] | None = None,
    source_errors: Mapping[str, str] | None = None,
    client: HttpClient | None = None,
    env: Mapping[str, str] | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    do_ingest: bool = True,
    store_abstracts: bool = False,
    store_metadata: bool = False,
    ignore_backoff: bool = False,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Deduplicate, enqueue candidates into SQLite, and execute the resumable download queue."""
    rid = run_id or f"run-{uuid.uuid4().hex[:12]}"
    started_at = _utc_now()
    raw_count = len(candidates)
    deduped, _sim_pairs = deduplicate_candidates(candidates)
    raw_pdf_map: dict[str, list[dict[str, Any]]] = {}

    with connect_bridge_db(db_path) as conn:
        for c in deduped:
            cid = _upsert_candidate(
                conn,
                c,
                run_id=rid,
                query=query,
                initial_state="queued",
                max_attempts=max_attempts,
            )
            raw_pdf_map[cid] = list(c.get("pdf_urls") or [])
        conn.commit()

    return _run_queue(
        db_path,
        staging_dir,
        selected_ids=[c["candidate_id"] for c in deduped] if deduped else None,
        run_id=rid,
        query=query,
        sources_queried=sources_queried,
        source_errors=source_errors,
        raw_count=raw_count,
        deduped_count=len(deduped),
        started_at=started_at,
        client=client,
        env=env,
        max_attempts=max_attempts,
        max_bytes=max_bytes,
        timeout=timeout,
        do_ingest=do_ingest,
        store_abstracts=store_abstracts,
        store_metadata=store_metadata,
        ignore_backoff=ignore_backoff,
        raw_pdf_url_map=raw_pdf_map,
    )


def download_selected(
    ids: Sequence[str],
    db_path: str | Path,
    staging_dir: str | Path,
    *,
    query: str | None = None,
    client: HttpClient | None = None,
    env: Mapping[str, str] | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    do_ingest: bool = True,
    store_abstracts: bool = False,
    store_metadata: bool = False,
    ignore_backoff: bool = True,
    requeue: bool = False,
) -> dict[str, Any]:
    """Run the resumable queue strictly for the selected candidate IDs/DOIs/arXiv IDs."""
    clean_ids = [s.strip() for s in ids if s.strip()]
    if not clean_ids:
        raise ValueError("ids must contain at least one candidate ID, DOI, or arXiv ID.")
    if requeue:
        norm_dois = {normalize_doi(x) for x in clean_ids if normalize_doi(x)}
        norm_arxivs = {normalize_arxiv_id(x) for x in clean_ids if normalize_arxiv_id(x)}
        with connect_bridge_db(db_path) as conn:
            rows = conn.execute("SELECT candidate_id, doi, arxiv_id FROM bridge_candidates").fetchall()
            for r in rows:
                if (
                    r["candidate_id"] in clean_ids
                    or (r["doi"] and normalize_doi(r["doi"]) in norm_dois)
                    or (r["arxiv_id"] and normalize_arxiv_id(r["arxiv_id"]) in norm_arxivs)
                ):
                    _set_queue_state(
                        conn,
                        r["candidate_id"],
                        "queued",
                        attempts=0,
                        next_attempt_at=None,
                        last_error=None,
                        status_reason="requeued_explicitly",
                    )
    return _run_queue(
        db_path,
        staging_dir,
        selected_ids=clean_ids,
        query=query,
        client=client,
        env=env,
        max_attempts=max_attempts,
        max_bytes=max_bytes,
        timeout=timeout,
        do_ingest=do_ingest,
        store_abstracts=store_abstracts,
        store_metadata=store_metadata,
        ignore_backoff=ignore_backoff,
    )


def queue_status(db_path: str | Path) -> dict[str, Any]:
    """Return current bridge queue state counts and item details."""
    with connect_bridge_db(db_path) as conn:
        rows = conn.execute(
            """
            SELECT q.*, c.title, c.doi, c.arxiv_id, c.arxiv_version,
                   c.access_label, c.pra_paper_id, c.oa_status, c.is_oa
            FROM bridge_queue q
            JOIN bridge_candidates c ON c.candidate_id = q.candidate_id
            ORDER BY q.updated_at DESC, q.candidate_id ASC
            """
        ).fetchall()
    counts: dict[str, int] = {s: 0 for s in QUEUE_STATES}
    items: list[dict[str, Any]] = []
    for r in rows:
        st = r["state"]
        counts[st] = counts.get(st, 0) + 1
        items.append(
            {
                "candidate_id": r["candidate_id"],
                "title": r["title"],
                "doi": r["doi"],
                "arxiv_id": r["arxiv_id"],
                "arxiv_version": r["arxiv_version"],
                "state": st,
                "access_label": r["access_label"],
                "pra_paper_id": r["pra_paper_id"],
                "attempts": r["attempts"],
                "max_attempts": r["max_attempts"],
                "last_error": r["last_error"],
                "next_attempt_at": r["next_attempt_at"],
                "staging_path": r["staging_path"],
                "sha256": r["sha256"],
                "source_url": r["source_url"],
                "version_type": r["version_type"],
                "license": r["license"],
                "status_reason": r["status_reason"],
                "updated_at": r["updated_at"],
            }
        )
    return {
        "total": len(items),
        "counts": counts,
        "items": items,
    }


def build_manifest(
    db_path: str | Path,
    *,
    run_id: str | None = None,
    query: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
    sources_queried: Sequence[str] | None = None,
    source_errors: Mapping[str, str] | None = None,
    raw_count: int | None = None,
    deduped_count: int | None = None,
    selected_count: int | None = None,
    candidate_ids: Sequence[str] | None = None,
    persist: bool = False,
) -> dict[str, Any]:
    """Build (and optionally persist) a provenance manifest JSON dict for a run."""
    with connect_bridge_db(db_path) as conn:
        if candidate_ids is not None:
            id_set = list(candidate_ids)
            if id_set:
                placeholders = ",".join("?" for _ in id_set)
                rows = conn.execute(
                    f"""
                    SELECT c.*, q.state, q.attempts, q.last_error, q.staging_path,
                           q.sha256, q.source_url, q.version_type, q.license AS q_license,
                           q.verification_json, q.status_reason
                    FROM bridge_candidates c
                    JOIN bridge_queue q ON q.candidate_id = c.candidate_id
                    WHERE c.candidate_id IN ({placeholders})
                    ORDER BY c.candidate_id ASC
                    """,
                    id_set,
                ).fetchall()
            else:
                rows = []
        elif run_id:
            rows = conn.execute(
                """
                SELECT c.*, q.state, q.attempts, q.last_error, q.staging_path,
                       q.sha256, q.source_url, q.version_type, q.license AS q_license,
                       q.verification_json, q.status_reason
                FROM bridge_candidates c
                JOIN bridge_queue q ON q.candidate_id = c.candidate_id
                WHERE q.run_id = ? OR c.run_id = ?
                ORDER BY c.candidate_id ASC
                """,
                (run_id, run_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT c.*, q.state, q.attempts, q.last_error, q.staging_path,
                       q.sha256, q.source_url, q.version_type, q.license AS q_license,
                       q.verification_json, q.status_reason
                FROM bridge_candidates c
                JOIN bridge_queue q ON q.candidate_id = c.candidate_id
                ORDER BY c.candidate_id ASC
                """
            ).fetchall()

        state_counts: dict[str, int] = {s: 0 for s in QUEUE_STATES}
        papers: list[dict[str, Any]] = []
        all_sources: set[str] = set(sources_queried or [])
        for r in rows:
            st = r["state"]
            state_counts[st] = state_counts.get(st, 0) + 1
            srcs = json.loads(r["sources_json"] or "[]")
            all_sources.update(srcs)
            papers.append(
                {
                    "candidate_id": r["candidate_id"],
                    "doi": r["doi"],
                    "arxiv_id": r["arxiv_id"],
                    "arxiv_version": r["arxiv_version"],
                    "title": r["title"],
                    "authors": json.loads(r["authors_json"] or "[]"),
                    "year": r["year"],
                    "venue": r["venue"],
                    "oa_status": r["oa_status"],
                    "is_oa": None if r["is_oa"] is None else bool(r["is_oa"]),
                    "status": st,
                    "why": r["status_reason"] or st,
                    "access_label": r["access_label"],
                    "pra_paper_id": r["pra_paper_id"],
                    "sha256": r["sha256"],
                    "source_url": redact_url(r["source_url"]),
                    "version_type": r["version_type"],
                    "license": r["q_license"] or r["license"],
                    "sources": srcs,
                    "provenance": json.loads(r["provenance_json"] or "{}"),
                    "conflicts": json.loads(r["conflicts_json"] or "{}"),
                    "similarity_flags": json.loads(r["similarity_flags_json"] or "[]"),
                    "verification": json.loads(r["verification_json"]) if r["verification_json"] else None,
                    "attempts": r["attempts"],
                    "last_error": redact_secrets(r["last_error"] or "") or None,
                }
            )

        rid = run_id or f"run-{uuid.uuid4().hex[:12]}"
        t_start = started_at or _utc_now()
        t_end = finished_at or _utc_now()
        counts = {
            "found": raw_count if raw_count is not None else len(papers),
            "deduped": deduped_count if deduped_count is not None else len(papers),
            "selected": selected_count if selected_count is not None else len(papers),
            "downloaded": state_counts.get("downloaded", 0),
            "verified": state_counts.get("verified", 0) + state_counts.get("ingested", 0),
            "ingested": state_counts.get("ingested", 0),
            "abstract_only": state_counts.get("abstract_only", 0),
            "metadata_only": state_counts.get("metadata_only", 0),
            "paywalled_no_oa": state_counts.get("paywalled_no_oa", 0),
            "failed": state_counts.get("failed", 0),
            "quarantined": state_counts.get("quarantined", 0),
        }
        manifest: dict[str, Any] = {
            "manifest_version": MANIFEST_VERSION,
            "run_id": rid,
            "query": query,
            "started_at": t_start,
            "finished_at": t_end,
            "sources_queried": sorted(all_sources),
            "source_errors": {k: redact_secrets(v) for k, v in (source_errors or {}).items()},
            "counts": counts,
            "papers": papers,
        }
        if persist:
            conn.execute(
                """
                INSERT OR REPLACE INTO bridge_runs (
                    run_id, query, started_at, finished_at, sources_queried_json, counts_json, manifest_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    query,
                    t_start,
                    t_end,
                    json.dumps(manifest["sources_queried"]),
                    json.dumps(counts),
                    json.dumps(manifest, ensure_ascii=False),
                ),
            )
            conn.commit()
    return manifest


def write_manifest(manifest: Mapping[str, Any], out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cmd_search(args: argparse.Namespace) -> int:
    sources = [s.strip() for s in args.sources.split(",") if s.strip()] if args.sources else None
    if args.doi:
        cand = resolve_doi(args.doi)
        report = {
            "run_id": f"run-{uuid.uuid4().hex[:12]}",
            "query": f"doi:{cand.get('doi') or args.doi}",
            "started_at": _utc_now(),
            "finished_at": _utc_now(),
            "sources_queried": cand.get("sources") or [],
            "source_errors": cand.get("resolver_errors") or {},
            "raw_count": 1,
            "deduped_count": 1,
            "similarity_pairs": [],
            "candidates": [cand],
        }
    else:
        if not args.query:
            raise ValueError("Provide --query or --doi.")
        report = search_topic_with_report(args.query, limit=args.limit, sources=sources)

    if args.db:
        with connect_bridge_db(args.db) as conn:
            for c in report["candidates"]:
                _upsert_candidate(
                    conn,
                    c,
                    run_id=report["run_id"],
                    query=report["query"],
                    initial_state="discovered",
                )
            conn.commit()

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.manifest and args.db:
        manifest = build_manifest(
            args.db,
            run_id=report["run_id"],
            query=report["query"],
            started_at=report["started_at"],
            finished_at=report["finished_at"],
            sources_queried=report["sources_queried"],
            source_errors=report["source_errors"],
            raw_count=report["raw_count"],
            deduped_count=report["deduped_count"],
            persist=True,
        )
        write_manifest(manifest, args.manifest)
    if not args.out:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _cmd_download(args: argparse.Namespace) -> int:
    if args.candidates_json:
        raw_data = json.loads(Path(args.candidates_json).read_text(encoding="utf-8"))
        if isinstance(raw_data, dict):
            candidates = raw_data.get("candidates") or []
            query = args.query or raw_data.get("query")
            sources_queried = raw_data.get("sources_queried")
            source_errors = raw_data.get("source_errors")
        elif isinstance(raw_data, list):
            candidates = raw_data
            query = args.query
            sources_queried = None
            source_errors = None
        else:
            raise ValueError("candidates JSON must be a list or search report object.")
        manifest = download_candidates(
            candidates,
            args.db,
            args.staging_dir,
            query=query,
            sources_queried=sources_queried,
            source_errors=source_errors,
            max_attempts=args.max_attempts,
            max_bytes=args.max_bytes,
            timeout=args.timeout,
            do_ingest=not args.no_ingest,
            store_abstracts=args.store_abstracts,
            store_metadata=args.store_metadata,
        )
    elif args.ids:
        manifest = download_selected(
            args.ids,
            args.db,
            args.staging_dir,
            query=args.query,
            max_attempts=args.max_attempts,
            max_bytes=args.max_bytes,
            timeout=args.timeout,
            do_ingest=not args.no_ingest,
            store_abstracts=args.store_abstracts,
            store_metadata=args.store_metadata,
            requeue=args.requeue,
        )
    else:
        manifest = _run_queue(
            args.db,
            args.staging_dir,
            query=args.query,
            max_attempts=args.max_attempts,
            max_bytes=args.max_bytes,
            timeout=args.timeout,
            do_ingest=not args.no_ingest,
            store_abstracts=args.store_abstracts,
            store_metadata=args.store_metadata,
        )
    if args.manifest:
        write_manifest(manifest, args.manifest)
    print(json.dumps(manifest["counts"], indent=2))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    st = queue_status(args.db)
    if args.json:
        print(json.dumps(st, indent=2, ensure_ascii=False))
        return 0
    print(f"Total tracked candidates: {st['total']}")
    for state, cnt in st["counts"].items():
        if cnt > 0:
            print(f"  {state}: {cnt}")
    for item in st["items"]:
        label = item["title"] or item["doi"] or item["candidate_id"]
        reason = f" ({item['status_reason']})" if item.get("status_reason") else ""
        print(f"- {item['candidate_id']} [{item['state']}] access={item['access_label']} | {label}{reason}")
    return 0


def _cmd_manifest(args: argparse.Namespace) -> int:
    sources = [s.strip() for s in args.sources.split(",") if s.strip()] if args.sources else None
    if args.run_id:
        with connect_bridge_db(args.db) as conn:
            row = conn.execute(
                "SELECT manifest_json FROM bridge_runs WHERE run_id = ?", (args.run_id,)
            ).fetchone()
        if row is not None:
            manifest = json.loads(row["manifest_json"])
        else:
            manifest = build_manifest(
                args.db, run_id=args.run_id, query=args.query, sources_queried=sources
            )
    else:
        manifest = build_manifest(args.db, query=args.query, sources_queried=sources)
    if args.out:
        write_manifest(manifest, args.out)
        print(f"Wrote manifest to {args.out}")
    else:
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="search_bridge.py",
        description="OA-first paper search, resumable download, verification, and pra.py ingest bridge.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", help="Search OA-first sources or resolve a single DOI.")
    p_search.add_argument("--query", default=None, help="Topic search query.")
    p_search.add_argument("--doi", default=None, help="Resolve a single DOI instead of topic search.")
    p_search.add_argument("--limit", type=int, default=10, help="Max results per source.")
    p_search.add_argument(
        "--sources",
        default=None,
        help="Comma-separated sources (default: openalex,semantic_scholar,crossref,arxiv).",
    )
    p_search.add_argument("--db", default=None, help="Optional SQLite DB to record discovered candidates.")
    p_search.add_argument("--out", default=None, help="Write JSON report to file instead of stdout.")
    p_search.add_argument("--manifest", default=None, help="Optional manifest JSON output path (requires --db).")
    p_search.set_defaults(func=_cmd_search)

    p_dl = sub.add_parser("download", help="Enqueue candidates and/or resume the download+verify+ingest queue.")
    p_dl.add_argument("--db", required=True, help="SQLite DB path.")
    p_dl.add_argument("--staging-dir", required=True, help="Directory for .part downloads and staged PDFs.")
    p_dl.add_argument("--candidates-json", default=None, help="Path to JSON output from 'search'.")
    p_dl.add_argument("--ids", nargs="*", default=None, help="Specific candidate IDs, DOIs, or arXiv IDs to run.")
    p_dl.add_argument("--query", default=None, help="Query label for manifest provenance.")
    p_dl.add_argument("--manifest", default=None, help="Write run provenance manifest JSON here.")
    p_dl.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS)
    p_dl.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_PDF_BYTES)
    p_dl.add_argument("--timeout", type=float, default=DEFAULT_DOWNLOAD_TIMEOUT)
    p_dl.add_argument("--no-ingest", action="store_true", help="Verify only; do not hand off to pra.py ingest.")
    p_dl.add_argument("--store-abstracts", action="store_true", help="Store abstract-only records in pra.py labelled 'abstract'.")
    p_dl.add_argument("--store-metadata", action="store_true", help="Store metadata-only/paywalled records labelled 'metadata'.")
    p_dl.add_argument("--requeue", action="store_true", help="Explicitly requeue selected IDs even if terminal.")
    p_dl.set_defaults(func=_cmd_download)

    p_st = sub.add_parser("status", help="Show download queue counts and candidate statuses.")
    p_st.add_argument("--db", required=True, help="SQLite DB path.")
    p_st.add_argument("--json", action="store_true", help="Output JSON.")
    p_st.set_defaults(func=_cmd_status)

    p_mf = sub.add_parser("manifest", help="Emit a provenance manifest JSON from the bridge DB.")
    p_mf.add_argument("--db", required=True, help="SQLite DB path.")
    p_mf.add_argument("--run-id", default=None, help="Specific run_id (optional).")
    p_mf.add_argument("--query", default=None, help="Query label override.")
    p_mf.add_argument("--sources", default=None, help="Comma-separated sources override.")
    p_mf.add_argument("--out", default=None, help="Output file path (else stdout).")
    p_mf.set_defaults(func=_cmd_manifest)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, LookupError, ValueError, PermissionError, RuntimeError, sqlite3.Error) as exc:
        print(f"Error: {redact_secrets(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
