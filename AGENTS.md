# AGENTS.md

- Purpose: VEA (Video Editing Automation) — media engine (`engine/`, `vea` CLI), shared contracts, and Premiere integration linked by JSON Schema contracts.
- Build: `python -m pip install -r requirements-dev.txt && python -m pip install -e ./engine` (Node.js 20+ needs no install).
- Test: `python tools/validate_contracts.py`, `python -m unittest discover -s packages/python/tests -v`, `python -m pytest engine/tests -q`, `npm test`.
- Verify: also run `python tools/check_docs.py`, `python tools/check_site.py`, `python tools/check_public_hygiene.py`, `python tools/check_policy_integrity.py`; CI runs all of them (`.github/workflows/validate.yml`).
- Run: `vea --help`; real Premiere, CUDA, Apple Silicon and external-SSD behavior needs manual host checks (`docs/INTEGRATION_TEST_CHECKLIST.md`). Never report an unrun check as passing.
- Do not change: never overwrite or delete source media or existing sequences; keep the `vea` CLI name, contract schema versions and the `10_REPORTS/codex_handoff.md` report path.
- Workflow: Use a task branch and pull request. Do not force-push. Never use a merge fallback to bypass a failed or unavailable check.
- Security: public repo. Never commit secrets, tokens, media, Premiere projects, MOGRT, personal data or user-specific absolute paths.
