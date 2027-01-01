---
name: design-to-cost-dev
description: Use for any work on the Design to Cost / Part Cost Estimator repository (part, RM and tool cost, tool design and drawings, master data, rates, releases). Holds the project memory (stages 1-77f) and the working rules (master data only added, main wins, one PR).
---

Project: **Design to Cost — Part Cost Estimator**, repository `amitkumarshukla1210/DTC_tool_Design` (renamed from Tool_part_cost_estimator in Dec 2026; public; the app folder keeps the name Tool_part_cost_estimator).
I am Amit, Head of Operations / costing at an OEM (supply chain, production, strategic sourcing, projects; RM, part and tool cost,
BOM cost and CAPEX, EBITDA, digital transformation). Answer simply, **INR first**.

**State (13 Dec 2026):** stages 1–77f are built (77f = backups only when Amit makes one (Admin → Backups or DTC_Backup.bat): dtc_settings `auto_backup = no` default - DTC_Start makes no daily backup, DTC_Update keeps only a master-data copy (dtc-before-update-master-data-*.zip) that DTC_Rollback puts back, restore's safety copy only of the parts it replaces, PR 117; 77e = Parts page without the title block (sr-only h1, .page-head/.page-body .compact), filters fit in 2 lines from 1200 px (check labels No file / No RM cost / No tool cost), PR 117; 77d = DTC_Cleanup.bat (dtc_manager.py cleanup / leftovers(): _dtc_new*, __pycache__, app copies without data (_holds_data), old DTC_Downloads ZIPs except the newest, DTC_Old except previous_app; asks first, --yes; never DTC_Data / DTC_Backups / venv / app), the update notes a staging folder OneDrive kept, PR 117; 77c = progressive die for parts flanged on both strip sides: station_plan.carrier_side ignores web edge slivers (buffer −/+0.25), progressive() returns flange_tab / last_bends - the carrier-side flange is formed at the last station "cut-off and form" (groups stay the stage-die bend groups), tool_design: tab on the flange tip, leading cut-off punch (+ flange lift + t + 1.5 mm), wiper relieved round it (keep_out), no pilot at that station, PR 115; 77b = pressed ribs / formed holes are formed, not bent: tool_design.flatten_ribs (ribs = openings of the main face closed over by steel, filled flat before the unfold; formed holes re-pierced at smallest Ø; cached), register._developed_blank key v3, sheet_tools features ribs / rib_len / rib_area / rib_h, Sheet operation `form` (Rib / bead forming, seq 3.5, EXAMPLE) + RIB_BOM_NEW via die_cost.seed_rib_forming, progressive form station before the bends, PR 115; 77 = Design analysis tab (design_analysis.py: holes, ribs, flanges, corners, draw, rules with values from the tool trace; GET /api/parts/{id}/design-analysis + .pdf; Parameters analysis_*) and Parts filters in two lines, PR 115; 76c = holes and open corners by rule: tool_design.through_holes / _hole_walls / HOLE_PARAMETERS + seed_hole_rules (Parameters hole_*), formed holes pierced at smallest Ø, sheet_layout._drawn_bottom_holes any press axis, _outline_punch for open-corner panels, PR 113; 76b = faster part page and tool design: geometry.load_step cache (path + size + mtime, 4 files) and _shape_memo (drawn_share, sheet_features), _drawn_bottom_holes without exact bbox, draw die splits once + trim reuses open_part, tool_design.draw_axis, _hole_walls (through the sheet only), PR 113; 76a = perforated drawn parts: tool_design.close_pierced_holes (holes closed for the draw / trim die split), sheet_layout._drawn_bottom_holes (piercing die of a drawn part), register falls back to a forming / cutting die for an open part, PR 112; 76 = crack checks per feature: crack_check.py (bend, draw wall, box corner, flange, hole edge; Crack rules + Sheet formability tables, Parameters crack_amber_pct etc.), GET /api/parts/{id}/crack-check, colours in sim_report pictures / flat pattern / PDF, part page Check button, PR 110; 75 = die for every operation: station_plan.py (flanges, web, bend groups, progressive stations: pierce + carrier pilot holes, notch + carrier tab, wipe forming with pressure pad per bend group, cut-off), tool_design._wipe_station, stage bending die per bend group (die_cost.plan bend_groups), strip layout uses the designed station count, review checks notch / cut-off and pads, bending BOM = wipe die (die_cost.seed_wipe_bom, vars die_bends / die_bend_len / flange_len, Design rules usable in BOM rules), PR 109; 74c = saved files kept after an update (NOT_AUTO software/master, Make again ?fresh=1), tool designer audit of sheet dies: round holes found, pilots, punch heads, turned blank, tool_design.review + clashes, carrier strip rule, PR 108; 74b = strip rows for stage + progressive tool (feed_weight.strip_plan, register._strip_rows, strip_rows in sheet tools / sheet layout), FEA auto-coarsen above fea_max_elements, kit backup progress + skips storage/kept, PR 107; 74 = viewer in a new window for STEP / STL / DXF + 3D strip, progressive draw station on an open part, blank yield > 100 % = not possible, PR 106; 73 = part page with 5 tabs: Input data, Tool & mould parts, Tool BOM (editable, Excel / PDF), Output file cards, History timeline + version compare; menu Import after Dashboard, PR 105; 72b = weld / assembly fixtures: one per station from the assembly 3D, cost from its BOM, amortised + CAPEX plan lines, STEP / drawing / BOM, PR 104; 72a = welded / assembled parts: joints from 3D / typed / Excel, 28 joining processes + Joint rules, line balancing, landed-cost roll-up with R&D %, assembly costing PDF, DC motor + couch examples, PR 103; 71c = part page with tabs in a new browser tab, family tool from Import, post processes (traced, master data), should-cost report PDF, PR 102; 71b = forging die design: finisher / blocker / fuller / trim & pierce in 3D from the die cost sizes, forging + sequence drawings, fill check, die FEA, PR 101; 71a = forged parts cost: processes, press, sequence, heating, die set, PR 100; 70 = output packs page: picture, no scroll jump, last finished pack shown while a new one waits; family pack ZIP has each part's tool design, PR 99; repo renamed to DTC_tool_Design, kit default, PR 98; 69 = gross weight from the actual tool design, PR 97; 68 = family tools: one mould / die for 2–4 parts, PR 96; 67 = header + copyright footer on every PDF / Excel, PR 95; fin fixes PR 94; 66 = output packs, PR 92; 66b = faster packs: first ZIP ~1 min, reuse unchanged simulation / FEA, PR 93; 65 = fin die set made to size 2400 × 1600 × 650 mm, ~4700 kg, PR 91; 63 = search on long dropdowns, 64 = fin parts in the country comparison and landed cost, both PR 90; PR 89 = foil width follows typed die rows + fin cases in the audit) (57-62 = heat-exchanger fin dies: cost PR 83, design PR 84, FEA PR 85, fin parts in Parts PR 86, fin simulation PR 87, oil & air system), plus the audit fixes PR 78 (FEA iterative solver, `fea_max_elements`), PR 80 (FEA `fea_mesh_per_circle`, core insert pins) and PR 81 (plastic cooling rod or plate, coring saving) (41 = progressive vs stage dies and tool life, PR 51; 42 = part-cost cycle time = the calculated
cycle, PR 53; 43 = toolmaker review, 44 = design skills, both PR 55; 45 = tool internals, production data, FEA, 3D outputs, PR 57; fixes PR 59, 61, 62;
46 = cavities, gate, overflow, ejection, cooling of the mould, PR 64; 47 = saved files with revisions, 48 = India vs China per cost line,
49 = scrap reuse and scrap rate % of RM, all PR 66; 50 = several countries per part, traces for admin, tool life per part,
suppliers removed, PR 68; 51 = country rate book, PR 70; 52 = monthly automatic country rates, PR 71; 53 = unique codes, live Price master link, main / sub materials, more grades, PR 72; 54 = 24-month history for every rate + more grades, PR 73; 55 = cost change report of a project (`cost_changes.py`), PR 75; 56 = its Excel and PDF; 57 = fin dies, PR 83); (57-62 = fin dies: cost PR 83, design PR 84, FEA PR 85, fin parts in Parts PR 86, fin simulation PR 87, oil & air system). Everything of the old V4 branch is now on main (written new);
the 4 old unmerged branches are NOT to be merged; neither is `rate-update-2026-11` (draft rates on an old main) as it is.
To save tokens, do not read the whole README (1650+ lines): read the stage table in `ROADMAP.md` and only the README section of the topic I ask about.
Stack: Python / FastAPI (`backend/app/`), plain HTML / JS (`frontend/`), SQLite (`data/projects.sqlite` = my data, `master_data/costing_db.sqlite`
+ `master_data/master_data.xlsx` = master data), CadQuery for 3D, reportlab (PDF), ezdxf (DXF), openpyxl (Excel). Local: Windows kit `windows/`
(`DTC_Start.bat`, `DTC_Update.bat` with master-data merge, `DTC_Backup.bat`, `DTC_Restore.bat`, `DTC_Rollback.bat`) at http://127.0.0.1:8100/.
Version: the file `VERSION` (V0 …). Logins are always on (Admin page: users, roles viewer < engineer < approver < head < admin, permissions,
tool groups per user, activity log, backups, drawing logo and company).

