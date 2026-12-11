# Architecture

Optwin is one Python backend (FastAPI) and one plain-JavaScript page. No build step, no database server: SQLite plus a folder per PCB.

## Layers

```
 browser  app/static/js  ──HTTP/JSON──►  l3d.api  (routes: thin, validate input, map errors to HTTP codes)
                                            │
                                            ▼
                    l3d.twin.service ─►  l3d.service  (application layer: analysis jobs, engines, edits, re-runs)
                    (PCB pages: Workspace, part page, BOM, report, runs, layers, what-if, inspection, personas)
                       ┌───────────────┬────┴──────────┬──────────────┬───────────────┐
                       ▼               ▼               ▼              ▼               ▼
                   l3d.photo      l3d.geometry    l3d.analysis     l3d.ai        l3d.storage
                 photo -> parts   3D files/scans   free space,     models,       SQLite + files
                 -> 3D board      -> measured      heat, BOM,      chat agent
                                  faces            engines
                                            ▲
                                       l3d.config  (paths and settings, read by every layer)
```

Rules that keep it maintainable:

- **Routes stay thin.** A route checks the request, calls one `service` function and shapes the response. No business logic in `api/`.
- **`service` is the only entry point** for the API, the chat agent (`ai/agent.py`) and scripts, so every feature behaves the same everywhere.
- **Only `storage/store.py` touches the database.** Moving to Postgres means changing that one file.
- **The AI never produces numbers.** Sizes, gaps, heat and fit come from `analysis/` and `geometry/`; the AI finds and names parts and explains results.
- **Every path and setting lives in `config.py`.** Nothing else reads `.env` or builds paths from `__file__`.
- **Estimates say so.** Every characteristic and health score carries its source; user edits always win.

## The PCB layer (`l3d.twin`)

| Module | Job |
|---|---|
| `characteristics` | heat, sound, vibration, rated temperature, expected life and a health score per part (`config/characteristics.json`) |
| `parts_db` | markings to part numbers (`config/part_numbers.json`) |
| `home` | the Workspace summary behind `GET /api/home`: PCB cards, this month's numbers, recent activity, needs your attention |
| `bom_page` | BOM rows with edits, costs, confidence, functions (`config/part_functions.json`), zones and risks; `bom_diff` for BOM changes between two runs or PCBs; Excel / CSV / pick-and-place / JSON export; part-list CSV import |
| `report` | the printable PCB report (`GET /api/boards/{id}/report`): one self-contained HTML page with images inlined, a rule-based written overview, totals by function, grouped BOM, hottest and flagged parts, comments, last inspection |
| `runs`, `accuracy` | part-by-part diff of two runs (matched on the photo or the board), answer keys and precision / recall / F1 |
| `layers` | heat, height, free space, sound and health as transparent PNGs over the board face plus per-part colors |
| `simulate` | what-if move / swap checks and "fits here" spots, using the same layout model as the engines |
| `inspection` | ORB + homography alignment of a new photo, Lab color and structure comparison per part, optional AI matching |
| `multiview` | angled photos and video frames, median part heights from the vision model, twin rebuilt with them |
| `personas` | thermal, cost, manufacturing and reliability experts answering from computed facts (model or rule-based) |
| `jobs` | background jobs per board with their status on disk (survive restarts, report interruptions) |

## Production safety

- `api/auth.py`: no sign-in; every request is made by the local admin, so the audit log records what and when, not who.
  Limit access at the network or proxy when hosted.
- `api/app.py`: every request gets an `X-Request-ID`; non-GET API calls go to the audit log; unexpected errors become a JSON
  answer with the id. Start-up re-queues interrupted analyses and starts the backup schedule.
- `ops/backup.py`: SQLite online backup + files into one zip, checked on restore (zip test, unsafe paths, integrity check),
  previous store kept aside. `GET /readyz` checks the database and the store.
- `jsonio.write_json` is atomic (temp file + `os.replace`); SQLite runs in WAL mode with a busy timeout.

