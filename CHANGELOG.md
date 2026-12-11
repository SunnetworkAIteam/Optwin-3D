# Changelog

## 2.8.0

- **Guardrails** on the assistant, the part chat and the expert panel. Input rails run before any model call: Meta
  Prompt Guard 2 (22M, about 20 ms on a CPU) when installed, then the rules in `config/guardrails.json` (injection
  phrasing, requests for keys or other people's chats, off-topic requests). NeMo Guardrails is an optional slower
  self-check (`OPTWIN_NEMO=1`). The output rail checks every part id, part number and temperature in an AI answer
  against the twin and the tools' results, and marks anything it can't trace as not verified. Blocks and flags go to
  the audit trail; each answer shows "Checked against this twin".
- **Audit trail with provenance.** Who changed what and when, the values before and after, and the version each
  change produced: part moves, renames, adds and deletes, BOM edits and imports, versions, rules, scenarios, checks, AI
  answers and safety blocks. Filters (PCB, person, action, period) and CSV export on Admin; the raw request log is
  folded below it. Each part page has **Where these numbers come from**: capture and scale, the AI run (models, calls,
  tokens, cost), heat model, library rating and your edits with who and when. Set **Your name** in Settings so your
  changes carry it.
- **AI usage tracking.** Every AI call is stored with its feature (extraction, assistant, part chat, expert panel,
  photo question, validation, height refine), model, tokens in and out, cost, time, PCB and person. Metrics has an
  **AI usage** card grouped by feature, PCB, person, day or model, with each row's calls one click away.
- **Run checks (virtual validation).** Heat vs rating, board temperature, overlap, clearance, height limit, keep-outs,
  board edge and crowded zones. Each finding has a computed cause (which parts put the heat there, in °C, and which
  version moved them closer, by whom) and a fix found by searching free spots and kept only when the twin shows the
  finding cleared with no new issue. The AI writes only the summary, which passes the grounding rail. Printable report
  (Print or save as PDF).
- **Live scorecard and scenarios in Simulate.** While you drag, the scorecard updates the hottest point, parts over
  or near their rating, free area, largest free spot and rule violations, each marked better, worse or no change.
  Move several parts to build a scenario, save it, compare scenarios side by side and apply one (one new version).
- **One engine, domain packs.** The scenario engine (`twin/assess.py`) shifts each moved part's heat field instead of
  re-running the analysis, so a scenario scores in about 0.3 s. Checks and scorecard metrics are defined by a domain
  pack (`twin/packs.py`); the PCB pack is the one shown today.
- **Tests:** trail, provenance, usage, guardrails (block and allow), grounding, scorecard, scenarios, validation.

## 2.7.0

- **New name: Optwin.** A digital twin you can feel. The name, report, API title, packages and Settings
  defaults all say Optwin (a saved "optiQa" or "Optiq" name moves to the new default; a name you chose stays). The
  logo image is still being chosen, so the top bar and report show the name only.
- **Product page with a live 3D scene** (built on the Haptwin splash design): a real-looking PCB on a glowing platform
  with its digital twin floating above it, turning and leaning toward the pointer. Heading "Know your hardware inside
  out." with one Get started button. The four steps run along the bottom: **Capture, Identify, Analyze, Optimize**;
  pointing at one shows it in 3D. No prices in the product wording.
- **Living BOM:** every change to the twin saves a BOM version. The BOM page has a Versions card: a timeline of parts,
  BOM lines, free board area and the hottest point, the version list, naming (Variant A/B), compare with any version and
  **What changed** (added, removed, quantity or cost changes and moved parts). Workspace History shows saved versions.
- **Placement on the PCB (What-if):** board use with crowded zones, placement rules per PCB (minimum gap, height limit,
  keep-out areas) with an editor, keep-outs drawn in red, best spots in green while dragging, and the area a move frees or
  takes, with the largest free spot before and after.
- **Feel the twin:** snapping to whole millimeters, resistance where a part would collide, red/green glow and a tip
  with the verdict and heat under the cursor.
- **Failure handling:** a failure policy for every step (docs/ARCHITECTURE.md); saving a version can never break an edit.
- **No sign-in:** the sign-in page, shared password, session cookies and the user chip are removed; the app runs open.
  The audit log keeps recording every change. When hosting, limit access at the network or proxy.
- **Wording:** Workspace line "Bring in a PCB, and Optwin extracts every part and builds its BOM and digital twin."; drop
  area "Every part extracted into a 3D twin and a BOM, in about 2 minutes."
- **Tests:** versions and what changed, placement rules and area, edit names.

## 2.6.0

- **Product page:** one screen with a PCB photo behind it. The tagline "Every part of a PCB, measured.", one Get
  started button, the flow from a board photo to a priced BOM (Board photo, Every part found, Measured in 3D, Priced
  BOM) with real numbers from your latest PCB, and what it saves a team (no calipers, no spreadsheets, no waiting on
  quotes, no guesswork). Opened from the optiQa logo.
- **Workspace:** the drop area, other ways to start and this month's numbers stay on top. Below them, one card with
  three tabs: **PCBs** (a list with picture, status, parts, coverage, est. cost, comments and last update, or picture
  cards; filters for Ready, Measuring, With comments and Single parts), **History** (every event grouped by day, with
  filters) and **Needs attention**. What's new is removed.
- **Compare and inspect:** one page with two modes, Compare PCBs or runs and Inspect a new photo. The separate
  Inspect tab is gone; `#/inspect/<id>` still opens the Inspect mode.
- **Admin:** backups and the audit log only. User accounts are no longer managed in the app (the `/api/admin/users`
  endpoints are removed); sign-in uses the shared `APP_PASSWORD`.
- **Top bar and Settings:** no AI key notice in the top bar, a gear icon for Settings, no logo upload in Settings,
  American spelling (color, discolored).

## 2.5.0

- **Clearer names:** the Boards tab is now **Workspace**. Uploads are called **PCB** across the app, the assistant and
  the exports; **board** is kept for the physical object in a photo (the drop area, photo tips, "Measuring your board").
- **PCB report (PDF):** a new **Report (PDF)** button on the BOM page opens a clean printable report: picture, key
  numbers, a written overview, totals by function, the grouped BOM, hottest parts, flagged parts, open comments and the
  last inspection. Press **Save as PDF**. New endpoint `GET /api/boards/{id}/report`.
- **Written PCB overview:** a short summary in plain sentences (size and kind, parts and types, main functions, hottest
  part, free space, estimated cost, parts to check), built from the measured numbers, no AI cost.
- **Functional groups:** every part belongs to a function (Processing, Memory, Power, Expansion and storage,
  Connectivity and I/O, Cooling, Support and passives; `config/part_functions.json`). The BOM shows totals **by
  function** or **by board zone**, and exports include the function column.
- **BOM on the board:** a picture of the PCB beside the totals. Point at a BOM line and its part lights up; click a part
  to jump to its line.
- **Confidence in the BOM:** a Confidence column with a bar, so the lines to check stand out.
- **BOM changes in Compare:** lines added in B, only in A, with a different quantity or a different cost, each showing
  A → B, plus the part count and estimated cost from A to B. Filters for each kind of change.
- **Docs:** README and architecture updated; Docker volume renamed to `optiqa-data`.

## 2.4.0

- **Boards page, redesigned:** a measuring-frame drop area (rulers, corner marks, one button) to add a board photo;
  other ways to start (3D model or scan, a single part, the demo board); this month's boards, parts measured,
  average coverage and AI spend; your boards as picture cards with status, type, parts, size, estimated cost and
  open comments, with filters (All, Ready, Measuring, With comments, Single parts), sort and search. A board being
  measured shows a scan line and progress on its card. No chat box and no history column.
- **Recent activity, Needs your attention, What's new:** boards finished, comments, real prices entered and
  inspection results; open comments, parts to check, estimated prices and missing parts, each with a button that
  goes straight there. New endpoint `GET /api/home`, read from data the app already keeps.
- **Splash page from the logo only:** the app opens on the Boards page; the optiQa logo opens the product page
  (`#/welcome`) with clearer wording and who it is for.

## 2.3.0

- **New name and logo:** the product is now optiQa, with the orange 3D Q logo (built-in logo, favicon, sign-in
  page). A name or tagline saved under the old defaults switches to the new ones; a name you chose stays.
- **Splash page:** the first page is one fixed screen with no scrolling and no chat box: what optiQa does, an
  isometric board whose parts rise and get measured, and buttons to upload a board photo or try the demo. Drop a
  photo anywhere on it to start. The optiQa logo always leads here; the Boards page moved to `#/boards`.
- **BOM cost:** every part has a unit cost and a line cost (unit cost × quantity), and the header shows the total
  parts cost. Prices start as typical estimates per part type (`config/part_costs.json`, shown in italics) until
  you type a real price or import a part list with a Unit cost or Price column; your prices win and are marked.
  Costs are in the CSV, grouped CSV, Excel (with the total in the Summary sheet) and JSON exports.
- **BOM layout:** columns sit under category headings (Identity, Package, Quantity and cost, Placement, Condition,
  Review) with a divider between blocks, in both the full and the grouped view.

## 2.2.0

- **New layout:** page tabs (Boards, Twin, BOM, Compare, Metrics, Inspect) across the top, the board switcher on
  board pages, Admin and Settings on the right, and a role badge (Admin or User, no names) in the bottom left.
- **Boards page:** recent boards (with status and open-comment counts), recent chats and your parts in a panel on
  the left; in the middle the penguin and one box to drop a board file or ask a question, with quick ways to add
  a photo, CAD file, 3D model, scan, single part or the demo board. Drop a file anywhere on the page to add it.
- **Scan screen:** while a new board is measured, a gold line sweeps the photo, live steps tick off, and the parts
  that were found appear as labeled boxes before the board opens.
- **Part panel:** the 3D model and the enhanced close-up photo are shown together. The photo is cleaned, enlarged
  and sharpened locally (OpenCV, nothing leaves the computer), cached after the first view, and can be switched
  to the original. Measurements always use the original photo.
- **BOM:** new columns for value, description, package, mounting type, pin count and rotation (editable and
  importable), a "Group identical parts" switch (one line per identical part with quantity and references), a
  Grouped sheet in Excel, a grouped CSV export, and rotation in the pick-and-place file.
- **Comments on parts:** write a note on a part and press Save; reply, edit, resolve, reopen or delete. Open
  comments show as pins on the 3D board, in the part panel, in a Comments panel (Open, Resolved, Mine, All), as
  counts on the BOM and the Boards page, and as review notes in the BOM exports. Stored in the app database, so
  backups and the audit log include them.

## 2.1.0

- **Part inspector on the board:** clicking a part keeps you on the 3D board. The part is put in the spotlight (rest
  of the board dimmed, view shifted so the part is not hidden behind the panel) and the inspector beside it shows
  the close-up, key numbers and tabs for Overview, Physics, Fit, Alternatives, BOM and Actions, with previous/next,
  a question box and a link to the full part page.
- **Photo close-ups:** the Photo view shows the part in its surroundings inside a gold frame, sharpened and
  enlarged up to 3×. When the board photo has too few pixels on a small part, the app says so instead of showing a
  smeared texture on the 3D model.
- **Walk with the mouse:** click the board to walk there, drag to look around, scroll to step, click a part to walk
  up to it and open it. A map of the board in the corner shows where you are; click it to walk there.
- **Tour:** ten stops in a sensible order (CPU, memory, slots, power, I/O), each opened in the inspector with the
  part circled slowly, a progress bar, Back / Pause / Next, and the option to step off the tour and back on.
- **Removed:** part prices, suppliers, lifecycle, the live supplier lookup (Nexar) and the cost & procurement
  expert. Cost tracking is kept for AI model usage only (Metrics and Quality).

## 2.0.0: new product interface

- **Product:** renamed. New interface with these pages, each with its own address:
  - Boards
  - Twin
  - Part
  - BOM
  - Compare
  - Metrics
  - Inspect
  - Admin
- **Twin:**
  - layers: heat, height, free space, sound, health
  - Walk mode
  - guided Tour
  - Exploded view
  - What-if drag with live checks and "move it here for real"
  - "where else it fits" spots
  - hover tips
  - collapsible tool panel
- **Part page:**
  - identity and part number from markings
  - physics: heat, sound, vibration, rated temperature, expected life
  - health score
  - the room around the part, fits and alternatives
  - BOM fields and history
  - a question box
- **BOM page:**
  - editable part number, maker, quantity and notes
  - zones and risks
  - Excel, CSV, pick-and-place and JSON exports
  - part-list CSV import
- **Runs:**
  - re-run a board with another model, chosen per run (Gemini 4 Argon included)
  - part-by-part comparison
  - answer keys with precision, recall and F1
  - metrics over time and per model
- **Inspection:** compare a new photo with the twin (missing, damaged, changed, shifted, wrong, extra), in quick or full mode, with a test photo of planted defects.
- **Extra views:** angled photos and video frames measure real part heights; videos are kept for a splatting service.
- **Experts:**
  - thermal, cost, manufacturing and reliability personas
  - an `expert_panel` tool for the assistant
  - a context-aware chat: "this part" means the selected part, and the camera flies to the part an answer is about
- **Production:**
  - user accounts and roles
  - audit log
  - request ids and clean error answers
  - scheduled backups with restore
  - re-queue of interrupted analyses
  - atomic JSON writes
  - SQLite WAL
  - `/readyz`
- **Fix:** a part type added in the Library without every field no longer breaks later analyses.

## 1.2.0 — AI cost and usage metrics
- Every AI call is tagged with the board or chat it was for (also inside parallel detection threads).
- Failed AI calls are now logged with their error; rate-limit retries are counted.
- Prices moved to `config/model_prices.json` (editable, no code change): adds Claude Haiku 5.5 (higher rate over
  100K-token prompts) and Gemini 4 Argon's price change on 1 December 2026. Groq chat tokens are now counted.
- Each board's analysis time is recorded.
- New API: `GET /api/metrics` (totals, per model, per board, per chat) and `GET /api/boards/{id}/metrics`.
- Validation tab: cost and time to analyse this board, cost per named part, cache hit rate, failures, retries,
  cost per board and cost per chat answer. A chat about a board counts under the chat, not twice.
- Existing databases are upgraded automatically (new columns are added; saved boards and chats are kept).

## 1.1.0 — code restructure (no feature changes)
- Backend split into packages: `api/` (app factory and route modules), `ai/`, `photo/`, `geometry/`, `analysis/`, `storage/`.
- One `config.py` for every path and setting; the two `.env` readers are merged into one.
- `server.py` reduced to a start-up script; the API is built by `l3d.api.create_app()`.
- Database connections are now closed after every query; JSON files are always closed (`jsonio`).
- Modules no longer reach into each other's private names (`store.rename_board`, `llm.drain_log`, `service.add_demo_board`...).
- Type hints and docstrings on public functions; logging instead of `print`.
- Frontend `app.js` split into ES modules (`js/core`, `js/features`, `js/panels`); same screens and behaviour.
- Tooling: `pyproject.toml` (ruff, mypy, pytest), ESLint and Prettier, pre-commit, CI workflow, dev requirements.
- Fix: asking for alternatives of a part that does not exist now returns 404 "no such part" instead of a server error.
