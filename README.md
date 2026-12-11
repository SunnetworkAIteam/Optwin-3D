# Optwin: a digital twin you can feel

Seamless extraction and BOM management that cut R&D time. Bring in a **photo**, a **CAD / 3D model** or a **3D scan**:
Optwin **extracts** every part, helps you **understand** what each part is and does, **analyzes** heat, height and
layout, and **suggests** what fits when you try a change on the twin. The demo is shown on PCBs. From there your team can:

- see the **bill of materials** with part numbers, packages, quantities, costs and confidence
- group the BOM **by function** (processing, memory, power, I/O, cooling, passives) or by board zone
- point at a BOM line and see the **part light up on the board photo**
- download a **PCB report** (PDF) to share with people who don't use the app
- **compare** two runs or two PCBs, part by part and **BOM line by BOM line**, with the cost difference
- switch **data layers** on in 3D: heat, height, free space, sound, health
- **drag a part** on the twin: it snaps to whole mm, resists collisions, glows red or green, shows heat under the cursor and
  the best spots in green, and checks your **placement rules** (keep-out areas, minimum gap, height limit)
- keep a **living BOM**: every change to the twin saves a new version; name versions (Variant A, Variant B), compare
  any two and see **what changed**, with a timeline of parts, BOM lines, free board area and the hottest point
- **inspect** a new photo for missing, burnt, shifted or wrong parts
- leave **comments** on parts, and ask the **assistant** or the **expert panel**

Every number (size, space, heat, fit, cost) comes from the measuring engines or your own data and is labeled as
measured or estimated. The AI finds and names parts and explains results; it never invents numbers.

## Start
1. Copy `.env.example` to `.env` and add your key, for example `ANTHROPIC_API_KEY=...`. Never paste keys in chat.
2. Run the start script, then open **http://localhost:8000**:
   - Windows: `start.bat`
   - Mac / Linux: `./start.sh`
   - by hand: `pip install -r requirements.txt` then `python app/server.py`
3. No key yet? Choose **Try the demo PCB** in the Workspace. It uses a built-in stand-in AI and costs nothing.
   3D files also work without a key.

## Pages
| Page | What it does |
|---|---|
| **Workspace** | The home page. Drop a board photo on the measuring frame, or start from a 3D model, scan, single part or the demo PCB, with this month's numbers (PCBs, parts measured, coverage, AI spend) beside it. Below, one card with three tabs: **PCBs** (a list or picture cards, with filters and search), **History** (every event grouped by day, filtered by PCBs, versions, comments, prices or inspections) and **Needs attention** (open comments, parts to check, estimated prices, missing parts, each with a button that goes there). |
| **Product page** | Opened from the Optwin name. One screen: "Know your hardware inside out." with one **Get started** button, and a live 3D scene of a real-looking PCB with its digital twin floating above it, turning every few seconds and leaning toward the pointer. The four steps run along the bottom (**Capture, Identify, Analyze, Optimize**); pointing at one shows it in 3D. Without WebGL a still picture is shown. |
| **Twin** | The PCB in 3D: <br>• **Layers:** heat, height, free space, sound and health <br>• **Modes:** Orbit, **Walk** (arrow keys / WASD), **Tour** (guided stops), **Exploded** (parts lift by height), **What-if** (drag a part; space, heat, spacing and your placement rules are checked live; board use, crowded zones and the area a move frees or takes are shown) <br>• **Panel tabs:** Assistant, Experts, Parts, Alternatives, Quality, Library <br>• **Photo & edit:** fix any box, and save checked parts as the **answer key** <br>• **Comments** as pins on the parts |
| **Part page** | One part in full: 3D close-up and enhanced photo, marking, part number and maker, size, height and position, heat, sound and vibration, **health score**, room on each side, **where else it fits**, alternatives that fit, neighbors, edit history and comments. |
| **BOM** | Every part with value, part number, maker, description, **confidence**, package, mounting, pins, quantity, unit and line cost, placement, condition and review notes, all editable in place. <br>• **Totals by function or by board zone** (parts, heat, estimated cost) <br>• **On the board:** point at a line to light up its part on the photo; click a part to jump to its line <br>• **Versions:** every twin change saves a version; name it, compare with any other, see what changed and the timeline <br>• **Group identical parts** into one line with quantity and references <br>• Costs start as typical estimates (`config/part_costs.json`, shown in italics) until you enter real prices <br>• Exports: **Report (PDF), Excel, CSV, pick-and-place, JSON**; **import** a part list (CSV) |
| **PCB report** | A clean printable page: picture, key numbers, a written overview, totals by function, the grouped BOM, hottest parts, flagged parts, open comments and the last inspection. Opens from **Report (PDF)** on the BOM page; use **Save as PDF**. |
| **Compare and inspect** | One page with two modes. **Compare PCBs or runs:** two runs (same PCB with another model or date) or two PCBs, side by side in 3D with linked cameras. <br>• parts only in A, only in B, renamed or moved are colored <br>• **BOM changes:** lines added, removed, with a different quantity or cost, and the total cost from A to B <br>• both runs' numbers: parts, confidence, coverage, precision, recall, F1, cost, time <br>• an assistant that knows both PCBs <br>**Inspect a new photo:** the photo is aligned to the PCB and every part compared: **missing, burnt or discolored, changed, shifted, wrong or extra**. **Quick** mode needs no AI; **Full** adds AI part matching. **Angled photos or a video** measure real part heights. |
| **Metrics** | AI cost, cache hit rate, failure rate, every run over time, averages per model, calls per model and job. |
| **Admin** | **Backups** with download and one-click restore, and the **audit log** of every change. |
| **Settings** | The gear icon: product name, tagline, accent color, light or dark theme, and which AI models are ready. |

