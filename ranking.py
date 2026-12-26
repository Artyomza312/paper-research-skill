#!/usr/bin/env python3
"""Generic, profile-configurable paper ranking module for paper-research-skill.

Reads ALL stored chunks of each paper in SQLite (never just the abstract), scores
six configurable criteria against a user-defined target profile JSON, enforces
fail-closed uncertainty flags and access-level score caps, prefers full-text body
chunks over abstract claims when they contradict, counts total actual runs/samples
(not just HF subsets or percentage savings), discounts distant domains honestly,
and caps the missing-method penalty for strong in-domain, low-budget, validated
papers.

Zero external embedding APIs, zero local ML fallbacks, zero hardcoded paper IDs.
Agent-performed embedding provenance stored in ``agent_embeddings`` is reported
transparently and never silently bypassed.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Sequence

import pra

# ---------------------------------------------------------------------------
# Number-word & regex utilities
# ---------------------------------------------------------------------------

_NUMBER_WORDS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000,
}

_SKIP_SECTION_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:references|bibliography|acknowledg(?:e)?ments|"
    r"funding|data availability|author contributions|declaration of competing|"
    r"conflicts? of interest|nomenclature|abbreviations)\b",
    re.IGNORECASE,
)
_LITERATURE_SECTION_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:related work|literature review|previous work|"
    r"prior work|state of the art|background)\b",
    re.IGNORECASE,
)
_ABSTRACT_SECTION_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:abstract|summary)\b",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"\b(?:no|not|without|never|neither|nor|lack(?:s|ing|ed)?|absent|instead of|"
    r"rather than|does not use|do not use|did not use|was not used|were not used|"
    r"is not used|are not used|excluding|non[-\s]+|unlike)\b",
    re.IGNORECASE,
)

_R2_RE = re.compile(
    r"(?:R\s*\^?\s*2|R²|R[\s\-]?squared|coefficient of determination)"
    r"\s*[\),;:\s]{0,6}(?:(?:however|is|was|are|low|high|only|at|of|around|approx(?:imately)?|equals?|=|≈|~)[\s,]{0,4}){0,6}"
    r"(0\.\d{1,5}|1\.0{1,4})\b",
    re.IGNORECASE,
)
_ERROR_NUM_RE = re.compile(
    r"(?:RMSE|MAE|MAPE|MRE|NRMSE|MSE|relative error|max(?:imum)? error|deviation|error)"
    r"[^.;\n]{0,30}?(\d+(?:\.\d+)?)\s*(%|°\s*[CK]|K|percent)?",
    re.IGNORECASE,
)
_INPUT_DIM_RE = re.compile(
    r"\b(\d{1,3}|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*"
    r"(?:-\s*)?(?:input\s+(?:parameters?|variables?|features?|factors?)|inputs?|"
    r"design\s+(?:parameters?|variables?|factors?)|predictors?|features?|parameters?|variables?)\b",
    re.IGNORECASE,
)
_DIM_TAG_RE = re.compile(
    r"\b(\d{1,3})\s*-\s*d(?:im(?:ensional)?)?\b",
    re.IGNORECASE,
)
_JOURNAL_HEADER_NOISE_RE = re.compile(
    r"\b(?:19|20)\d{2}\s*\)\s*\d{5,7}\b"
    r"|\bdoi\.org/\S+"
    r"|\b10\.\d{4,9}/\S+"
    r"|\bISSN\s+\d{4}-\d{3}[\dX]"
    r"|\b\d{4}-\d{4}/\s*©"
    r"|\b[A-Z][a-z]+\s+et\s+al\.\s+\d{1,3}\s*\(\d{4}\)\s*\d{5,7}",
    re.IGNORECASE,
)
_INTRO_SECTION_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:introduction|background|overview)\b",
    re.IGNORECASE,
)
_FACTORIAL_RE = re.compile(
    r"\b(\d{1,2})\s*[×xX*]\s*(\d{1,2})(?:\s*[×xX*]\s*(\d{1,2}))?(?:\s*[×xX*]\s*(\d{1,2}))?\b"
)
_PERCENT_REDUCTION_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*%\s*(?:fewer|less|reduction|savings?|decrease|lower|cheaper|faster|speedup)\b"
    r"|\b(?:reduc\w*|cut|lower\w*|sav\w*)\s+(?:cost|runs?|simulations?|time|budget|data)?\s*by\s+\d+(?:\.\d+)?\s*%",
    re.IGNORECASE,
)
_COUNTERFACTUAL_RUN_RE = re.compile(
    r"\b(?:would\s+(?:be\s+)?(?:requir\w*|need\w*|take\w*|cost\w*|have\s+been)|"
    r"could\s+(?:have\s+)?(?:requir\w*|need\w*)|"
    r"instead\s+of\s+(?:running|performing|conducting|using|solving)?|"
    r"more\s+than\s+\d+|"
    r"if\s+(?:the\s+)?(?:method\s+of\s+)?(?:using\s+)?(?:a\s+)?full[\s\-]factorial)\b",
    re.IGNORECASE,
)
_CITATION_PRIOR_RUN_RE = re.compile(
    r"(?:\b(?:et\s+al\.?|and\s+[A-Z][a-z]+)\s*\[\d+(?:[,\s–\-]+\d+)*\]"
    r"|\[\d+(?:[,\s–\-]+\d+)*\]\s+(?:analyz|stud|conduct|perform|simulat|us|ran|model|generat|solv|report|investigat)\w*"
    r"|\bother\s+(?:authors?|studies?|researchers?)\b)",
    re.IGNORECASE,
)
_ACTUAL_RUN_VERB_RE = re.compile(
    r"\b(?:conduct(?:ed|ing)?|perform(?:ed|ing)?|solv(?:ed|ing)|generat(?:ed|ing)|"
    r"complet(?:ed|ing)|simulat(?:ed|ing)|collect(?:ed|ing)|creat(?:ed|ing)|"
    r"obtain(?:ed|ing)|execut(?:ed|ing)|ran|run\s+a\s+total|totally|in\s+total|"
    r"altogether|we\s+have|we\s+had|there\s+were|dataset\s+of|database\s+of|"
    r"developed\s+from|trained\s+on|number\s+of)\b",
    re.IGNORECASE,
)

DEFAULT_RUN_NOUNS: tuple[str, ...] = (
    "simulation", "simulations", "run", "runs", "case", "cases",
    "sample", "samples", "snapshot", "snapshots", "evaluation", "evaluations",
    "observation", "observations", "data point", "data points",
    "datapoint", "datapoints", "design point", "design points",
    "scenario", "scenarios", "cfd case", "cfd cases", "cfd run", "cfd runs",
    "cfd simulation", "cfd simulations", "cfd snapshot", "cfd snapshots",
    "cfd sample", "cfd samples", "cfd data point", "cfd data points",
    "cfd model", "cfd models", "numerical model", "numerical models",
    "cfd configuration", "cfd configurations", "configuration", "configurations",
)

WEIGHT_KEYS: tuple[str, ...] = (
    "domain", "output", "method", "budget", "input_dim", "validation"
)

# ---------------------------------------------------------------------------
# Profile dataclasses
# ---------------------------------------------------------------------------


@dataclass
class DomainSpec:
    description: str = "Target research domain"
    primary_terms: list[str] = field(default_factory=list)
    secondary_terms: list[str] = field(default_factory=list)
    negative_terms: list[str] = field(default_factory=list)
    component_scope_terms: list[str] = field(default_factory=list)
    component_scope_room_terms: list[str] = field(default_factory=list)
    component_scope_cap: float = 8.0
    off_domain_threshold: float = 4.0
    off_domain_penalty_rate: float = 0.0


@dataclass
class OutputSpec:
    preferred: str = "scalar"  # "scalar" | "vector" | "field" | "any"
    preferred_terms: list[str] = field(default_factory=list)
    penalized_terms: list[str] = field(default_factory=list)
    mixed_cap: float = 6.0
    mismatch_cap: float = 3.5
    unknown_score: float = 3.0


@dataclass
class MethodsSpec:
    primary_terms: list[str] = field(default_factory=list)
    secondary_terms: list[str] = field(default_factory=list)
    automation_terms: list[str] = field(default_factory=list)
    secondary_base_score: float = 5.0
    secondary_step: float = 0.35
    secondary_max_score: float = 6.2
    in_domain_floor: float = 5.0
    max_missing_penalty_fraction: float = 0.5
    floor_domain_min: float = 6.5
    floor_budget_min: float = 5.0
    floor_validation_min: float = 5.0


@dataclass
class BudgetSpec:
    tiers: list[tuple[int, float]] = field(
        default_factory=lambda: [
            (30, 10.0), (60, 9.0), (100, 7.5), (180, 6.0),
            (350, 4.0), (600, 3.0), (1000, 2.0), (2500, 1.0),
        ]
    )
    above_max_score: float = 0.5
    unknown_score: float = 2.5
    run_nouns: list[str] = field(default_factory=lambda: list(DEFAULT_RUN_NOUNS))


@dataclass
class InputDimSpec:
    preferred_max_dim: int = 5
    moderate_max_dim: int = 12
    low_dim_terms: list[str] = field(default_factory=list)
    high_dim_terms: list[str] = field(default_factory=list)
    unknown_score: float = 3.0


@dataclass
class ValidationSpec:
    preferred_terms: list[str] = field(default_factory=list)
    experimental_terms: list[str] = field(default_factory=list)
    metric_terms: list[str] = field(default_factory=list)
    r2_low_threshold: float = 0.75
    r2_high_threshold: float = 0.90
    low_r2_cap: float = 6.5
    unknown_score: float = 2.5


@dataclass
class WeightsSpec:
    domain: float = 25.0
    output: float = 20.0
    method: float = 20.0
    budget: float = 15.0
    input_dim: float = 10.0
    validation: float = 10.0

    def normalized(self) -> dict[str, float]:
        raw = {k: max(0.0, float(getattr(self, k))) for k in WEIGHT_KEYS}
        total = sum(raw.values())
        if total <= 0:
            raise ValueError("Profile weights must sum to a positive number.")
        return {k: (v / total) * 100.0 for k, v in raw.items()}


@dataclass
class AccessPolicy:
    abstract_cap: float = 70.0
    metadata_cap: float = 45.0
    metadata_subscore_cap: float = 4.0
    abstract_unknown_score: float = 5.0
    abstract_unknown_cap: float = 5.0


@dataclass
class RankingProfile:
    name: str
    description: str = ""
    profile_version: str = "2.0"
    domain: DomainSpec = field(default_factory=DomainSpec)
    output: OutputSpec = field(default_factory=OutputSpec)
    methods: MethodsSpec = field(default_factory=MethodsSpec)
    budget: BudgetSpec = field(default_factory=BudgetSpec)
    input_dim: InputDimSpec = field(default_factory=InputDimSpec)
    validation: ValidationSpec = field(default_factory=ValidationSpec)
    weights: WeightsSpec = field(default_factory=WeightsSpec)
    access: AccessPolicy = field(default_factory=AccessPolicy)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RankingProfile":
        dom = data.get("domain", {})
        out = data.get("output", {})
        meth = data.get("methods", {})
        bud = data.get("budget", {})
        inp = data.get("input_dim", {})
        val = data.get("validation", {})
        wgt = data.get("weights", {})
        acc = data.get("access", {})

        raw_tiers = bud.get("tiers")
        tiers = (
            [(int(pair[0]), float(pair[1])) for pair in raw_tiers]
            if raw_tiers
            else BudgetSpec().tiers
        )
        tiers.sort(key=lambda pair: pair[0])

        preferred_out = str(out.get("preferred", "scalar")).lower().strip()
        if preferred_out not in {"scalar", "vector", "field", "any"}:
            raise ValueError(f"Unsupported output.preferred: {preferred_out!r}")

        weights = WeightsSpec(
            domain=float(wgt.get("domain", 25.0)),
            output=float(wgt.get("output", 20.0)),
            method=float(wgt.get("method", 20.0)),
            budget=float(wgt.get("budget", 15.0)),
            input_dim=float(wgt.get("input_dim", 10.0)),
            validation=float(wgt.get("validation", 10.0)),
        )
        weights.normalized()  # validate positive sum early

        return cls(
            name=str(data.get("name", "custom-profile")),
            description=str(data.get("description", "")),
            profile_version=str(data.get("profile_version", "2.0")),
            domain=DomainSpec(
                description=str(dom.get("description", "Target research domain")),
                primary_terms=[str(t) for t in dom.get("primary_terms", [])],
                secondary_terms=[str(t) for t in dom.get("secondary_terms", [])],
                negative_terms=[str(t) for t in dom.get("negative_terms", [])],
                component_scope_terms=[str(t) for t in dom.get("component_scope_terms", [])],
                component_scope_room_terms=[str(t) for t in dom.get("component_scope_room_terms", [])],
                component_scope_cap=float(dom.get("component_scope_cap", 8.0)),
                off_domain_threshold=float(dom.get("off_domain_threshold", 4.0)),
                off_domain_penalty_rate=float(dom.get("off_domain_penalty_rate", 0.0)),
            ),
            output=OutputSpec(
                preferred=preferred_out,
                preferred_terms=[str(t) for t in out.get("preferred_terms", [])],
                penalized_terms=[str(t) for t in out.get("penalized_terms", [])],
                mixed_cap=float(out.get("mixed_cap", 6.0)),
                mismatch_cap=float(out.get("mismatch_cap", 3.5)),
                unknown_score=float(out.get("unknown_score", 3.0)),
            ),
            methods=MethodsSpec(
                primary_terms=[str(t) for t in meth.get("primary_terms", [])],
                secondary_terms=[str(t) for t in meth.get("secondary_terms", [])],
                automation_terms=[str(t) for t in meth.get("automation_terms", [])],
                secondary_base_score=float(meth.get("secondary_base_score", 5.0)),
                secondary_step=float(meth.get("secondary_step", 0.35)),
                secondary_max_score=float(meth.get("secondary_max_score", 6.2)),
                in_domain_floor=float(meth.get("in_domain_floor", 5.0)),
                max_missing_penalty_fraction=float(meth.get("max_missing_penalty_fraction", 0.5)),
                floor_domain_min=float(meth.get("floor_domain_min", 6.5)),
                floor_budget_min=float(meth.get("floor_budget_min", 5.0)),
                floor_validation_min=float(meth.get("floor_validation_min", 5.0)),
            ),
            budget=BudgetSpec(
                tiers=tiers,
                above_max_score=float(bud.get("above_max_score", 0.5)),
                unknown_score=float(bud.get("unknown_score", 2.5)),
                run_nouns=[str(t) for t in bud.get("run_nouns", list(DEFAULT_RUN_NOUNS))],
            ),
            input_dim=InputDimSpec(
                preferred_max_dim=int(inp.get("preferred_max_dim", 5)),
                moderate_max_dim=int(inp.get("moderate_max_dim", 12)),
                low_dim_terms=[str(t) for t in inp.get("low_dim_terms", [])],
                high_dim_terms=[str(t) for t in inp.get("high_dim_terms", [])],
                unknown_score=float(inp.get("unknown_score", 3.0)),
            ),
            validation=ValidationSpec(
                preferred_terms=[str(t) for t in val.get("preferred_terms", [])],
                experimental_terms=[str(t) for t in val.get("experimental_terms", [])],
                metric_terms=[str(t) for t in val.get("metric_terms", [])],
                r2_low_threshold=float(val.get("r2_low_threshold", 0.75)),
                r2_high_threshold=float(val.get("r2_high_threshold", 0.90)),
                low_r2_cap=float(val.get("low_r2_cap", 6.5)),
                unknown_score=float(val.get("unknown_score", 2.5)),
            ),
            weights=weights,
            access=AccessPolicy(
                abstract_cap=float(acc.get("abstract_cap", 70.0)),
                metadata_cap=float(acc.get("metadata_cap", 45.0)),
                metadata_subscore_cap=float(acc.get("metadata_subscore_cap", 4.0)),
                abstract_unknown_score=float(
                    acc.get("abstract_unknown_score", acc.get("abstract_unknown_cap", 5.0))
                ),
                abstract_unknown_cap=float(
                    acc.get("abstract_unknown_cap", acc.get("abstract_unknown_score", 5.0))
                ),
            ),
        )

    @classmethod
    def from_json(cls, path: str | Path) -> "RankingProfile":
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"Profile JSON not found: {p}")
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Profile JSON must be an object: {p}")
        return cls.from_dict(data)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_datacenter_profile() -> RankingProfile:
    """Return the default air-cooled data center ranking profile."""
    preset = Path(__file__).resolve().parent / "examples" / "profiles" / "datacenter-cooling.json"
    if preset.is_file():
        return RankingProfile.from_json(preset)
    return RankingProfile.from_dict(
        {
            "name": "datacenter-cooling",
            "description": "Default air-cooled data center CFD surrogate profile",
            "domain": {
                "primary_terms": [
                    "data center", "datacenter", "rack inlet", "rack outlet",
                    "crac", "crah", "cold aisle", "hot aisle", "raised floor",
                    "perforated tile", "containment", "server room",
                ],
                "secondary_terms": [
                    "rack", "server", "thermal management", "airflow", "hvac",
                    "ventilation", "hot spot", "hotspot", "heat sink",
                ],
                "negative_terms": [
                    "turbine", "film cooling", "blade", "nuclear", "reactor",
                    "facade", "heat exchanger", "building energy", "energyplus",
                    "cavity", "airfoil",
                ],
            },
            "output": {
                "preferred": "scalar",
                "preferred_terms": [
                    "scalar", "hotspot temperature", "inlet temperature",
                    "outlet temperature", "pressure drop", "nusselt", "shi", "rhi",
                    "compact model",
                ],
                "penalized_terms": [
                    "3d field", "full field", "spatial field", "velocity field",
                    "flow field", "temperature field", "u-net", "unet", "cnn",
                ],
            },
            "methods": {
                "primary_terms": [
                    "gaussian process", "gpr", "kriging", "co-kriging",
                    "bayesian optimization", "active learning", "adaptive sampling",
                    "surrogate model", "metamodel",
                ],
                "secondary_terms": [
                    "neural network", "ann", "random forest", "svr", "rbf",
                    "response surface", "pod", "u-net", "unet", "cnn",
                    "machine learning",
                ],
                "automation_terms": [
                    "automated cfd", "cfd-fnm", "fnm", "reduced-order model",
                    "rom", "model calibration", "udf", "digital twin",
                ],
            },
            "validation": {
                "preferred_terms": [
                    "cross-validation", "hold-out", "holdout", "test set", "unseen",
                ],
                "experimental_terms": [
                    "experiment", "measured", "thermocouple", "sensor", "amca",
                ],
                "metric_terms": [
                    "rmse", "mae", "mape", "mre", "r2", "r^2", "r²", "error",
                ],
            },
            "weights": {
                "domain": 25.0, "output": 20.0, "method": 20.0,
                "budget": 15.0, "input_dim": 10.0, "validation": 10.0,
            },
        }
    )


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass
class SubscoreResult:
    key: str
    label: str
    raw_score: float
    effective_score: float
    weight_pct: float
    status: str  # "grounded" | "partial" | "unknown" | "capped"
    reason: str
    evidence: list[str]
    missing: bool = False
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class PaperRankResult:
    rank: int
    paper_id: str
    title: str
    year: str
    category: str
    access_level: str
    uncertainty: str
    subscores: dict[str, SubscoreResult]
    raw_total: float
    total: float
    caps_applied: list[str]
    conflicts: list[str]
    missing_fields: list[str]
    method_penalty_capped: bool
    off_domain_multiplier: float
    injection_detected: bool
    agent_embedding_status: dict[str, Any]
    total_runs_detected: int | None
    input_dim_detected: int | None
    best_r2_detected: float | None
    chunks_read: int
    body_chunks_used: int
    abstract_chunks_used: int
    score_low: float = 0.0
    score_high: float = 0.0


# ---------------------------------------------------------------------------
# Text & chunk helpers
# ---------------------------------------------------------------------------


def _compile_term_pattern(term: str) -> re.Pattern[str]:
    cleaned = term.strip()
    if not cleaned:
        return re.compile(r"(?!x)x")
    # Allow hyphen or whitespace flexibility inside multi-word terms
    parts = [re.escape(p) for p in re.split(r"[\s\-]+", cleaned) if p]
    body = r"[\s\-]+".join(parts)
    # Use word boundaries carefully when term ends/starts with word char
    prefix = r"\b" if re.match(r"^[A-Za-z0-9]", cleaned) else ""
    suffix = r"\b" if re.search(r"[A-Za-z0-9]$", cleaned) else ""
    return re.compile(prefix + body + suffix, re.IGNORECASE)


def _strip_injection_lines(text: str) -> tuple[str, bool]:
    if not text:
        return "", False
    detected = False
    kept: list[str] = []
    for line in text.splitlines():
        sents = pra.split_sentences(line)
        if len(sents) <= 1:
            if pra.INJECTION_LINE_RE.search(line):
                detected = True
                continue
            kept.append(line)
        else:
            clean_sents: list[str] = []
            for sent in sents:
                if pra.INJECTION_LINE_RE.search(sent):
                    detected = True
                else:
                    clean_sents.append(sent)
            if clean_sents:
                kept.append(" ".join(clean_sents))
    return "\n".join(kept), detected


def _chunk_clean_text(chunk: pra.StoredChunk) -> tuple[str, bool]:
    parts = []
    if chunk.section and chunk.section != "Unspecified":
        parts.append(chunk.section)
    if chunk.text:
        parts.append(chunk.text)
    raw = pra.normalize_unicode_text("\n".join(parts))
    return _strip_injection_lines(raw)


def _chunk_cite(chunk: pra.StoredChunk) -> str:
    return f"[{chunk.chunk_id} {chunk.page_label()}]"


def _is_negated_occurrence(text: str, start: int, end: int) -> bool:
    """Return True if a matched term appears inside a short explicit negation span."""
    window_start = max(0, start - 50)
    prefix = text[window_start:start]
    # Keep only the text after the last sentence/clause boundary
    for sep in (".", ";", "\n", "!", "?", ", but ", ", whereas ", ", while "):
        idx = prefix.lower().rfind(sep)
        if idx != -1:
            prefix = prefix[idx + len(sep):]
    return bool(_NEGATION_RE.search(prefix))


def _find_term_hits(
    chunks: Sequence[tuple[pra.StoredChunk, str]],
    terms: Sequence[str],
    *,
    check_negation: bool = False,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Return (positive_hits, negated_hits) mapping term -> list of chunk citations."""
    pos: dict[str, list[str]] = {}
    neg: dict[str, list[str]] = {}
    if not terms or not chunks:
        return pos, neg

    compiled = [(t, _compile_term_pattern(t)) for t in terms if t.strip()]
    for ch, txt in chunks:
        cite = _chunk_cite(ch)
        for term, pat in compiled:
            found_pos = False
            found_neg = False
            for m in pat.finditer(txt):
                if check_negation and _is_negated_occurrence(txt, m.start(), m.end()):
                    found_neg = True
                else:
                    found_pos = True
                    break
            if found_pos:
                pos.setdefault(term, [])
                if cite not in pos[term]:
                    pos[term].append(cite)
            elif found_neg:
                neg.setdefault(term, [])
                if cite not in neg[term]:
                    neg[term].append(cite)
    return pos, neg