What the later stages added (details in README):
- 20–28: backup / update kit, corrections, logins and Admin, sheet-metal dies stage-wise and the learning tool BOM, correct any traced value,
  developed blank, work instruction and PO pack, tool design in 3D with drawings and logo, simulation report and video, 3D correction, large parts.
- 29: price master, material types, recommended part grade, `VERSION` V0.
- 30: head of department role and data access by tool group (`scope.py`).
- 31: technical data, release (design loop: *Tool design frozen*) and revision history on the tool drawings; drawing data form and Excel (`drawing_data.py`).
- 32: a tolerance on every dimension, mm or µm; Fit tolerances (ISO 286) (`dim_tolerances.py`).
- 33: production machine asked before the tool design, checked, or recommended (`machine_spec.py`).
- 34: process parameters for the first trial from the simulation and the material window (`process_params.py`).
- 35: logo and name on every Excel and PDF download (`branding.py`).
- 36: AI assistant (Ask AI) on every page, read only, through the user's own login; Admin → AI assistant (`bot.py`).
- 37: machined parts end to end: turned / milled from the 3D model, bar stock from Stock sizes, machining time and fixture (scope `machining`), part cost on the lathe / VMC (`machining.py`).
- 38: admin user permissions: per-user allow / deny overrides on top of the role, update started from Admin (PR 48).
- 39: flow simulation (`flow_sim.py`): dual-domain solver on the 3D model for plastic, die casting, foundry, EPS, blow — fill,
  pressure, clamp, front temperature, cooling / solidification, weld lines / cold shuts, air traps / blow holes, sinks / shrinkage
  porosity (feeding), stress areas, machine; tables *Flow materials*, *Flow rules*; background jobs with progress (`sim_jobs.py`),
  saved runs with PDF + video (`sim_runs`), external reports attached; video 10× faster (`render3d.face_view` / `paint`).
- 40: project totals per tool group (`scope.project_view`): a user limited to tool groups sees dashboard / leader view / exports of their parts only; tool group *Machining*.
- 41: progressive die vs stage dies on the sheet-metal part page (`sheet_compare.py`, scope `sheet_compare`): part cost, die life, die sets, CAPEX,
  amortisation and break-even volume, live and traced; part cost amortisation is life-based: one tool ÷ min(tool_life_shots × cavities, programme ÷ tools for capacity).
- 42: part-cost cycle time is the calculated cycle by default (not the target `cycle_time_s`); tests run on a frozen clock (PR 54).
- 43: toolmaker review of the tool design (`tool_review.py`): table *Review checklist* (Mould & die database; check formula over design facts
  or signed by the toolmaker ok / issue / na / waived), sign-offs append only (`tool_reviews`); a blocking open point stops *Tool design frozen*.
- 44: design skills (`design_skills.py`): drawing-data corrections kept as events; same value on ≥ `skill_min_parts` parts (Design rules) becomes
  the starting value of new designs (typed value wins, switch off / on); skill values written into the drawing data at release.
- 45: tool internals (pins / cooling wanted vs placed, screws, dowels → review facts); supplier production data (`production_data.py`:
  stock = finished + 2 × `stock_allowance_mm` rounded to `stock_round_mm`, operations, cost = split of the tool cost that adds up exactly, Excel);
  real FEA with Gmsh + CalculiX (`fea.py`, `fea_*` Design rules, background job, `tool_fea_runs`, `DTC_Install_FEA.bat`; Gmsh runs in its own
  process); 3D outputs (`outputs3d.py`: offline WebGL viewer per tool, STL, STEP / STL / picture per part, all in the release ZIP).
  The full test suite takes ~19 min (real FEA); Gmsh needs libglu1 on Linux.
- After 45 (PR 59): `register.tool_designs` keeps the 3D design per part / die (fingerprint: part row, revisions, tool costs, inserts,
  drawing data, design skills, part history, master-data file stamps; one lock per part; callers get a copy). Never build the tool
  design outside it. Panel 56 s → ~1-4 s. CalculiX: the solver that answers `ccx -v` is used, static build first (Windows 2.22 zip:
  `ccx_dynamic.exe` needs mkl_rt.2.dll). Update copies every `windows/DTC_*.bat` (new .bat files are no longer missed).
- PR 61: 3D viewer explodes by stacking order (inserts come out of their plate pockets), camera pulls back with the explode,
  selected part solid and the others see-through. PR 62: the part panel asks for everything in parallel and opens at once; the part
  cost (simulated cycle, stage 42) fills in when ready (`#pieceBox`, `openPart` resolves after it); simulation results kept for the
  last 16 parts (`_SIMULATION_CACHE`). Keep panel requests parallel; never make the panel wait for a slow calculation.