## AI models (set in `.env`; pick per run in **Quality → Run again**)
| Job | Default | Why |
|---|---|---|
| Find and name parts | `claude-opus-5-5` | most accurate on board photos; Gemini 4 Argon, Sonnet 5.5 and Gemini 3.8 Flash can be chosen per run |
| Quick checks | `claude-haiku-5-5` | about 20× cheaper |
| Chat, expert panel | `claude-sonnet-5-5` | strong tool use at about half the cost of Opus |
| Optional second opinion | `ML_SECOND_MODEL=gemini-4-argon` | a different model for detection pass 2 makes the coverage estimate more independent |

AI calls are retried on rate limits, **cached** (the same image, prompt and model are never billed twice) and logged
with tokens, cost and the PCB or chat they were for. Use paid API tiers only, because board photos may be confidential.

## Production safety
- **No sign-in:** the app runs open. Each browser sends the name set in **Settings → Your name**, so the audit trail can tell people apart; it is attribution, not authentication. When hosting, limit access at the network or proxy (for example an AWS security group or load balancer rule).
- **Audit trail:** every change is recorded with who, what, when, the values before and after and the version it produced (Admin, with filters and CSV export). The request log (method, path, result, time, request id) is kept below it.
- **Guardrails:** Prompt Guard 2 (optional: `pip install transformers torch` and an `HF_TOKEN` that has accepted the model's license) or built-in rules screen every chat message; AI answers are checked against the twin. Tune the rules in `config/guardrails.json`. `OPTWIN_PROMPT_GUARD=0` turns Prompt Guard 2 off; `OPTWIN_NEMO=1` adds the NeMo Guardrails self-check (`pip install nemoguardrails langchain-anthropic`, config in `config/nemo/`; adds about a second per message).
- **Backups:** a full, consistent copy every `BACKUP_EVERY_HOURS` (default 24), keeping the newest `BACKUP_KEEP` (14). A restore checks the backup first and keeps the current data aside.
- **Crash recovery:** analyses cut short by a restart are re-queued; every JSON file is written atomically; SQLite runs in WAL mode with a busy timeout.
- **Errors:** every request has an `X-Request-ID`; unexpected errors return a clean message that quotes it, and the full trace goes to the log. A failing optional service (AI, reconstruction) falls back instead of breaking the page.
- **Health checks:** `/healthz` reports that the app is alive. `/readyz` checks the database and the store; the Docker health check uses it.

## Optional connections
| Setting | What it adds |
|---|---|
| `SPLAT_SERVICE_URL` | a 3D reconstruction (Gaussian splatting) service for board videos; until then videos are kept and their frames measure heights |

## Folders
```
app/
  server.py                    python app/server.py
  static/                      the web app (no build step)
    js/main.js                 entry point
    js/core/                   API client, DOM helpers, shared state, router (one address per page)
    js/features/               Workspace, product page, 3D page, part drawer, chat, photo editor, settings, uploads
    js/twin/                   3D viewer (layers, exploded, walk, tour, what-if drag), layer and mode controls
    js/pages/                  part page, BOM, compare, metrics, inspect, admin
    js/panels/                 Parts, Alternatives, Quality, Library, Experts tabs
    vendor/                    three.js, marked, Instrument Sans font
src/l3d/
  config.py                    every path and setting (.env is loaded here)
  service.py                   PCB analysis: jobs, viewer data, engines, edits, re-runs, recovery
  twin/                        PCB pages: Workspace summary, BOM (functions, costs, BOM changes), PCB report,
                               characteristics, part numbers, runs and accuracy, layers, what-if, inspection,
                               extra views, expert personas, background jobs
  api/                         app factory, request tracing and audit, routes/
  ops/backup.py                backups, restore, schedule
  ai/                          llm.py (Claude / Gemini / Groq / stand-in, retries, cache, cost), agent.py, prices.py
  photo/ geometry/ analysis/   photo route, 3D route, layout and engines
  storage/store.py             SQLite: PCBs and runs, BOM edits, comments, chats, corrections, AI usage, users, audit
config/                        part library, alternatives, characteristics, part numbers, part costs, part functions, model prices
docs/ARCHITECTURE.md           how it fits together
tests/                         pytest with the stand-in AI (no paid calls)
```

## Deploy (Docker)
```bash
cp .env.example .env              # add your AI key
docker compose up -d --build      # http://<server>:8000; PCBs and backups live in the optiqa-data volume (name kept so existing data stays)
```
Put a reverse proxy (Caddy / Nginx) in front for HTTPS and set `COOKIE_SECURE=1`. One VM with 4 vCPU / 16 GB RAM is plenty.
`restart: unless-stopped` brings the app back after a crash or reboot, and interrupted analyses continue.

## Limits (say these up front)
- **Photo sizes** come from the scale (reference parts or the board size you type), so a straight top-down photo is best.
- **Heights** start as typical values per part type. Add angled photos or a video under **Compare and inspect → Inspect a new photo** to measure them.
- **Heat, sound, vibration, life and health** are planning estimates from typical values. Replace them with datasheet values in the Library, `config/characteristics.json` or the BOM page. Heat is not a thermal simulation.
- **Costs** are typical estimates per part type until you enter real prices or import a priced part list.
- **Inspection quick mode** compares appearance, so lighting changes can show as "changed". Full mode adds AI part matching.
- **Electrical checks** are placement rules; a full electrical check needs the netlist.

## Development
```bash
pip install -r requirements-dev.txt
python -m pytest                          # 41 checks with the stand-in AI (no API cost)
ruff check . && ruff format --check .     # Python lint and format
mypy                                      # type check
npm install && npm run lint && npm run format:check
```
CI runs the same checks on every push. Standards: [CONTRIBUTING.md](CONTRIBUTING.md). Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