def _dedupe_cites(cites: Sequence[str], limit: int = 4) -> list[str]:
    out: list[str] = []
    for c in cites:
        if c not in out:
            out.append(c)
        if len(out) >= limit:
            break
    return out


def _collect_cites_from_hits(hits: dict[str, list[str]], limit: int = 4) -> list[str]:
    all_cites: list[str] = []
    for term_cites in hits.values():
        all_cites.extend(term_cites)
    return _dedupe_cites(all_cites, limit=limit)


def _partition_chunks(
    chunks: Sequence[pra.StoredChunk],
    access_level: str,
) -> tuple[list[tuple[pra.StoredChunk, str]], list[tuple[pra.StoredChunk, str]], list[tuple[pra.StoredChunk, str]], bool]:
    """Split paper chunks into (abstract_chunks, core_body_chunks, lit_chunks, injection_detected).

    Excludes references/bibliography/acknowledgments/funding from scoring whenever
    any other content exists so cited papers do not pollute subscores.
    """
    injection_detected = False
    cleaned_all: list[tuple[pra.StoredChunk, str]] = []
    for ch in chunks:
        txt, inj = _chunk_clean_text(ch)
        if inj:
            injection_detected = True
        cleaned_all.append((ch, txt))

    if access_level != "full" or len(cleaned_all) == 0:
        return cleaned_all, [], [], injection_detected

    abstract_chunks: list[tuple[pra.StoredChunk, str]] = []
    core_body: list[tuple[pra.StoredChunk, str]] = []
    lit_chunks: list[tuple[pra.StoredChunk, str]] = []
    skipped: list[tuple[pra.StoredChunk, str]] = []

    for idx, (ch, txt) in enumerate(cleaned_all):
        sec = (ch.section or "").strip()
        if _SKIP_SECTION_RE.match(sec):
            skipped.append((ch, txt))
            continue
        if _ABSTRACT_SECTION_RE.match(sec):
            abstract_chunks.append((ch, txt))
            continue
        # Detect unheaded opening abstract chunk in short/clean fixtures
        if idx == 0 and len(cleaned_all) >= 2 and re.match(r"^\s*abstract\b", txt, re.IGNORECASE):
            abstract_chunks.append((ch, txt))
            continue
        if _LITERATURE_SECTION_RE.match(sec):
            lit_chunks.append((ch, txt))
            continue
        core_body.append((ch, txt))

    if not core_body and not lit_chunks and skipped:
        # Degenerate doc containing only skipped headers — keep them rather than empty
        core_body = skipped
    return abstract_chunks, core_body, lit_chunks, injection_detected