## The two input routes

| Step | Photo route (`photo/`) | 3D route (`geometry/`) |
|---|---|---|
| Check | `vision.check_board`: is it a board, form factor, board box | file type and surfaces (`modelio`) |
| Find parts | `vision.analyze`: pass 1 tiles, pass 2 rotated 90°, pass 3 close-up check | virtual LiDAR (`lidar`), clean (`preprocess`), six depth views (`project`) |
| Measure | `recon.build`: scale from reference parts, cross-checked with the form factor | `device.analyse_device` + `analysis/layout`: measured on the depth views |
| Output | `analysis.json`, `analysis.npz`, `viewer.glb`, `detections.json` | `analysis.json`, `analysis.npz`, viewer file |

Both routes write the same analysis files into `store/boards/<id>/`, so `analysis/` and the UI never need to know where a board came from.

## Validation (photo route)

- Pass 1 and pass 2 are independent looks. Parts found by both are paired (`vision.match_passes`).
- The Chapman capture–recapture estimate `(n1 + 1)(n2 + 1) / (m + 1) − 1` gives the estimated total on the board.
- Coverage = found ÷ estimated total. Extraction = named with confidence ÷ estimated total.
- Pass 3 re-checks every part below 75% confidence on zoomed contact sheets, without the first guess.
- `scripts/evaluate.py` scores detection against hand-labelled photos.

## BOM features

- **Functions:** each part type maps to one function in `config/part_functions.json` (Processing, Memory, Power,
  Expansion and storage, Connectivity and I/O, Cooling, Support and passives). Types not listed fall under Other.
- **On the board:** `service.bom` returns `board_map` with the PCB size, the photo address and, per part, its box on
  the photo (`img_box`, fractions) and its center and size in mm. The BOM page draws it as SVG and links rows and parts.
- **BOM changes:** `bom_page.bom_diff` keys a line by part type, part number (or value) and package, and reports each
  line as added, removed, quantity, cost or same with both sides. `compare_runs` includes it as `bom_diff`.
- **Report:** `report.build` reads the same BOM rows and summary as the BOM page, so the numbers always match.

## Living BOM and placement (`twin/history.py`, `twin/placement.py`)

- **Versions:** every change to a twin (first measurement, re-run, Photo & edit, rename, what-if move, BOM cell edit, part
  list import) calls `history.safe_snapshot(bid, reason)`. It stores the trimmed BOM rows and stats (parts, BOM lines, free
  board %, hottest point, est. cost) in the `twin_versions` table, and only when the content digest changed.
  `history.diff` compares any two versions (`bom_page.bom_diff` plus parts moved more than 1 mm). Versions can be named
  (Variant A, Variant B). API: `GET /api/boards/{id}/bom-page/versions`, `GET .../versions/{n}/diff?base=`, `PATCH .../versions/{n}`.
- **Placement:** `placement.usage` gives board use (used/free %, largest free spot, nine zones and which are crowded).
  Rules per PCB (`rules.json` in its folder: minimum gap, height limit, up to 20 keep-out areas in mm) are checked by
  `simulate.check_move` along with the area a move frees and takes. API: `GET/PUT /api/boards/{id}/placement`.
- **Feel:** in What-if the dragged part snaps to whole millimeters, lags behind the pointer where it would collide, glows
  red/green, shows the best spots in green and keep-outs in red, and a tip under the cursor gives the verdict and heat.

## Trust: audit trail, AI usage and guardrails (`twin/trail.py`, `ai/guard.py`, `actor.py`)

- **Who.** The browser sends `X-User-Name` (Settings → Your name); the middleware puts it in a context variable
  (`actor`), copied into background work, so every trail entry and AI call carries it.
- **Trail.** `trail.record()` writes one `events` row per change, after the change, linked to the latest version, with
  before and after values. It never raises. `trail.provenance()` explains each number on a part page.
- **AI usage.** Every model call goes through `llm._log` with its feature (`llm.tagged(feature=...)`), person and
  request id; `store.usage_by()` groups the `llm_calls` table by feature, PCB, person, day or model.
