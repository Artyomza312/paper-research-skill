# Publishing paper-research-skill v0.1.0 on GitHub (Artyomza312)

This package is the clean release tree. It contains no paper data, databases,
logs, credentials, or personal files. The test suite passed on the build box:
130 passed.

## One-time publish (run while signed in as Artyomza312)

1. Create an empty public repository named `paper-research-skill` under
   Artyomza312 (no README, no .gitignore, no license file — they are included).
2. In this folder, run:

```bash
git init -b main
git add .
git commit -m "Release paper-research-skill v0.1.0"
git remote add origin git@github.com:Artyomza312/paper-research-skill.git
git push -u origin main
git tag -a v0.1.0 -m "paper-research-skill v0.1.0"
git push origin v0.1.0
```

3. On GitHub, create a release from tag `v0.1.0` titled
   `paper-research-skill v0.1.0` and paste the v0.1.0 section of CHANGELOG.md.

Repository description suggestion:
"Local, provenance-tracked academic paper research CLI with fail-closed
verification, configurable ranking, and PDF figure extraction."

Topics suggestion: research, academic-papers, rag, provenance, verification,
ranking, sqlite, python.