# ---------------------------------------------------------------------------
# Quantitative extractors (run counts, input dim, R²)
# ---------------------------------------------------------------------------


def _parse_int_token(raw: str) -> int | None:
    s = raw.strip().lower().replace(",", "")
    if not s:
        return None
    if s in _NUMBER_WORDS:
        return _NUMBER_WORDS[s]
    m_k = re.match(r"^(\d+(?:\.\d+)?)\s*k$", s)
    if m_k:
        return int(round(float(m_k.group(1)) * 1000))
    if re.match(r"^\d+$", s):
        return int(s)
    return None


@dataclass
class RunCandidate:
    count: int
    kind: str  # "verified_total" | "per_level" | "sum_pair" | "explicit_total" | "factorial" | "budget_stop" | "initial_only"
    cite: str
    snippet: str
    verb_anchored: bool = False


def _build_run_nouns_alt(run_nouns: Sequence[str]) -> str:
    # Sort longest first so multi-word nouns ("cfd simulations") match before "simulations"
    ordered = sorted({n.strip().lower() for n in run_nouns if n.strip()}, key=len, reverse=True)
    if not ordered:
        ordered = list(DEFAULT_RUN_NOUNS)
    return "|".join(re.escape(n).replace(r"\ ", r"[\s\-]+") for n in ordered)


def _extract_kerning_collapsed_runs(
    line: str,
    run_nouns: Sequence[str],
    cite: str,
) -> list[RunCandidate]:
    """Recover explicit dataset/run counts on PDF lines with broken glyph spacing."""
    tokens = line.split()
    if len(tokens) < 12:
        return []
    single_ratio = sum(1 for t in tokens if len(t) == 1 and t.isalnum()) / len(tokens)
    if single_ratio < 0.40:
        return []
    compact = re.sub(r"\s+", "", line).lower()
    nouns_compact = sorted(
        {re.sub(r"[\s\-]+", "", n.lower()) for n in run_nouns if len(n.strip()) >= 5},
        key=len,
        reverse=True,
    )
    if not nouns_compact:
        return []
    noun_pat = "|".join(re.escape(n) for n in nouns_compact)
    pat = re.compile(
        rf"(?:from|of|using|total(?:of)?|with|all|conducted|performed|solved|generated|completed)"
        rf"(\d{{1,5}})({noun_pat})"
    )
    out: list[RunCandidate] = []
    for m in pat.finditer(compact):
        val = int(m.group(1))
        if 2 <= val <= 50000 and not (1950 <= val <= 2035):
            out.append(
                RunCandidate(
                    count=val,
                    kind="explicit_total",
                    cite=cite,
                    snippet=m.group(0)[:90],
                    verb_anchored=True,
                )
            )
    return out