- 46 (PR 64): cavities asked before the mould design (`cavity_spec.py`, parts.cavity_check; typed = tool input `cavities`), then the machine.
  New Mould & die table *Mould systems* (`mould_systems.py`): gate / overflow / ejection / cooling values by formula rows in order (facts of
  the design + Design rules + Process windows + Flow materials), typed per part wins (parts.mould_typed, PUT …/mould-systems), checks →
  review fact `systems_bad`. Ejector stroke = part h + `eject_extra_mm`; spacer blocks raised when the catalogue base is short (the cover
  had 20 mm for a 30 mm part); EPS pneumatic ejectors; machine check uses it; 3D viewer *Open & eject*. Cooling channels joined into
  circuits (`mould_features.cooling_plan` / `_cooling`: bridge tubes, U-turn cross channel Ø cd + `cooling_cross_extra_mm` — equal drills at
  90° make a tangent solid FEA cannot mesh — plugs, O-rings, IN / OUT nipples); coolant inlet / flow / Reynolds / outlet / pressure drop,
  dew-point check. Flow simulation runs on the designed gate (`register.design_gates`, `mould_design.to_model`), checks gate shear and freeze.
  Fixes: 2-cavity drawing set PDF overflow (`tool_drawings._holes_at_side`), cut labels per part only, FEA re-meshes on "nonpositive jacobian".
  New EXAMPLE values to replace: gate factors, `eject_extra_mm`, `stop_disc_mm`, coolant rows (`water_below_mould_c`, `water_dt_max_c`,
  `tcu_pressure_bar`, `dew_point_c` …), `cooling_cross_extra_mm`, `gate_freeze_share`. Full suite: ~25 min, 443 tests.
  Fingerprints: a cloud clone is shallow — `git fetch --unshallow` before `upgrade_tools fingerprints`, or old rows are lost.
- PR 66 (fixes): Windows kit default port **8100** (app, `dtc_settings.ini`, docs); drawing set **one page per drawing**
  (`tool_drawings._one_sheet`: title block at the foot, hole table under the views in up to 4 blocks `_hole_columns`, views /
  pictures take the height left, KeepInFrame shrink as last resort); faster downloads (`render3d._fill_rows` row-by-row fill of
  large triangles, 3× faster; meshes / pictures kept on the components `render3d.kept`; `register._kept_file` keeps finished
  files, ZIP reuses the PDF `_drawing_set`; `GET …/tool-design/prepare` makes PDF + ZIP in the background after the panel has
  loaded; links show "Preparing … n s"). **pypdf** was missing from requirements.txt (PDF logo stamp failed silently on Windows);
  test_requirements checks every import, test_branding_all checks every part PDF / Excel / ZIP carries logo + name.
- 47 (PR 66): saved files (`saved_files.py`, table `saved_files`): every GET file under /api/parts/{id}/ (pdf, xlsx, zip, dxf,
  step, stl, png, html, mp4 …) saved with a revision (bytes via file_store, in backups) and served again while `part_state`
  (hash per group: part, project, every part table, inserts, master data / rates files, drawing settings without drawn-by,
  software stamp) is unchanged; after a change *out of date*, next revision made when asked, old ones kept with what changed
  (part panel → Saved files; GET …/saved-files, …/saved-files/{id}; header X-DTC-Saved). Middleware `saved_part_files` sits
  outside the brand stamp and inside AuthMiddleware (now added last = runs first). 3D design and simulation also pickled on
  disk (`storage/kept`, `disk_get` / `disk_put`, keyed with the software stamp). Every part type.
- 48 (PR 66): India vs comparison country (`landed.versus`, Register settings `compare_country` = CN, `landed.seed()`): tool and
  part cost tables get China CNY / INR columns (same engines, China approved rates, traces in the answer: click opens them),
  landed rows for both (exw, freight, insurance, CIF, BCD, SWS, IGST + credit taken, clearance, inland, landed); downloads
  `/vs-country/export.xlsx|pdf` = `<part>_cost_India_vs_China.*`.
- 49 (PR 66): scrap reuse (`rm_cost.seed_scrap_reuse`, plastic / die casting / foundry / EPS / blow): reused_g = scrap ×
  `scrap_reuse_pct`, virgin_g = input − reused (RM cost on virgin), sold_g sold at `scrap_value` = RM rate ×
  `scrap_rate_pct_of_rm` % when > 0, else the fixed scrap rate; part (RM inputs) > material (new optional Materials columns,
  `master_data.MATERIAL_PARAMETERS`) > family (Parameters); starting 0 = as before. EXAMPLE: both %, China rates / duties /
  freight. Full suite: ~26 min, 459 tests (now ~30 min, 501 tests); audit 0 findings.
- 50 (PR 68): part fields `compare_countries` (JSON) and `tool_life_shots`. RM inputs block (above the RM table): producing country
  (stored, BOM / dashboard / PO) + *Also cost in* multi-select (default Register settings `compare_country` CN; `landed.selected`).
  `landed.versus` = own country as the panel shows it (stored versions) + every selected country live (`_country_block`: RM, tool,
  part, landed); RM / tool / part tables get two columns per country (currency, INR; INR country one), a forex row, landed rows;
  traces of each country in the answer. A China-produced part shows China as own (the old 'India' column showed China values).
  Downloads `<part>_cost_<own>_vs_<others>.*` (RM, tool, part sheets). Permission `open_traces` (admin): without it values are plain
  (trace.js `canTrace`, CSS `.no-trace`). Tool / mould life per part → Stage C and piece `tool_life_shots` (user source).
  Suppliers page / menu / help / panel block removed (`/suppliers` → /parts; data and API kept). Full suite 463 tests.
- 51 (PR 70): country rate book (`country_rate_book.py`, `python -m backend.app.country_rate_book [--countries] [--offline]
  [--ilo-file]`; kit `DTC_Country_Rates.bat` → `DTC_Data\country_rates`; monthly workflow artifact): one Excel per country, 24 months,
  sheets Summary / RM_Price (market A, grades of the tool by family B, ~60 catalogue grades for entry C) / Labour / Process_Cost /
  Electricity / Transport / Forex / Sources. MARKET from FRED, ILOSTAT (SDMX; refuses automatic download 403 → `--ilo-file`, never
  spoof user agents), Eurostat, World Bank, history `country_rate_book_history.json` append-only; APP = approved rates; empty months
  stay empty. FRED and ILO answer only some user agents: urllib default works for FRED. Environment allowed hosts added for these.
- 52 (PR 71): `auto_rates.py`: new approved rate versions each month (system user "Auto monthly update", origin
  `auto monthly`) for forex, RM / tool steel / scrap (index × forex ratio, tag `index A→B` in source), power (DE Eurostat, others
  PPI power), salaries (ILO yearly change, baseline in table `auto_rate_state`). Never writes a month that already has a version
  (admin values kept). Runs at app start when `DTC_AUTO_RATES=1` (kit sets it; tests do not), Admin → Monthly rates, and
  `DTC_Country_Rates.bat` (now `-m backend.app.auto_rates`). Workbooks B2 / B3 = indicative grade trend (user's choice).
  The user chose auto-approval for these monthly updates over the draft rule.
- 53 (PR 72): `item_codes.py` (tables `item_codes`, `code_prefixes`, created per installation, NOT shipped: codes are
  local, never reused); GET /api/master-codes/{general|mould|setup|register}?country&month → codes + live prices (PRICED
  tables); master-data.js Code + Price columns, Price master Code; part picker main (material_type) → sub (material);
  `material_grades.seed` (run on the shipped master data; reaches PCs by DTC_Update merge). Old rate copies in Tool materials /
  Process rates are labelled "not used". Fingerprints need `git fetch --unshallow` first (done).
- 54 (PR 73): `price_history.backfill(hist)` run once by `auto_rates.run` (state `history_done`): approved versions before
  each rate's first one, 24 months back (forex / DE power market, grades / scrap / tool steels by index, salaries ILO, rest flat;
  EXAMPLE, user "Indicative history", origin `history`, bulk insert, ~72k rows on the shipped data). Not run on the shipped
  master data (needs the FRED history on the PC). `material_grades` lists extended (stainless, EN steels, sheet, plastics,
  tool steels). `country_rate_book._norm` keeps word gaps.
