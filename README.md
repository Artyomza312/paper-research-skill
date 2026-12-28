# Paper Research Assistant (`paper-research-skill`)

### Give your agent a researcher's soul.

Most paper tools are search boxes. This skill turns your coding agent into a
**research assistant**: it walks into your project, looks around, understands
your topic and what is missing, and proactively proposes the next step in
plain language — find papers, download and verify them, rank them against
your profile, extract numbers you can defend, and build slides where every
claim traces back to an exact page.

![The research-assistant soul in a real live test](examples/readme/soul.png)

> **Live test, topic only:** given nothing but a broad research topic, the
> agent found **216 strictly relevant papers**, downloaded, verified and
> stored **78 full texts (1,776 pages)**, and honestly reported the rest:
> 43 abstract-only, 59 paywalled, 34 failed downloads, 2 quarantined fakes.
> Every count reconciles.

## The Soul

On activation the agent does not dump commands. It inspects your project
read-only, proposes tailored next actions in plain language, asks one clear
question, and routes itself to the right sub-skill. For thorough coverage it
switches to **broad coverage (adversarial) mode**: many query angles, strict
relevance screening, verified downloads, reconciled counts, and a self-audit
of its own weak spots.

## Workflow

![Workflow from topic to verified evidence](examples/readme/workflow.png)

## Slides From Verified Evidence

Every numeric claim carries its source, or the build fails closed.

![Showcase slide deck](examples/readme/slides.gif)

## Install (v0.6.0)

Clone the repository and install with exact pinned Python dependencies
(`setuptools==80.9.0`, `pymupdf==1.26.7`, `numpy==2.3.5`; optional extras:
`sqlite-vec==0.1.6`, `pytest==8.4.2`, `psutil==7.1.0`):

```bash
git clone https://github.com/Artyomza312/paper-research-skill.git
cd paper-research-skill
python3 -m venv .venv
.venv/bin/python -m pip install --no-build-isolation ".[vector,test]"
```

For core runtime only (without optional vector or test extras):

```bash
.venv/bin/python -m pip install --no-build-isolation .
```

Five skills live together under `skills/` — `paper-search`, `paper-research`,
`research-visualize`, `paper-visuals`, `paper-slides` — with zero bundled
third-party repositories. Works with Antigravity, Claude Code, Codex, Gemini
and any agent that reads `SKILL.md` skills. English-first; Persian papers
supported.

To check optional, user-approved, pinned companion tools (read-only; never
installs automatically):

```bash
python3 optional_tools.py
```

See [`OPTIONAL_TOOLS.md`](OPTIONAL_TOOLS.md) for exact upstream commits,
licenses, and manual install commands.

## Principles

- **Open-access first.** Legal open-access sources only (`openalex`,
  `semantic_scholar`, `crossref`, `arxiv`, plus fallback `unpaywall` and
  `core`). Paywalled papers are labelled `paywalled_no_oa`, never bypassed.
  Unknown or unsupported sources fail closed.
- **Fail-closed.** Every number traces to a verified chunk/page/DOI, or is
  refused as `Not stated in the paper`.
- **Honest labels.** Abstract-only and metadata-only papers never yield
  full-text claims.
- **Local and yours.** SQLite store, provenance manifests, no cloud lock-in,
  no bundled third-party code.

## Docs

- Entry point & soul: [`SKILL.md`](SKILL.md)
- Routing: [`skills/ROUTING.md`](skills/ROUTING.md)
- Search/download bridge: [`skills/paper-search/SKILL.md`](skills/paper-search/SKILL.md)
- Optional pinned companion tools: [`OPTIONAL_TOOLS.md`](OPTIONAL_TOOLS.md)
- Attribution & notices: [`NOTICE`](NOTICE)
- Showcase deck: [`examples/showcase/index.html`](examples/showcase/index.html)

Apache-2.0.