- **Guardrails.** Input rails (Prompt Guard 2, then rules, then optional NeMo) run in `agent.chat` and the expert panel
  before any model call. The output rail checks part ids, part numbers and temperatures against the twin plus the
  tool results of that answer (`s["evidence"]`).

## Scenarios, scorecard and checks (`twin/assess.py`, `twin/validate.py`, `twin/scenarios.py`, `twin/packs.py`)

- **One engine.** `assess.build(bid, moves)` repaints the label map with the moved footprints and moves each moved
  part's heat field (subtract the old window, add the new one; four spread-lengths around the part). Every part's
  temperature, the free area and the checks follow from that state. The live scorecard, scenarios and checks all use
  it, so they never disagree.
- **Packs.** A pack names the checks and the scorecard metrics (with which direction is better). The PCB pack is the
  only one today; another domain adds a pack, not a new engine.
- **Checks.** Findings are computed; causes come from the heat model (each source's °C at the part) and the version
  history; fixes are the nearest free spots, tried as scenarios and kept only if the finding clears with no new one.
  The AI writes only the summary, which passes the output rail. The last run is saved as `validation.json`.

## Failure handling

Every step either retries, skips or stops, and every failure is logged (`logger.exception`) with the request or board id.

| Step | On failure | What the user sees |
|---|---|---|
| AI call (find, name, explain) | retried up to 5 times with backoff on rate limits, overload, 5xx and timeouts; other errors stop | the run fails with the reason, or a chat answer says what went wrong |
| Measuring a board (`service._run`) | stops; status set to `failed` (or `rejected` if it is not a board); re-queued on restart if interrupted | the PCB shows Failed with the reason in Workspace and History |
| Saving a version (`history.safe_snapshot`) | skipped; the change itself is kept | nothing breaks; the next change saves a version |
| Best spots, placement summary in What-if | skipped in the page | the move checks still run |
| Writing JSON files | atomic (temp file + replace), so a crash never leaves half a file | |
| Database | WAL mode, busy timeout of 15 s instead of failing at once | |
| Backup restore | checked first (zip test, unsafe paths, integrity); the previous store is kept aside | a clear error and the old data stays |
| Unexpected API error | turned into a JSON answer with the request id | a short message with the id to report |
| Product page 3D | without WebGL, or if the scene fails, a still picture is shown | the page still reads well |

## Background work

`service.add_board` stores the upload and queues `service._run` on a thread pool (`ML_WORKERS`). Progress is written to the
store (`status`, `step`, `message`) and the page polls `GET /api/boards`. AI calls inside a job run in parallel (`ML_AI_PARALLEL`),
are retried on rate limits, cached by image + prompt + model, and logged with tokens and cost (`ai/llm.py`).

## Frontend

`app/static/js/main.js` starts the app. `core/` holds the API client, DOM helpers, shared state and the hash router
(`#/` Workspace, `#/welcome` product page, `#/inspect/<board>` the Inspect mode of Compare, `#/twin/<board>`, `#/part/<board>/<id>`, `#/bom/<board>`, `#/compare/<a>/<b>`,
`#/metrics`, `#/inspect/<board>`, `#/admin`).
`pages/` has one module per page; `features/` and `panels/` own the twin page's areas; `twin/` holds the `TwinViewer`
(a subclass of the base `Viewer` adding layers, exploded view, walking, tours and what-if dragging) and its controls.
Design tokens live at the top of `style.css` (solder-mask green, orange for heat highlights, a dark stage
for 3D, one typeface).

## Wording

The app calls an upload a **PCB** (Workspace, cards, BOM, report, Compare). **Board** is used only for the physical
object in front of the camera: the drop area, photo tips, "Measuring your board", the board edge and surface. American
English throughout.

## Configuration

See `.env.example`. Settings are read through `config.app_config()` at the moment they are used, so tests and deployments can
change them through the environment.