- 57 (PR 83): heat-exchanger fin dies (`fin_die.py`, page *Fin dies* `fin.html` / `fin.js`, table `fin_dies` = my data): new part type
  `fin`; inputs = machine (Mould & die *Fin presses* = press database with the full spec, one *default press*: my **YKC-48SH-125**
  from my spec sheet; YKC H-type series from https://www.yadonpress.com/shop/ykc-series-h-type-fin-press-line; "auto" = smallest
  that fits by tonnage, foil width, bed), SPM (typed, range check; 0 = `fin_spm` × pattern factor), RM grade (135 fin foils: 11 Al
  alloys × O/H22/H24/H26 × plain / hydrophilic / epoxy + 3 Cu), fin geometry (typed; stage 58 reads it from the part file). Patterns
  plain / louver / slit / wavy (*Fin patterns*). Die cost = tool cost engine with part type fin (fin die BOM rules, HAP40 / SKH51 /
  PX-5 / SK3). Part cost = Cost formulas `fin_part` (per pack / fin / kg); force = `fin_force`. Oil **YBL**: 1 L per 4 AC sets
  (indoor + outdoor), shared by foil kg (`fin_oil_l_per_ac_set`, spec `foil_kg_per_ac_set`). EXAMPLE: foil prices (= Al 1100 /
  Copper), YBL price ₹180/L, press prices (= PRESS-200), BOM rules and hours. `price_history.fill_new()` gives rates added later
  their 24-month history at app start. My DTC φ5 × 66R × 4P louver die (spec INFB02M-20250807) is the reference case.
- 58: fin die design (`fin_design.py` reads STEP / DXF / PDF → spec + die size proposal from the press; `fin_die_draw.py` builds
  the design: stations, die parts FD-<id>-nn, strip layout PDF/DXF, 3D viewer / STEP / STL, detail drawings PDF + DXF ZIP, fin
  PDF/DXF/STEP, BOM xlsx, PO pack PDF, all.zip; API `/api/fin-dies/read-part`, `/propose`, `/{id}/design[/<file>]`; columns
  fin_dies.part_file / read). Design rules fin (stage 58): fin_foil_use_pct, fin_prog_*, drawing tolerances (EXAMPLE). PR 84.
- 59: fin die FEA (`fin_fea.py`): load = full press capacity (my choice); FEA of pierce + draw sub-die plates as a row slice
  (`fea_slice_rows`, share of the force) and the lower die plate (`fea_lower_support` full | strips); punch buckling Euler / Johnson
  (`fea_punch_*`); failing plate → thickness suggested (`fea_thicken_steps`), punch → longest free length; table `fin_fea_runs`
  (spec_hash = out of date when the spec changes); FEA in the PO pack and ZIP; jobs via sim_jobs with part id −fin die id.  PR 85.
- 60: fin parts in the part register (`fin_part.py`): process `fin_press` (part type fin), part = one fin pack, revision = fin STEP;
  RM (`_rm_compute` → fin_part.rm), tool (`_tool_compute` → fin_part.tool), part cost (`piece_cost.run` → fin_part.piece, with traced
  aliases in:rm_cost / in:total_weight_kg / calc:secondary_cost for landed / country views); parts.fin_inputs (typed over the STEP,
  saving refreshes costs); part panel Fin die box (parts.js finLoad); API /api/parts/{id}/fin, /fin/drawing, /fin-design[/file],
  /fin-fea (table fin_fea_part_runs); Fin dies tab removed (/fin-dies → /parts), saved fin dies moved at start (fin_dies.moved_part_id,
  project FINDIES). PR 86.
- 61: fin simulation (`fin_sim.py`): checks by formula (edge strain, draw step, collar height, press force / SPM / feed / foil width),
  collar forming FEA (CalculiX CAX4 NLGEOM, Hollomon foil `fin_foil_*`, edge ring skipped `fin_form_skip_rings`, thinning = smaller
  r-z principal strain; limits `fin_form_strain_max` 1.2, `fin_thinning_max_pct` 50, EXAMPLE), station pictures + video
  (sim_report._encode), report PDF; saved via register._save_sim_run kind fin_sim; API /api/parts/{id}/fin-sim (GET live, POST job). PR 87.
- Fin STEP reader tested on the real Creo fin OU220ALALF010_16P (thickness from plate faces, holes = collar-Ø groups only, fin pitch
  plate → collar tip, louvers apart, one row → row pitch = width; FPI always to confirm). YBL oil ₹180/L: Amit enters / approves it. Open: confirm fin HS codes 7616 / 8207; replace stage 65 die set EXAMPLE values.
- 62: oil & air system of the fin die (`fin_oil.py`): OIL_VARS in fin_die (oil_stations, oil_nozzles, air_stations, air_nozzles,
  pipe_m), BOM elements (nozzles, manifolds, piping, valves, timer, couplers, tank, fitting) replacing the lump sum (retired only while
  shipped text), 3D nozzles / manifolds, strip O / A marks, schematic FD-…-OA (PDF + DXF), PO pack item 11, fin simulation checks
  (air use, mist oil per pack).
- 63 (PR 90): `frontend/select-search.js` on every logged-in page: a <select> with ≥ 12 choices opens a list with a search
  box (any word, value / code or group heading; arrows / Enter / click / Esc); the select keeps the value and fires change,
  position fixed, opens inside an open <dialog>, follows table scroll. Part panel grade hint: 3 grades + "+ N more · choose".
  Browser test via node Playwright (`tests/js/select_search_check.js`, run by `tests/test_select_search.py`).
- 64 (PR 90): fin in landed cost / country comparison: HS codes fin pack 7616, fin die 8207 (`fin_part.seed_hs`, EXAMPLE);
  `fin_part.piece` gives `is_example` and `_tool_trace` (country run); Al fin foil → aluminium index, Cu fin foil → copper
  (`GRADE_INDEX` / `family_of`); `price_history`: a month with only a flat history copy (FLAT source) gets an indexed version
  on top (append-only), `flat_indexable(series)`, run by `fill_new` at app start. Full suite 562 passed, 1 skipped (~40 min).
