# Contributing

## Set up
```bash
python -m venv .venv && .venv\Scripts\activate        # Mac / Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
pre-commit install                                      # optional: run the checks before every commit
npm install                                             # optional: frontend lint and format
```

## Before you push
```bash
ruff check . && ruff format --check .
mypy
python -m pytest
npm run lint && npm run format:check
```
CI runs the same commands; a pull request must be green.

## Where code goes
| You are adding... | Put it in |
|---|---|
| a new HTTP endpoint | a route in `src/l3d/api/routes/<area>.py` that calls `service` |
| a new use case (something the app can do) | a function in `src/l3d/service.py` |
| a calculation on a measured board | `src/l3d/analysis/` |
| reading or writing 3D files and scans | `src/l3d/geometry/` |
| anything photo-specific | `src/l3d/photo/` |
| a model call or a chat tool | `src/l3d/ai/` |
| a table or query | `src/l3d/storage/store.py` only |
| a setting or a path | `src/l3d/config.py` and `.env.example` |
| a screen or panel | `app/static/js/features/` or `app/static/js/panels/` |

## Standards
- Python: formatted by `ruff format` (120 columns), linted by `ruff`, type hints on public functions, a docstring on every public function and module.
- No `print` in library code: use `logging.getLogger(__name__)`.
- Read and write JSON with `l3d.jsonio` (always UTF-8, always closed).
- Never call a paid AI API in tests: use the stand-in model (`photo/demo.py`, `llm.set_fake`).
- Every behaviour change comes with a test.
- JavaScript: ES modules, formatted by Prettier, linted by ESLint. Each module owns one area of the screen.
- Never commit `.env`, keys, or customer board images.