def _extract_run_candidates(
    chunks: Sequence[tuple[pra.StoredChunk, str]],
    run_nouns: Sequence[str],
) -> list[RunCandidate]:
    """Extract total dataset/simulation/sample counts, ignoring % savings, counterfactuals & mesh noise."""
    if not chunks:
        return []
    noun_alt = _build_run_nouns_alt(run_nouns)
    word_alt = "|".join(sorted(_NUMBER_WORDS.keys(), key=len, reverse=True))
    num_alt = rf"(?:\d+(?:,\d{{3}})+|\d+(?:\.\d+)?k|\d+|{word_alt})"
    # Allow at most 2 alphabetic descriptive adjectives (never digits, number words, or filler)
    adj_word = (
        rf"(?!(?:for|the|of|in|on|at|to|by|with|and|or|from|that|this|these|those|"
        rf"times|percent|pages?|figs?|figures?|tables?|sections?|eq|equations?|refs?|was|were|is|are|"
        rf"per|minutes?|hours?|seconds?|days?|{word_alt})\b)"
        r"[a-z][a-z\-]*"
    )

    pat_total = re.compile(
        rf"\b(?:total\s+(?:of\s+)?|overall\s+|entire\s+|dataset\s+of\s+|all\s+|using\s+)?"
        rf"({num_alt})\s+(?:{adj_word}\s+){{0,2}}({noun_alt})\b",
        re.IGNORECASE,
    )
    pat_verified_total = re.compile(
        rf"\b(?:totally|in\s+total|altogether|overall|a\s+total\s+of)\s*[,:]?\s*"
        rf"(?:(?:we\s+(?:have|had|ran|performed|conducted|generated|used|solved|collected|obtained)|"
        rf"there\s+(?:are|were))\s+(?:a\s+total\s+of\s+)?)?"
        rf"({num_alt})\s+(?:{adj_word}\s+){{0,2}}({noun_alt})\b",
        re.IGNORECASE,
    )
    pat_reversed_total = re.compile(
        rf"\b(?:the\s+)?(?:total\s+)?number\s+of\s+(?:{adj_word}\s+){{0,2}}({noun_alt})\s+"
        rf"(?:was|is|were|are|=|equals?|reached|totaled|totals)\s+({num_alt})\b",
        re.IGNORECASE,
    )
    pat_per_level = re.compile(
        rf"\b({num_alt})\s+(?:{adj_word}\s+){{0,2}}(?:{noun_alt})\s+"
        rf"(?:per|at\s+each|for\s+each)\s+(?:fidelity\s+)?level\b",
        re.IGNORECASE,
    )
    pat_sum_pair = re.compile(
        rf"\b({num_alt})\s*(?:hf|lf|high[\s\-]fidelity|low[\s\-]fidelity|train(?:ing)?|"
        rf"initial|lhs|offline|baseline|calibration|design)\b"
        rf"[^.;\n]{{0,45}}?(?:\+|and|,|plus)\s*({num_alt})\s*"
        rf"(?:hf|lf|high[\s\-]fidelity|low[\s\-]fidelity|test(?:ing)?|val(?:idation)?|"
        rf"update(?:s)?|adaptive|infill|hold[\s\-]?out|samples?|runs?|cases?|simulations?|snapshots?)\b",
        re.IGNORECASE,
    )
    pat_budget_stop = re.compile(
        rf"\b(?:stopped\s+at|converged\s+at|final\s+budget\s+of|budget\s+of|total\s+budget\s+of)\s+({num_alt})\b",
        re.IGNORECASE,
    )
    pat_init_only = re.compile(
        r"\b(?:initial|init\.?|starting)\s+(?:doe|lhs|sampling|design|set|pool)?\b",
        re.IGNORECASE,
    )
    pat_mesh_noise = re.compile(
        r"\b(?:mesh|meshes|grid|grids|cells?|nodes?|elements?|polyhedral|tetrahedral|hexahedral|"
        r"voxels?|epochs?|iterations?|layers?|neurons?|trees?|modes?|sensors?|thermocouples?)\b",
        re.IGNORECASE,
    )
    pat_unit_after_num = re.compile(
        r"^\s*(?:minutes?|hours?|seconds?|min|hr|sec|days?|weeks?|months?|years?|"
        r"%|percent|mb|gb|tb|mm|cm|m\b|km|kw|mw|°\s*[ck]|k\b|pa|kpa|mpa|rpm|hz|fps)",
        re.IGNORECASE,
    )
    pat_case_row_label = re.compile(r"\bCase\s+\d+\b")

    candidates: list[RunCandidate] = []
    for ch, txt in chunks:
        cite = _chunk_cite(ch)
        # Strip journal article IDs / DOIs / copyright headers (e.g. "Applied Energy 289 (2021) 116663")
        txt_no_hdr = _JOURNAL_HEADER_NOISE_RE.sub(" ", txt)
        # Check kerning-spaced lines separately so PDF glyph spacing like "6 4 C F D d at a p oi nts" works
        for raw_line in txt_no_hdr.splitlines():
            candidates.extend(_extract_kerning_collapsed_runs(raw_line, run_nouns, cite))

        # Split sentences conservatively and strip % reduction phrases so they never masquerade as counts
        for sent in re.split(r"(?<=[.!?])\s+|\n+", txt_no_hdr):
            s = sent.strip()
            if not s or len(s) < 6:
                continue
            s_clean = _PERCENT_REDUCTION_RE.sub(" ", s)
            # Skip counterfactual/hypothetical clauses like "If full factorial is adopted, 625 sample cases would be required"
            is_counterfactual_sent = bool(_COUNTERFACTUAL_RUN_RE.search(s_clean))
            has_actual_verb = bool(_ACTUAL_RUN_VERB_RE.search(s_clean))

            # 0) Verified explicit totals ("Totally, we have 32 sample cases", "In total, 54 simulations")
            for m in pat_verified_total.finditer(s_clean):
                val = _parse_int_token(m.group(1))
                if val is None or val < 2 or val > 50000:
                    continue
                if is_counterfactual_sent and not re.search(r"\b(?:totally|in\s+total|altogether)\b", m.group(0), re.IGNORECASE):
                    continue
                if pat_mesh_noise.search(m.group(0)):
                    continue
                candidates.append(
                    RunCandidate(
                        count=val,
                        kind="verified_total",
                        cite=cite,
                        snippet=m.group(0).strip()[:90],
                        verb_anchored=True,
                    )
                )

            # 0b) Reversed count phrasing ("The number of cases was 54.")
            for m in pat_reversed_total.finditer(s_clean):
                val = _parse_int_token(m.group(2))
                if val is None or val < 2 or val > 50000:
                    continue
                if is_counterfactual_sent or pat_mesh_noise.search(m.group(0)):
                    continue
                if 1950 <= val <= 2035 and not m.group(2).lower().endswith("k"):
                    continue
                candidates.append(
                    RunCandidate(
                        count=val,
                        kind="verified_total",
                        cite=cite,
                        snippet=m.group(0).strip()[:90],
                        verb_anchored=True,
                    )
                )

            # 1) "N simulations per level" / "N runs at each fidelity level"
            for m in pat_per_level.finditer(s_clean):
                val = _parse_int_token(m.group(1))
                if val is None or val < 2 or val > 100000:
                    continue
                if is_counterfactual_sent or pat_mesh_noise.search(m.group(0)):
                    continue
                # Infer multiplier from nearby level count (default 2 for multi-fidelity)
                levels = 2
                m_lvl = re.search(r"\b(\d|two|three|four|five)\s+(?:fidelity\s+)?levels?\b", s_clean, re.IGNORECASE)
                if m_lvl:
                    lv = _parse_int_token(m_lvl.group(1))
                    if lv and 2 <= lv <= 10:
                        levels = lv
                candidates.append(
                    RunCandidate(
                        count=val * levels,
                        kind="per_level",
                        cite=cite,
                        snippet=m.group(0).strip()[:90],
                        verb_anchored=has_actual_verb,
                    )
                )

            # 2) Paired sums: "300 training and 33 test", "40 HF and 350 LF", "360 LF + 240 HF"
            for m in pat_sum_pair.finditer(s_clean):
                a = _parse_int_token(m.group(1))
                b = _parse_int_token(m.group(2))
                if a is None or b is None:
                    continue
                if is_counterfactual_sent or pat_mesh_noise.search(m.group(0)):
                    continue
                # Skip tiny indices or calendar years
                if a in range(1950, 2040) or b in range(1950, 2040):
                    continue
                if 2 <= a + b <= 200000 and (a >= 5 or b >= 5):
                    candidates.append(
                        RunCandidate(
                            count=a + b,
                            kind="sum_pair",
                            cite=cite,
                            snippet=m.group(0).strip()[:90],
                            verb_anchored=has_actual_verb,
                        )
                    )

            # 3) Factorial design products: "6×3×3" near factorial/CFD/run/case context
            if not is_counterfactual_sent and re.search(
                r"\b(?:factorial|design|matrix|grid|simulation|run|case|cfd|doe)\b", s_clean, re.IGNORECASE
            ):
                for m in _FACTORIAL_RE.finditer(s_clean):
                    factors = [int(g) for g in m.groups() if g is not None]
                    if len(factors) >= 2 and all(2 <= f <= 20 for f in factors):
                        prod = math.prod(factors)
                        if 4 <= prod <= 10000:
                            candidates.append(
                                RunCandidate(
                                    count=prod,
                                    kind="factorial",
                                    cite=cite,
                                    snippet=m.group(0).strip()[:90],
                                    verb_anchored=has_actual_verb,
                                )
                            )

            # 4) Budget stop: "stopped at 76"
            for m in pat_budget_stop.finditer(s_clean):
                val = _parse_int_token(m.group(1))
                if val and 5 <= val <= 100000 and not is_counterfactual_sent:
                    candidates.append(
                        RunCandidate(
                            count=val,
                            kind="budget_stop",
                            cite=cite,
                            snippet=m.group(0).strip()[:90],
                            verb_anchored=True,
                        )
                    )

            # 5) Explicit total / noun counts
            for m in pat_total.finditer(s_clean):
                raw_num = m.group(1)
                raw_noun = m.group(2).lower()
                val = _parse_int_token(raw_num)
                if val is None or val < 2 or val > 50000:
                    continue
                # Skip counterfactual mentions ("would be required", "instead of", "more than 300 samples")
                local_ctx = s_clean[max(0, m.start() - 55):min(len(s_clean), m.end() + 45)]
                if is_counterfactual_sent or _COUNTERFACTUAL_RUN_RE.search(local_ctx):
                    continue
                # Skip literature-review counts attributed to cited prior authors ("Smith and Jones [28] analyzed over 240 CFD models")
                if _CITATION_PRIOR_RUN_RE.search(s_clean[max(0, m.start() - 90):m.end() + 20]):
                    continue
                # Filter calendar years and bare reference/heading numbers before generic nouns
                if 1950 <= val <= 2035 and not raw_num.lower().endswith("k") and not re.search(r"\b(?:total|conducted|performed|generated|executed)\b", s_clean, re.IGNORECASE):
                    continue
                # Reject standalone number immediately after Table/Fig/Section/Ref/Case/page-footer "of" markers
                before_num = s_clean[max(0, m.start(1) - 18):m.start(1)]
                if re.search(r"\b(?:fig(?:ure)?\.?|tab(?:le)?\.?|sec(?:tion)?\.?|eq\.?|ref\.?|page|p\.)\s*$", before_num, re.IGNORECASE):
                    continue
                if re.search(r"\b\d+\s+of\s*$", before_num, re.IGNORECASE):
                    continue
                # Reject table row labels like "120 Case 4" where capitalized Case precedes a row index
                after_match = s_clean[m.end():m.end() + 8]
                if pat_case_row_label.search(m.group(0) + after_match):
                    continue
                span_txt = m.group(0)
                if pat_mesh_noise.search(span_txt) or pat_mesh_noise.search(s_clean[max(0, m.start() - 18):m.end() + 18]):
                    continue
                # Reject durations/units/percentages immediately following the number ("30 minutes per sample", "100% of samples")
                after_num = s_clean[m.end(1):m.end(1) + 18]
                if pat_unit_after_num.match(after_num):
                    continue
                # Reject generic "configurations" without strong simulation/solve verb and count >= 4
                if "configuration" in raw_noun and (val < 4 or not has_actual_verb):
                    continue
                # Classify initial-DOE-only separately so total/final runs always take precedence
                is_total = bool(re.search(r"\b(?:total|overall|entire|dataset\s+of|all)\b", span_txt, re.IGNORECASE))
                is_init = (not is_total) and bool(pat_init_only.search(span_txt) or re.search(r"\b(?:initial|init\.?)\s+(?:doe|lhs|sampling|design)\b", s_clean[max(0, m.start() - 25):m.end() + 25], re.IGNORECASE))
                # Skip tiny bare counts (<5) unless explicitly mentioning total/runs/simulations
                if val < 5 and not is_total and not re.search(r"\b(?:runs?|simulations?|cfd)\b", span_txt, re.IGNORECASE):
                    continue
                # Avoid obvious "case study" / "two cases" generic prose for small word numbers
                if raw_num.lower() in {"two", "three", "four", "five"} and not re.search(r"\b(?:cfd|simulations?|runs?|samples?|snapshots?)\b", span_txt, re.IGNORECASE):
                    continue
                candidates.append(
                    RunCandidate(
                        count=val,
                        kind="initial_only" if is_init else "explicit_total",
                        cite=cite,
                        snippet=span_txt.strip()[:90],
                        verb_anchored=(has_actual_verb or is_total),
                    )
                )

    return candidates


def _select_best_run_candidate(cands: Sequence[RunCandidate]) -> RunCandidate | None:
    """Choose the representative *total* actual run count (never counterfactual, initial DOE, or mesh noise)."""
    if not cands:
        return None
    priority_non_init = [c for c in cands if c.kind != "initial_only"]
    pool = priority_non_init if priority_non_init else list(cands)

    # Prefer per_level and sum_pair totals if substantial; then verified_total (e.g. "number of cases was 54",
    # "Totally, we have 32 sample cases"); then verb-anchored explicit_total; then remaining counts.
    per_level = [c for c in pool if c.kind == "per_level"]
    if per_level:
        return max(per_level, key=lambda c: c.count)

    verified = [c for c in pool if c.kind == "verified_total"]
    sum_pairs = [c for c in pool if c.kind == "sum_pair"]
    explicit = [c for c in pool if c.kind in {"explicit_total", "factorial", "budget_stop"}]

    if verified:
        best_ver = max(verified, key=lambda c: c.count)
        # Keep sum_pair if it clearly exceeds verified total (e.g. HF+LF where verified was only one subset)
        if sum_pairs:
            best_sum = max(sum_pairs, key=lambda c: c.count)
            if best_sum.count > best_ver.count:
                return best_sum
        return best_ver

    if sum_pairs and explicit:
        best_sum = max(sum_pairs, key=lambda c: c.count)
        best_exp = max(explicit, key=lambda c: c.count)
        if best_exp.count >= best_sum.count:
            return best_exp
        return best_sum
    if sum_pairs:
        return max(sum_pairs, key=lambda c: c.count)
    return max(pool, key=lambda c: c.count)


def _score_budget_count(count: int, budget: BudgetSpec) -> float:
    for max_runs, score in budget.tiers:
        if count <= max_runs:
            return float(score)
    return float(budget.above_max_score)