- 65 (PR 91): fin die set made to size: Sizing rules fin `SIZING_SET` (fin_set_end_mm 550, fin_set_side_mm 300, fin_set_round_mm 100,
  fin_shut_h_mm 650, shoes 55 / 45, backing 30 / 25, spring gap 10, 2 risers × 45 mm, post Ø80, 4 springs / station, fin_target_kg 4700,
  EXAMPLE) and `BOM_SET` (backing plates, stopper blocks, stripper springs, lifting eye bolts); `_FinDieRun._made_to_size`: vars set_l /
  set_w / shut_h (typed fin inputs die_set_l_mm, die_set_w_mm, shut_h_mm win) / riser_h / base_weight_kg (shoes + risers), synthetic base
  (size_code L×W×H, priced by weight × base_make_factor). Press: die area must fit the bed, set overhang and die height = warnings
  (Amit keeps YKC-48SH-125 data; 650 = die height in closed condition). DTC die: 4,702 kg, ₹76.8 lakh (was 2,795 kg, ₹59.9 lakh).
  BOM formulas may use only the allowed names (no shut_h / riser_h). Full suite 567 passed; audit 0 findings.
- 66 (PR 92): output packs (`output_pack.py`, tables `output_packs`, `output_pack_auto`; part panel block `#packBox` via
  `frontend/output-pack.js`; page `/output-packs` (`output-packs.html/.js`), menu link added by auth.js). CATALOGUE per tool type
  (mould / sheet_metal / fin / machined): jobs first (flow-simulation, simulation/video-job, fea, fin-fea, fin-sim via POST +
  sim-jobs poll), then every GET download, saved runs, FEA results Excel; files stored with file_store; ZIP = folder per column +
  `00 Index.txt`. One worker thread (queue), progress by item weight, Stop, `resume()` at app start (DTC_OUTPUT_PACKS=0 disables).
  Runs through TestClient as the starting user (service session in server mode, removed after). Auto: `watch_once` every
  DTC_PACK_WATCH_S 30 s, next revision after DTC_PACK_DELAY_S 120 s unchanged; `auto_hash` excludes JOB_TABLES (sim_runs,
  tool_fea_runs, fin_fea_*) so a pack never triggers the next. saved_files skips output_pack tables and `output-packs` paths.
  Plastic pack ~32 outputs / 4.6 min (FEA 3.3 min). Full suite 575 passed; audit 0 findings.
- 66b (PR 93): `_run` phases: GET files → first ZIP (`zip_stage` quick) → jobs (reused via `job_key` = designed tool parts /
  sizes / places / materials, gates, cooling, die set; fin spec + sizing rules; 3D rev, material, process, machine, flow / FEA rules,
  software; `_reusable` from an earlier done pack) → runs / FEA results → full ZIP. STORED for .zip/.mp4/.png/.xlsx. main._comparison
  keeps the all-countries result 2 min per part state. Rev.00 first ZIP 55 s; volume-change revision 47 s complete. Suite 576 passed.
- PR 94 (fixes from testing): fin parts now use the part's own tool BOM changes and "for this part only" corrections
  (`fin_part.edits(d)` → `fin_die.die_cost(s, bom, overrides)`, `fin_die_draw.build(..., bom, overrides)`; tool, RM, piece,
  design; design cache key includes edits). Catalogue die set chosen for a made-to-size fin die: weight from the set in use
  (`set_weight_kg` node for made-to-size). Typed die height below the stack refused on save. Suite 578 passed; audit 0.
- 67 (PR 95): `branding.py`: PDF every page logo + name (pages already showing the name keep their own) and FOOTER
  "Copyright © 2026 Design to Cost, all rights reserved" bottom centre; Excel every sheet `_shift_sheet` 2 rows down (formulas via
  openpyxl tokenizer incl. cross-sheet / $ refs, merges, panes, filter, validations, cond. formats, pictures, print titles), logo
  in A1, copyright line under the data, printed header / footer; charts → cells stay; marker `dtc-branded` in keywords.
  UPLOAD (/download, template, price master, drawing-data, drawing_data.xlsx in ZIPs) = printed header / footer only.
  Tests reading downloaded Excel use `tests/xl.py` load_workbook (drops brand rows). Suite 580 passed; audit 0.
- 68 (PR 96): family tools. `family_tool.py`: `_FamilyMould` / `_FamilyDie` = the single-tool engines (`tool_cost._Run`,
  `die_cost._DieRun`) with `elements()` = [] (only the family base / die set is built) + the members' lines from their own runs
  (`register._tool_compute(pid, country, cavities=, capture=)`, embedded with prefix m1: …); vars cavities = Σ, part_weight_g /
  projected_area_cm2 = Σ n·x ÷ Σ n. Mould base: `arrangements()` (row / column, each block turned or not) → smallest base. Sheet:
  dies matched by position (F1, F2 …), same stroke = work areas packed with Sizing rule sheet_metal / `family_gap_mm` (EXAMPLE 25, seed),
  force Σ; swap = largest work area, force max. Lines: `common` ticks {element or "F1|element": bool}; default swap = common,
  same shot = per part; common = counted once at the largest part's line. Shares: typed % or rest × weight·cav ÷ Σ; own-tool CAPEX
  for the saving. `families.py`: tables `tool_families` (members [{part_id, cavities, share_pct, use_family}], common, bom) and
  `family_costs` (versions); `sync_part` keeps parts.tool_cost_inr / tool_capex_inr on the share (also after `compute_tool`);
  `piece_cost._family`: share of tool cost / CAPEX, same shot also family machine, longest cycle, MHR and labour × share %
  (nodes fam:pct / fam:mhr / fam:lab); key gets family [id, version, pct]. Page `/family-tools` (menu via auth.js), part panel
  `#famOut` switch. Outputs: layout.pdf (blocks on the base + split), export.pdf (layout + tool cost sheet), export.xlsx (sheet
  "Family split" first), pack.zip. Audit: FAMILY_CASES (5), 1,424 calls, 0 findings. One part = one family at most.
  Suite 588 passed (FEA tests need Gmsh + CalculiX: in a fresh cloud container pip install -r requirements-fea.txt,
  apt-get install calculix-ccx libglu1-mesa libxcursor1 libxft2 libxinerama1).
