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

## Install

```bash
npx github:Artyomza312/paper-research-skill
```

Five skills install together — `paper-search`, `paper-research`,
`research-visualize`, `paper-visuals`, `paper-slides` — plus vendored tools
under `vendor/`. Works with Antigravity, Claude Code, Codex, Gemini and any
agent that reads `SKILL.md` skills. English-first; Persian papers supported.

## Principles

- **Open-access first.** Legal sources only by default; paywalled papers are
  labelled `paywalled_no_oa`, never silently bypassed.
- **Fail-closed.** Every number traces to a verified chunk/page/DOI, or is
  refused as `Not stated in the paper`.
- **Honest labels.** Abstract-only and metadata-only papers never yield
  full-text claims.
- **Local and yours.** SQLite store, provenance manifests, no cloud lock-in.

## Docs

- Entry point & soul: [`SKILL.md`](SKILL.md)
- Routing: [`skills/ROUTING.md`](skills/ROUTING.md)
- Search/download bridge: [`skills/paper-search/SKILL.md`](skills/paper-search/SKILL.md)
- Vendored tools & licenses: [`vendor/README.md`](vendor/README.md)
- Showcase deck: [`examples/showcase/index.html`](examples/showcase/index.html)

Apache-2.0. 179 tests passing.