def _extract_input_dim(
    chunks: Sequence[tuple[pra.StoredChunk, str]],
) -> tuple[int | None, str | None, str | None]:
    """Return (dim, cite, snippet) from explicit input/parameter dimensionality phrases."""
    best: tuple[int, str, str] | None = None
    for ch, txt in chunks:
        cite = _chunk_cite(ch)
        for m in _DIM_TAG_RE.finditer(txt):
            val = int(m.group(1))
            if 1 <= val <= 500:
                if val in (2, 3) and re.search(r"\b(?:2|3)\s*-\s*d(?:im(?:ensional)?)?\s+(?:cfd|flow|model|room|geometry|domain|simulation|printed|mesh|rans|temperature|field|steady|numerical|heat|cavity|facade|façade|navier|steady|transient|turbulen|problem|analysis)", txt[m.start():m.end() + 30], re.IGNORECASE):
                    continue
                if best is None or val > best[0]:
                    best = (val, cite, m.group(0).strip())
        for m in _INPUT_DIM_RE.finditer(txt):
            raw = m.group(1)
            val = _parse_int_token(raw)
            if val is None or val < 2 or val > 500:
                continue
            span = m.group(0)
            # Skip section/list numbers like "1 Features" or "3.1 Parameters"
            before = txt[max(0, m.start(1) - 10):m.start(1)]
            if before.strip() == "" or before.rstrip().endswith("."):
                if re.match(r"^\d+\s+[A-Z]", span):
                    continue
            # Filter generic phrases like "3 parameters" referring to model hyperparams
            ctx = txt[max(0, m.start() - 20):min(len(txt), m.end() + 25)]
            if re.search(r"\b(?:hyperparameter|kernel|fitting|model\s+parameters?|empirical|tuning|equation)\b", ctx, re.IGNORECASE):
                continue
            if "input" in span.lower() or "design" in span.lower() or "predictor" in span.lower() or "variable" in span.lower() or "feature" in span.lower():
                if best is None:
                    best = (val, cite, span.strip())
                elif ("input" in span.lower() or "design" in span.lower()) and val >= best[0]:
                    best = (val, cite, span.strip())
    if best is None:
        # Fallback: detect explicit short inline input lists like "Tin, Vin and P are inputs"
        m_list_re = re.compile(
            r"\b([A-Za-z][A-Za-z0-9_]{0,14}(?:\s*,\s*[A-Za-z][A-Za-z0-9_]{0,14}){1,6}\s+(?:and|&)\s+[A-Za-z][A-Za-z0-9_]{0,14})\s+(?:are|as)\s+(?:the\s+)?inputs?\b",
            re.IGNORECASE,
        )
        for ch, txt in chunks:
            m_l = m_list_re.search(txt)
            if m_l:
                items = [x.strip() for x in re.split(r",|\band\b|&", m_l.group(1)) if x.strip()]
                if 2 <= len(items) <= 10:
                    return len(items), _chunk_cite(ch), m_l.group(0).strip()[:60]
        return None, None, None
    return best


def _extract_r2_values(
    chunks: Sequence[tuple[pra.StoredChunk, str]],
) -> list[tuple[float, str, bool]]:
    """Return list of (r2, cite, is_test_context)."""
    found: list[tuple[float, str, bool]] = []
    for ch, txt in chunks:
        cite = _chunk_cite(ch)
        for m in _R2_RE.finditer(txt):
            val = float(m.group(1))
            if 0.0 < val <= 1.0:
                ctx = txt[max(0, m.start() - 40):min(len(txt), m.end() + 40)]
                is_test = bool(re.search(r"\b(?:test|testing|hold[\s\-]?out|val(?:idation)?|cv|cross[\s\-]?validation|unseen|out[\s\-]?of[\s\-]?sample)\b", ctx, re.IGNORECASE))
                found.append((val, cite, is_test))
    return found


# ---------------------------------------------------------------------------
# Per-criterion scoring
# ---------------------------------------------------------------------------