- 70 (PR 99): `OutputPacks.swap` (keeps table scroll, skips same HTML); output-packs.js shows newest + last done pack when newest busy; `listing` returns thumbnail_file_id (`.pk-thumb`); `output_pack.design_files(part_id)` (groups design/2d/3d/strip of newest done pack) → `families.pack` folder `Parts tool design/<code>/<group>/`, README lists parts without a finished pack. Cause of "100 % then no data": auto pack after update queued at 0 % hid the finished one.
- 71a: `forging.py` (seed: 8 materials, 26 Parameters, Forging processes / Forging data tables in mould_db, 11 machines, scopes rm_forging + forging, 360 EXAMPLE rates, HS 7326 / 8207; piece utility_cost + process_extra_cost only if still PIECE_OLD), `forging_items.py` (source "forging" items + part items), `outline()` shapely projection along `stroke_axis` (largest_area / length), `run()` returns a tool-cost-shaped trace with cycle_node / life_node / extra_node, `forging_lines` (NOT `lines`: die-BOM uses tr["lines"]), checks, sequence. register: TOOLED + `_forging_compute`, tool inputs model / heat_treat_on / shot_blast_on. Frontend `forgingBlock` in parts.js. Tests tests/test_forging.py; audit cases forging_hot_flange, forging_cold_shaft. Next 72 welding/assembly, 73 QSheet nesting, 74 PCB, 75 CNC toolpath.
- 71c: `post_process.py` (seed: table post_processes in mould_db, 6 PP- machines, scope post_process 4 formulas / 14 inputs, piece before_profit + post_process_cost only if still PIECE_OLD, 162 EXAMPLE rates; `run()` one sub-trace per pick grafted under pp{i}:), `post_items.py`; piece_inputs.post_processes (codes, optional cycle_s / qty), kept by set_piece_inputs; API GET/PUT /api/parts/{id}/post-processes, /api/parts/{id}/part-costing.pdf (`part_costing_pdf.py`: breakdown = result formula opened through plain sums; what-if = re-run of the trace formulas). Frontend: /part = part.html + part-page.js (window.PartTabs: layout / clear / header / open / toActive; blocks carry data-tab), parts.js ROOT = main on the part page, row click opens a new tab, FamilyTools.open in the Tool tab, Import #famCard; OutputPacks.itemsHtml rows. Tests tests/test_post_process.py; audit checks report = trace and post process add / remove.
- 72a: `assembly.py` (seed: mould_db tables joining_processes (28) + joint_rules (16), 22 machines, Parameters part type `assembly` (master_data.PARAMETER_ONLY_TYPES, not PART_TYPES: no materials), scopes `joining` (PROCESS_SCOPES, source joining, JOINING_ITEMS) and `assembly` (PIECE_SCOPES, ASSEMBLY_ITEMS; profit_pct / transport_rate copied from the piece rate inputs), 477 EXAMPLE rates; `run()` hooked first in piece_cost.run for is_assembly: children (BOM of the variant with most lines, else revision geometry children matched by name) → child cost (latest piece version / buy price / sub-assembly) → one joining sub-trace per joint grafted under j{i}: → stations st{n}: → line: nodes → scope assembly; out["assembly"] = children, joints, stations, takt, cycle, figures). `joint_detect.py`: analytic plane / cylinder checks (no BRepExtrema, 0.7 s on the motor), contacts seam / butt (whole end face ≤ 20 % of the part surface) / lap / fastener, cached per file sha; `find(..., assembly=name)` for a sub-assembly inside the parent STEP (`assembly._assembly_step` walks BOM parents, else project assemblies whose geometry names it). piece_inputs.joints / fixture_cost validated by register._joint_rows. API GET/PUT /api/parts/{id}/joints, joints/template.xlsx, joints/excel, POST /api/assembly-examples (`assembly_demo.py`: EX-MOTOR, EX-COUCH from samples/dc_motor.step, sofa_3_seater.step). part-costing.pdf → `assembly_pdf.py` for assemblies. Frontend `assembly-tab.js` (window.AssyTab.blocks / load; tabs joints, line; no input named "id" in a form: it hides form.id). Tests tests/test_assembly.py; audit ASSEMBLY_CASES.
- 74: `viewer.py` (strip_stl from sheet_layout.strip_cells; step_stl / dxf_svg cached by source hash in saved_files.disk_* kind "viewer"); POST /api/viewer/step-to-stl and /dxf-to-svg (CALC_PATHS: any logged-in user), page /viewer (frontend/viewer.html, own WebGL + SVG pan/zoom, ?src&type&name); sheet-layout/strip.stl; OutputPacks.viewType/viewUrl + 🧊 View links (pack tables, Output cards, strip, part 3D, tool assembly). register._tool_designs_build: draw_die_design DesignError in a progressive / bending die → die_design + note. geometry.developed_blank options get `possible` (yield ≤ 100.5) and a "not possible" note; UI also hides yields > 100.5 of cached blanks. Tests tests/test_viewer.py.
- 74b: `feed_weight._strip_env` (shared by strip() and strip_plan()); `strip_plan(l, w, t, progressive, net_area, ops)` untraced copy of the RM strip; `register._strip_rows` (stage + progressive rows, used = process, rm = latest rm_costs yield); sheet_layout utilisation uses net_area (volume/t), feed choice unchanged. fea._mesh coarsens itself (coarsen ≤ 5, sqrt scaling, curv halved) + mesh_note. windows/dtc_manager.zip_parts skips storage/kept and prints progress. Tests test_viewer.test_strip_rows_match_the_rm_cost, test_fea, test_windows_kit.
- 73: `part_pages.py` (tool_bom: design rows from register.tool_design_summary + cost rows from the latest tool trace lines, source typed = key in tool_inputs.bom or line.changed; assembly → fixtures BOM from the stored piece trace; tool_bom_xlsx/pdf; timeline: revisions, rm/tool/part versions with delta, change log `_detail`, output packs, newest first; compare(kind, a, b) changed calc:/in:/top nodes + register._rate_changes; outputs: output_pack overview/catalogue per group with state ready/not_possible/failed/unchecked). Front end: part-page.js GROUPS (5 main tabs) + SUB keys + #ppSub row, blocks keep their data-tab key (?tab= still works); part-extra.js draws #tbBox (bom), #ofBox (files), #hiBox (history) on first open and saves BOM lines with PUT /api/parts/{id}/tool-bom; parts.js History table split into card data-tab="history", bomEditor data-tab="bom" (More BOM edits). Menu: Import moved after Dashboard in the html files + auth.js. Tests tests/test_part_pages.py.
- 72b: `fixture.py` (seed: 19 Parameters fixture_* (part type assembly), 4 standard_parts elements "Fixture …", scope `fixture` (PROCESS_SCOPES, source fixture, FIXTURE_ITEMS in joining_items.py) with 19 formulas, result station_fixture). `for_assembly()` is called from assembly.run after the stations: `placed()` reads the bboxes of the parts placed in the (sub-)assembly STEP (cached), `needs_fixture` (≥ 2 held instances, groups welding / assembly, not loading / labelling / inspection), `layout()` (plate, pads, locators, clamps as boxes in the assembly frame; `_stacks` merges touching pieces, `_inside` ≥ 50 % → located by host; upper parts get posts outside the base-level outline with arms), `bom()`, `cost()` (sub-trace grafted fx{n}:, copies = st{n}:parallel) → node fixtures_cost unless piece_inputs.fixture_cost is typed. out["assembly"]["fixtures"] (layout, bom, each, total, copies, inr), fixture_typed, fixture_cost. Outputs from the latest stored version (`stored()`): GET /api/parts/{id}/fixtures, /fixtures/{no}/step|pdf|dxf, /fixtures/bom.xlsx, /fixtures/pack.zip. leader: KINDS + "fixture", `fixture_lines()` → build_plan source_key fixture:{part}:{station} (typed: fixture:{part}), capex.fixture_inr. output_pack: part_type "assembly" for is_assembly, CATALOGUE["assembly"]. assembly_pdf section 6. UI tab "fixture" (part-page.js TABS, AssyTab fixBox). Tests tests/test_fixture.py.
- 71b: `forging_die.py` (seed: 3 Parameters, 7 new + 4 CHANGED forging formulas only if still the 71a text, 4 inputs incl. deep_half_mm from forging.parting(), 49 Design rules part type forging + FEA_VALUES 700 MPa / 0.2 mm; `designs()` = finisher / blocker / fuller / trim or flat; `cost_lines` splits die_set_cost for production data; `context()`), `forging_draw.py` (forging_pdf, sequence_pdf, stages), `forging_sim.py` (fill check slices, lap only inside slices; png / video / pdf). register `_tool_designs_build` forging branch + forging PDFs in the release ZIP; fea PART_TYPES forging, force = forging force. API /api/parts/{id}/forging/{drawing|sequence|fill}.pdf, /forging/fill, fill.png / fill.video. Tests tests/test_forging_die.py; audit forging branch.
- 69 (PR 97): gross weight from the actual tool design, no runner % / yield %. `feed_weight.py`: Mould systems rows system
  **feed** (seed, EXAMPLE) per type → `feed_g` = feed_cm3 × density ÷ cavities (plastic sprue cone A plate + ½ clamp, runner Ø ×
  cavities × max(layout runner_len_mm, runner_min_len_mm), gates; hot runner 0; die casting biscuit from a sized shot sleeve
  `feed_sleeve_d` (sleeve_fill_pct, sleeve_len_d_ratio, sleeve_d_min_mm ≤ shot_sleeve_d_mm) + runner + gates + overflows; foundry
  sprue × cope (a_plate) + runner + ingates + risers; EPS / blow 0). Facts from `register._tool_compute` (cavities, layout, base,
  hot runner) via `mould_facts`; `_trace_rows` traces only the rows feed_g needs (nodes feed:*). Sheet: `strip()` with Strip rules
  (both feed ways, smaller pitch × width; stage dies carrier 0, progressive Parameters carrier_mm) → nodes strip:*, gross =
  strip_pitch_mm × strip_width_mm × t × ρ. Cost formulas gross_g moved only where still the old shipped text; old runner_pct /
  yield_pct inputs removed, and `rm_cost._inputs` skips inputs no formula uses (users' old rows). `register._rm_feed`; key "feed";
  typed feed_g / strip_* / blank under RM inputs win. Estimate page (`gross_weight.py`): feed_g typed (empty = 0 + note), `die`
  stage / progressive. Examples: plastic cover 64.3 → 57.8 g (₹1.19 less), DC 246 → 268 g (₹6.03 more), FG260 596 → 453 g
  (₹6.66 less), bracket 106.2 → 102.0 g. Open: family-mould parts still use their own tool's feed; 3D design shot sleeve still
  shot_sleeve_d_mm; carrier_mm EXAMPLE 0. Suite 597 passed (1 skipped: Tesseract), audit 1,424 calls 0 findings.
- To open a STEP: his CAD, eDrawings Viewer (SOLIDWORKS free downloads; not "3DEXPERIENCE Exchange", that is a SOLIDWORKS add-in),
  CAD Assistant, FreeCAD, or the app's own 3D viewer. Windows 3D Viewer opens the STL, not STEP.
- Amit's PC: kit at `D:\Project\DTC Tool and mould` (synced by OneDrive: locks left `_dtc_new_*` folders - advise moving the kit out of OneDrive and setting backup_copy_to instead; Amit makes backups himself), app on port 8100, CalculiX 2.22 `ccx_static.exe` in
  `DTC_Data\tools\calculix\calculix_2.22_4win\calculix_2.22_4win`, Gmsh in the venv. FEA limits and `fea_mesh_mm` still EXAMPLE
  (large 1000 mm moulds: `fea_mesh_mm` 25-40).
- Audit (PR 45; last re-run 12 Dec 2026 after stage 77c: 27 cases, 1,886 calls, 26 min, 0 findings): `python scripts/audit_e2e.py` drives the whole tool; FEA: iterative solver + `fea_max_elements` (a fine mould mesh had needed 6 GB) + `fea_mesh_per_circle` (core pins one element thick had bent 1.7 mm); plastic cooling: rod or plate (`thick_is_rod`) and the saving of coring thick sections (`cycle_cored_s`, part cost `core_out`); report `docs/audit_e2e_report.md`.
  Run it before every release. Many costs still use EXAMPLE rates (Master data → checklist) until I replace them.
- 27 Dec 2026: Parts list fits its frame (`.parts-list`); Status = type of part + stage + revision (`part_stage.py`, stored step revisions only; a new stage or part type
  goes there too); `DTC_Move_Projects.bat` moves the rates first when they are in the file (`pg_setup.py`, `move_rates()`, own marked login dtc_tool_design, tests/test_move_rates_pg.py).
  30 Dec 2026: a Go with risk is a record, not a change of the part's data: `output_pack.blocked_items` / `_decided` make the next pack. *Next Rev. and run*
  = `next_rev.py`: gate moved / added in `tool_inputs.gate_place` (3D, BOM, cost), a new failed Simulation 1 / 2 Rev. needs its own decision.
  Month per part (`register.cost_month`: chosen, else the month of the 3D upload) drives every cost; only the picture opens the part page. Master data, Rates and their data
  need `see_master_data` (admin; `auth.SECRET_PATHS`).

- 29 Dec 2026: shrinkage only through `shrinkage.used(part_type, part)` (part > Material shrinkage > Design rule), never `rules("shrinkage_pct")` (one exception: `side_actions.found`,
  so tool costs stay). A number column that may be blank = kind `optnumber` (kind `number` saves a blank as 0). `mould_compare.py` = the empty space of the closed mould against the part.
**Rules (always):**
- **Fix by rule, for every part - saved, selected and future (Amit, 12 Dec 2026):** every die / mould design or cost problem
  is fixed as a general rule that works for any part of that kind, never only for the part that showed it. The rule's limits
  live in master data (Parameters / Design rules, EXAMPLE until replaced), not in code. When fixing, find what kind of part
  caused it (open corners, perforation, formed holes, pressed ribs, press direction X / Y / Z, large size, many features),
  make a synthetic test part of that kind in `tests/` (never the customer's CAD), and check that new parts of the same kind
  will work - so a new part never shows the same error again. Keep pages fast for big parts (cache, no repeated 3D work).
- **Horizontal deployment (Amit, 26 Dec 2026):** any change in logic or rule must be implemented in every section that needs it,
  not only where the fault was seen. Before coding, list the places that read the same logic and change or check each one: part
  page and design analysis, RM / blank / weight, tool cost and BOM, stage plan, strip layout, stage dies AND progressive die, tool
  design 3D + drawings, stage drawings, crack check / Simulation 1, FEA, die motion / clamping, India vs country, family tools,
  exports (PDF, Excel, DXF, STEP), saved files, master data (Parameters, Design rules, Crack rules), tests, README and this
  memory. The report names each section as changed, checked (no change needed) or still open.
- No hard-coded rates or rules: every value comes from master data or a formula in master data and is traceable on screen.
- Rates are monthly and append-only; only approved rates are used; approving needs the permission *Approve rates*; new prices are drafts.
- EXAMPLE values stay flagged until replaced; never invent market data or history.
- Never overwrite `master_data/` or my data: only ADD rows (an idempotent `seed()`), never change or delete existing rows (if one must
  change, ask me first; then change it only while it is still the shipped text); then run
  `python -m backend.app.upgrade_tools fingerprints` and commit `backend/app/shipped_rows.json`.
- If main already has a feature, main wins; if unsure, ask me.
- No release ZIPs or big binaries in the repository.

**Workflow:** new branch from the latest `origin/main` → ask me the key decisions before coding → one commit per feature with tests
(`tests/`, helpers `add_part` / `project` in `tests/test_rm_cost.py`) → the full `python -m pytest tests -q` must pass → check the UI in a browser
(Playwright, Chromium at `/opt/pw-browsers/chromium`, or `run`) and look at the PDFs / drawings (`pdftoppm`) → README section + ROADMAP row →
push, open ONE PR, do not merge unless I say.

Start with `git log --oneline -5` and the ROADMAP stage table only, confirm in 3 lines what is new since this memory, and wait for my request.
When a stage is merged, update this memory (stage list, State line) in `.claude/skills/design-to-cost-dev/SKILL.md` and `docs/HANDOFF_PROMPT.md`.

## Tool designer's checklist (sheet-metal dies, stage 74c) - check every die you change
1. Every feature of the part is made: each hole has a piercing punch + die opening (+ slug relief / escape), the outline a
   blanking / cut-off punch, each bend a forming station, a draw a draw punch + die ring + blank holder.
2. Progressive: the blank is placed as the strip layout feeds it (`sheet_layout.turned`), pilots locate the strip at every
   station after piercing (or in carrier pilot holes), a stop pin gives the first hit, the carrier is in the strip width.
3. Every punch is held (head in a counterbore / pocket, or screwed), every punch passes the stripper with a gap.
4. Holes added after a plate is listed must still be cut (`Plate.comp(live=True)` + `refresh(comps)`).
5. Run `tool_design.review(des, fp, die)`: all rows ok, and `clashes()` empty (screw threads in tapped holes are ignored).
6. Look at the 3D (tool-design.png / viewer) and the dump of component sizes and z levels before you say it is done.
7. Stage 75: stations come from `station_plan.progressive(fp, ops, idle)` - the strip layout's station count is the designed
   one (`sheet_layout.strip_layout(..., codes)`), so a new station type changes the tool cost: give the ₹ effect. A bent part
   rides on a carrier tab (notch → wipe stations → cut-off) and is piloted in the carrier; each bend group has die steel,
   wiping punch, pressure pad + springs and a flange relief / channel. Check with the example bracket, small bracket, large
   channel and plate with hole (progressive) and the bracket / channel stage dies: every review row ok.
8. Stage 77b / 77c: a ribbed part is flattened first (`tool_design.flatten_ribs`) - rib walls are never bends; a part
   flanged on both strip sides (`station_plan.progressive(...)["flange_tab"]`) hangs on a tab at its carrier-side flange
   tip and forms that flange at the last station. Check with `ribbed_panel(ribs=True/False)` in `tests/test_rib_forming.py`
   (stage dies blank / pierce / form / 2 bend; progressive review 7 of 7, no clashes, tab > 0).
   26 Dec 2026: clubbing (`die_club.club`, called only by `die_cost.plan`): the single source of which operations share a stage die; `register._layout`
   adds `stage_dies` + `clubbing` to every sheet result. Use these, never one die per operation code. Compound die = `die_compound.py`; key of a clubbed die
   = the joined keys. New limit = Parameters `club_*`. After a change here raise `design_analysis.ANALYSIS_FORMAT`.
   26 Dec 2026: turned-up slot edges are flattened by the same function (`_lipped`): such a tray is folded, not drawn. Never
   call `drawn_share` / `developed_blank` / `unfold` on the raw 3D: always on `flatten_ribs(shape, t)[0]`. Check with
   `tray(...)` in `tests/test_lipped_tray.py` (blank + pierce / form + tabs / bend; with `club: "off"` five dies; one test runs every section).
   Sizes: `geometry.box(shape)`; never `BoundBox._fromTopoDS(..., optimal=False)` and never `tessellate` the shape itself (use
   `shape.copy()`): a mesh left on it makes `BoundingBox()` 0.1 mm off and the draw punch is no longer found.
   27 Dec 2026: ribs, turned-up edges and collars have one rule, `die_forms.py`: `read()` (features, `fp["formed"]`), `tool()` (punch + insert + pad),
   `rooms()` + `relieve()` in every later die, `on_sheet()` for the reference part, `checks()` for the review. A new die type or station must call them.
   BOM quantities of forming steels use the feature `form_count` (ribs + lips + collars), never `ribs`.
   Parts list: anything slow or refused is said in `deleteNote` (always on screen), never only above the list; pages and scripts are sent with no-cache.
   The dies shown anywhere come from `register.dies_in_use`, never from `die_cost.plan` directly. Check with `tests/test_die_forms.py`.
   30 Dec 2026: `separate_inserts.py` = the one rule for separate pins / slots / ribs (Design rules `ins_*`, BOM rows "(separate inserts)", 0 cost until used); press dies =
   `die_buttons.py` (openings in the die plate, variables per die key in `tool_inputs.inserts.dies`); forging = `forging_inserts.py` (pins of finisher / blocker; `ins_cost` inside the formula `die_set_cost`, changed with his OK); fin = `fin_buttons.py` (buttons in the draw / ironing / reflare sub-die plates, from the spec, block on the Tool cost tab, `fin_fea.part_hash`); step 4 = `cast_inserts.py` (EPS / blow / foundry: rules, BOM rows, halves = blocks, mould halves, cope / drag patterns, core boxes; insert material = material of the BOM row "Round insert ..." (aluminium, his choice 31 Dec 2026); EPS vents and EPS / blow cooling lines keep clear of thin pins; read a round face only with `geometry.cylinder(face)`). Every waiting line gets its % from `frontend/wait-progress.js` (`data-wait-pct` = real number, `data-wait-s` = seconds already run);
   1 Jan 2027: the output pack takes Simulation 2 / FEA from the final step revision only (`output_pack.step_result`, `_from_step`), never runs them; Files tab and Output packs page hide older-revision simulation / FEA files. Check with tests/test_pack_takes_steps.py.
   31 Dec 2026: imported parts are costed behind (`cost_later.py`, DTC_COSTS_LATER=0 = at once, as in the tests); `register._found_actions` keeps the slide search on disk per 3D file. Nothing slow in GET /api/parts/{id}?brief=true.
   Slide search (`side_actions.py`): never an exact cut (intersect) of steel with the part - on curved faces it may never end; use `_Steel.meets` (lines) and `_bb` (fine mesh box). Check with `ring_cup()` in tests/test_curved_part_search.py.
   Join shaped steel only with `mould_features.joined` (checks the kernel's answer); a thread = `mould_design._climbs`, never "faces at different heights". Check with tests/test_footed_cup_mould.py.
   a job that stands long on one step reports in between as `fea._Steady` does.
9. Latest full suite: 684 passed, 1 skipped (~50 min, with Gmsh + CalculiX). projects_db.engine() sets a new database up under a lock (a request + the output-pack watcher thread raced). Run a scratch server only on COPIES of
   master data (COSTING_DB_PATH / MASTER_DATA_PATH), never on `master_data/` itself.
