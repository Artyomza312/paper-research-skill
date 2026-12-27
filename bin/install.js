#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const SKILL_NAME = "paper-research-skill";
const MARKER = ".paper-research-skill.json";
const PACKAGE_ROOT = path.resolve(__dirname, "..");
const PAYLOAD = [
  "SKILL.md",
  "skills",
  "search_bridge.py",
  "pra.py",
  "ranking.py",
  "figures.py",
  "visuals.py",
  "slides.py",
  "examples",
  "vendor",
  "LICENSE",
  "NOTICE",
  "README.md",
];
const SUB_SKILLS = [
  "paper-search",
  "paper-research",
  "paper-visuals",
  "paper-slides",
  "research-visualize",
];
const SKIP_DIR_NAMES = new Set([".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"]);

function shouldCopy(src) {
  const base = path.basename(src);
  if (SKIP_DIR_NAMES.has(base)) return false;
  if (base.endsWith(".pyc") || base.endsWith(".pyo")) return false;
  return true;
}

const TARGETS = {
  agents: () => path.join(os.homedir(), ".agents", "skills", SKILL_NAME),
  claude: () => path.join(os.homedir(), ".claude", "skills", SKILL_NAME),
  codex: () =>
    path.join(process.env.CODEX_HOME || path.join(os.homedir(), ".codex"), "skills", SKILL_NAME),
  gemini: () => path.join(os.homedir(), ".gemini", "skills", SKILL_NAME),
};

function usage() {
  return `paper-research-skill installer

Usage:
  npx paper-research-skill [install] [options]
  npx github:Artyomza312/paper-research-skill [install] [options]

Options:
  --target <name>   Install location preset: agents (default), claude, codex, gemini
                    agents  -> ~/.agents/skills/${SKILL_NAME}
                    claude  -> ~/.claude/skills/${SKILL_NAME}
                    codex   -> $CODEX_HOME/skills/${SKILL_NAME} (default ~/.codex/skills/...)
                    gemini  -> ~/.gemini/skills/${SKILL_NAME}
  --dir <path>      Install into this exact directory instead of a preset
  --force           Overwrite even if the destination exists and was not
                    created by this installer
  -h, --help        Show this help

Re-running the installer is safe: it refreshes the skill files in place and
leaves any other files in the destination untouched.

Note: the skill's CLI (pra.py) needs Python 3.12+ with pymupdf, numpy, and optionally sqlite-vec for the vector index.
This installer only places the skill files; it does not install Python packages.`;
}

function parseArgs(argv) {
  const opts = { target: "agents", dir: null, force: false };
  const args = argv.slice();
  if (args[0] === "install") args.shift();
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (a === "-h" || a === "--help") return { help: true };
    else if (a === "--force") opts.force = true;
    else if (a === "--target") {
      const v = args[++i];
      if (!v || !TARGETS[v]) throw new Error(`Unknown --target "${v || ""}". Use: ${Object.keys(TARGETS).join(", ")}`);
      opts.target = v;
    } else if (a === "--dir") {
      const v = args[++i];
      if (!v) throw new Error("--dir needs a path");
      opts.dir = v;
    } else {
      throw new Error(`Unknown argument "${a}". Run with --help.`);
    }
  }
  return opts;
}

function expandHome(p) {
  if (p === "~") return os.homedir();
  if (p.startsWith("~/")) return path.join(os.homedir(), p.slice(2));
  return p;
}

function main() {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(`Error: ${err.message}`);
    process.exit(2);
  }
  if (opts.help) {
    console.log(usage());
    return;
  }

  const dest = path.resolve(expandHome(opts.dir || TARGETS[opts.target]()));

  for (const item of PAYLOAD) {
    if (!fs.existsSync(path.join(PACKAGE_ROOT, item))) {
      console.error(`Error: package is incomplete, missing ${item}`);
      process.exit(1);
    }
  }

  if (fs.existsSync(dest)) {
    const entries = fs.readdirSync(dest);
    const ours = fs.existsSync(path.join(dest, MARKER));
    if (entries.length > 0 && !ours && !opts.force) {
      console.error(
        `Error: ${dest} already exists and was not created by this installer.\n` +
          `Re-run with --force to install into it anyway, or pick another --dir.`
      );
      process.exit(1);
    }
  }

  fs.mkdirSync(dest, { recursive: true });
  for (const item of PAYLOAD) {
    fs.cpSync(path.join(PACKAGE_ROOT, item), path.join(dest, item), {
      recursive: true,
      force: true,
      filter: shouldCopy,
    });
  }

  let version = "unknown";
  try {
    version = JSON.parse(fs.readFileSync(path.join(PACKAGE_ROOT, "package.json"), "utf8")).version;
  } catch {}
  fs.writeFileSync(
    path.join(dest, MARKER),
    JSON.stringify({ name: SKILL_NAME, version, installedAt: new Date().toISOString() }, null, 2) + "\n"
  );

  // Install each sub-skill as a sibling folder so agents discover all five.
  const parent = path.dirname(dest);
  for (const sub of SUB_SKILLS) {
    const subDest = path.join(parent, sub);
    if (subDest === dest) continue;
    fs.mkdirSync(subDest, { recursive: true });
    fs.cpSync(path.join(PACKAGE_ROOT, "skills", sub, "SKILL.md"), path.join(subDest, "SKILL.md"), { force: true });
    fs.writeFileSync(
      path.join(subDest, MARKER),
      JSON.stringify({ name: sub, suite: SKILL_NAME, version, suiteDir: dest, installedAt: new Date().toISOString() }, null, 2) + "\n"
    );
  }
  fs.cpSync(path.join(PACKAGE_ROOT, "skills", "ROUTING.md"), path.join(parent, "paper-research-ROUTING.md"), { force: true });

  console.log(`Installed ${SKILL_NAME} v${version} suite to:\n  ${dest}`);
  console.log(`Sub-skills installed alongside: ${SUB_SKILLS.join(", ")}`);
  console.log(`Routing guide: ${path.join(dest, "skills", "ROUTING.md")}`);
  console.log(
    `\nNext: the skill CLIs need Python 3.12+ with pymupdf, numpy, and optionally sqlite-vec for the vector index, e.g.\n` +
      `  python3 -m venv .venv && .venv/bin/pip install pymupdf numpy sqlite-vec\n` +
      `Then run:\n` +
      `  python3 ${path.join(dest, "search_bridge.py")} --help\n` +
      `  python3 ${path.join(dest, "pra.py")} --help`
  );
}

main();