def _score_paper(
    paper: sqlite3.Row,
    chunks: Sequence[pra.StoredChunk],
    profile: RankingProfile,
    agent_status: dict[str, Any],
) -> PaperRankResult:
    w = profile.weights.normalized()
    access = str(paper["access_level"])
    title = str(paper["title"] or "")
    category = str(paper["category"] or "")
    year = str(paper["year"] or "")
    paper_id = str(paper["paper_id"])

    abstract_chunks, core_body, lit_chunks, injection_detected = _partition_chunks(chunks, access)
    # Build synthetic title chunk for metadata-only or title matching
    title_clean, title_inj = _strip_injection_lines(pra.normalize_unicode_text(title))
    if title_inj:
        injection_detected = True
    title_chunk_pair: list[tuple[pra.StoredChunk, str]] = []
    if chunks:
        title_chunk_pair = [(chunks[0], title_clean)]

    # Primary evidence pool:
    # - full access with core body -> core_body (abstract kept separate for conflict checks!)
    # - For long full-text papers, also split non-intro body chunks so Introduction citations
    #   of prior work do not falsely credit methods/negative domain terms.
    if access == "full" and core_body:
        evidence_chunks = core_body
        non_intro_body = [
            (ch, txt) for ch, txt in core_body
            if not _INTRO_SECTION_RE.match((ch.section or "").strip())
        ]
        method_chunks = non_intro_body if len(non_intro_body) >= 3 else core_body
        fallback_chunks = core_body + lit_chunks
    elif access == "full" and lit_chunks:
        evidence_chunks = lit_chunks
        method_chunks = lit_chunks
        fallback_chunks = lit_chunks
    else:
        evidence_chunks = abstract_chunks
        method_chunks = abstract_chunks
        fallback_chunks = abstract_chunks

    conflicts: list[str] = []
    caps_applied: list[str] = []
    missing_fields: list[str] = []

    # ------------------------------------------------------------------
    # 1. Domain similarity (A)
    # ------------------------------------------------------------------
    dom_pos_title, _ = _find_term_hits(title_chunk_pair, profile.domain.primary_terms)
    dom_neg_title, _ = _find_term_hits(title_chunk_pair, profile.domain.negative_terms)
    dom_sec_title, _ = _find_term_hits(title_chunk_pair, profile.domain.secondary_terms)

    dom_pos_body, _ = _find_term_hits(evidence_chunks, profile.domain.primary_terms)
    dom_sec_body, _ = _find_term_hits(evidence_chunks, profile.domain.secondary_terms)
    dom_neg_body, _ = _find_term_hits(evidence_chunks, profile.domain.negative_terms)

    # Filter out single passing mentions of negative domain terms in long full-text papers
    if access == "full" and len(evidence_chunks) >= 6:
        dom_neg_body = {t: cs for t, cs in dom_neg_body.items() if len(cs) >= 2 or t in dom_neg_title}

    # Combine title + body (and check abstract for conflict if full)
    dom_primary_terms = set(dom_pos_title) | set(dom_pos_body)
    dom_secondary_terms = set(dom_sec_title) | set(dom_sec_body)
    dom_neg_terms = set(dom_neg_title) | set(dom_neg_body)

    if access == "full" and abstract_chunks and core_body:
        dom_pos_abs, _ = _find_term_hits(abstract_chunks, profile.domain.primary_terms)
        if dom_pos_abs and not dom_primary_terms and dom_neg_terms:
            conflicts.append(
                f"domain: abstract mentions {sorted(dom_pos_abs)[:3]}, but full text matches off-domain terms {sorted(dom_neg_terms)[:3]}"
            )

    n_prim = len(dom_primary_terms)
    n_sec = len(dom_secondary_terms)
    n_neg = len(dom_neg_terms)

    # Distant-domain check: negative terms in title OR dominant negative terms with weak primary
    title_is_negative = len(dom_neg_title) >= 1 and len(dom_pos_title) == 0
    dom_cites = _dedupe_cites(
        _collect_cites_from_hits(dom_pos_body)
        + _collect_cites_from_hits(dom_neg_body)
        + _collect_cites_from_hits(dom_sec_body)
        + _collect_cites_from_hits(dom_pos_title)
        + _collect_cites_from_hits(dom_neg_title),
        limit=4,
    )

    if title_is_negative and n_prim <= 1:
        # Clearly a different domain (e.g., turbine, nuclear reactor, heat exchanger, building facade)
        dom_raw = 2.0 if n_sec >= 2 else (3.0 if n_prim == 1 else 1.5)
        if n_sec >= 3 and "cavity" in dom_neg_terms or "ventilated room" in dom_secondary_terms:
            dom_raw = 4.5
        dom_status = "grounded"
        dom_reason = (
            f"Off-domain title/focus ({', '.join(sorted(dom_neg_title)[:3])}); "
            f"primary={n_prim}, secondary={n_sec}, negative={n_neg}."
        )
    elif n_prim >= 3:
        dom_raw = min(10.0, 8.5 + 0.5 * min(3, n_prim - 3))
        if n_neg >= 2 and len(dom_pos_title) == 0:
            dom_raw = max(5.0, dom_raw - 2.0)
        dom_status = "grounded"
        dom_reason = (
            f"Strong primary domain match ({', '.join(sorted(dom_primary_terms)[:5])})"
            + (f"; off-domain terms noted: {', '.join(sorted(dom_neg_terms)[:3])}" if n_neg else "")
            + "."
        )
    elif n_prim >= 1 and (len(dom_pos_title) >= 1 or n_neg == 0):
        dom_raw = 7.0 + min(2.0, 0.5 * (n_prim - 1) + 0.25 * min(4, n_sec))
        if n_neg >= 2 and len(dom_pos_title) == 0:
            dom_raw = max(3.5, dom_raw - 3.0)
        dom_status = "grounded"
        dom_reason = (
            f"In-domain match ({', '.join(sorted(dom_primary_terms)[:4])}; secondary={n_sec}, negative={n_neg})."
        )
    elif n_sec >= 2 and n_neg == 0:
        dom_raw = min(6.0, 4.0 + 0.4 * min(5, n_sec))
        dom_status = "partial"
        dom_reason = f"Adjacent domain only (no primary terms; secondary: {', '.join(sorted(dom_secondary_terms)[:4])})."
    elif n_sec >= 1 and n_neg >= 1:
        dom_raw = 3.0
        dom_status = "grounded"
        dom_reason = f"Weak/distant domain (secondary: {', '.join(sorted(dom_secondary_terms)[:3])}; negative: {', '.join(sorted(dom_neg_terms)[:3])})."
    elif n_neg >= 1:
        dom_raw = 1.5
        dom_status = "grounded"
        dom_reason = f"Distant domain ({', '.join(sorted(dom_neg_terms)[:3])})."
    else:
        dom_raw = 3.0 if access != "metadata" else min(3.0, profile.access.metadata_subscore_cap)
        dom_status = "unknown"
        dom_reason = f"{pra.NOT_STATED} (no domain keywords matched)."
        missing_fields.append("domain")

    if access == "metadata" and dom_raw > profile.access.metadata_subscore_cap:
        dom_raw = min(dom_raw, 4.0 if len(dom_pos_title) >= 1 else profile.access.metadata_subscore_cap)
        # Note: title-explicit domain in metadata-only gets modest capped credit
        if dom_raw == 4.0:
            dom_status = "capped"

    # Component/single-server scope check: when title focuses on a component compact model
    # rather than room/aisle/facility/rack cooling, cap domain modestly for scope transferability.
    if (
        access != "metadata"
        and profile.domain.component_scope_terms
        and dom_raw > profile.domain.component_scope_cap
    ):
        comp_title_hits, _ = _find_term_hits(title_chunk_pair, profile.domain.component_scope_terms)
        room_title_hits, _ = _find_term_hits(title_chunk_pair, profile.domain.component_scope_room_terms)
        if comp_title_hits and not room_title_hits:
            dom_raw = profile.domain.component_scope_cap
            dom_status = "capped"
            dom_reason += (
                f" Component-level scope ({', '.join(sorted(comp_title_hits)[:2])}); "
                f"capped at {profile.domain.component_scope_cap}."
            )

    dom_res = SubscoreResult(
        key="domain",
        label="Domain similarity",
        raw_score=round(dom_raw, 2),
        effective_score=round(dom_raw, 2),
        weight_pct=round(w["domain"], 2),
        status=dom_status,
        reason=dom_reason,
        evidence=dom_cites,
        missing=(dom_status == "unknown"),
        details={
            "primary_matches": sorted(dom_primary_terms),
            "secondary_matches": sorted(dom_secondary_terms),
            "negative_matches": sorted(dom_neg_terms),
        },
    )

    # ------------------------------------------------------------------
    # 2. Output type match (B)
    # ------------------------------------------------------------------
    out_pref_hits, _ = _find_term_hits(evidence_chunks, profile.output.preferred_terms, check_negation=True)
    out_pen_hits, _ = _find_term_hits(evidence_chunks, profile.output.penalized_terms, check_negation=True)
    out_pref_title, _ = _find_term_hits(title_chunk_pair, profile.output.preferred_terms)
    out_pen_title, _ = _find_term_hits(title_chunk_pair, profile.output.penalized_terms)

    # In long full-text papers, require >=2 chunk mentions (or title hit) for penalized field terms
    # so casual mentions of "flow field" / "temperature field" do not penalize scalar CFD studies.
    if access == "full" and len(evidence_chunks) >= 6:
        out_pen_hits = {t: cs for t, cs in out_pen_hits.items() if len(cs) >= 2 or t in out_pen_title}

    # Symmetric fallback: if body/title never states output type, fall back to abstract (body always wins on conflict)
    if (
        access == "full"
        and abstract_chunks
        and not out_pref_hits
        and not out_pen_hits
        and not out_pref_title
        and not out_pen_title
    ):
        out_pref_hits, _ = _find_term_hits(abstract_chunks, profile.output.preferred_terms, check_negation=True)
        out_pen_hits, _ = _find_term_hits(abstract_chunks, profile.output.penalized_terms, check_negation=True)

    if access == "full" and abstract_chunks and core_body:
        abs_pref, _ = _find_term_hits(abstract_chunks, profile.output.preferred_terms, check_negation=True)
        abs_pen, _ = _find_term_hits(abstract_chunks, profile.output.penalized_terms, check_negation=True)
        if abs_pref and not abs_pen and out_pen_hits and not out_pref_hits:
            conflicts.append(
                f"output: abstract suggests {sorted(abs_pref)[:2]}, but full text reports {sorted(out_pen_hits)[:2]}"
            )
        elif abs_pref and not abs_pen and len(out_pen_hits) >= 2 and ("u-net" in out_pen_hits or "unet" in out_pen_hits or "3d field" in out_pen_hits or "temperature field" in out_pen_hits):
            conflicts.append(
                f"output: abstract highlights {sorted(abs_pref)[:2]}, full text also uses field output {sorted(out_pen_hits)[:2]}"
            )

    n_op = len(set(out_pref_hits) | set(out_pref_title))
    n_ox = len(set(out_pen_hits) | set(out_pen_title))
    out_cites = _dedupe_cites(
        _collect_cites_from_hits(out_pref_hits) + _collect_cites_from_hits(out_pen_hits),
        limit=4,
    )
    out_missing = False

    if profile.output.preferred == "any":
        out_raw = 8.0 if (n_op or n_ox) else profile.output.unknown_score
        out_status = "grounded" if (n_op or n_ox) else "unknown"
        out_reason = "Profile accepts any output type."
        out_missing = out_status == "unknown"
    elif n_op >= 1 and n_ox == 0:
        out_raw = min(10.0, 8.0 + 0.5 * min(4, n_op - 1))
        out_status = "grounded"
        out_reason = f"Matches preferred {profile.output.preferred} output ({', '.join(sorted(set(out_pref_hits) | set(out_pref_title))[:4])})."
    elif n_op >= 1 and n_ox >= 1:
        # Mixed output (e.g. both spatial field prediction and scalar summaries)
        out_raw = min(profile.output.mixed_cap, 4.5 + 0.5 * min(3, n_op))
        out_status = "capped"
        out_reason = (
            f"Mixed output: preferred ({', '.join(sorted(set(out_pref_hits) | set(out_pref_title))[:3])}) "
            f"plus penalized ({', '.join(sorted(set(out_pen_hits) | set(out_pen_title))[:3])}); "
            f"capped at {profile.output.mixed_cap}."
        )
    elif n_ox >= 1 and n_op == 0:
        out_raw = min(profile.output.mismatch_cap, max(1.0, profile.output.mismatch_cap - 0.5 * min(3, n_ox - 1)))
        out_status = "capped"
        out_reason = f"Output mismatch against {profile.output.preferred} profile ({', '.join(sorted(set(out_pen_hits) | set(out_pen_title))[:4])})."
    else:
        out_raw = profile.access.abstract_unknown_score if access == "abstract" else profile.output.unknown_score
        out_status = "unknown"
        out_missing = True
        out_reason = f"{pra.NOT_STATED} (output type not clearly specified)."
        missing_fields.append("output")

    if access == "metadata":
        if out_missing:
            out_raw = min(out_raw, profile.access.abstract_unknown_cap)
        else:
            out_raw = min(out_raw, profile.access.metadata_subscore_cap)
            out_status = "capped"

    out_res = SubscoreResult(
        key="output",
        label=f"Output match ({profile.output.preferred})",
        raw_score=round(out_raw, 2),
        effective_score=round(out_raw, 2),
        weight_pct=round(w["output"], 2),
        status=out_status,
        reason=out_reason,
        evidence=out_cites,
        missing=out_missing,
        details={
            "preferred_matches": sorted(set(out_pref_hits) | set(out_pref_title)),
            "penalized_matches": sorted(set(out_pen_hits) | set(out_pen_title)),
        },
    )

    # ------------------------------------------------------------------
    # 3. Total data/simulation budget (D) — body wins over abstract!
    # ------------------------------------------------------------------
    body_run_cands = _extract_run_candidates(evidence_chunks, profile.budget.run_nouns)
    if not body_run_cands and access == "full" and lit_chunks:
        body_run_cands = _extract_run_candidates(lit_chunks, profile.budget.run_nouns)
    best_body_run = _select_best_run_candidate(body_run_cands)

    if access == "full" and abstract_chunks and core_body:
        abs_run_cands = _extract_run_candidates(abstract_chunks, profile.budget.run_nouns)
        best_abs_run = _select_best_run_candidate(abs_run_cands)
        if best_abs_run and best_body_run:
            lo = max(1, min(best_abs_run.count, best_body_run.count))
            hi = max(best_abs_run.count, best_body_run.count)
            if hi / lo >= 2.0:
                conflicts.append(
                    f"budget: abstract says {best_abs_run.count} ({best_abs_run.cite}), "
                    f"full text says {best_body_run.count} ({best_body_run.cite}) — using full text"
                )
        elif best_abs_run and not best_body_run:
            best_body_run = best_abs_run

    bud_missing = False
    total_runs_detected: int | None = None
    bud_cites: list[str] = []
    if best_body_run is not None:
        total_runs_detected = best_body_run.count
        bud_raw = _score_budget_count(best_body_run.count, profile.budget)
        bud_status = "grounded"
        bud_reason = (
            f"Total detected count={best_body_run.count} ({best_body_run.kind}: "
            f"{best_body_run.snippet!r})."
        )
        bud_cites = [best_body_run.cite]
    else:
        bud_raw = profile.access.abstract_unknown_score if access == "abstract" else profile.budget.unknown_score
        bud_status = "unknown"
        bud_missing = True
        bud_reason = f"{pra.NOT_STATED} (no total run/sample count found)."
        missing_fields.append("budget")

    if access == "metadata":
        bud_raw = min(bud_raw, profile.access.metadata_subscore_cap, 2.5 if bud_missing else profile.access.metadata_subscore_cap)
        if not bud_missing:
            bud_status = "capped"

    bud_res = SubscoreResult(
        key="budget",
        label="Data/run budget",
        raw_score=round(bud_raw, 2),
        effective_score=round(bud_raw, 2),
        weight_pct=round(w["budget"], 2),
        status=bud_status,
        reason=bud_reason,
        evidence=bud_cites,
        missing=bud_missing,
        details={"total_runs_detected": total_runs_detected},
    )

    # ------------------------------------------------------------------
    # 4. Input dimensionality (E)
    # ------------------------------------------------------------------
    dim_val, dim_cite, dim_snip = _extract_input_dim(evidence_chunks)
    if dim_val is None and access == "full" and abstract_chunks:
        dim_val, dim_cite, dim_snip = _extract_input_dim(abstract_chunks)
    low_dim_hits, _ = _find_term_hits(method_chunks, profile.input_dim.low_dim_terms)
    high_dim_hits, _ = _find_term_hits(method_chunks, profile.input_dim.high_dim_terms)

    inp_missing = False
    inp_cites: list[str] = []
    if dim_val is not None:
        if dim_val <= 3:
            inp_raw = 9.5
        elif dim_val <= profile.input_dim.preferred_max_dim:
            inp_raw = 8.5
        elif dim_val <= 8:
            inp_raw = 7.0
        elif dim_val <= profile.input_dim.moderate_max_dim:
            inp_raw = 5.5
        elif dim_val <= 25:
            inp_raw = 3.5
        elif dim_val <= 50:
            inp_raw = 2.5
        else:
            inp_raw = 1.5
        inp_status = "grounded"
        inp_reason = f"Detected input dimensionality ≈ {dim_val} ({dim_snip!r})."
        inp_cites = [dim_cite] if dim_cite else []
    elif low_dim_hits and not high_dim_hits:
        inp_raw = 8.0
        inp_status = "partial"
        inp_reason = f"Low-dimensional phrasing matched ({', '.join(sorted(low_dim_hits)[:3])}); exact count not stated."
        inp_cites = _collect_cites_from_hits(low_dim_hits)
    elif high_dim_hits:
        inp_raw = 2.5
        inp_status = "grounded"
        inp_reason = f"High-dimensional phrasing matched ({', '.join(sorted(high_dim_hits)[:3])})."
        inp_cites = _collect_cites_from_hits(high_dim_hits)
    else:
        inp_raw = profile.access.abstract_unknown_score if access == "abstract" else profile.input_dim.unknown_score
        inp_status = "unknown"
        inp_missing = True
        inp_reason = f"{pra.NOT_STATED} (input dimensionality not specified)."
        missing_fields.append("input_dim")

    if access == "metadata":
        inp_raw = min(inp_raw, 2.5 if inp_missing else profile.access.metadata_subscore_cap)
        if not inp_missing:
            inp_status = "capped"

    inp_res = SubscoreResult(
        key="input_dim",
        label="Input dimensionality",
        raw_score=round(inp_raw, 2),
        effective_score=round(inp_raw, 2),
        weight_pct=round(w["input_dim"], 2),
        status=inp_status,
        reason=inp_reason,
        evidence=inp_cites,
        missing=inp_missing,
        details={"input_dim_detected": dim_val},
    )

    # ------------------------------------------------------------------
    # 5. Validation & reported error (F)
    # ------------------------------------------------------------------
    val_pref_hits, _ = _find_term_hits(evidence_chunks, profile.validation.preferred_terms, check_negation=True)
    val_exp_hits, _ = _find_term_hits(evidence_chunks, profile.validation.experimental_terms, check_negation=True)
    val_met_hits, _ = _find_term_hits(evidence_chunks, profile.validation.metric_terms)

    r2_list = _extract_r2_values(evidence_chunks)
    if not r2_list and access == "full" and abstract_chunks:
        r2_list = _extract_r2_values(abstract_chunks)
    test_r2 = [v for v in r2_list if v[2]]
    best_r2: float | None = None
    best_r2_cite: str | None = None
    if test_r2:
        best_r2, best_r2_cite, _ = max(test_r2, key=lambda item: item[0])
    elif r2_list:
        best_r2, best_r2_cite, _ = max(r2_list, key=lambda item: item[0])

    val_missing = False
    val_cites = _dedupe_cites(
        ([best_r2_cite] if best_r2_cite else [])
        + _collect_cites_from_hits(val_pref_hits)
        + _collect_cites_from_hits(val_exp_hits)
        + _collect_cites_from_hits(val_met_hits),
        limit=4,
    )

    n_vp = len(val_pref_hits)
    n_ve = len(val_exp_hits)
    n_vm = len(val_met_hits)

    if n_vp == 0 and n_ve == 0 and n_vm == 0 and best_r2 is None:
        val_raw = profile.access.abstract_unknown_score if access == "abstract" else profile.validation.unknown_score
        val_status = "unknown"
        val_missing = True
        val_reason = f"{pra.NOT_STATED} (no validation protocol or error metrics found)."
        missing_fields.append("validation")
    else:
        val_score = 3.5
        if n_vp >= 1:
            val_score += 2.0
        if n_ve >= 1:
            val_score += 2.0
        if n_vm >= 1:
            val_score += 1.5
        if best_r2 is not None:
            if best_r2 >= profile.validation.r2_high_threshold:
                val_score += 1.0
            elif best_r2 < profile.validation.r2_low_threshold:
                val_score = min(val_score, profile.validation.low_r2_cap)
        val_raw = min(10.0, val_score)
        val_status = "capped" if (best_r2 is not None and best_r2 < profile.validation.r2_low_threshold) else "grounded"
        parts_desc: list[str] = []
        if n_vp:
            parts_desc.append(f"split/CV={sorted(val_pref_hits)[:2]}")
        if n_ve:
            parts_desc.append(f"experimental={sorted(val_exp_hits)[:2]}")
        if n_vm:
            parts_desc.append(f"metrics={sorted(val_met_hits)[:3]}")
        if best_r2 is not None:
            parts_desc.append(f"R²={best_r2:.4g}")
            if best_r2 < profile.validation.r2_low_threshold:
                parts_desc.append(f"(below {profile.validation.r2_low_threshold}; capped at {profile.validation.low_r2_cap})")
        val_reason = "; ".join(parts_desc) + "."

    if access == "metadata":
        val_raw = min(val_raw, 1.5 if val_missing else profile.access.metadata_subscore_cap)
        if not val_missing:
            val_status = "capped"

    val_res = SubscoreResult(
        key="validation",
        label="Validation & accuracy",
        raw_score=round(val_raw, 2),
        effective_score=round(val_raw, 2),
        weight_pct=round(w["validation"], 2),
        status=val_status,
        reason=val_reason,
        evidence=val_cites,
        missing=val_missing,
        details={"best_r2_detected": best_r2},
    )

    # ------------------------------------------------------------------
    # 6. Method match (C) — with negation check & in-domain penalty cap!
    # ------------------------------------------------------------------
    # Use method_chunks (excludes Introduction on long full-text papers) so cited prior work
    # does not falsely credit Gaussian process / ML methods to physics-only papers.
    m_prim_body, m_prim_neg = _find_term_hits(method_chunks, profile.methods.primary_terms, check_negation=True)
    m_sec_body, _ = _find_term_hits(method_chunks, profile.methods.secondary_terms, check_negation=True)
    m_auto_body, _ = _find_term_hits(method_chunks, profile.methods.automation_terms, check_negation=True)

    # Title terms count only if not negated in body
    m_prim_title, _ = _find_term_hits(title_chunk_pair, profile.methods.primary_terms)
    m_sec_title, _ = _find_term_hits(title_chunk_pair, profile.methods.secondary_terms)
    m_auto_title, _ = _find_term_hits(title_chunk_pair, profile.methods.automation_terms)

    # On long full-text papers, require a primary method term to appear in >=2 chunks OR in the title
    if access == "full" and len(method_chunks) >= 6:
        m_prim_body = {t: cs for t, cs in m_prim_body.items() if len(cs) >= 2 or t in m_prim_title}

    prim_terms = (set(m_prim_body) | set(m_prim_title)) - set(m_prim_neg)
    sec_terms = set(m_sec_body) | set(m_sec_title)
    auto_terms = set(m_auto_body) | set(m_auto_title)

    # Abstract vs body conflict check (full text wins!)
    if access == "full" and abstract_chunks and core_body:
        m_prim_abs, _ = _find_term_hits(abstract_chunks, profile.methods.primary_terms, check_negation=True)
        if m_prim_abs and (set(m_prim_abs) & set(m_prim_neg) or not prim_terms):
            conflicts.append(
                f"method: abstract mentions preferred method {sorted(m_prim_abs)[:3]}, "
                f"but full text negates/omits it ({sorted(m_prim_neg)[:3]}) — using full text"
            )

    meth_cites = _dedupe_cites(
        _collect_cites_from_hits(m_prim_body)
        + _collect_cites_from_hits(m_sec_body)
        + _collect_cites_from_hits(m_auto_body),
        limit=4,
    )
    meth_missing = False

    if prim_terms:
        meth_raw = min(10.0, 8.0 + 0.5 * min(4, len(prim_terms) - 1))
        meth_status = "grounded"
        meth_reason = f"Preferred method(s): {', '.join(sorted(prim_terms)[:4])}."
    elif sec_terms:
        meth_raw = min(
            profile.methods.secondary_max_score,
            profile.methods.secondary_base_score
            + profile.methods.secondary_step * min(4, len(sec_terms) - 1),
        )
        if auto_terms:
            meth_raw = min(profile.methods.secondary_max_score + 0.3, meth_raw + 0.3)
        meth_status = "grounded"
        meth_reason = f"Secondary ML/surrogate method(s): {', '.join(sorted(sec_terms)[:4])} (no primary method)."
    elif auto_terms:
        meth_raw = min(5.0, 3.5 + 0.3 * min(5, len(auto_terms) - 1))
        meth_status = "partial"
        meth_reason = f"Automation/physics ROM framework only ({', '.join(sorted(auto_terms)[:4])}); no ML surrogate."
    else:
        meth_raw = 1.0 if access != "metadata" else 1.5
        meth_status = "unknown" if access == "metadata" else "grounded"
        meth_missing = (access == "metadata")
        if m_prim_neg:
            meth_reason = f"Explicitly lacks preferred method ({', '.join(sorted(m_prim_neg)[:3])})."
        else:
            meth_reason = "No preferred or secondary method matched (physics/experimental baseline)."
        if meth_missing:
            missing_fields.append("method")

    if access == "metadata":
        meth_raw = min(meth_raw, profile.access.metadata_subscore_cap)

    # Penalty cap: missing preferred method must not crush an in-domain, low-budget, validated paper
    meth_eff = meth_raw
    method_penalty_capped = False
    floor_by_frac = 10.0 * (1.0 - profile.methods.max_missing_penalty_fraction)
    eff_floor = max(profile.methods.in_domain_floor, floor_by_frac)
    if (
        access != "metadata"
        and not dom_res.missing
        and not bud_res.missing
        and not val_res.missing
        and dom_res.raw_score >= profile.methods.floor_domain_min
        and bud_res.raw_score >= profile.methods.floor_budget_min
        and val_res.raw_score >= profile.methods.floor_validation_min
        and meth_raw < eff_floor
    ):
        meth_eff = eff_floor
        method_penalty_capped = True
        meth_status = "capped"
        meth_reason += (
            f" In-domain low-budget validated penalty cap applied: {meth_raw:.1f} -> {meth_eff:.1f}/10."
        )
        caps_applied.append(f"method_penalty_cap({meth_raw:.1f}->{meth_eff:.1f})")

    meth_res = SubscoreResult(
        key="method",
        label="Method match",
        raw_score=round(meth_raw, 2),
        effective_score=round(meth_eff, 2),
        weight_pct=round(w["method"], 2),
        status=meth_status,
        reason=meth_reason,
        evidence=meth_cites,
        missing=meth_missing,
        details={
            "primary_matches": sorted(prim_terms),
            "secondary_matches": sorted(sec_terms),
            "automation_matches": sorted(auto_terms),
            "negated_primary": sorted(m_prim_neg),
            "method_penalty_capped": method_penalty_capped,
        },
    )

    subscores: dict[str, SubscoreResult] = {
        "domain": dom_res,
        "output": out_res,
        "method": meth_res,
        "budget": bud_res,
        "input_dim": inp_res,
        "validation": val_res,
    }

    # ------------------------------------------------------------------
    # Weighted aggregation + off-domain transferability discount + access caps
    # ------------------------------------------------------------------
    raw_total = sum((w[k] / 100.0) * (subscores[k].raw_score * 10.0) for k in WEIGHT_KEYS)
    eff_total = sum((w[k] / 100.0) * (subscores[k].effective_score * 10.0) for k in WEIGHT_KEYS)

    off_domain_multiplier = 1.0
    dom_thr = profile.domain.off_domain_threshold
    if (
        profile.domain.off_domain_penalty_rate > 0
        and dom_res.effective_score < dom_thr
        and w["domain"] > 0
    ):
        gap = (dom_thr - dom_res.effective_score) / max(0.1, dom_thr)
        w_factor = min(1.0, w["domain"] / 25.0)
        off_domain_multiplier = max(0.5, 1.0 - profile.domain.off_domain_penalty_rate * gap * w_factor)
        dom_part = (w["domain"] / 100.0) * (dom_res.effective_score * 10.0)
        other_part = eff_total - dom_part
        eff_total = dom_part + off_domain_multiplier * other_part
        caps_applied.append(f"off_domain_scale({off_domain_multiplier:.3f})")

    if access == "abstract":
        uncertainty = "medium"
        if eff_total > profile.access.abstract_cap:
            caps_applied.append(f"abstract_cap({eff_total:.1f}->{profile.access.abstract_cap:.1f})")
            eff_total = profile.access.abstract_cap
    elif access == "metadata":
        uncertainty = "high"
        if eff_total > profile.access.metadata_cap:
            caps_applied.append(f"metadata_cap({eff_total:.1f}->{profile.access.metadata_cap:.1f})")
            eff_total = profile.access.metadata_cap
    else:
        if len(missing_fields) >= 2 or conflicts or injection_detected:
            uncertainty = "medium"
        else:
            uncertainty = "low"

    # Uncertainty interval for unstated/missing fields (prevents false precision)
    raw_low = sum(
        (w[k] / 100.0) * ((2.0 if subscores[k].missing else subscores[k].effective_score) * 10.0)
        for k in WEIGHT_KEYS
    )
    raw_high = sum(
        (w[k] / 100.0) * ((8.5 if subscores[k].missing else subscores[k].effective_score) * 10.0)
        for k in WEIGHT_KEYS
    )
    if off_domain_multiplier < 1.0:
        dom_part = (w["domain"] / 100.0) * (dom_res.effective_score * 10.0)
        raw_low = dom_part + off_domain_multiplier * (raw_low - dom_part)
        raw_high = dom_part + off_domain_multiplier * (raw_high - dom_part)
    score_low = raw_low
    score_high = raw_high
    if access == "abstract":
        score_low = min(score_low, profile.access.abstract_cap)
        score_high = min(score_high, profile.access.abstract_cap)
    elif access == "metadata":
        score_low = min(score_low, profile.access.metadata_cap)
        score_high = min(score_high, profile.access.metadata_cap)

    return PaperRankResult(
        rank=0,
        paper_id=paper_id,
        title=title,
        year=year,
        category=category or _infer_category(dom_res, meth_res),
        access_level=access,
        uncertainty=uncertainty,
        subscores=subscores,
        raw_total=round(raw_total, 2),
        total=round(eff_total, 2),
        caps_applied=caps_applied,
        conflicts=conflicts,
        missing_fields=missing_fields,
        method_penalty_capped=method_penalty_capped,
        off_domain_multiplier=round(off_domain_multiplier, 4),
        injection_detected=injection_detected,
        agent_embedding_status=agent_status,
        total_runs_detected=total_runs_detected,
        input_dim_detected=dim_val,
        best_r2_detected=best_r2,
        chunks_read=len(chunks),
        body_chunks_used=len(core_body),
        abstract_chunks_used=len(abstract_chunks),
        score_low=round(score_low, 2),
        score_high=round(score_high, 2),
    )


def _infer_category(dom_res: SubscoreResult, meth_res: SubscoreResult) -> str:
    in_dom = dom_res.raw_score >= 6.5
    has_ai = bool(meth_res.details.get("primary_matches") or meth_res.details.get("secondary_matches"))
    if in_dom and has_ai:
        return "in-domain+method"
    if in_dom:
        return "in-domain-baseline"
    if has_ai:
        return "off-domain+method"
    return "other"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def rank_database(
    db_path: str | Path,
    profile: RankingProfile | None = None,
    *,
    paper_refs: Sequence[str] | None = None,
    top_k: int | None = None,
) -> list[PaperRankResult]:
    """Rank papers stored in SQLite against ``profile`` using all stored chunks."""
    active_profile = profile if profile is not None else default_datacenter_profile()
    with pra.connect_db(db_path) as conn:
        if paper_refs:
            rows: list[sqlite3.Row] = []
            seen: set[str] = set()
            for ref in paper_refs:
                row = pra.find_paper(conn, ref)
                if row is None:
                    raise LookupError(f"Paper not found for id/DOI: {ref}")
                pid = str(row["paper_id"])
                if pid not in seen:
                    seen.add(pid)
                    rows.append(row)
        else:
            rows = conn.execute("SELECT * FROM papers ORDER BY paper_id").fetchall()

        results: list[PaperRankResult] = []
        for row in rows:
            pid = str(row["paper_id"])
            chunks = pra.load_chunks(conn, paper_id=pid)
            agent_status = pra.get_agent_embedding_status(conn, pid)
            results.append(_score_paper(row, chunks, active_profile, agent_status))

    # Sort descending by total, then lower uncertainty, then full access, then paper_id
    unc_order = {"low": 0, "medium": 1, "high": 2}
    acc_order = {"full": 0, "abstract": 1, "metadata": 2}
    results.sort(
        key=lambda r: (
            -r.total,
            unc_order.get(r.uncertainty, 3),
            acc_order.get(r.access_level, 3),
            r.paper_id,
        )
    )
    for idx, res in enumerate(results, start=1):
        res.rank = idx

    if top_k is not None:
        if top_k < 1:
            raise ValueError("top_k must be >= 1.")
        return results[:top_k]
    return results


def results_to_dicts(results: Sequence[PaperRankResult]) -> list[dict[str, Any]]:
    return [asdict(r) for r in results]


def write_ranking_csv(
    results: Sequence[PaperRankResult],
    out_path: str | Path,
) -> None:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "rank", "paper_id", "title", "year", "category", "access_level",
        "uncertainty", "domain", "output", "method_raw", "method_eff",
        "budget", "input_dim", "validation", "total_runs_detected",
        "input_dim_detected", "best_r2_detected", "raw_total", "total",
        "score_low", "score_high",
        "off_domain_multiplier", "caps_applied", "conflicts",
        "missing_fields", "agent_embeddings_complete", "reason", "evidence",
    ]
    with p.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in results:
            all_ev: list[str] = []
            reasons: list[str] = []
            for k in WEIGHT_KEYS:
                sr = r.subscores[k]
                all_ev.extend(sr.evidence)
                reasons.append(f"{k}={sr.effective_score:.1f}: {sr.reason}")
            writer.writerow(
                {
                    "rank": r.rank,
                    "paper_id": r.paper_id,
                    "title": r.title,
                    "year": r.year,
                    "category": r.category,
                    "access_level": r.access_level,
                    "uncertainty": r.uncertainty,
                    "domain": r.subscores["domain"].effective_score,
                    "output": r.subscores["output"].effective_score,
                    "method_raw": r.subscores["method"].raw_score,
                    "method_eff": r.subscores["method"].effective_score,
                    "budget": r.subscores["budget"].effective_score,
                    "input_dim": r.subscores["input_dim"].effective_score,
                    "validation": r.subscores["validation"].effective_score,
                    "total_runs_detected": "" if r.total_runs_detected is None else r.total_runs_detected,
                    "input_dim_detected": "" if r.input_dim_detected is None else r.input_dim_detected,
                    "best_r2_detected": "" if r.best_r2_detected is None else r.best_r2_detected,
                    "raw_total": r.raw_total,
                    "total": r.total,
                    "score_low": r.score_low,
                    "score_high": r.score_high,
                    "off_domain_multiplier": r.off_domain_multiplier,
                    "caps_applied": "; ".join(r.caps_applied),
                    "conflicts": "; ".join(r.conflicts),
                    "missing_fields": "; ".join(r.missing_fields),
                    "agent_embeddings_complete": bool(r.agent_embedding_status.get("complete")),
                    "reason": " | ".join(reasons),
                    "evidence": "; ".join(_dedupe_cites(all_ev, limit=16)),
                }
            )


def _apply_weight_overrides(profile: RankingProfile, overrides: Sequence[str] | None) -> RankingProfile:
    if not overrides:
        return profile
    alias_map = {
        "domain": "domain", "A": "domain", "a": "domain",
        "output": "output", "B": "output", "b": "output",
        "method": "method", "C": "method", "c": "method",
        "budget": "budget", "D": "budget", "d": "budget",
        "input_dim": "input_dim", "E": "input_dim", "e": "input_dim",
        "validation": "validation", "F": "validation", "f": "validation",
    }
    for item in overrides:
        if "=" not in item:
            raise ValueError(f"Weight override must be key=value, got: {item!r}")
        k_raw, v_raw = item.split("=", 1)
        key = alias_map.get(k_raw.strip())
        if key is None:
            raise ValueError(f"Unknown weight key {k_raw!r}; expected one of {WEIGHT_KEYS}")
        setattr(profile.weights, key, float(v_raw.strip()))
    profile.weights.normalized()
    return profile


def run_cli_from_args(args: argparse.Namespace) -> int:
    profile = (
        RankingProfile.from_json(args.profile)
        if args.profile
        else default_datacenter_profile()
    )
    profile = _apply_weight_overrides(profile, args.weight)
    results = rank_database(
        args.db,
        profile=profile,
        paper_refs=args.papers or None,
        top_k=args.top_k,
    )
    if args.out_csv:
        write_ranking_csv(results, args.out_csv)
    if args.out_json:
        out_j = Path(args.out_json)
        out_j.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "profile": profile.to_dict(),
            "normalized_weights": profile.weights.normalized(),
            "count": len(results),
            "results": results_to_dicts(results),
        }
        out_j.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        print(f"Profile: {profile.name} | Papers ranked: {len(results)}")
        print(
            f"{'#':>3} {'paper_id':20s} {'acc':8s} {'unc':6s} "
            f"{'dom':>4} {'out':>4} {'m_r':>4} {'m_e':>4} {'bud':>4} {'dim':>4} {'val':>4} {'total':>6}  caps"
        )
        for r in results:
            s = r.subscores
            print(
                f"{r.rank:3d} {r.paper_id:20s} {r.access_level:8s} {r.uncertainty:6s} "
                f"{s['domain'].effective_score:4.1f} {s['output'].effective_score:4.1f} "
                f"{s['method'].raw_score:4.1f} {s['method'].effective_score:4.1f} "
                f"{s['budget'].effective_score:4.1f} {s['input_dim'].effective_score:4.1f} "
                f"{s['validation'].effective_score:4.1f} {r.total:6.2f}  {', '.join(r.caps_applied)}"
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ranking.py",
        description="Generic, profile-configurable paper ranking over SQLite chunks.",
    )
    parser.add_argument("--db", required=True, help="Path to SQLite database.")
    parser.add_argument(
        "--profile", default=None,
        help="Path to ranking profile JSON. If omitted, uses the built-in default profile.",
    )
    parser.add_argument("--out-csv", default=None, help="Output CSV path.")
    parser.add_argument("--out-json", default=None, help="Output JSON path with full evidence & subscores.")
    parser.add_argument("--top-k", type=int, default=None, help="Limit results to top K.")
    parser.add_argument("--papers", nargs="*", default=None, help="Optional subset of paper_id/DOI values.")
    parser.add_argument(
        "--weight", action="append", default=None,
        help="Override a profile weight as key=value (repeatable).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run_cli_from_args(args)
    except (FileNotFoundError, LookupError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
