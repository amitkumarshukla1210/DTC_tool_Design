<img src="theme/logo.png" alt="Design to Cost logo" height="42" />

# Design to Cost

**Part Cost Estimator** is the Design to Cost module that estimates **part cost, tool cost and machine size** straight
from a 3D CAD model (STEP file).
It covers four manufacturing routes:

| Part type | Process examples |
|---|---|
| Plastic | Injection moulding |
| Die casting | High-pressure die casting (Al, Zn, Mg) |
| Foundry | Sand / gravity / low-pressure casting (iron, steel, Al) |
| Sheet metal | Blanking, piercing, bending, drawing |

It's built in stages. **Stage A** reads the 3D model and works out the geometry and net weight.
**Stage B** turns net weight into gross weight, material yield and raw-material (RM) cost per part.
**Stage C** works out cavities per tool and the number of tools. The **tool cost engine** (roadmap stage 4) then sizes the
mould or die, builds its BOM and prices it process by process with the MHR and labour rate of the tool country.
Later stages build on these numbers to produce the product BOM, part cost and press tonnage.

**No rates or rules are written in the code.** They all live in two editable data files, which you change on the
**Master data** page (see [Master data](#master-data)).


---

## Stage A: what it does today

Upload a STEP file, choose the part type and enter (or pick) the material density. The page shows:

| Output | How it is calculated |
|---|---|
| **Volume** (cm³, mm³) | Exact solid volume from the CAD kernel (OpenCascade via CadQuery) |
| **Net part weight** (g / kg) | Volume (cm³) × density (g/cm³) |
| **Bounding box L × W × H** (mm) | Tight axis-aligned box around the part. L ≥ W ≥ H |
| **Projected area** (cm²) | "Shadow" area of the part seen along X, Y and Z, with through-holes removed. The largest one is taken as the mould/die opening direction |
| Surface area (cm²) | Extra: useful later for painting, plating and coating cost |
| 3D viewer | Rotate / zoom / pan the part, with its bounding box shown |

**Assumptions**
- CAD units are **millimetres** (the STEP default in almost all CAD systems).
- The bounding box follows the model's own X/Y/Z axes. Export the part in its moulding/casting orientation for best results.
- If a STEP file has several solid bodies, they are added together.

Material presets (PP, ABS, PA66 GF30, ADC12, Zamak, grey iron, CRCA, SS304 and more) fill in typical densities.
Always check against your material datasheet.

---

## Stage B: gross weight & RM cost

After a part is analysed, a **Stage B** section appears under the results. It shows only the inputs that apply to the
chosen part type, with typical starting values filled in, and recalculates as you type.

| Part type | Inputs (default) | Gross weight |
|---|---|---|
| Plastic | Runner weight % of net (15 %), purge / start-up loss (2 %) | Net × (1 + runner %) |
| Die casting | Casting yield % (60 %): biscuit, runners, overflows. Melt loss (3 %) | Net ÷ yield % |
| Foundry | Casting yield % (65 %): gating, risers. Melt loss (4 %) | Net ÷ yield % |
| Sheet metal | Thickness and flat blank L × W (**calculated** from the 3D model, can be typed over), gap between blanks (5 mm); sheet size (2500 × 1250) and edge trim (5 mm) for the nesting information | (Blank L + gap) × (blank W + gap) × thickness × density. Blanks per sheet and sheet utilisation are shown as information |

All part types also use a **material rate per kg** and a **scrap / regrind / returns value per kg**. Both are **approved rates of the
producing country** from the rate library (categories `material` and `material_scrap`, item = the material name), for the costing month.
The page has a *Producing country* and a *Costing month* box; the cost is shown in that country's currency (and in INR). Type a
rate only to replace the library rate; it is then traced as your input. Nothing is hard-coded: the steps below are rows in
**Master data → Countries, machines & formulas** (scopes `rm_plastic`, `rm_die_casting`, `rm_foundry`, `rm_sheet_metal`) and every
result on the page is clickable for its formula, inputs and sources. Only the sheet nesting search is done in code.

**Formulas**
- (These are the default formulas in master data; change a row there and every RM cost follows.)
- Returns / scrap = gross − net (runners, biscuit, overflows, risers, or the sheet skeleton and punched holes)
- Material used per part = gross × (1 + process or melt loss %). For sheet metal it equals gross.
- Material yield = net ÷ material used
- RM cost = material used (kg) × material rate
- Scrap credit = returns / scrap (kg) × scrap value
- **Net RM cost per part = RM cost − scrap credit**

**Sheet metal nesting.** Blanks are laid out in a straight grid on the sheet, and both blank orientations are tried.
The page shows blanks per sheet (e.g. 45 × 10 = 450) and the % of the sheet that ends up in parts.
Thickness is found from the most common distance between opposite flat faces of the model. The blank is the part's
L × W for a flat part. For a bent part, the developed length is (volume ÷ thickness) ÷ width.
Both are estimates, so check them against the drawing or flat pattern, especially for parts with large cut-outs or deep draws.

---

## Stage C: cavities & number of tools

The Stage C section appears after Stage B. The defaults come from master data, and the annual volume and shift pattern
are kept when you analyse the next part.

| Step | Formula |
|---|---|
| Planned hours / year | working days × shifts × hours per shift |
| Productive hours / year | planned hours × OEE. **OEE is applied once, here** |
| Cavities needed | (annual volume ÷ productive hours) × cycle time (s) ÷ 3600 |
| Fit on plate | straight-grid layout of the part footprint (across the parting plane) on the mould plate / die / flask / press bed, with spacing |
| Cavities per tool | needed, rounded up to an allowed count (`standard_cavities`, e.g. 1, 2, 4, 6, 8…), capped by what fits and by `max_cavities` |
| Tools in parallel | ceil(cavities needed ÷ cavities per tool) |
| Tools over programme | max(tools in parallel, ceil(shots over programme ÷ tool life)) |
| Machine utilisation | (shots × cycle ÷ 3600 ÷ OEE) ÷ (planned hours × tools in parallel) |

- **Plastic cycle time** is estimated from the main wall thickness: `cycle_base_s + cooling_factor × wall²` (8 s + 2 × wall² by default). Replace it with your own process or mould-flow figure.
- **Sheet metal:** a "cavity" is a part per stroke, the layout uses the Stage B flat blank, and total dies = die sets × operations.

A test checks that OEE is used only once. Halving OEE must exactly double the cavities needed, and
utilisation × machines × cavities must equal cavities needed.

---

## Tool cost: moulds and dies (roadmap stage 4)

For plastic moulds and die-casting dies, the section under Stage C on the Estimate page, and the **Tool cost** block of
every registered part, work out what the tool costs, process by process. Nothing is typed into the code: rules, machines,
formulas and rates all come from master data and the approved rate library of the **tool country**.

1. **Mould size** (mould & die database):
   - **Insert per cavity** = part L × W + 2 × `insert_wall_mm`. Height per half = part height ÷ 2 + `insert_backing_mm`.
   - **Cavity layout:** every rows × columns grid is tried. The winner needs the smallest standard mould base; ties go to
     fewer empty positions, then the squarer layout. Pocket = inserts + `insert_gap_mm` between them.
   - **Mould base** = the smallest base in *Mould bases* whose insert pocket takes the inserts (either way round). A warning
     shows if the insert is deeper than the A/B plate allows.
2. **BOM:** every *BOM element* row of the part type is evaluated with its rules (quantity, catalogue price each, steel weight
   each, hours each, amount each). Hour rules use the part's size, volume, surface area and the **Process time parameters**
   (removal rate in cm³/h, finishing and EDM rate in cm²/h, set-up hours, polished share …), for example
   CNC hours = `cnc_setup_h + part_box_cm3 / 2 / cnc_rough_cm3_per_h + part_surface_cm2 / 2 / cnc_finish_cm2_per_h`.
3. **Each line is priced** with the tool country's approved rates:

   | Part of a line | Cost |
   |---|---|
   | Steel | quantity × weight × steel rate (`tool_material`) |
   | Mould base, standard parts | quantity × catalogue price. Prices are kept in INR in master data and converted with that month's forex |
   | Machine hours (*Tool processes*: `machine_hour`) | hours × (**MHR** of the machine + operators × **labour rate** of their grade) |
   | Labour hours (`labour_hour`, e.g. design) | hours × designers × designer labour rate |
   | Per-unit processes (`unit`) | amount × rate per kg / cm² / mm / m², at least the **minimum charge per job** (cutting, heat treatment, nitriding, texture, …) |

   *Tool processes* (mould & die database) names, for each process, how it is priced, its machine, the labour grade and
   the operators per machine. Operators can be a fraction: 0.5 means one operator runs two machines. The MHR and labour
   rate are the rate engine's own traced results, so every hour opens to depreciation, interest, power, maintenance,
   floor space, consumables, overhead and labour.
4. **Try-out:** the clamp force (formula scope `tool_clamp`: projected area × cavities × cavity pressure × safety factor ÷ 1000)
   picks the **smallest machine** of the process named in Parameters → `trial_machine_process` whose tonnage takes it.
   Trial cost = trials × hours per trial × (its MHR + try-out crew) + trials × shots × shot weight × part material rate.
5. **Tool cost per tool** (formula scope `tool`, all editable):
   - manufacturing cost = steel + mould base & standard parts + processes + design + try-out
   - \+ toolmaker overhead % and profit % (on cost + overhead)
   - \+ packing % and warranty / spares % of the tool price (warranty can be switched off per tool)
   - \+ transport = tool weight × transport rate per kg
   - **Tool CAPEX** = tool cost × tools over the programme (Stage C).

   Overhead, profit, packing and warranty % are per-country library rates (category `tool_commercial`, seeded as EXAMPLE values).

**Tool country.** Each part has a *tool country*. Blank means its producing country. A mould for an Indian part can be costed
with China's rates, for example. Results are shown in that country's currency and in INR.

**On the part register.** A part you make by moulding or die casting gets a numbered **tool cost version**, just like the RM cost:
- **Cavities** follow Stage C, using the part's annual volume. Blank means Σ variant annual volume × quantity in that variant.
- **Tools over the programme** come from Stage C (capacity and tool life).
- In **Tool features and tool country** you can type over cavities, hot runner, slides, lifters, small inserts and warranty.
- A new version is made when the revision, material, process, tool country, month, features, volume or programme life change.
- Newer approved rates never change a stored version. The part says *Newer approved rates exist*: recalculate the part,
  or use **Recalculate tools** on the Dashboard for the whole project.
- The Parts list has a *Tool cost (INR)* column, filters (*Tool cost from / to*, *No tool cost yet*) and a sort.
- The **Dashboard** shows the tool & mould CAPEX against the CAPEX budget.
- The **tool cost sheet** (Excel: Summary, Cost build-up, BOM & processes, Steps, Inputs, Rates used, Example values; and PDF) is on
  the part and on the Estimate page.

Sheet-metal dies are costed die by die (stages 9, 10 and 23), foundry patterns since stage 27 and machining fixtures since stage 37.

**Example warning.** Every tool cost shown carries the red **"Uses example rates – not for negotiation"** warning while any
rate **or** master-data row it uses (machine, BOM element, tool process, time parameter, mould base, sizing rule) is still an
EXAMPLE. The warning says how many of each are left. It is on the Estimate page, the part panel, the Parts list, the
Dashboard, the first row of every sheet of the Excel exports, and a red box on the PDFs.

---

## Replace example values (roadmap stage 4b)

**Master data → Replace example values** (`/master-data/examples`) is your checklist for getting rid of every EXAMPLE value,
step by step:

- **Tiles at the top:** example rates left (of all approved rates), how many of them a stored RM or tool cost uses, example
  master-data rows left, and the % replaced so far.
- **Rates in the rate library, by category** (part materials, scrap values, tool steels, process rates per hour / per unit,
  minimum charges, machine prices, consumables, salaries, electricity, rent, interest, hours, overhead, profit, toolmaker terms,
  forex): how many are still EXAMPLE, of how many, a progress bar and the count per country. Click a category for its list: item,
  country, current value, month and *used by* (parts whose latest stored cost uses it; those come first).
  - **Replace:** type the real value. It is saved as a new **approved** version, and the old version is kept.
  - **Keep:** the example value is right; it is approved again as a real value.
  - You need your approver name once (asked on the page).
- **Master-data rows, by table** (BOM elements, mould bases, machines, time parameters, tool processes, process rates, tool
  materials, country index, sizing rules, insert rules and materials). Tables with one value (sizing rules, time parameters,
  mould base cost, densities, insert rules) are replaced right there. **Edit** opens the others in the Master data editor on
  that sheet with *Examples only* ticked. **Keep** clears the row's Example flag. Every save goes through the table's normal checks.
- Filter by country, search, or show only the rates used in stored costs. **Export checklist (Excel)** has Summary, Example
  rates and Example rows sheets.

Stored costs never change by themselves: recalculate them (part panel or Dashboard) to use the replaced values. The
*"Uses example rates – not for negotiation"* warning goes away once every value a cost uses is replaced.

---

## Master data

Open **Master data** in the page header. It has two data sets, each with a table editor, **Save**, **Undo**,
**Download Excel** and **Upload Excel**. Every save or upload is checked first. A bad value is rejected with its sheet
and row number (e.g. *"Parameters row 18, cycle_time_s: 'abc' is not a number"*), the row is highlighted, and the file
stays unchanged.

### 1. General master data: `master_data/master_data.xlsx`
| Sheet | Contents |
|---|---|
| Parameters | All Stage B / C defaults and rules per part type (`all` = every type): runner %, yields, melt/process loss, sheet size, working days, shifts, OEE, cycle time, max cavities, plate size, spacing, tool life, `standard_cavities`, plastic cycle rule, the tonnage factors (cavity pressure, safety factors) and the try-out (`trial_machine_process`, `trials`, `trial_hours_each`, `trial_shots_each`) |
| Materials | Part materials with their density and part type (family). These are the presets on the estimator and the choices on the register. **Material rates are approved rates in the rate library** (see Part RM cost) |

You can also edit this file directly in Excel while the server runs. It is re-read when it changes.
Write lists like `standard_cavities` as `1, 2, 4, 8`, with spaces, so Excel keeps them as text.

### 2. Costing database: `master_data/costing_db.sqlite`
One SQLite file holds the mould & die tables, the rate engine set-up and the country rate library. The Master data
page edits the first two; country rates are edited on the **Rates** page (see below).

#### Mould & die tables
| Table | Contents |
|---|---|
| Mould bases | Standard sizes: L × W, insert pocket L × W, A / B / clamp / support / spacer / ejector plate thicknesses, stack height, weight, cost |
| Tool materials | Core/cavity and plate steels (P20, 2738, S136, H13, 1.2343 ESR, C45, D2, BeCu): density, rate/kg, hardness |
| BOM elements | Guide pillars, bushes, ejector/return pins, sprue bush, locating ring, hot runner, cooling, slides, lifters, inserts, steel cutting, machining, grinding, polishing, heat treatment, nitriding, design, assembly. Each has a **category** (made / bought_out / process), a **material** and a **tool process**, and five **rules**: quantity, bought-out cost each (INR), weight each (kg), hours each and amount each (in the process unit, e.g. kg for heat treatment) |
| Process rates | CNC milling, EDM, wire cut, grinding, deep-hole drilling, polishing, heat treatment, fitting & assembly, design, tryout: India rate/hour (the all-in rates of the library grid) |
| Sizing rules | `insert_wall_mm`, `insert_gap_mm`, `insert_backing_mm`, `plate_floor_mm` per part type |
| Tool processes | How each tool process is priced: `machine_hour` (machine + labour grade + operators), `labour_hour` (design) or `unit` (a *Process rates by unit* row), and its cost group (cutting, machining, polishing, treatment, assembly, design, trial). The `trial` row's machine is `by tonnage` |
| Process time parameters | Per part type: CNC set-up and removal rates, EDM share and rate, grinding and polishing rates, steel density. The BOM rules use them by name |

**Every seeded row is an EXAMPLE placeholder** (`is_example` = yes, shaded yellow in Excel). Replace them with your
catalogue, supplier and toolroom values. Editing a row on the page clears its Example flag, and the *Examples only*
filter shows what is still left to replace.

**Rules** are one-line formulas, for example `max(4, ceil(cavities * projected_area_cm2 / 8))` or
`cavities if hot_runner else 0`. Allowed: numbers, + − * / ( ), comparisons, `a if condition else b`, `and / or / not`,
`ceil, floor, round, min, max, abs, sqrt`, and these variables: `cavities`, `layout_rows`, `layout_cols`, `part_l`,
`part_w`, `part_h`, `projected_area_cm2`, `part_weight_g`, `part_volume_cm3`, `part_surface_cm2`, `part_box_cm3`,
`insert_each_l`, `insert_each_w`, `insert_half_h`, `pocket_l`, `pocket_w`, `base_l`, `base_w`, `base_stack_h`,
`base_weight_kg`, `hot_runner`, `slides_per_cavity`, `lifters_per_cavity`, `inserts_per_cavity`, `density`, plus every
name in *Process time parameters* of the part type. The exported Excel file has a *Formula help* sheet listing them.
Rules are checked when you save, and they cannot run any other code.

#### Countries, machines & formulas (the rate engine's logic)
| Table | Contents |
|---|---|
| Countries | Code, name and currency. India, China, Korea, Japan, Taiwan, Thailand, Vietnam, Germany and USA to start with; add more as rows |
| Machines | Technical data only: connected kW, power load factor, floor area, life, residual %, maintenance % per year, plus tonnage and tie-bar/bed size for presses. **Prices and consumables are country rates** |
| Labour grades | Operator, skilled machinist, toolmaker, designer |
| Cost formulas | Every step of the MHR, labour rate, RM cost and tool cost as a formula, e.g. `depreciation = depreciation_per_year / annual_hours`. Exactly one row per scope is the final result. Tool scopes: `tool_clamp` (clamp force for the try-out machine) and `tool` (try-out, overhead, profit, packing, transport, warranty, tool cost, CAPEX) |
| Formula inputs | Where each variable comes from: a country rate (category + item; `{machine}` / `{grade}` / `{material}` are filled in), a machine field, a Parameters row, a part value (RM) or a tool engine value (`source = tool`: steel, bought-out, process and design cost, tool weight, shot weight, try-out MHR and crew, …). Money inputs are converted to the costing country's currency with that month's forex rates |

Change a formula here and every MHR changes with it. Saves are checked first: unknown names, a formula that depends on
itself, or a missing final result are refused with the row number.

**Back up your data:** both files are in the `master_data/` folder. Copy that folder, or use *Download Excel*, before
big changes.

---

## Part register & project dashboard (roadmap stage 1)

**Dashboard → + New project** (code, name, customer, CAPEX budget) and **+ Variant** (e.g. STD, with target BOM
cost and annual volume). **Edit project → Delete project** removes a project with its variants, BOM, parts, revisions,
cost versions and CAPEX lines: type the project code to confirm. It is refused while one of its parts is used by another
project (in its BOM or moulded into its part), a backup ZIP `dtc-before-delete-<code>-<time>.zip` is made first (restore
it with `backup.py --restore` or `DTC_Restore.bat`), and in server mode only an admin may delete.

**Remove or delete a part** (Parts → open the part → bottom of the details form):
- **Remove from project BOM:** takes the part out of the BOM of every variant of its project. The part stays in the parts list with its files and costs.
- **Delete part:** removes it from the register: revisions, RM / tool / part cost versions, suppliers, BOM lines and its tool CAPEX line.
  - Type the part code to confirm.
  - A backup ZIP `dtc-before-delete-<code>-<time>.zip` is made first.
  - It is refused while the part is moulded into another part.
  - Who may do it: *Admin → Users, roles & permissions → Delete parts* (approver by default).

**Every table has column filters:** the ▾ in a column header opens a search box and the column's values as tick boxes
(multi-select, with Select all, Clear all and Reset). Filters on several columns combine; *Clear all filters* above the
table shows every row again. The heading text and its ▾ sit side by side, centred on one level in every column; in the
parts list the long headings (Volume, Net RM cost, Tool cost) go on two lines. Then bring in the parts on **Import**:

- **3D file (part or assembly):** upload a STEP file. An assembly is split into its parts automatically:
  - The tree shows every part with a thumbnail, its quantity in the parent and its total quantity.
  - Repeated parts (4 identical pins) become **one part with quantity 4**.
  - Parts that only look identical (same volume, area and size, different name) are **flagged as look-alikes** and
    kept separate, for you to decide.
  - Tick the parts to register. For each one, set the code (blank = generated from the pattern in master data, e.g.
    `SCT26-0001`), name, material, process and sourcing (Make / Bought-out / Existing / Not required).
  - The process is **suggested, with its reason** (click *why?*):
    1. **Material first.** Its part type in Master data → Materials sets the family: plastics → moulding,
       ADC12 / aluminium alloys → die casting, cast iron → foundry, steel / aluminium sheet grades → sheet metal.
    2. **Then geometry**, by rules in Part register setup: main wall, how much of the surface is at that constant
       wall, bends, fill ratio, size.
    3. **Then inserts:** moulded-in inserts turn it into *insert moulding* or *insert die casting*.

    Choose the material in the tree and the suggestion updates. It is a proposal, so please check it.
  - **Moulded-in inserts are detected.** A smaller part that is largely enclosed by a bigger one in the same
    assembly (e.g. brass threaded inserts in plastic bosses) is listed under its body for you to confirm. A
    confirmed insert becomes its own part (bought-out by default) linked to the body with its quantity. It is not
    a BOM child, because the body is one moulded part.

  Each part's own STEP file and thumbnail are stored, and the BOM tree is added to the chosen variant.
  Re-importing an unchanged assembly creates no new revisions.
- **Excel bulk upload:** download the template, fill one row per part (code, name, rev, file name, material,
  process, sourcing, volume, programme life, target cost, variant, parent part, quantity, what changed), then upload
  it together with the STEP files or a ZIP. Files are matched by name.
  - Rows without a file are registered as **File missing**.
  - Every row is checked first, so nothing is saved if any row is wrong. The error names the row.
  - Insert rows name their moulded part in `insert_of_part_code`, with `insert_quantity` and the bought-out price
    (`unit_price`, `price_currency`, `price_source`, `price_month`).

**Parts** is the register: search by code, name or material and filter by project, process, status, sourcing, rev,
target cost range or *file missing*, with paging and Excel export. Click a part to:
- edit its details (every change goes into its **history**: old → new, who, when)
- see the current revision's geometry. **Volume**, **net weight** (volume × material density from master data) and
  **projected area** are clickable for their trace.
- see the **suggested process and why**, and use it with one click
- **link moulded-in inserts:** an existing part code, or a new insert part with its material, its own 3D file or a
  simple shape with dimensions (pin, bush / threaded insert, hex nut, strip), and its price, source and month.
  The weight is then shown as **body weight + insert weight = total weight**, each with its full trace.
- set the **bought-out price** of any BOP part (price, currency, source, month, example flag)
- download each revision's STEP file
- **compare two revisions side by side**
- upload a **new revision** (old revisions are kept)
- see where the part is used

The insert-moulding rules for the later stages are already in **Master data → Part register setup → Insert
moulding rules** (all EXAMPLE values):
- loading time, manual and robot
- shuttle / rotary-table share
- pre-heat limit
- vertical machine and robot thresholds
- inserts per shot, which caps the cavities
- locating pin, magnet and pocket costs
- weld-line, stress and insert-shift risk limits
- extra rejection
- insert handling %

The mould concept (stage 5), simulation (stage 6) and part costing (stage 8) will use them.

**Dashboard** shows, per project:
- parts, file missing, open corrections, CAPEX budget and targets
- variants with target BOM cost
- the BOM tree
- parts by status, process and sourcing
- **Export PDF** (project summary) and **Export Excel** (part register)

The RM cost (stage 2) and the tool & mould CAPEX against the budget (stage 4) are on the dashboard; the full BOM cost comes with part costing (stage 8).

**Where your data lives:**
- `data/projects.sqlite` holds projects, parts, revisions, BOM and history.
- The storage folder holds the CAD files and thumbnails, each stored once by checksum. It is `storage/` by default;
  change `storage_folder` in Master data → Part register setup → Register settings, e.g. to a network drive.

Both are **your company data**: they are not committed to GitHub, so back them up. The project tables also run on
PostgreSQL later: set `DATABASE_URL`, e.g. `postgresql+psycopg://user:password@server/dtc`.

---

## Part RM cost on the register (roadmap stage 2)

Every part of the register that you **make** (moulding, die casting, foundry, sheet metal) and that has a material gets a
**raw-material (RM) cost**. It is the Stage B calculation, run on the part's current revision:

1. **Net weight** = CAD volume × material density (body only for an insert-moulded part; inserts are costed in stage 8).
2. **Gross weight, returns, material used, yield, RM cost, scrap credit, net RM cost** from the `rm_<family>` formulas in master data.
3. **Inputs** come from three places, each shown in the trace:
   - the **rate library**: the approved material rate and scrap value of the part's producing country for the costing month;
   - **Master data → Parameters** of the family (runner %, yield %, losses, sheet size, gap, edge);
   - the **3D file**: net weight, sheet thickness and flat blank (estimated; check them against the drawing).

   Type any of them over in the part panel (**RM inputs, country and month**); it is then traced as your input.
4. The result is stored as a numbered **RM cost version** with its full trace and the rate versions it used.

**When a new version is made.** Automatically, when something the result depends on changes: a new revision, the material, process,
sourcing, producing country, costing month, your typed inputs, or the inserts. If nothing changed, no version is made. Versions are
never overwritten.

**New rates do not change old costs.** Approving a newer rate leaves every stored cost as it was. The part then shows *Newer approved
rates exist* with the old and new value of each rate, and you click **Recalculate with latest rates** (the Dashboard has
**Recalculate RM** for a whole project). The same notice appears when you change a formula in master data.

**Who gets an RM cost.** Not assemblies, and not bought-out / existing / not-required parts (those show their bought-out price). Machined
parts get the RM of their bar stock (stage 37). A part without a material, a density, a 3D file or an approved rate shows
exactly what is missing; the weights are still shown, and nothing wrong is stored.

**Where it appears.**
- **Parts:** *Net RM cost (INR)* column, filters *RM cost from / to* and *No RM cost yet*, sort by highest RM cost, and in the part
  panel the full RM block (clickable values, versions, Excel and PDF cost sheet).
- **Dashboard:** *RM cost* per variant = Σ (total quantity × net RM cost) over the BOM, its share of the target BOM cost, and the
  number of parts still without an RM cost. It is labelled **raw material only**: process cost comes in stage 8.
- **Estimate page:** *Open in Estimate* on a part loads its STEP file, material, country and typed inputs without uploading again;
  **Save to part** stores the inputs you changed and makes a new version.
- **Exports:** the **RM cost sheet** of a part (Excel with Summary, Steps, Inputs and Rates used sheets, and PDF) and RM columns in the
  Parts Excel export and in the project PDF.

**Producing country.** Each part has an optional producing country; blank means the default in **Master data → Part register setup
→ Register settings → default_country** (India). Material rates are seeded for India only (EXAMPLE values). Rates for the other countries
are seeded in stage 3 (see below); a part set to a country with a missing rate says which rate is missing.

**Material rates moved.** `rate_per_kg` and `scrap_rate_per_kg` are no longer in the *Materials* sheet. Their values became EXAMPLE
approved rates for India (month 2026-10, approved as "Example seed"). Set your own on the **Rates** page, or import them from Excel. An older
`master_data.xlsx` that still has the two columns can be uploaded; the columns are ignored and the upload tells you so.

---

## Material & process rates by country (roadmap stage 3)

Open **Rates → Material & process rates**. It is a grid of item × country (India, China, Korea, Japan, Taiwan,
Thailand, Vietnam, Germany, USA) for the costing month. Choose what to see, in the country's currency or in INR:

| Group | Items | Charged per |
|---|---|---|
| Part materials, and their scrap value | ABS, PP, PA66 GF30, ADC12, CRCA, SS 304, aluminium, copper, … (22) | kg |
| Tool steels | P20, 2738, S136, H13, 1.2343 ESR, D2, SKD11, mould base steel, C45 / S50C, BeCu | kg |
| Processes per hour | CNC milling, EDM, wire cut, grinding, deep-hole drilling, polishing, heat treatment, fitting, design, try-out | hour |
| Processes per unit | heat treatment and vacuum heat treatment, cutting | kg |
| | wire cut | cm² or mm of cut |
| | polishing, mirror polishing, texture / etching, nitriding, hard chrome | cm² |
| | painting | m² or unit |
| | transport | kg |
| Minimum charge per job | for the per-unit processes that have one | job |

- These are **ordinary rates in the rate library**: approved, versioned by month, with source, history and trend.
  Click a value to see all of that. Small grey text under a value is the INR value and the difference against India.
- **Master data holds the list, the unit and the India value**; the other countries are derived:
  - *Tool materials* and *Process rates* (India rate per kg / per hour) and the new *Process rates by unit*
    (what it is charged per, India rate, minimum charge per job) are in **Master data → Mould & die database**.
  - *Country rate index* is in **Master data → Countries, machines & formulas**. It gives each country's price level
    against India (India = 1) for part materials, tool steels and processes.
- **Proposing rates.** A country's rate = India rate × index ÷ forex (INR per unit of its currency), rounded to 3
  significant digits. *Propose missing rates from India × index* saves **drafts** for review, only where a country has no
  version of that rate yet. It never changes an existing rate. If a country has no index row or forex rate, it is skipped
  and the message says why.
- **First set-up.** The India values that were in Master data became the first approved version (source "Moved from
  Master data in Stage 3"). The other 8 countries are approved **EXAMPLE** values from the indices (all marked •).
  Replace them with supplier quotes or market rates (**New version** in the Rate library, or Excel import as drafts).
- **Example-rate warning.** Any cost that uses a rate still marked EXAMPLE shows a red banner
  **"Uses example rates – not for negotiation"**: on the Parts list and part panel, the Dashboard, the Estimate page
  (RM cost and tool cost) and the Rates page (machine & labour rates). The same banner is the first row of every sheet
  of the Excel exports (RM cost sheet, part register) and a red box on the PDFs (RM cost sheet, project summary). It goes
  away when every rate used has been replaced by a real approved rate.
- Because part-material rates now exist for every country, **a part set to another producing country gets its RM cost
  straight away** (stage 2), in that country's currency and in INR.
- The tool cost engine (stage 4, see *Tool cost* above) prices moulds and dies with these country rates.

---

## Mould concept v1 (roadmap stage 5)

On a part's panel (plastic / die casting) open **Mould concept** and press *Analyse*. The 3D model is ray-cast along X, Y and Z:
faces shadowed along the opening direction are undercuts. The axis with the least undercut is proposed; undercut regions
facing outward become **slides**, inward ones **lifters** (plastic only). *Use … in the tool cost* saves them as the part's
slides / lifters and recalculates. Gate, runner, cooling, ejection and insert proposals are the first matching row of
**Mould & die database → Concept rules**; thresholds are `undercut_*` rows of Sizing rules. All are EXAMPLE values and
all results are proposals to check.

## Simulation & analysis v1 (roadmap stage 6)

On a part's panel (plastic or die casting), open **Simulation & analysis** and press *Analyse*, or download the **PDF report with maps**.
- **Maps** (ray casting on the 3D model): wall thickness per face, draft angle to the opening direction, sink-risk
  (thicker than `sink_ratio` × wall), thin walls (below `thin_ratio` × wall) and undercuts.
- **Cycle time**: cooling (plastic: centre-line formula with diffusivity, melt / mould / eject temperature) or
  solidification (die casting) + fill + open / eject + insert loading (Insert moulding rules, less the share a shuttle hides).
- **Clamp force** = projected area × cavities × cavity pressure (from flow length ÷ wall) × safety factor. The smallest
  machine of `trial_machine_process` with enough tonnage is selected.
- **Corrections required**: low draft, sink risk, thin walls, undercuts, no machine large enough, cycle above plan.

Every formula is a row of **Mould & die database → Simulation rules**, evaluated in order (each may use the ones above
it, Parameters and Insert moulding rules; `log` and `exp` are allowed). All rows are EXAMPLE values. This is a quick analytical
estimate; the filling, pressure and defects come from the **Flow simulation** (stage 39).
Large STEP files are tessellated once per server process and reused by the concept, simulation and process-parameter
cards. An unchanged simulation is also reused for its report, video and process settings; a new revision or changed
master-data input triggers a fresh calculation. The first run on a detailed model can still take a minute.

**Thick sections: rod or plate, and the saving of coring them (audit after stage 56).** The cooling time is worked out for the
thickest section (95th percentile of the measured wall). From the middle of that section the simulation also measures its width
across, in two directions: about as wide as thick (`thick_width_ratio` ≤ 1.6, e.g. a solid boss column under a threaded insert)
is a **rod**, which cools from all round (Simulation rules `cool_shape_factor` 23.13, `cool_log_factor` 1.602); anything wider is
a **plate** (π², 4/π, as before). Example: the insert-moulded housing's Ø10 × 12 mm boss columns: cooling 93 s instead of 192 s,
cycle 98 s, part cost ₹26.78 instead of ₹37.83. The *Core out thick sections* correction now gives the cycle if the section is
cored to the nominal wall (`cooling_cored_s`, `cycle_cored_s`), and the part cost shows the **design saving** worked out with the
same part cost formulas (housing: cycle 17 s, ₹17.82, **₹8.95 less per part**). All rows EXAMPLE.

## FEA line by line, Stop, Release (25 Dec 2026)

- **Decision per failed line** (`fea_decisions.py`, table `fea_decisions`, append only): *Do correction* or *Go with risk* (reason, one for many lines).
  *Do correction* is offered where the software has a correction (bottom shoe, B plate, over-stressed insert); a die plate has none.
  Tool BOM, cost and output stay blocked until each failed line has passed or goes with risk.
- **Only changed lines are calculated again**: a line keeps its result while shape, size, steel, support and outline (`fea.line_of`) are the same.
  Before, any new tool design revision made every line out of date. *Run all lines again* is still there.
- **Stop / Start again**: Stop ends the mesher and solver; finished lines are stored as they come and kept; a stopped check is not restarted by itself.
- **Time**: a mesh that ran into the 5-minute limit on this PC is not tried again at that size (30 days). A part that cannot be meshed coarser
  goes on up to 30 minutes instead of ending without a result.
- **Release tool design** (`POST /api/parts/{id}/tool-design/release`) replaces the Design loop table; *Open again* needs a reason. The old status history is kept.
  Dashboard and leader view: *Open corrections* = parts with a check failed at its latest revision and no accepted risk.
- Press tools show *Simulation 2 · Not needed*; Tool BOM comes before Tool / mould cost. Tests: `tests/test_fea_decisions.py`.

## Design loop (roadmap stage 7; its table was replaced by the Release button on 25 Dec 2026)

Each part's panel has a **Design loop** card: the status flow, *Move to* (the allowed next statuses, plus **↩ Back to** any
earlier status, e.g. a forgotten Concept tool step; a step back always needs a comment and shows as ↩ in the timeline) with a comment,
and the timeline of status changes and revisions (who, when, why, days in each status). The rules are columns of
**Part register setup → Part statuses**: *Allowed next statuses*, *Comment required to enter* and *Status after a new
revision upload* (e.g. Corrections required → Revised when the corrected model is uploaded). In the Simulation card,
*Put this result in the Design loop form* proposes Corrections required (with the corrections as the comment) or
Simulation OK. Tick two revisions to compare them side by side, including their latest RM and tool cost.

## Part cost (roadmap stage 8)

On a part's panel, **Part cost** shows the piece cost once the RM and tool cost of the current revision exist:
RM + process cost ((MHR of the machine the tool's clamp force selects + operators × operator labour rate) ÷ parts
per hour) + secondary operations + inserts (BOP price × quantity + handling) + rejection (with the inserts lost) +
overhead + profit + packing + tool amortisation (tool CAPEX ÷ annual volume × programme years) + logistics
(weight × transport rate). Insert loading time per shot is added to the cycle. Click any value for its trace,
down to the electricity rate inside the MHR. Type over cycle time, cavities or secondary operations %, then
*Save and store* for a new numbered version (old versions never change); Excel and PDF carry the full backup.
The steps are Cost formulas of scope **piece**, their inputs Formula inputs of that scope (Parameters, the rate
library or values worked out by the app: see the Formula help sheet). All are EXAMPLE values.

**Cycle time in the part cost (stage 42).** The cycle time is **the calculated one by default**, never the target of
Parameters → `cycle_time_s`. Moulds, dies, EPS and blow tools use the cycle of the part's simulation (fill + cooling + open / eject,
insert loading), the same number as on the Simulation card and the Process parameters sheet. Sheet metal uses strokes per part
÷ press speed: one stroke for a progressive die, one per operation for multi-stage dies, with the Design rules `press_spm`,
`press_spm_manual` and `press_spm_draw_factor` (slower for drawn parts; EXAMPLE values). Type your own cycle time on the part (or
change it from the traceability panel) to override it; clear it to go back to the calculated one. If the cycle cannot be
calculated (for example no simulation for the part), the target of Parameters is used and the trace says why. Stored part cost
versions never change: the part shows that inputs changed and you recalculate on purpose.

## Sheet-metal tools I (roadmap stage 9)

For parts whose process is sheet metal, the **Sheet-metal tools** block on the part panel reads the 3D model (thickness, holes,
bends, blank) and proposes the **operation sequence** (blanking, piercing, drawing, bending, trimming), the **force of each
operation** (perimeter × thickness × shear strength, bend and draw formulas), the **tonnage** with the press safety factor, the
**smallest press** (Machines whose process is `press_machine_process`) and **formability checks** (bend radius, hole size,
draw ratio, springback). *Progressive* puts all operations in one die (one press); *multi-stage* gives each operation its own
press. The die type follows the part's process (progressive / multi-stage); the block also shows what the rules suggest
(volume, size, draw depth). Edit the die type, draw depth, bend radius or the operation list per part and save.
Everything is data in **Mould & die database → Sheet materials, Sheet operations, Sheet rules, Sheet checks** and the sheet-metal
Parameters; all rows are EXAMPLE values.


**Operations in order** (Sheet-metal tools block on the part): the current sequence is listed (the suggested one, or yours), with ↑ / ↓ to reorder, ✕ to remove, *Add operation* and *Reset to suggested*; *Save and recalculate* stores it.
## Sheet-metal tools II (roadmap stage 10)

The **Sheet-metal tools** block also shows the **blank** and the **progressive strip layout**. A flat part gets its real outline and
holes; a bent part the developed rectangle (the blank estimate: bend lines and hole positions need a real unfolder, e.g. the FreeCAD
SheetMetal workbench). The strip is worked out for the blank fed along its length and along its width; the better material
utilisation is shown: pitch = blank along the feed + bridge, strip width = blank across + 2 edge margins, stations = operations +
idle stations, pilots. The formulas are **Mould & die database → Strip rules** and sheet-metal Parameters (EXAMPLE values).
Downloads: **Blank DXF** and **Strip DXF** (CUT layer, dimensions) and the **Tool pack PDF** (dimensioned blank, strip layout, simplified
stage sketches, forces). The stage sketches show the flat blank (with holes once pierced), not formed shapes.

## Country comparison and landed cost (roadmap stage 11)

On a part's panel (plastic / die-cast / sheet-metal parts with a tool), **Country comparison and landed cost → Compare all countries**
costs the part **and its tool as if made in each country** (that country's approved material, machine, labour, power and process rates,
through the same RM, tool-cost and part-cost engines). The **ex-works** price (part cost without local logistics) is shown in the local
currency, USD and INR. For imports into India it adds **freight** (sea or air per kg × weight), **insurance** (% of ex-works + freight)
= CIF, **Basic Customs Duty** (by HS code and origin; the FTA / preferential rate of JP, KR, TH, VN is used when you keep the box
ticked), **SWS** (% of BCD), **IGST** (on CIF + BCD + SWS; the credit is shown separately when `igst_claimable` is 1), **clearance** and
**inland transport** → **landed cost in INR**. The forex effect (± `fx_scenario_pct`, 5 %), a stacked bar chart and the cheapest country are
shown; Excel and PDF carry the full data and the rate versions used. HS codes: **Mould & die database → HS codes**. Duty, freight and
import rates are approved versions in the rate library (categories `duty`, `freight`, `import`). All are EXAMPLE values;
check the tariff heading and rates with your customs broker.

## Monthly rate update (roadmap stage 12)

**Rates → Rate review → Fetch now**, or the GitHub Action *Monthly rate update* (1st of each month 05:17 UTC; also *Run workflow*), fetches:
- **Forex** from the ECB euro reference rates (USD, EUR, CNY, JPY, KRW, THB as INR per unit; TWD and VND are not published by the ECB and stay manual).
- **Price index** (World Bank WDI, consumer prices, annual; Taiwan is not published) and from it **index-based proposals**:
  new rate = last approved rate × (latest index ÷ index of the year it was approved). Which rate categories get proposals is
  **Mould & die database → Update rules**. Rates still marked EXAMPLE are left alone (replace them first, see *Replace example values*).

Everything arrives as a **Draft** with its source link and fetch date; nothing is approved automatically. If a source fails the
reason is written to the **Update log** (Rate review tab), the last approved values stay in use and costing is not affected.
The Action opens a pull request with the changed `costing_db.sqlite`; it needs *Settings → Actions → General → Allow GitHub Actions to create and approve pull requests*.
The same run works from the command line: `python -m backend.app.rate_update`.

## Project leader view (roadmap stage 13)

The project dashboard now starts with the **Project leader view**:
- **BOM cost vs target** per variant: Σ quantity × the part's latest stored part cost (parts we make) or its bought-out price; moulded-in
  inserts are inside their body's cost. *Recalculate part costs* refreshes every part after rates change.
- **CAPEX**: tool & mould CAPEX (stored tool costs), **machine CAPEX** (machine type chosen by each part's clamp force; hours = annual volume
  ÷ parts per hour ÷ OEE, divided by the hours one machine runs per year, rounded up per type; price from the rate library), other lines,
  total against the budget.
- **CAPEX plan**: *Add lines for costed tools and machines* creates one line per tool and machine type (amounts refresh, your supplier, dates and
  payments are kept); add other lines by hand. Set the project's **SOP date** (Edit project): each line's payment milestones
  (**Part register setup → CAPEX payment milestones**: share % and weeks before / after the need-by date) get due dates; tick a milestone when paid; overdue ones are flagged.
  Cash-out by month and totals by supplier and country follow.
- **Open corrections** from the design loop, and the consolidated **Excel and PDF** (summary, BOM cost, machines, plan, payments, timeline).

## Harness & PCB BOM extraction (roadmap stage 14)

Open **Harness & PCB** in the header and upload a file:
- **Harness**: a KBL or VEC **XML** export (wires are grouped by part, colour and cross-section with their count and total length; connectors, terminals,
  seals, sleeves, tapes, clips, grommets and labels are counted), or a **text PDF** drawing with a BOM table (the header row must name a quantity or part number
  column). Scanned PDFs, scan images and DWG/DXF drawings are described in the next section.
- **PCB**: a BOM **CSV or Excel** from KiCad, Altium or any tool (designator column plus two of value, footprint, quantity, part number), an optional **pick-and-place
  (CPL) CSV** (placement count, board extents, cross-check with the BOM) and the bare-board data you type (layers, thickness, width, height). SMT / THT is
  taken from the BOM column or guessed from the package name (guesses are marked).
- **Review**: every line has a confidence and the reason it is lower (no part number, quantity differs from the designators, category guessed, ...). Lines under 0.8 are
  yellow; editing a line sets it to 1. Add or remove lines, *Mark reviewed* (reopened by any later edit), export to Excel. Changes are in the history.

The XML reader follows the KBL / VEC structure by element names and was built and tested with small hand-made samples, not with your real exports:
check the first real file and tell me what differs. Costing is in the next section.

## EPS (thermocole) moulds and PET stretch blow moulding (roadmap stages 18 and 19)

Two more part types run through the same stages as injection moulding; pick the material and the process follows (*Master data → Materials*, part type `eps` or `blow`):

- **EPS shape moulding (thermocole)**, process `eps_moulding`: foam weight = CAD volume × foam density (e.g. 20 kg/m³ = 0.020 g/cm³); bead cost per kg with trim and fines;
  **tool** = aluminium cavity and core blocks in a steam chest (Mould bases series *Steam chest*), steam vents (count from the surface area), fill guns, ejectors, valves and fittings; the
  **steam pressure** times the projected area sets the locking force that picks the EPS moulding machine; **steam** per kg of part is added to the part cost (Parameters `steam_kg_per_kg_part`, rate `utility / steam_per_kg`).
- **PET stretch blow moulding (bottles)**, process `stretch_blow_moulding`: bottle weight = **outer surface × average wall × density** (a bottle is a thin shell, so the CAD volume is not used; wall = Parameters `blow_wall_mm`, or type `wall_mm` under RM inputs for the part);
  **tool** = blow mould (aluminium cavity halves, base and neck inserts, vents, cooling, stretch rod and blow nozzle per cavity) in a blow-mould holder; blow pressure × projected area picks the stretch blow machine; the
  **preform** is an ordinary plastic part (*PET preform grade*, injection moulding, high cavity count) and its injection conversion is added to the bottle's cost as a share of the resin cost (Parameters `preform_conversion_pct`, example 28 %):
  cost the preform as its own part to replace that share by your real preform price.

All new rows are EXAMPLE values (machines EPS-1000/1400/1800 and ISBM-2C/4C/6C/8C, materials, aluminium 7075 / 6061, bases, BOM rules, cycle times, steam and resin rates for 9 countries, HS 3923). The country comparison and landed cost, the part cost and the project view work
for them unchanged. The concept and simulation cards (opening direction, undercuts, wall and draft maps) are for plastic injection and die casting only.

## Developed blank for the best material yield, and the simulation result in the design loop (roadmap stage 25)

**Blank of a bent sheet-metal part.** The blank is worked out from the 3D model for the best material yield. Material
yield = flat part area ÷ blank area; holes are added back, because they are punched out of the blank.

| Part | Blank |
|---|---|
| Flat part | Its own length × width |
| Bends all running the same way (L, U, Z, channel, angle bracket) | A **developed straight strip**: width = the part's size along the bend line, length = flat area ÷ width. The L / U shape is then formed in a **bending stage**, which the operations include. |
| Bends both ways (tray / box) | (L + 2·H) × (W + 2·H), corners notched |
| Mostly one way (≥ 90 % of the sheet area) with small tabs, ribs or embossings the other way | Still the developed straight strip |

Before, a bent part kept its formed width. For an L bracket 300 × 100 mm made from a 20 mm strip, that gave a 300 × 100
blank at 26.5 % yield; the developed strip is 398 × 20 at about 100 % (gross weight then adds only the gap between blanks).

**How the bend line is found:**
- Rounded bends: coaxial cylinder pairs one thickness apart (hole walls are not bends).
- Sharp-cornered models: where two sheet faces with different normals meet. A sheet face is one with a twin face one thickness away; edge and side faces don't count.

The *Sheet-metal tools* block shows the options with their yield, the chosen one ticked. The gross weight, RM cost, nesting,
strip layout and dies use the chosen blank, and the RM / tool cost asks for a recalculation when it changes. Other sizes can
still be typed under RM inputs.

**Downloads, stage-wise (sheet-metal dies).** The *Dies suggested* table has **PDF · Excel** per die: the die (operations,
work area, die plate L × W × H, die set and plate material, press and force, cost) and its full bill of material with grade,
make and standard part numbers. The *All dies* row (and *Tool cost → Excel / PDF*) gives a dies summary plus one page / sheet
per die (Stage 1 of N, …). Blank DXF, strip DXF and the tool pack PDF stay under *Sheet-metal tools → Blank and strip layout*.

**Comparing countries.** *Country comparison and landed cost* on the part: tick the countries (or **All** / **None**) and
**Compare the ticked countries**. Each row has the part ex-works and landed in India, plus the **tool cost in the country's
currency, ex-works in INR and landed in INR** (cheapest marked). Excel and PDF keep the same countries. The *Tool country*
of the part (Tool features) is still one country: the one its stored tool cost is calculated for.

**Base material of moulds and dies.** *Mould bases* now have a **plate material** (grade from Tool materials; C45 / S50C for
the example bases, EN8 (080M40) added with an example price in every country) and a **make**. The traceability of the base
shows the material, the base weight and the plate steel value (weight × steel rate); the steel grade drop-down changes it for
this part. A base with no catalogue price (cost 0) is priced by weight: plate steel value × `base_make_factor` (Sizing rules,
2.2 = machining, pillars, bushes, screws; EXAMPLE).

**Tool BOM table on the part** is now a closed section (*Tool BOM table · optional*): grade, price and base are normally
changed in the traceability window; the table and *+ New grade / + New standard part* are inside it.

**Simulation result in the Design loop.** The Design loop card now shows the simulation result for the part:
- **Plastic / die casting:** *Run simulation & show result* opens *Tool cost → Simulation & analysis* (wall, draft, sink and undercut maps, cycle time, clamp force, machine) and runs it.
- **Sheet metal:** the forming result, from the Sheet-metal tools:
  - the blank and its yield;
  - every stage with its force and press;
  - the formability checks (bend radius, holes, draw ratio, springback), as "No corrections required" or the list of corrections.

**Put this result in the Design loop form** fills *Move to* (Simulation OK / Corrections required) and the comment when that move is
allowed from the current status. Moving from *Simulation* to *Simulation OK* then records the result in the timeline.

## Correct any value from the traceability panel (roadmap stage 24)

Click any value of a part's RM cost, tool cost or part cost: the **traceability** window opens. **⤢ Full screen** works there
and on the part window, and the choice is remembered on the PC. Below the formula or source there is **Change this value** or
**Change this formula**, with these choices:

| Button | What it does |
|---|---|
| **For this part only** | The new value or formula replaces the rate-library or master-data one **in this part's cost only**. The cost is recalculated and stored as a new version; the part cost follows. The value shows *changed for this part* with who, when and what it was. **Reset to master data** removes it. Other parts are not touched. |
| **Save for the future** | Corrects the source: a **rate** gets a new rate-library version this month (approved when you may approve rates, else a draft for the approver); a **master-data value** (Parameters, Sizing rules, Process time parameters, Tool materials, Tool processes, Machines, Mould bases, Standard parts) or a **rule / formula** (BOM element rules, Cost formulas) is changed in its master-data row and loses its EXAMPLE flag. New and recalculated costs use it; stored costs show "master data changed" until you recalculate. |

**How a number in a rule is arrived at:** a rule such as `1500 + die_l * die_w / 100` (screws, dowels & bolts) is the BOM
element's rule in master data. The numbers in it are its constants (here a base price of 1500 INR plus 1 INR per cm² of die
plate), the names are the inputs listed below it, and the notes of the element are shown. Change it for this part, or save it
for every tool.

**Steel grade from the trace:** clicking a steel rate (e.g. *Steel rate · D2*) or a line's steel cost shows at the top
**why this grade** for every BOM line using it (Grade rule with its reason, learned from your earlier parts, your choice or the
element default) and a **grade drop-down with the approved price per kg** of each grade in the tool country, showing the
difference (e.g. 520 INR/kg instead of 500, +4 %) and the make. Tick the lines, click **Use this grade for the ticked lines**:
the tool cost is recalculated and stored and the choice is learned for the next parts. Works for every mould and die.

**Mould base / die set:** clicking the mould base or die set price shows every base of that part type (size, usable area,
stack height, weight, price) with **Use for this part** (instead of the smallest that fits; a smaller one is warned) and
**+ Add a row** (saved to Master data → Mould bases, then selectable).

**Default grade, make, standard part and price per BOM element:** *Mould & die database → BOM elements* has the columns
*Material* (grade), *Make*, *Standard part* and *Price each, INR* next to the rules. Every costing recalls them as the default
of the line, unless you change it on the part. Ticking **my default** on a part's BOM line saves all four there. A blank or 0
price means the line is calculated.

## Sheet-metal dies and the tool BOM: grade, make, standard parts, learning (roadmap stage 23)

**Sheet-metal dies, stage-wise.** A sheet-metal part's tool cost (Parts → the part → Tool cost) suggests its dies from
the operations in order and the die type (Sheet-metal tools):
- **Multi-stage**: one die per operation (*Die 1: Blanking*, *Die 2: Piercing*, *Die 3: Bending (V)*…).
- **Progressive**: one die holding every station.

Each die is sized as follows:

| Value | Rule |
|---|---|
| Die plate length / width | Work area (blank, or strip pitch × stations) + 2 × `die_wall_mm` |
| Die plate height | max(`die_plate_min_mm`, `die_plate_t_factor` × thickness) |
| Die set | The smallest one in *Mould bases* (part type `sheet_metal`) that takes the die plate |

Each die then gets the BOM elements of its operations (*BOM elements → operations*):
- die plate and blanking punch (D2, from *Grade rules*);
- piercing punches (standard), punch holder, stripper and hardened backing plates;
- bending punch and V-block, pressure pad, draw punch, draw ring and blank holder;
- pilots (progressive), springs, screws and dowels;
- wire cut of the die profile and the punches, CNC, grinding, heat treatment, fitting and design.

Each die is priced like a mould: steel rates, machine hour rate (MHR) + labour, try-out on the smallest *Press* that takes the die's force × `press_safety_factor`, then overhead, profit, packing, transport and warranty. The part shows a table of the dies (operations, die set, die plate, press, cost each) and the total. CAPEX = Σ dies × tools over the programme.

**Tool BOM on the part** (every mould and die). Each line shows:
- **Grade**, suggested in this order:
  1. your change on the part;
  2. **learned from your earlier parts**;
  3. *Grade rules*;
  4. the element default.
- **Make** (from the element, the grade or the standard part).
- **Standard part** with the maker's **part number**.
- **Price each** and the line cost.

Change any of them and click **Save**: the tool cost is recalculated and stored as a new version, and the line is marked *changed by you*. *Price each* (INR) replaces the calculated cost of the line; *Reset* goes back to the suggestion. Tick **my default** to make the grade and make the master-data default of that element for every new tool (needs *Edit master data*).

**Learning.**
- Every grade, make or standard part you choose on a line is remembered per part type and element, the same part material first.
- The **next new parts** get it as their suggestion, shown as *learned · 2× · last on RF220CRLRL002*.
- A part that already has a tool cost keeps the choices it was costed with, so its cost does not move on its own.

**New grade / new standard part** (on the BOM):
- **+ New grade**: name, make / mill, price per kg and its country, density, hardness. This adds a *Tool materials* row and its price as a rate of that country. The rate is approved when you may approve rates; otherwise it is a draft for the approver.
- **+ New standard part**: code, **part number**, description, make, BOM element it fits, price and country. This adds a *Standard parts* row.

From then on both are in the drop-downs.

**Grade rules** (*Mould & die database → Grade rules*): per part type and BOM element, the first rule that applies (by order) gives the grade and the reason shown. Each rule has a condition on e.g. `programme_shots`, `annual_volume` or `t`, plus *part material contains* keywords. Examples:

| Element | Material / condition | Grade |
|---|---|---|
| Cavity / core insert | PVC, or PC / PMMA / clear | S136 ESR |
| Cavity / core insert | Glass-filled (GF) | H13 |
| Cavity / core insert | Over 1 million shots | H13 |
| Die-casting inserts | Over 150,000 shots | 1.2343 ESR |
| Die plate, blanking punch | Thickness ≥ 3 mm or over 2 million strokes | SKD11 |

Otherwise an element keeps its default grade (2738 for plastic inserts, D2 for cutting steels). All of these are EXAMPLE values to replace with your tooling standard.

## Logins, admin control and suppliers (roadmap stage 22)

**Logins are always on.** Everybody uses their own login ID; every change, approval and backup is recorded under that ID.

- **First start.** With no user yet, the app opens **First start: create the admin** (`/setup`): admin ID, full name and a
  password of 10+ characters. This page works only once; after it, everyone uses **Log in**.
- **Forgotten password** (also the admin's): at the PC that runs the app, double-click **`DTC_ResetPassword.bat`**
  (or `python -m backend.app.server_tools reset-password NAME`). The user is made active again and logged out everywhere.

**Admin** (menu, top right) shows tabs according to the signed-in user's permissions. **Users, roles & permissions** is visible only to admins; **My password** remains available to every signed-in user.

| Tab | What it does |
|---|---|
| **Users, roles & permissions** | Admin creates login IDs (user ID, full name, role, first password), changes name and role, blocks / unblocks a user and sets a new password. The last active admin cannot be removed or demoted. The same tab sets role defaults and per-user **Inherit / Allow / Deny** overrides; overrides are audited. |
| **My password** | Every user changes their own password after confirming the old one. Admins can set a new password for another user, but existing passwords are never displayed. |
| **Activity log** | Who changed what and when, newest first: projects, variants, parts (incl. status, revisions, costs, suppliers), suppliers, users, permissions, master-data and rate saves, rate approvals and backups. Filters (what, who, from, to, search), *Show more*, **Export Excel**. |
| **Backups & update** | Installed version and data folder, **Backup now**, every backup ZIP with *Download*, update reports, and—when the user has **Update the app** permission—an authenticated update action that stops and restarts the Windows kit after making a backup. |

Role defaults include project data and master-data changes (engineer), rate approval (approver), and backups / app updates (admin). A per-user Allow can grant an engineer extra authority; Deny removes an action even if the user's role normally allows it. **Managing login IDs and permissions stays admin-only.** On the Windows kit, the authenticated update button is permission-checked; `DTC_Update.bat` remains a local host-maintenance tool and is controlled by Windows access to the installation.

**Suppliers** (menu) is the supplier master:

- **Supplier code** is automatic from Master data → Part register setup → Register settings → `supplier_code_pattern` (`SUP-{seq:04d}` → SUP-0001, SUP-0002…), or typed.
- Each supplier holds:
  - name, status (`supplier_statuses`: approved / trial / blocked / inactive);
  - commodities / processes, country, city, address;
  - contact person, e-mail, phone;
  - GST / tax ID, payment terms, quote currency;
  - certifications (IATF 16949, ISO…), last audit date, capacity;
  - quality, delivery and cost scores (0–100), whose average is the **rating**.
- The list shows counts per status. Click a code to see its details, the parts it quotes for and its history. **Export Excel** gives two sheets: suppliers and part quotes.
- A supplier used by a part or a CAPEX line cannot be deleted; set it to *inactive*.
- **On a part** (Parts → part → **Suppliers & quotes vs should-cost**): add suppliers, one *main* and the others *alternate*. Each one gets its piece price, tool price, currency, quote reference and date. The quote is converted to INR with the approved forex of the quote month, and the gap to our should-cost (the part's stored part cost and tool cost) is shown in INR and %.
- **CAPEX plan** lines take the supplier from the master: type its code, e.g. SUP-0001. Its name and country go on the line, and the "by supplier" totals use it. A renamed supplier updates its lines.

## Server mode (roadmap stage 17)

Logins are on everywhere (stage 22). For a team, run the app once on a server instead of on each laptop:

```
pip install -r requirements.txt -r requirements-server.txt        # psycopg is only needed for PostgreSQL
export DTC_ADMIN_PASSWORD='a long first password'                 # optional: creates the first user "admin"; else /setup asks on first start
export DATABASE_URL='postgresql+psycopg://user:password@dbhost/dtc'
export DTC_STORAGE_FOLDER=/srv/dtc-files                          # shared folder for CAD files and thumbnails (or set it in Master data → Register settings)
export DTC_COOKIE_SECURE=1                                        # when served over HTTPS
uvicorn backend.app.main:app --host 0.0.0.0 --port 8100           # put an HTTPS reverse proxy (nginx, Caddy, IIS) in front
```

- **Logins and roles**: everybody, including admins, logs in; the admin adds users and manages role defaults and per-user overrides on **Admin → Users, roles & permissions** (user ID, role, active, groups). **viewer** reads; **engineer** changes projects, parts, costs and master data; **approver** also approves rates; **admin** also manages users. The last admin cannot be removed. Admins can reset a password but cannot view one; passwords are stored as scrypt hashes, sessions expire after 12 hours,
  changing a password or deactivating a user ends their sessions.
- **Who did what**: every history record shows the logged-in user, and an approved rate shows the approver who clicked, never a typed name.
- **Move from the local PC**: `python -m backend.app.server_tools migrate-projects --from sqlite:///data/projects.sqlite --to postgresql+psycopg://...` copies all project data into an empty
  database (ids are kept); copy the `storage/` folder to the shared folder; `server_tools create-user NAME --role ...` and `server_tools check` help with set-up.
- **Not changed**: the costing database (rates, formulas, machines, mould and sheet tables, `master_data/costing_db.sqlite`) and `master_data.xlsx` stay files on the server (one web process, a few
  dozen users is fine; back them up with the database). `GET /api/server/health` reports mode, database kind and whether the storage folder is writable.

The migration is the checked copy of `projects_copy.py` (tested on PostgreSQL 16, December 2026).

## Scanned drawings and DWG (roadmap stage 16)

The Harness & PCB page also reads:
- **Scanned PDFs and images** (`.pdf` without text, `.png`, `.jpg`, `.tif`) with **Tesseract OCR** (open source). Pages are rendered at 300 dpi, Tesseract returns word boxes,
  the words are put into rows and cells, columns follow the header row (the same header words as a text PDF), and every cell keeps its OCR confidence: a line is as sure as its least
  sure word, so doubtful numbers turn yellow in the review table. Use straight, dark, 300 dpi scans; check every number in the yellow lines.
- **DXF** drawings: the text (TEXT, MTEXT, block attributes) is put into the same row / column grid.
- **DWG** drawings: converted to DXF first with **ODA File Converter** (free, proprietary licence) or **LibreDWG** (`dwg2dxf`, GPL), then read as DXF.

Nothing is bundled. Install Tesseract (Windows: the UB Mannheim installer; Linux: `apt install tesseract-ocr`) and/or a DWG converter, restart the app; the page shows what it found. If a tool is not on the PATH
set `DTC_TESSERACT` or `DTC_DWG_CONVERTER` to its full path. Without them, text PDFs, XML, DXF and CSV / Excel work as before.

## Harness & PCB costing (roadmap stage 15)

On the **Harness & PCB** page, below the BOM, choose the producing country and month and press **Calculate cost**:
- **Harness**: wires = total length × price per metre from the **Part library** (matched by part number), else copper content (cross-section × 8.96 g/cm³)
  × (copper rate + conversion rate per kg of copper) from the approved rates of the country; connectors, terminals, seals, sleeves, tapes, clips, ... = quantity ×
  Part library price; **processing** = driver (wires, crimps, connectors, wire length, sleeves, ...) × seconds ÷ 3600 × (MHR of the machine + operators × labour rate).
- **PCB**: components from the Part library, **bare board** = area (typed or from the pick-and-place extents) × rate per cm² of its layer count (rate category `pcb_board`) × (1 + panel waste),
  assembly processes (SMT placements, THT placements, test) with their machine MHR and labour.
- Then rejection, overhead, profit and packing (Cost formulas of scope `harness` / `pcb`). Click any value for its trace, down to the electricity rate in a machine hour rate.

Master data: **Part register setup → Part library** (price per piece or per metre, currency, source, month) and **Harness and PCB processes** (driver, seconds, machine, labour grade,
operators); new EXAMPLE machines (cut-and-strip, crimp press, SMT line, test bench) and rates for 9 countries. **A part that is not in the library is listed as "not priced" and
counts as 0** until you add it: nothing is guessed. Distributor price APIs (Octopart, Mouser, Digi-Key) are not used. A wire line's length is the total length of its wires.

## Price master and material types (roadmap stage 29)

**Master data → Price master** (`/master-data/prices`) shows the month-wise prices of the rate library as an item × month grid for
one country: **tool materials** (category `tool_material`), **part raw materials** (`material`) and their **scrap value**
(`material_scrap`); 24 months by default, plus next month.

- A cell shows the approved price costing uses in that month: yellow = a version starts that month, grey = carried over from an
  earlier month, empty = no rate yet. The grid starts from the rates you have and fills up as real months are entered; there is
  no made-up history.
- **Type a price** under a month: a new version from that month on, saved as a **draft** for Rates → Rate review. Only a
  user with the permission *Approve rates* sees *Save & approve* (unticked by default) and can approve at once. Old versions
  are never changed, so stored costs only change when you recalculate.
- **Excel**: download the grid, type prices under any month, upload: only changed cells become new versions (drafts, unless
  an approver ticks *Save & approve*).
- **New grades** are added where they always are: Tool BOM → *+ New grade* (stage 23), Master data → Tool materials or Materials.
  **Standard parts** keep their catalogue price (Mould & die database → Standard parts) and are not in this grid.

**Material type and recommended grade.** Tool materials and Materials have a *Material type* column (pre-hardened mould steel,
hot-work, cold-work, stainless, copper alloy, aluminium, plate steel; PP, ABS, aluminium die-cast alloy, carbon steel sheet, ...).
In Materials one grade per type and part type is marked *recommended*; the part panel shows it next to the material drop-down with
**Use it** (the drop-down still offers every grade). An older workbook without these columns still loads.

New EXAMPLE grades (EXAMPLE rates in all 9 countries, so the example warning shows wherever they are used): Beryllium copper C17200
and C17510, NAK80, 1.2316 ESR; PP copolymer (impact), PP talc filled 20 %, ABS flame retardant V0, PA66 GF30 heat stabilised,
CRCA D513 EDD, Stainless steel 430, Aluminium AlSi10Mg.

**Release name V1** (V0 until the stage 80 / R5 merge): the `VERSION` file; shown in the page footer, the API docs (`/docs`), Admin → Backups & update and
`dtc_manager.py status`.

API: `GET /api/price-master/meta`, `GET /api/price-master/grid?group=&country=&months=`, `POST /api/price-master/price`
(`group, item, country, month, value, approve`), `GET /api/price-master/export.xlsx`, `POST /api/price-master/upload`
(permission *Edit rates*; `approve` defaults to false, and `approve: true` needs *Approve rates*, as everywhere: every
approved rate version, on the Rates page too, is checked in `rates.create`).

## Rates page: country rate library, MHR & labour rates

Open **Rates** in the header. Pick the **producing country** and the **costing month**.

- **Machine & labour rates:** the MHR of every machine and the labour rate of every skill level, in the country's
  currency and in INR. **Click any number** to open the traceability panel, which shows:
  - the formula, and each input with its value and source (rate version, month, approval, source URL, EXAMPLE flag)
  - the full breakup with each component's share
  - the list of rate versions used, so a report can be reproduced later

  Click an input to drill down further (MHR → Power → Electricity rate → its history and trend chart).
- **Rate library:** the approved value of every rate for the chosen month. A rate can be:
  - **New version:** saved as a Draft for review, or with **Save & approve** in one step
  - downloaded with its full history to Excel
  - **imported from Excel**, where every row becomes a Draft and nothing existing is changed
- **Rate review:** every Draft or Reviewed version next to the approved value it would replace. It shows:
  - % change, highlighted above your threshold (5 % by default)
  - source link and comment

  You can edit the proposed value, then Approve, Mark reviewed or Reject, one by one or in bulk.
  Your name for approvals is asked once and remembered.

Rules: approved versions are never changed or deleted, and costing uses only the latest **approved** version up to the
costing month. A missing rate shows a clear message on that row and does not break the rest of the page.

**MHR** = depreciation + interest + power + maintenance + floor space + consumables + overhead (per hour), with:
- annual hours = working days × shifts × hours per shift × utilisation %
- depreciation = (price − residual) ÷ life ÷ annual hours
- interest = (price + residual) ÷ 2 × interest % ÷ annual hours
- power = kW × load factor × electricity rate
- floor space = m² × rent per m² per month × 12 ÷ annual hours
- overhead = overhead % × machine cost subtotal

**Labour rate** = (monthly salary × 12 × (1 + employer %)) ÷ (working days × hours per shift) × (1 + supervision %) ÷ productive %.

All seeded country rates, machine prices and machine data are **EXAMPLE values** (approved as "Example seed", 2026-10).
Use *Examples only* in the Rate library to work through them.

---

## Update, correct and back up (read this before every update)

**Where your work lives.** Your projects, parts and costs are in `data/` and your CAD files in `storage/`; both are **never** in GitHub. Your rates, machines, formulas and other master data are in
`master_data/` **and are in GitHub**, so a new download would replace your edits with the example values. Always back up first.

```
python backup.py                         # zips master_data/, data/ and the CAD storage folder into backups/dtc-backup-<time>.zip (keep a copy elsewhere too)
python backup.py --restore latest        # puts the newest backup back (what is there now is zipped first as dtc-before-restore-<time>.zip)
python backup.py --restore latest --only data,storage     # only part of it: master_data, data, storage
python update.py                         # backup, then git pull
```

**The correction workflow.**
1. Report the problem (page, what you did, what you expected, what you saw; the exact error text or a screenshot).
2. The fix arrives as a pull request on GitHub with the tests that were run; after you merge it, update your PC.
3. **If you cloned the project with git** (recommended): `python update.py`. It backs up, fetches, and pulls. If you changed `master_data/` and the new version leaves it alone, yours is kept. If **both** changed
   it, `update.py` stops without changing anything and tells you why: choose `--keep-mine` (your master data stays; the new example rows are missing) or `--take-new` (the new master data is used; yours is in the backup), or send the backup
   to have the new rows merged into your file. Then `pip install -r requirements.txt` and restart the app.
4. **If you use ZIP downloads on Windows**: use the update kit below (`DTC_Update.bat`). It does the backup, the new version and the master-data merge for you.
5. Check one known part (compare with its last cost) before you rely on the new version.

There is no limit on the number of corrections; each one is a new pull request. With PostgreSQL (server mode) back up the database with `pg_dump` as well.

## Install and update on Windows (ZIP download, local http://127.0.0.1:8100)

The `windows/` folder holds an update kit: `dtc_manager.py` and six double-click files. They live in the folder **above**
the app (the *base folder*, e.g. `D:\DTC\`). Your data is kept **outside** the app folder, so the app folder can be
deleted and replaced by every new version without losing anything.

```
D:\DTC\                           base folder (any name)
  Tool_part_cost_estimator\       the app            replaced by every update (old one moved to DTC_Old\)
  DTC_Data\                       YOUR DATA          never replaced
     master_data\                   rates, machines, formulas (costing_db.sqlite, master_data.xlsx)
     data\                          projects, parts, cost versions (projects.sqlite)
     storage\                       CAD files and thumbnails
     logs\                          one report per update (what was merged)
  DTC_Backups\                    backup ZIPs        (+ a copy to OneDrive / a pen drive: backup_copy_to)
  DTC_Downloads\                  new version ZIPs
  DTC_Old\                        the last 3 app versions, for DTC_Rollback.bat
  venv\                           Python libraries   kept, so CadQuery is not downloaded again each time
  dtc_settings.ini                port, GitHub, backup copy folder, ...
  dtc_manager.py  DTC_Start.bat  DTC_Update.bat  DTC_Backup.bat  DTC_Restore.bat  DTC_Rollback.bat  DTC_ResetPassword.bat  DTC_Cleanup.bat
```

| Double-click | What it does |
|---|---|
| `DTC_Start.bat` | The app on **http://127.0.0.1:8100** (the browser opens). Keep the window open; close it to stop the app. |
| `DTC_Update.bat` | A software update. 1) checks the app is stopped, 2) a small **copy of your master data** (the update adds the new version's rows to it; no full backup), 3) new version: **download from GitHub** or **a ZIP you downloaded**, 4) installs the libraries and test-starts the new version: if that fails, nothing is changed, 5) old app folder → `DTC_Old\`, new one in place, 6) **merges the new master data into yours** (below), 7) writes a report to `DTC_Data\logs\`. Each update uses a fresh `_dtc_new_*` staging folder, so a leftover `_dtc_new` from an older update cannot block it; a staging folder that OneDrive or an antivirus keeps open stays behind - `DTC_Cleanup.bat` removes it later. |
| `DTC_Backup.bat` | Backup now - like **Admin → Backups** in the app, this is how backups are made (no automatic backups unless `auto_backup = yes` in `dtc_settings.ini`: then `DTC_Start.bat` makes one when the last is older than `auto_backup_days` and `DTC_Update.bat` a full one before it updates) (`DTC_Backups\dtc-backup-<time>.zip`, plus the copy folder if set). It shows a file count while it works and leaves out `storage\kept\` (the app's re-buildable 3D / FEA / drawing cache). |
| `DTC_Restore.bat` | Lists the backups; pick one and choose: everything, only projects + CAD files, or only master data. What is there now is backed up first. Backups made by `backup.py` work too. |
| `DTC_Rollback.bat` | Back to the version before the last update **with the master data of that moment**; projects and CAD files stay as they are (with `auto_backup = yes`: all data of that moment, data changed after the update stays in the safety backup). |
| `DTC_ResetPassword.bat` | New password for a login ID (e.g. a forgotten admin password). Only possible at this PC. |
| `DTC_Cleanup.bat` | Frees disk space: lists, with sizes, the leftover `_dtc_new*` folders of earlier updates, `__pycache__`, extra copies of the app without data (e.g. `Tool_part_cost_estimator (1)`), old version ZIPs in `DTC_Downloads\` (the newest is kept) and old versions in `DTC_Old\` (the one `DTC_Rollback.bat` needs is kept), then asks before it deletes. `DTC_Data`, `DTC_Backups`, `venv`, the app, the kit files and an app copy that still holds projects or CAD files are never touched. The app must be stopped. A folder that OneDrive keeps open is reported: pause OneDrive and run it again. Tip: keep the kit folder outside OneDrive and set `backup_copy_to` to a OneDrive folder instead. |

**First time (moving from your current installation).** Your current app folder keeps working until the end of step 4.
1. Stop the running app (close its window).
2. Download the new version: GitHub → **Code → Download ZIP**. Save it in the base folder (the folder that holds your current `Tool_part_cost_estimator…` folder) or in your Downloads folder.
3. Open the ZIP, go into its `windows` folder and copy `dtc_manager.py` and the six `DTC_*.bat` files into the base folder.
4. Double-click `DTC_Update.bat`, answer **2** (the ZIP). It finds your old app folder (also a double-unzipped `…-main\…-main`), backs up its data
   (`DTC_Backups\dtc-before-migration-*.zip`, never deleted), copies `master_data`, `data`, `storage` and your old `backups` into `DTC_Data` / `DTC_Backups`,
   installs the new version and moves the old folder to `DTC_Old\`. You do not delete anything by hand.
5. Double-click `DTC_Start.bat`. The first start asks you to create the admin ID (see *Logins, admin control and suppliers*).
   Check one known part against its last cost. Your old start file is no longer needed.

**Every next update.** Double-click `DTC_Update.bat` → **1** (download from GitHub) or **2** (a ZIP you downloaded) → `DTC_Start.bat`. The kit updates itself from the new ZIP.

**Your master data is merged, not overwritten** (`backend/app/upgrade_tools.py`): new tables, columns and rows of the new version are added;
rows you never changed take the new version's values; **rows you changed stay yours** (the report lists any of them the new version also changed);
your rate versions are never changed (only rate rows you do not have are added). "Never changed" means the row is identical to a row some released
version shipped: `backend/app/shipped_rows.json` holds a fingerprint of every row ever shipped (developers: after changing `master_data/`, run
`python -m backend.app.upgrade_tools fingerprints`; a test fails until you do).

**Rates on PostgreSQL.** When `DTC_Data\keys\costing_database_url` holds a PostgreSQL address, `DTC_Backup.bat`, the copy before an update, `DTC_Restore.bat` and `DTC_Rollback.bat` copy the rates and master data from / to PostgreSQL (checked row by row; PostgreSQL must be running). The address with its password is never in a backup. Backups made by `DTC_Backup.bat` before 25 Dec 2026 hold only the old rates file: restore says so, and replaces the rates on PostgreSQL with them only when you answer yes.

**First move to PostgreSQL.** When the rates are still in the file, `DTC_Move_Projects.bat` moves them first (step 1), then the projects (step 2). It asks for
the PostgreSQL user (`postgres`) and its password; the password does not show and is not saved. It makes a database and a login of the app's own
(`dtc_tool_design`, UTF-8, random password, marked as its own: a database or login of another program is never used or changed; `backend/app/pg_setup.py`), backs up, copies and compares every row, and only then writes
`DTC_Data\keys\costing_database_url`. The files stay unchanged. No server, a wrong password or a failed copy changes nothing. On the way back it asks for the rates too.
Tests: `tests/test_move_rates_pg.py` (starts its own server with a password).

**Status in the Parts list.** Type of part, stage of the process flow and its revision, e.g. PLASTIC / Simulation 1 - Rev02 (`backend/app/part_stage.py`): the last stage
done without a gap before it; a check on Fail without Go with risk is where the part stands. Same names as the part page (tested). The Status filter
uses the stages; the Excel has the columns `part_group` and `stage` at the end. A new stage or part type of the flow is added there too (the tests fail if it is forgotten).

**Month of a part.** Column Month in the Parts list and next to the revision on the part page: the RM, tool and part cost use the rates of that month (the newest approved
rate up to it). Default = the month the current 3D was uploaded, never later than today; a part without a 3D follows today's month. `register.cost_month`; every engine reads
`part_detail()["costing_month"]`. A price entered later does not change the part until its month is changed. Only the picture opens the part page, not the row.

**Master data and Rates for the admin only.** Permission *See master data and rates* (default admin; Admin → permissions can give it to others). Without it the menu has no
such links, the pages go to the dashboard and the app refuses the data (`auth.SECRET_PATHS`; assistant included). A new address with prices or rules goes there too
(tests/test_master_data_hidden.py). The cost of a part still shows the prices used in it.

**Projects on PostgreSQL.** `DTC_Move_Projects.bat` moves the projects database (projects, parts, costs, results, users) onto the same PostgreSQL
server as the rates (schema `projects`); run it again to move everything back into the file. It first checks the file and lists every problem, makes a backup,
copies in one step (all or nothing) and compares every row. The file is not changed and stays in `DTC_Data\data`. CAD files stay in their folder.
The switch is the file `DTC_Data\keys\projects_on_postgresql`. Backup, restore, update and rollback then include the projects from PostgreSQL. A backup made
before the move replaces the live projects only when you answer yes. The app behaves on PostgreSQL as on the file (UTC times, sort order, row order, empty
values, long text, large numbers: rules in `backend/app/projects_db.py`). Tests: `DTC_TEST_PG_URL` (tests/test_projects_pg.py) and `DTC_TEST_PROJECTS_PG`
(the whole suite with the projects on PostgreSQL).

**Backup plan.** Automatic: before every update, before every restore and once a day at start. By hand: `DTC_Backup.bat`. The 3 newest are kept (always with the newest full one)
(`keep_backups`). Set `backup_copy_to` in `dtc_settings.ini` to a OneDrive / Google Drive / network folder so every backup also leaves the laptop.
To move to a new laptop: copy the base folder, or set up the kit there and restore the newest backup with `DTC_Restore.bat`.

**Settings (`dtc_settings.ini`, created on first use).** `port` (8100), `github_repo` and `branch` (main), `github_token` (only if the repository is
private: a fine-grained token for this repository with *Contents: read-only*; otherwise download the ZIP in the browser and choose 2), `backup_copy_to`,
`keep_backups`, `auto_backup_days`, `storage_folder` (empty = `DTC_Data\storage`), `python` (the Python that creates `venv\`; CadQuery needs 3.10–3.12,
the kit prefers 3.12 → 3.11 → 3.10 through the `py` launcher).

The app finds the data through environment variables the kit sets (`COSTING_DB_PATH`, `MASTER_DATA_PATH`, `DATABASE_URL`, `DTC_STORAGE_FOLDER`,
`DTC_BACKUP_FOLDER`), so `backup.py` inside the app backs up `DTC_Data` as well. Start the app only with `DTC_Start.bat`: started any other way it
would use the example data inside the app folder.

## Full roadmap

All planned stages are built: Stages A–C, the rate library and MHR engine, the part register (stages 1 and 1b), RM cost
(2), rates by country (3), tool cost (4, 4b), mould concept (5), simulation (6), design loop (7), part cost (8),
sheet-metal tools (9, 10), country comparison (11), monthly rate update (12), project leader view (13), harness & PCB
(14–16), server mode (17), EPS and PET blow moulding (18, 19), backup and the Windows update kit (20), the corrections
from use (21), logins with admin control and the supplier master (22), and sheet-metal dies stage-wise with the
editable, learning tool BOM (23), correcting any traced value for one part or for the future (24), the developed blank with the simulation result in
the design loop (25), the work instruction, drawings and PO pack (26), tool design in 3D with drawings, simulation report and
video (27), large parts with the audit gaps closed (28), and the price master with material types and the V0 release name (29). The original requirement sets **A** sheet-metal tools, **B** tool / mould / die cost, **C** country
rate library, **D** country comparison and **E** monthly rate update with approval are all covered.

### Ground rules for everything that follows
- **No hard-coded values.** Every number comes from master data or from a formula stored in master data.
- **Traceability.** Every value on screen can be clicked. It opens a panel showing:
  - the formula
  - every input and where it came from (master-data sheet/row, rate version and month, your input, or calculated)
  - approval status and history, and the full breakup.
- **Only approved rates are used in costing.** Every result records which rate versions it used, so old reports stay reproducible.
- **Example values** are clearly marked until you replace them with market rates.
- All results are shown in **INR and in the producing country's currency**.

### Decisions taken (from your answers)
| Topic | Decision |
|---|---|
| Users | Runs on your PC for one user, no login. Approvals record a name that is asked once and remembered. |
| MHR vs labour | **Separate.** MHR = machine cost only. Process cost = hours × (MHR + operators × labour rate of the skill level). |
| Depreciation / interest | Straight line: (price − residual) ÷ life years. Interest on average investment: (price + residual) ÷ 2 × interest %. |
| Hours basis | Fixed machine costs are spread over working days × shifts × hours per shift × utilisation %. |
| Overhead | Overhead % × machine cost subtotal (depreciation + interest + power + maintenance + space + consumables). |
| Labour rate | Monthly salary/CTC × 12 × (1 + employer extra-cost %) ÷ paid hours per year × (1 + supervision %) ÷ productive-time %. Employer % is per country (0 % if the CTC is all-inclusive). |
| Rate versions | One version per **month**. A costing "as of" a month uses the latest **approved** version up to that month. |
| Your own edits | Saved as a new version (old values never overwritten). By default it is a Draft for review; **Save & approve** approves it in one step. |
| Data home | **Costing database** (SQLite, `master_data/costing_db.sqlite`) with Excel import/export and editing in the app. |

### Stage plan
The full architecture, the honest "how automatic is each feature" table and the stage-by-stage plan (one PR per
stage) are in **[ROADMAP.md](ROADMAP.md)**. The two briefs it is built from are kept in `docs/`
(`MASTER_FLOW_PROMPT.txt`, `ROADMAP_PROMPT.txt`) so every future session works from the same requirements.

### Free official data sources planned for the monthly update (roadmap stage 12)
Only sources that publish free data for reuse are used, and nothing is scraped from sites that forbid it. Each licence
is checked again before its fetcher is switched on. **Switched on in stage 12:** the ECB euro reference rates (forex) and the
World Bank WDI consumer price index (indexation). The others in the table are not fetched yet: their rates stay manual or index-based.

| Data | Source | URL | Frequency | Licence / terms |
|---|---|---|---|---|
| Forex (EUR base: USD, INR, CNY, JPY, KRW, THB…) | European Central Bank euro reference rates | https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html | Daily (working days) | Free reuse with source attribution (to confirm) |
| Forex INR reference rate | Financial Benchmarks India (FBIL) | https://www.fbil.org.in | Daily | Terms to confirm |
| Forex TWD, VND | Central Bank of the Republic of China (Taiwan); State Bank of Vietnam | https://www.cbc.gov.tw · https://www.sbv.gov.vn | Daily | Terms to confirm |
| Metal commodity prices (aluminium, copper, nickel, zinc, iron ore…) | World Bank Commodity Price Data ("Pink Sheet") | https://www.worldbank.org/en/research/commodity-markets | Monthly | CC BY 4.0 (to confirm) |
| Labour earnings by occupation and country | ILO ILOSTAT | https://ilostat.ilo.org | Annual | Free reuse with attribution (to confirm) |
| Inflation / producer price indices (for index-based proposals) | World Bank World Development Indicators; national statistics offices | https://data.worldbank.org | Annual / monthly | CC BY 4.0 for WDI (to confirm) |
| Electricity, Germany (non-household) | Eurostat | https://ec.europa.eu/eurostat | Half-yearly | Free reuse with attribution (to confirm) |
| Electricity, USA (industrial) | US Energy Information Administration | https://www.eia.gov/electricity/data.php | Monthly | US government public data (to confirm) |
| Electricity, other countries | National regulators / utility tariff orders (e.g. Indian state commissions, KEPCO, TEPCO, Taipower, EGAT, EVN) | per country | When tariffs change | Manual entry unless an open API with clear terms exists |
| Steel grades, MHR, process rates, freight, duty | No free official API | — | — | Index-based proposals or manual entry, always approved by you |

### Key formulas
- **MHR** = depreciation + interest + power + maintenance + floor space + consumables + overhead, all per hour. The formula for each component is stored in master data.
- **Labour rate** = salary × 12 × (1 + employer %) ÷ paid hours/yr × (1 + supervision %) ÷ productive %.
- **Clamping force (plastic / die casting)**: `F (t) = projected area (cm²) × cavities × cavity pressure (bar) × safety factor ÷ 1000`.
- **Sheet-metal cutting force**: `F (t) = cut perimeter (mm) × thickness (mm) × shear strength (N/mm²) ÷ 9810`.
- **Gross weight** = net weight ÷ material yield.

---

## Work instruction, drawings and the PO pack

- **Help page → Start here → Work instruction (PDF)**: a step-by-step guide for a new user, made from a real example (L bracket
  EX26-0001: Rev A, simulation asks for a correction, Rev B, tool design frozen; plastic cover EX26-0002 with its mould). The
  sample STEP files and every output of the example (drawings, cost sheets, PO pack) can be downloaded there.
- **Part drawing**: part panel → Geometry → *Part drawing PDF / DXF* (three views, overall dimensions, title block, revision).
- **Tool drawing per stage**: Dies table → *Drawing PDF · DXF* per die (plan with pillars, die plate / work area, plate stack, main
  BOM); plastic / die-cast parts: *Mould concept drawing*. Concept layouts for quotation and PO reference; the 3D model is the master.
- **PO pack (ZIP)**: Tool cost → *⬇ PO pack*: `01_part` (STEP, drawing), `02_tool` (per stage drawing, cost PDF, BOM Excel; all
  stages; blank / strip DXF, tool pack), `03_cost` (RM and part cost), `README.txt`.
- Rebuild the PDF after a change of screens: `python docs/work_instruction/build_work_instruction.py` (needs Node.js with
  Playwright, and pdftoppm).

## Tool design in 3D, drawings, simulation report and video, 3D correction (stage 27)

- **Flat pattern of bent parts** (`unfold.py`): the part is unfolded from its 3D model (both rounded and sharp bends): real outline,
  holes with their positions, bend lines with angle, inside radius and direction. Developed length = angle × (inside radius +
  k-factor × t), k-factor in Mould & die database → Design rules. Used by the blank / strip DXF, the dies and the forming report.
- **Tool design** (Tool cost → *Tool design*): `tool_design.py` designs every die stage in 3D (bottom / top shoe, guide pillars and
  bushes, die plate with the blank outline or the holes + clearance, backing plates, stock guides or nest, fixed stripper, punch
  holder, blanking punch = outline − clearance, round piercing punches with heads, V-die and blade for bending, screws, dowels);
  `mould_design.py` the mould (core and cavity = blocks − part × (1 + shrinkage), parting plane at the open side (blow: middle),
  A / B plates with pockets, clamp and support plates, spacer blocks, ejector plates, ejector pins up to the core surface, return pins,
  sprue bush, locating ring, cooling channels kept clear of the part). Every size comes from the tool cost (die set / mould base,
  inserts) and **Design rules** (clearance %, fits, plate and pillar sizes, screw / dowel sizes, tolerances, finishes, shrinkage).
- **Drawings** (`tool_drawings.py`): drawing set PDF (assembly sheet with iso, exploded and section views and the BOM; a detail sheet
  per made part with views, overall dimensions, hole table from the datum corner with fits and depths, tolerances, material,
  hardness, heat treatment, finish) and DXF of every sheet at 1:1. **Release pack** ZIP: assembly STEP, STEP per part, PDF, DXF, BOM.
  **One page per drawing:** the title block sits at the foot of every sheet. A long hole table (a B plate with 48 ejector-pin holes)
  goes under the views in up to 4 blocks side by side. The views and the assembly pictures take the height that is left.
  Anything still too large is scaled down to fit the sheet; it never runs on to the next page.
  **Faster downloads:** pictures, meshes and finished files are made once and kept until the design or the drawing settings change.
  The release pack uses the drawing set already made. Once the tool-design panel has loaded, the server makes the drawing set and
  the release pack in the background (`GET …/tool-design/prepare`), so they are usually ready when you click. While a download is
  being made, the link shows *Preparing … n s*. Large mould on the test PC: drawing set 6.4 s → 4.7 s the first time and 0.1 s after;
  release pack 13 s → 6 s, and 0.3 s once kept.
- **Drawing frame** (`drawing_style.py`): logo, company, drawing number, revision, general tolerance, projection symbol, scale,
  sheet, drawn / checked / approved and notes on every drawing (part, tool concept, tool design, blank and strip DXF). Set on
  **Admin → Drawings** (upload your logo); in DXF the logo is drawn as hatches so it stays inside the file.
- **Simulation report and video** (`sim_report.py`): sheet metal - PDF with every formability check OK / FAIL, blank and yield,
  stages with force and press, a picture after every stage, flat pattern with bend lines; MP4 video of blanking, piercing and the
  bends folding (a failing bend in red). Plastic / die casting - MP4 of the wall, draft and risk maps. Videos need ffmpeg:
  `imageio-ffmpeg` (in requirements) brings it; without it an animated GIF is made.
- **Correct the 3D model** (`part_fix.py`): a bend whose inside radius is below the minimum gets the new radius with the outside
  size kept (new bend axis, corner rebuilt; checked: one solid, volume close); holes below the minimum are opened up. Preview
  (before / after and the bend profile), corrected STEP, and **Release as new revision** (old revisions stay, costs recalculated).
- All results are first-cut designs and analytical estimates by rules: the tool designer checks and completes them before release
  (see the audit PDF in Help → Documents).

## Large parts and the remaining tool types (stage 28)

- **Large parts (10-20 kg):** Master data → Machines has moulding machines to 4000 t (IMM-650 … IMM-4000), presses to 3000 t
  (PRESS-630 … PRESS-3000) and HPDC to 2500 t, with prices and consumables in every country (EXAMPLE). Mould bases to 2200 mm,
  heavy die sets to 4800 × 2400 and die-casting holders to 1600 mm are "made to order" (cost 0 → priced by weight). When no base
  takes more than one part, Stage C gives one cavity ("large part"); a blank larger than every sheet uses the large sheet in
  Parameters (`large_sheet_length_mm` × `large_sheet_width_mm`, 4000 × 2000). The try-out press / machine must fit by **force and
  bed / platen size**. Samples: `large_plastic_tub.step` (11.9 kg PP), `large_sheet_tray.step` (16.6 kg drawn tray),
  `large_sheet_channel.step` (18.3 kg U channel).
- **Sheet metal:** drawn parts (doubly curved walls) are recognised: blank → draw → trim; 3D **draw die** (punch, die, blank holder,
  cushion pins), **trim die**, **U-bending die** (pressure pad, springs, gauge pins), forming stations in progressive dies.
- **Moulds** (`mould_features.py`): sprue gate, cold runner with edge gates or hot-runner manifold and nozzles; **slides** (heel
  block, angle pin) and **lifters** where the analysis finds undercuts; die casting **shot sleeve, biscuit, runners, overflows and
  vacuum vents**; EPS **steam chambers, back plates, fill injectors, steam vents**; blow **neck and base inserts, blow pin**.
- **Foundry:** tool cost of the pattern equipment and its 3D design (match plate, cope / drag patterns with gating and riser,
  core box, flasks and pins). Simulation PDF + video for **EPS, blow moulding and foundry** (rules in Simulation rules).
- **Draft correction:** moulded parts get the draft added to the walls in 3D (default = minimum draft + 0.5°) and are released as a
  new revision; wall and rib changes stay in CAD.

## Head of department and data access by tool group (stage 30)

- **Roles:** viewer < engineer < approver < **head** < admin. *Head* (head of department) sees and changes the data of every tool group and
  every user, like an admin, but does not manage login IDs (role defaults and per-user overrides are managed by admins).
- **Tool groups:** Admin → Users, roles & permissions has check boxes per login ID: *Plastic moulding, Die casting, Foundry, Sheet metal, EPS, Blow moulding, Machining* (Machining added with the machined parts of stage 37).
  A viewer, engineer or approver with groups ticked sees only the parts whose process belongs to those groups, and the projects that hold
  such parts, that they created themselves, or that have no tool-group part yet; opening another group's part or project gives "not your tool
  group". They can give a part only a process of their own groups. Parts without a tool group (assemblies, bought-out) are seen by all.
- **Change of responsibility:** example: today *user1* has Sheet metal and EPS, *user2* Die casting and Plastic; in six months the admin ticks
  Die casting and EPS for user1 and Sheet metal and Plastic for user2. The data stays where it is; each user now sees the other groups.
- An ID with no group ticked sees everything (as before this stage), so existing IDs keep working until the admin sets their groups.
  The project dashboard totals still include all parts of an open project. With logins off (`DTC_MODE=local`) there are no limits.
- Code: `backend/app/scope.py`; `users.groups` (added to an existing database automatically). Tests: `tests/test_scope.py`.

## Technical data, release and revision history on the tool drawings (stage 31)

- **On every detail drawing** of the tool design (PDF drawing set and DXF): a *Technical data* block with material grade and hardness
  (from the tool BOM, change them there), **heat treatment** (hardened grades: the Design rules note), **surface treatment**,
  **surface roughness Ra** (Design rules `finish_general`), the **ISO 2768 general tolerance class** with its **linear and angular tables**
  (new master-data table *Mould & die database → General tolerances*, EXAMPLE values: check against your copy of ISO 2768-1) and your
  **note points**. The tool BOM Excel gets the same columns.
- **Review and change:** part panel → Tool design → *Drawing data*: one row per made part of every tool (heat and surface treatment, class,
  Ra, note points; *Save drawing data*), or *Drawing data sheet (Excel)*: change the coloured columns and upload it again.
  API: `GET / PUT /api/parts/{id}/drawing-data`, `GET …/drawing-data.xlsx`, `POST …/drawing-data/upload`.
- **Release date and approved by** come from the **design loop**: the drawings are released when the part reaches the last status
  (*Tool design frozen*): the date and the user who set it are printed (*Released*, *Approved*). Before that the title block says
  **NOT RELEASED** with the current status; *Approved* keeps the name from Admin → Drawings. Released data is locked: step the design loop
  back to change it.
- **Revision history** under the title block (PDF) and above it (DXF): part revisions, releases and every technical-data change of that
  drawing (date, change, by). The part drawing, tool concept drawing, blank and strip-layout DXF and the tool pack PDF get the release and
  the history of the part too.
- Code: `backend/app/drawing_data.py`, `drawing_style.py` (title block), `tool_drawings.py`; tables `tool_drawing_data`, `tool_drawing_edits`.
  Tests: `tests/test_drawing_data.py`.

## A tolerance on every dimension of the tool drawings (stage 32)

- Every dimension of a detail drawing (PDF and DXF) carries its tolerance, taken from what the design already assumes
  (Mould & die database → Design rules of the part type):
  overall length and width: **ISO 2768** of the drawing's class by size (`397.4 ±0.5`); plate thickness: `plate_thk_tol` (`±0.02`);
  fitted holes: the hole fit in their label (`Ø10 m6 / H7 dowel` → `H7 +0.015/0`) with **position** `position_tol` (`±0.01`);
  tapped holes: `thread_class` (`M10 … 6H`); other holes: `hole_clear_tol` (general by the diameter) and position general by the coordinate;
  openings: their own tolerance (`die_opening_tol`, `+0.01/0`). The hole table gets the columns *Ø tol.* and *Pos. ±*.
- Fit limits come from the new master-data table **Fit tolerances** (ISO 286: H6, H7, H8, h6, h7, g6, f7, k6, m6 by size range;
  EXAMPLE values from memory: check them against your copy of the standard). New Design rules rows: `thread_class`, `hole_clear_tol`.
- **mm or µm** per part (`H7 +15/0 µm`, `±20 µm`): *Drawing data* → *Dimension tolerances* → *Shown in*.
- **Change any tolerance** on the part panel (*Drawing data* → *Dimension tolerances*: L, W, H, H1, H1@pos, O1 …) or in the Excel sheet
  *Dimension tolerances*: `general`, `class`, a fit (`H7`, `g6`, `k6` …), `±0.02`, `+0.02/-0.01` or a thread class (`6H`); empty = as drawn.
  Each change is in the revision history. Code: `backend/app/dim_tolerances.py`. Tests: `tests/test_dim_tolerances.py`.

## The production machine of the tool (stage 33)

- **Asked first:** part panel → Tool design → *Make the tool design* opens *Which machine will this tool run on in production?* the first time
  (later: *Production machine…*). Moulding (plastic, die casting, EPS, blow): clamp tonnage, tie-bar clear distance H × V, smallest and largest
  mould height, opening stroke, ejector stroke, locating ring; press (sheet metal): tonnage, bolster L × W, smallest and largest shut height, stroke;
  foundry: flask L × W × H. Or pick a machine of Master data → Machines (its tonnage and platen / bed are filled in). Empty = not checked.
- **Checked:** every tool of the design (its force from the tool cost, its base / die set from the tool cost, its shut / mould height from the
  3D tool design, the part height for the strokes) against the machine: *tool needs / machine has / ok*, with what to do: a **riser / parallel of
  x mm** when the tool is lower than the machine takes, a bigger machine, fewer cavities, a longer stroke.
- **Skipped:** the software gives the machine the tool needs (tonnage + margin, tie bars / bolster, height range, strokes; margins in the new
  Design rules rows `rec_tonnage_margin_pct`, `rec_platen_margin_mm`, `rec_height_margin_mm`, `rec_stroke_factor`, `rec_stroke_extra_mm`, EXAMPLE)
  and the **nearest machine** of Master data → Machines.
- The result is one line in the notes of the drawing set and the release pack. The tool cost and its try-out machine (stages 4 and 28) are not
  changed, and the 3D design is not re-shaped by the machine (the advice says what to add). API: `GET / PUT /api/parts/{id}/machine`,
  `GET /api/parts/{id}/machine-check`. Code: `backend/app/machine_spec.py`. Tests: `tests/test_machine_spec.py`.

## Process parameters for the best part quality (stage 34)

- **Part panel → Process parameters → Work out** (also *Excel* and *PDF*): the machine settings for the first trial, each with its value,
  range and why: injection moulding (melt and mould temperature, fill time, injection rate, injection pressure, hold pressure and time,
  cooling time, back pressure, clamp force, ejection temperature, drying, cycle), die casting (metal and die temperature, slow and fast shot speed,
  fill time, intensification pressure, dwell, spray, clamp force), sheet metal (press tonnage, blank-holder force, strokes per minute, die
  clearance, overbend, draw speed), foundry (pouring temperature, poured weight, pouring time, solidification, shake-out), EPS (steam pressure,
  steaming and cooling time) and blow moulding (preform temperature, pre-blow and blow pressure, mould temperature and cooling).
- Worked out from the **simulation of the part** (fill, cooling and solidification time, flow ratio, injection pressure, clamp force and the thin /
  sink-risk / low-draft / undercut maps) or the **sheet-metal forces** (stages, draw ratio, springback), and the **material window**.
  Thin walls, sink-risk sections, long flow, low draft, undercuts, draw ratio and springback become **quality warnings with the remedy**.
- New master-data tables (Mould & die database): **Process windows** (temperatures and drying per material) and **Process parameters**
  (one formula row per setting, with min and max; `risk` rows for the warnings). All EXAMPLE values until you replace them with your shop's.
  The simulation (its rules and results) is not changed: the setting sheet uses the material window on top of it.
- API: `GET /api/parts/{id}/process-parameters` (`.xlsx`, `.pdf`). Code: `backend/app/process_params.py`. Tests: `tests/test_process_params.py`.

## Logo and name on every Excel and PDF download (stage 35)

- Every Excel the software hands out gets a picture with the **logo and the company name** (Admin → Drawings: your logo and company; default
  *Design to Cost*) to the right of the used cells of the first sheet, and the name in the **print header** of every sheet. No cell is moved or
  written, so the layout and values stay as each exporter made them (on paper the picture is on the page right of the data).
- PDFs that do not show the name yet get the logo and name in the top margin of every page (drawings and reports that already have the title
  block / header are left as they are). ZIP packs: the same for the Excel and PDF files inside.
- Files meant to be uploaded again stay plain: master-data, mould & die, costing setup, rates and register setup downloads, the import template
  and the price master export. Code: `backend/app/branding.py` (middleware in `main.py`). Tests: `tests/test_branding.py`.

## AI assistant: Ask AI (stage 36)

- **Ask AI** (bottom right of every page) answers questions in plain language, for example *What is the part cost of 1023 and what
  drives it?*, *Compare the tool cost of 1023 in India and China*, *Which parts of project X are over their target?*, *Send me the tool
  drawing and the PO pack of 1023*. It looks the numbers up in your projects, costs, traces and rates, says where they come from (rate and
  month, EXAMPLE rates, outdated costs) and gives files as **download links** (cost PDF / Excel, drawings PDF / DXF, tool design ZIP / STEP,
  simulation report and video, PO pack).
- **Who:** everyone who is logged in. The assistant sees **only what that user may see**: it reads through the app's own GET routes with the
  user's own login, so role and tool groups (stage 30) apply exactly as on the screens. A part of another tool group is refused the same way.
- **Read only:** it can never approve, change, recalculate or delete anything; for that it tells you which page and button to use.
- **Admin → AI assistant** (admin only): switch it on for all users, choose the model (*Claude Opus 5.5*, recommended; *Sonnet 5.5*, faster
  and about half the cost; *Haiku 5.5*, lowest cost for simple questions), enter the **Anthropic API key** (from console.anthropic.com; usage
  is billed to that account) and *Test the key*. The key is kept in the project database (`data/`, never in GitHub) and only its last 4
  characters are shown again. Backups contain it, so keep backup files safe. Without a saved key, `ANTHROPIC_API_KEY` on the server is used.
- **What leaves the PC:** the question and the data the assistant looks up for it are sent to Anthropic to write the answer. Every question
  (not the answer) is written to the **Activity log** (what: *bot*).
- The chat stays in the browser tab; *New chat* clears it. Code: `backend/app/bot.py`, `frontend/bot.js`, `frontend/bot.css`.
  Tests: `tests/test_bot.py` (a stand-in for Claude, so no key or internet is needed).

## Project totals per tool group (stage 40)

- For a user limited to tool groups (Admin → Users, roles & permissions, stage 30), the **project dashboard** and the **project leader view** count only the
  parts of their groups: part counts, files missing, RM, tool & mould CAPEX, BOM cost vs target of every variant (lines of other groups left out),
  machines needed and their CAPEX, and the CAPEX plan (tool lines of their parts, machine lines of the machines their parts need, and the other lines).
  A note says *"Your tool groups only (…): N part(s) of other tool groups are not counted"*; the Excel and PDF exports carry the same note.
- *Recalculate part costs* on the dashboard recalculates only their parts. Head of department and admin always see the whole project.
- Machined parts (stage 37) are the tool group **Machining**: tick it on Admin → Users, roles & permissions for the users who cost machined parts.
- Code: `scope.project_view`, `register.dashboard`, `leader.py`. Tests: `tests/test_scope.py`.

## Progressive die vs stage dies, and tool / mould life (stage 41)

**Part page → Sheet-metal tools → Progressive die vs stage dies → Compare.** Both die types are worked out live for the part
(nothing is stored, the part keeps its own die type):

| Line | Progressive die | Stage dies |
|---|---|---|
| Presses | 1 (all stations), picked by the total force | one per operation, each picked by its die's force |
| Time per part | 60 ÷ `progressive_spm` | `stage_hit_time_s` (the presses work side by side) |
| Operators | `progressive_operators` per press | `stage_operators_per_press` per press |
| Die life | `progressive_die_life_strokes` | `stage_die_life_strokes` |

RM cost is the same for both; the die set cost is the live tool cost of that die type (stage 23). The Cost formulas of scope
**sheet_compare** then give: process cost = (Σ press MHR + operators × labour rate) ÷ parts per hour, rejection, overhead,
profit, packing → ex-works cost; press lines needed for the volume; die sets over the programme = max(lines, ⌈programme parts ÷
die life⌉); tool CAPEX; parts per die set = min(die life, programme parts ÷ lines); amortisation = die set cost ÷ parts per die
set; **part cost per piece** = ex-works + amortisation; cost over the programme = ex-works × parts + tool CAPEX.
The card says which die type is cheaper at the part's volume (₹ per part and per year) and lists the part cost of both from
`compare_volume_min_factor` to `compare_volume_max_factor` × the volume; the **break-even volume** is found by a search
(bisection) between those volumes. Click any value for its trace. All new Parameters rows are **EXAMPLE** values.

**Tool / mould life in the part cost (all part types).** The part cost amortises one tool over the parts it makes:

    parts per tool  = min(tool_life_shots × cavities, programme parts ÷ tools for capacity)
    amortisation    = cost of one tool ÷ parts per tool

`tool_life_shots` is Master data → Parameters of the part type (plastic, die casting, foundry, sheet metal, EPS, blow; machined:
fixture life, EXAMPLE). Before stage 41 it was tool CAPEX ÷ programme parts, which charged the last tool in full even when most
of its life was unused. Tool CAPEX (the cash you spend) is unchanged. On your own install the update kit takes the new
amortisation formula only if you never edited that row; stored part costs change when you recalculate them.

## End-to-end audit (run before every release)

`python scripts/audit_e2e.py` drives the whole tool through its API like a user, on temporary copies of the master data (your data is not touched):
upload → register → RM cost → tool cost → simulation → tool design and drawings → drawing data → machine → process parameters → part cost →
country comparison → PO pack → project dashboard and leader view, for every tool group at low and high volume, large parts, insert moulding and a
machined part; then the exports, master-data round trips, wrong input (robustness) and logins with roles and tool groups. Every file is opened
(PDF, Excel, DXF, STEP, ZIP), every cost must be positive, no NaN, nothing slower than 60 s. Report: `docs/audit_e2e_report.md`.
`--only plastic` runs the cases whose name contains the word; `--robust` only the wrong-input checks.

## Machined parts: bar stock, machining time, machine and fixture (stage 37)

Parts with the process **Machined** (shafts, pins, bushes, blocks, brackets cut from bar or plate) are now costed end to end, like the
moulded and pressed parts: RM → machining & fixture → part cost → country comparison → project leader view → Excel / PDF.

- **Turned or milled** is read from the 3D model: the share of the surface that turns about one axis (cylinders, cones, shoulders and end
  faces) ≥ *Parameters → turned_min_round_share* (0.8) → **turned on the CNC lathe**, else **milled on the machining centre** (machines:
  *Parameters → machine_turned / machine_milled*). Drilled holes (up to *hole_max_dia_mm*) are found in the model; bores on the turning
  axis are turned, not drilled. You can type the route over on the part.
- **Bar stock** = the smallest standard size of *Mould & die database → Stock sizes* that holds the part with the allowances of
  Parameters: round bar (or hex) above the largest turned Ø + *dia_allowance_mm*; for a milled part the lightest of square bar, flat bar
  or plate (cut to width) above the part + 2 × *mill_allowance_mm*; cut length = part length + facing allowances + *cut_off_mm*.
  Example: a Ø40 × 110 shaft → round bar Ø45 × 116.
- **RM cost** (scope `rm_machined`): stock volume × density → + bar end loss → gross weight × bar rate − chips × scrap rate × chips sold %.
  Six bar grades seeded (EN1A free-cutting, EN8 / C45, EN19 / 42CrMo4, SS304, Al 6061-T6, brass CW614N) with rates for all 9 countries.
- **Machining time** (scope `machining`, *Countries, machines & formulas*): volume machined away ÷ rough removal rate + surface ÷ finish rate
  + drilled depth ÷ feed (rates per material in *Mould & die database → Machining data*) + tool changes and rapids + loading per set-up +
  set-up ÷ batch. The part cost uses this time as its cycle and the MHR of the lathe / machining centre.
- **Fixture**: set-ups × fixture rate (rate library *process_unit / Machining fixture (per set-up)*; soft jaws for turned parts = 0.3 of it),
  one set per machine needed for the annual volume → **fixture CAPEX**. It is stored as a version like a tool cost (part panel →
  *Machining & fixture*), so it is in the tool CAPEX, the CAPEX plan, the dashboard and the country comparison (HS 8487 part, 8466 fixture).
  The lathes and machining centres needed appear in the **machine CAPEX** of the project leader view.
- **Part panel → Machining & fixture**: route and machine with the reason, bar stock, holes, roughing / finishing / drilling time, machining
  time per part, machines needed, fixture cost and CAPEX; every value clickable to its formula and source. *Machining inputs*: route,
  stock shape (round, hex, square, flat, plate) and set-ups per part; they change the RM cost too. Excel and PDF sheet with all steps,
  inputs and rate versions.
- Everything new is added, nothing changed: the process *Machined* got the part type `machined` (it was empty), new Materials and
  Parameters rows, the tables *Stock sizes* and *Machining data*, the formulas of `rm_machined` and `machining`, and EXAMPLE rates
  (bar, chips, fixture, duty). All EXAMPLE until you replace them. Samples: `samples/machined_shaft.step`, `samples/machined_block.step`.
- Code: `backend/app/machining.py` (seed, stock search, machining & fixture), `geometry.machining_features`. Tests: `tests/test_machining.py`.

## Flow simulation: filling, pressure, defects, cooling, stress and machine (stage 39)

On a part's panel (plastic, die casting, foundry, EPS, blow moulding) open **Flow simulation** and press *Run flow simulation*.
It runs in the background with a **progress bar** (it also says when it waits for another simulation), so a large part never
leaves the page silent. Every run is **saved** with its **PDF report** and **video** under *Saved simulation runs* (date, revision,
who, clamp force, cycle, corrections), to download again later without calculating again.

- **Method** (`backend/app/flow_sim.py`): a 2.5D "dual-domain" solver on the surface of the 3D model. The CAD triangles are split
  to an even mesh (`mesh_size_mm`, at most `mesh_faces` triangles), the wall thickness is measured by rays through the part (rims and
  edges are told from thick sections by 4 tilted rays), and the two skins of every wall are linked through the thickness.
- **Gate**: typed (x, y, z in mm) or found by the solver (the gate with the least flow resistance to the last point to fill); 2–8
  gates are added where the flow resistance is highest.
- **Filling**: the part fills in the order of its flow resistance, Σ length / (h / h_ref)^k (Hele-Shaw); fill time from *Flow rules*
  (plastic: shot volume; die casting: the **NADCA** formula K · (Ti − Tf + S·Z) / (Tf − Td) · T; foundry: bottom-up by height, pour
  time K · √kg; EPS: bead filling). **Fill-time map** and a **filling animation** in the video.
- **Pressure** (plastic): power-law melt, dp = 12 η(γ̇) v L / h², η = η_ref (γ̇ / γ̇_ref)^(n−1) → injection pressure (+ runner loss),
  pressure map, **clamp force** from the pressure on the projected area or the hold pressure (die casting: intensification
  pressure; EPS: steam; blow: blow pressure; foundry: the **weight on the cope** against the metal head).
- **Thermal**: cooling time h² / (π² α) · ln(4/π · (Tm − Tw) / (Te − Tw)) (plastic), solidification B · (h/2)² (Chvorinov; metal, EPS),
  flow-front temperature. **Cycle time** (2 Jan 2027): the cooling / solidification time is the 95 % value **by area** (a few small
  thick spots - bosses, fillets, rib roots, many small CAD triangles - no longer set the cycle; they are still shown as hot spots), and
  for plastic the hold time runs inside the cooling time: cycle = fill + the longer of hold and cooling + open / eject. Saved runs keep
  their old numbers: run Simulation 2 again to get the new cycle into the part cost.
- **Defects, with where they are** (cm² at x, y, z): short shot / hesitation / misrun (a thin section crossed for longer than its
  freeze-off time, or pressure above the machine), **weld lines / cold shuts** (fronts meeting head-on; weak when the front is
  cooler), **air traps / gas porosity and blow holes** (last to fill; foundry: gas that cannot rise to the vents), **sink marks,
  voids and shrinkage porosity** (hot spots that solidify after their feed path from the gate; risers sized by modulus × 1.2 for
  castings), **stress areas** (sharp inside corners, steep cooling-time changes: residual stress / warpage); blow moulding: wall
  after stretching, over-stretch, thin corners.
- **Machine**: clamp force, injection / metal pressure, shot volume and weight → the smallest machine of `trial_machine_process`
  that takes it, and a check against the production machine of stage 33.
- **Master data** (Mould & die database, EXAMPLE values until you replace them): **Flow materials** (viscosity and n, diffusivity,
  no-flow / min-flow, solidus, liquidus, Chvorinov B, NADCA K and Z, shrinkage, modulus, bead size, PET stretch limit; one row for
  every moulded / cast material) and **Flow rules** (per part type, formulas evaluated in order). Every number of the report shows
  its rule or material row.
- **Accuracy**: a physics estimate for design and costing decisions, not a certified 3D Moldflow / MAGMA result (no packing,
  fibre orientation, warpage magnitude or turbulence). For the tool release of a critical part, run such a program and **attach
  its report** (PDF / MP4) under *Saved simulation runs*.
- **Speed**: about 15–60 s for a large part (150,000 solver triangles), plus about a minute for the video. The analysis video of
  *Simulation & analysis* is also made in the background now (*▶ Make the video*) and is 10× faster than before: each view of the
  part is drawn once (`render3d.face_view`) and only coloured for each map. Before, a detailed 3D model (300,000 triangles) took
  13 minutes on a server and more than 30 minutes on an office PC, so *Analysing the 3D model…* seemed to hang.
- Code: `flow_sim.py`, `sim_jobs.py` (background jobs), `render3d.py` (`face_view`, `paint`), `pdf_report.flow_pdf`, saved runs in the
  table `sim_runs` of your project database (files in the storage folder). Tests: `tests/test_flow_sim.py`.

## Toolmaker review of the tool design (stage 43)

On the part panel, under **Tool design**, the **Toolmaker review** lists what must be true before the design is frozen, for every tool
(each die stage, or the mould). Nothing is fixed in the code: the points, their check formulas and whether they block are in
**Master data → Mould & die database → Review checklist** (shipped as EXAMPLE rows for plastic, die casting, foundry, EPS, blow and sheet metal).

- **Automatic points** have a check formula over facts of the design: `made_parts`, `std_parts`, `no_material`, `no_hardness`,
  `rules_example`, `machine_typed`, `machine_bad`, `sim_runs`, `shut_height`. Example: `no_material == 0`. The page shows the formula and the message when it fails.
- **Toolmaker points** have no formula and are signed on the page: *ok*, *issue*, *not applicable* or *waived*. *Issue* and *waived* need a comment (why).
  An automatic point that fails can be *waived* with a comment.
- **Sign-offs are never overwritten.** Every decision is a new row (who, when, comment); the latest counts and *Review history* shows all.
- **Blocking points** (column *Blocks freezing the tool design*) stop the design loop from moving to its last status (*Tool design frozen*)
  until they are ok, not applicable or waived. The error names the open points.
- API: `GET /api/parts/{id}/tool-review`, `POST /api/parts/{id}/tool-review` with `tool`, `item`, `status`, `comment`.

## Design skills: the tool design learns from your corrections (stage 44)

Every change you save in **Tool design → Drawing data** (heat treatment, surface treatment, general tolerance class, Ra, tolerance unit)
is remembered with the tool part's name (e.g. *Cavity insert*), the part type, who and when.

- **When it becomes a skill.** The same value for the same field of the same tool part, set on at least **`skill_min_parts`** different parts
  (Master data → Mould & die database → Design rules, one row per part type, EXAMPLE value 2), becomes a skill. Without that row nothing is applied.
- **What a skill does.** On the next tool designs that field starts with the learned value, marked **skill** on the drawing data and printed on
  the detail drawings (PDF / DXF) and the BOM. When two values compete, the one set on more parts wins.
- **You stay in control.** A value typed on the part always wins over a skill. Under *Design skills learned by the team* every learned value shows
  the parts, who taught it and its state (applied, needs more parts, another value wins, switched off), with **Switch off / Switch on** (kept as history).
- **Released drawings never change.** When the design moves to *Tool design frozen*, the skill values it shows are written into its own drawing data
  (revision history: *Design skill values kept at release*).
- API: `GET /api/design-skills?part_type=…`, `POST /api/design-skills/status` with `part_type`, `component`, `field`, `value`, `active`.

## Tool internals, production data, strength check (FEA) and 3D outputs (stage 45)

All four are on the part panel under **Tool design**, after *Make the tool design*. Every number comes from the tool design, the tool cost
or Master data → Mould & die database → Design rules (new rows, EXAMPLE until you replace them).

**1. Tool internals.** Each mould shows *Internals*: ejector pins placed under the part vs the pins the pitch rule wants, cooling lines placed
clear of the part vs the lines tried, screws and dowels. The toolmaker review checks them (new rows *All wanted ejector pins are placed*,
*All cooling lines are placed clear of the part*, *Plates are held by socket head screws*).

**2. Production data for suppliers** (steel purchase and toolmaker quotes), per made tool part:
- **Stock size** = finished size + 2 × `stock_allowance_mm`, rounded up to `stock_round_mm`; **steel kg** = stock volume × the density in Tool materials.
- **Operations** from the part's own features: saw and square, drill / ream / tap / counterbore by hole kind, deep-hole drill the cooling lines,
  pockets and openings, CNC / EDM of moulding faces, heat treatment and grinding when hardened, surface treatment from the drawing data.
- **Cost (INR) = a split of the tool cost**, so the parts never disagree with it: a steel line (e.g. *Cavity insert (steel)*) goes to that part, the mould
  base / die set to the plates, the process groups in `production_cost_groups` (cutting, machining, polishing, treatment) over all made parts,
  by stock weight. Standard parts and tool-level costs (design, fitting, try-out, overhead, profit, packing, transport, warranty) are listed;
  **parts + standard parts + tool level = the tool cost**. Download: *Production data (Excel)*.

**3. Strength check (FEA)** with the free programs **Gmsh** (mesh) and **CalculiX** (solver), real FEA only:
- Parts: those whose name starts with a name in `fea_parts` (moulds: cavity insert, core insert, B plate; dies: die plate, bottom shoe).
- Load: the clamp / press force of the tool cost (÷ cavities) as cavity pressure on the moulding / forming faces seen from that side inside the
  part outline, clamp direction; total = that force. A blanking die plate is loaded on the ring around its opening.
- Support: inserts and the die plate held on their flat back face; the B plate and the bottom shoe on two strips (spacer block width, else
  `fea_support_strip_mm`). The B plate is checked alone (the support plate under it is left out): on the safe side.
- Result: largest deflection and von Mises stress (element average) against `fea_max_deflection_mm` and `fea_allow_stress_mpa`, with a picture;
  steel `fea_e_mpa`, `fea_poisson`, element size `fea_mesh_mm`. Runs in the background with progress; every run is kept; the toolmaker review
  reads the latest run of the revision. A peak at a thin feature (a core pin of a boss) is real: the picture shows where.
- **Memory (audit after stage 56):** CalculiX runs its *iterative* solver (same result as the direct one: B plate 250 × 230 × 60 mm,
  132,000 elements, 0.15239 vs 0.15243 mm and 348.6 MPa both, in about 1 GB and 1.5 min instead of 6 GB and 6 min). The mesh is
  counted before the solver: above `fea_max_elements` (Design rules, EXAMPLE 250,000 ≈ 2 GB) the check stops with a message
  (make `fea_mesh_mm` larger, or raise the limit if the PC has the memory) instead of filling the PC's memory.
- **Small round features (audit):** curved faces get `fea_mesh_per_circle` elements around a full circle (Design rules, EXAMPLE 12).
  Before, the Ø3 mm boss pins of the sample core insert were one element thick at `fea_mesh_mm` and bent 1.7 mm sideways (906 MPa)
  under the clamp-direction load; now the core insert gives 0.012 mm and 125 MPa (a solid insert on its full back face), and the
  10 mm mesh no longer fails on cooling holes, so no finer retry is needed (B plate 140,000 elements, about 1 GB, 2 min).
- **Install** (once): on Windows run **`DTC_Install_FEA.bat`** (puts Gmsh in the app's Python), then copy **`ccx.exe`** of the Windows CalculiX build
  (from the official CalculiX site, with its .dll files) into `DTC_Data\tools\calculix`, and restart. Without the programs the check says
  *Not available* and how to install them; nothing is estimated instead. Linux: `pip install gmsh` and the `calculix-ccx` package.

- If the CalculiX download holds several solvers (e.g. `ccx_dynamic.exe` and `ccx_static.exe`), the app takes the one that starts, the
  static build first; one that misses a .dll (the dynamic build needs Intel's `mkl_rt.2.dll`) is skipped and named on the page.
  `python dtc_manager.py fea` (or `DTC_Install_FEA.bat`) shows which one is used. A new `DTC_*.bat` of a new version is copied up by
  every update, also when the old `dtc_manager.py` did not know it yet.

**Speed.** The 3D tool design is made once and kept while nothing it depends on changes (part, revision, tool cost, inserts,
drawing data, design skills, master data and rates). Every block of the tool-design panel and every download (STEP, STL, PDF,
release ZIP, 3D viewer) uses it: on the example cover the panel's seven requests went from 56 s to under 4 s (about 1 s when kept).
Any change makes a new design on the next request.

**4. 3D outputs.** *Open 3D viewer* (per tool): rotate, zoom, explode, show the workpiece, click a part for its item, material, hardness, size,
stock, steel kg and its INR share. The explode separates the parts by stacking order, so a part that sits in a pocket (cavity insert in the
A plate, core insert in the B plate) comes out of it, and the view pulls back to keep the whole stack in sight; a selected part is shown
solid and the others see-through (switch off with *See through the others*). The same viewer is a single HTML file in the release ZIP (opens offline). Also: assembly STL, and STEP, STL and
a picture of every tool part (production-data table); the release ZIP holds `3D/STL/`, `pictures/` and the viewer.

## Cavities, gate, overflow, ejection and cooling of the mould (stage 46)

For every mould (plastic, die casting, EPS, blow moulding) and the foundry pattern equipment. Everything is on the part panel under
**Tool design**.

**1. Cavities first.** *Make the tool design* now asks the number of cavities before anything else (then the production machine of stage 33,
then the design). The form shows the **recommended** number of Stage C of the tool cost (cavities needed for the volume, cycle and OEE, and
what limits it). *Take the recommended* keeps following Stage C; a **typed** number (1-256) is saved as the tool input *cavities*, so the tool
cost, the layout, the mould base and the 3D design all use it. Change it later with *Cavities…*. The answer is kept on the part and logged.

**2. Mould systems: every size by a formula in master data.** New table Master data → Mould & die database → **Mould systems**: one row per
value, in order (part type, system, name, formula, unit, meaning, why; kind *value* or *check*). A row uses the facts of the design (part size,
volume, surface, weight, wall, cavities, layout, runner length, mould base plates, cooling circuits), the numeric Design rules and Parameters,
the material window (Process windows) and the flow material (Flow materials), and every row before it. The tool design panel shows each value
with its formula, the inputs and their values, and the source. **Type your own value** in *Your value* (empty = back to the formula): a typed
value wins and is marked *typed by you*. The values go on the drawing notes; failing checks go to the toolmaker review
(*Mould systems checks pass*). All seeded rows and the Design rules they use are **EXAMPLE** until you replace them.

| System | Plastic | Die casting | EPS | Foundry |
|---|---|---|---|---|
| Gate | gates per cavity by flow ratio (`flow_ratio_max`); thickness = `gate_thk_factor` × wall; width W = n × √(part surface) / 30 (`gate_n_factor`); land; runner D = √W × ⁴√L / 3.7; several edge gates per cavity built in 3D | NADCA fill time; gate area = volume / (fill time × `gate_velocity_m_s`); thickness, width; runner section = `runner_area_factor` × gate | fill guns per cavity = part volume / `eps_cm3_per_gun` (checked against the tool BOM) | poured weight, pouring time, choke area by Bernoulli; sprue, runner and ingate by the gating ratio; riser by the modulus method |
| Overflow | – | count by `overflow_pitch_mm`, volume = `overflow_pct` of the part, length from the volume | – | – |

**3. Ejection: the part comes off the core.** Ejector stroke needed = part height + `eject_extra_mm`. The catalogue mould base gives spacer block −
ejector plates − stop discs; when that is short (the example cover: 20 mm of stroke for a 30 mm part) the design **raises the spacer blocks**
(the mould gets higher; noted on the drawings and as a review check). The opening stroke = `rec_stroke_factor` × part height +
`rec_stroke_extra_mm`. EPS moulds get **pneumatic ejectors** (count by projected area, stroke checked). The production machine check (stage 33)
uses this ejector stroke. In the **3D viewer**, *Open & eject* (or *▶ Play*): the half above the parting plane lifts by the opening stroke, then
the ejector plates, pins, lifters and the part move up by the ejector stroke.

**4. Cooling circuits and water.** The channels in the inserts are joined into **circuits**: per insert half and row of cavities, the water
comes in through the plate on the operator side, runs through every insert of the row (bridge tubes with O-rings between them), turns back
in a cross channel of the last insert (plugged) and goes out on the same side. When the cross channel would hit the part, each channel is
its own straight circuit (OUT on the far side). IN / OUT nipples, plugs and O-rings are in the BOM; each circuit is listed on the drawing.
Per mould (plastic, die casting, blow; EPS: the spray in the two steam chambers): cooling time, heat per shot and in kW, **coolant inlet
temperature to keep** (mould temperature of the material window − `water_below_mould_c`), flow per circuit (the larger of the heat
load with `water_dt_max_c` and turbulent flow `reynolds_min`), speed, Reynolds number, **outlet temperature**, pressure drop of the longest
circuit. Checks: a circuit was placed, the inlet is not below the dew point (`dew_point_c`, the mould would sweat), the pressure drop is within
the pump (`tcu_pressure_bar`). The coolant is in Design rules `coolant_medium` (die casting: thermal oil).

**5. The flow simulation runs on the designed gate.** *Run flow simulation* uses by default **the gate(s) of the mould design** (first
cavity), mapped back to the part model, and the designed gate size: the shear rate in the gate (γ = 6Q / (W h²)) against the material limit
(Flow materials `max_shear_1_s`), and when the gate freezes against `gate_freeze_share` × the part cooling time (plastic). Both give a
correction when they fail, on the screen and in the PDF. Choose *found by the solver* or type a gate point for the solver's own gate.

## Saved files with revisions (stage 47)

Every file the software makes for a part is **saved in the database** the first time it is made: drawings, the tool design (picture,
3D viewer, STEP, STL, drawing set, release pack), RM / part / tool cost sheets, country comparison and *India vs China*, simulation
reports and videos, PO pack, production data, drawing data and the rest. Asked for again, the saved file comes back at once, **also
after you close and open the app**, while the data it was made from has not changed. The bytes are in the storage folder, so
`DTC_Backup.bat` backs them up and `DTC_Restore.bat` brings them back. This works for every part type: plastic, die casting, foundry,
sheet metal, EPS, blow moulding and machined.

- **When the data changes**, the saved file is marked **out of date**. The next revision is made when you open or download it again,
  and saved next to the earlier ones. A change of the part, its project, revisions, tool cost, inserts, drawing data, review, cavities,
  machine, mould systems, simulation runs, master data / rates, drawing settings (logo, company, checked / approved by) or the
  software version all count. Each group is hashed on its own, so every revision says **what changed**.
- **Part panel → Saved files**: every file with its revisions (newest first), *up to date* / *out of date*, what changed, by whom and
  when, and size. Every revision can still be downloaded (the file name gets `_rev<n>`).
- **The slow calculations behind the panels** (3D tool design, simulation) are kept on disk too (`storage/kept`), so after a restart
  the panel opens without designing or simulating again. A software update makes them once more (the kept ones belong to the old
  version).
- The saved-file step runs inside the login and tool-group checks and outside the logo stamp, so a saved file carries the logo and a
  user only gets files of his tool groups. Query parameters a page adds only to get a fresh picture (`t`) do not make new files.
- API: `GET /api/parts/{id}/saved-files`, `GET /api/parts/{id}/saved-files/{rev id}`; every saved download answers with the header
  `X-DTC-Saved: rev n …`.

## India vs China on every tool and part cost line (stage 48)

The **Tool cost** and **Part cost** tables of the part panel get two more columns: the same line worked out in the **comparison
country** (Part register setup → Register settings `compare_country`, **CN** unless you change it; any code of Master data → Countries
other than IN), in its currency (**CNY**) and in **INR** (approved forex). The values come from the same RM, tool-cost and part-cost
engines as India, with that country's approved rates; nothing new is calculated. Click a China value for its formula, inputs and rates.

Under each table are the **landed rows** for India and China: ex-works, freight (sea / air per kg), insurance, CIF, BCD (by HS code and
origin, FTA rate when available), SWS, **IGST shown with its credit taken** (Parameters `igst_claimable`), clearance, inland transport,
and the **landed cost at the factory**. These are the same rules and approved `duty`, `freight` and `import` rates as the country
comparison (stage 11). A note says how much China landed is dearer or cheaper than India.

Downloads: **⬇ India vs China (Excel / PDF)** under the tables, `<part>_cost_India_vs_China.xlsx / .pdf`, with a tool cost sheet, a part
cost sheet (India | unit | China CNY | China INR per line, then the landed rows) and the rates used. With another comparison country
the names follow it (e.g. `_India_vs_Vietnam`). The China rates, duties and freight are EXAMPLE values until you replace them.

**Logo and company name**: PDFs had no logo on a fresh Windows install, because the stamp needs `pypdf`, which was not in
`requirements.txt`. It is now, and `DTC_Update.bat` installs it. A test checks that every PDF, Excel and ZIP of a part carries the logo
and *Design to Cost*, and another that every library the code imports is in `requirements.txt`.

## Scrap used again and scrap rate as % of the RM price (stage 49)

For **plastic, die casting, foundry, EPS and blow moulding** (sheet metal and machined parts are as before) the RM cost now follows
how the shop floor works. Scrap = gross − net weight (runner, sprue, biscuit, overflows, gating). A share of it is used again in
production (regrind / remelt), so only the **virgin** material is bought. The scrap left is **sold** at the scrap rate:

    scrap used again   = scrap × scrap_reuse_pct / 100
    virgin material    = material used (gross + purge / melt loss) − scrap used again        → RM cost = virgin kg × RM rate
    scrap left to sell = scrap − scrap used again                                             → scrap credit = − kg × scrap rate
    scrap rate         = RM rate × scrap_rate_pct_of_rm / 100 when that % is above 0, else the fixed scrap rate (rate library)

Example: gross 2 kg, net 1.4 kg → scrap 0.6 kg; 20 % used again = 0.12 kg → virgin 1.88 kg; 0.48 kg sold.

Both % come from the **part** (RM inputs, traced as your input), else the **material** (Master data → Materials, new columns
`scrap_reuse_pct`, `scrap_rate_pct_of_rm`; blank = not set), else the **family** (Master data → Parameters). The starting values are
**0 % and 0**, so RM costs stay as before until you enter your values. The new steps are Cost formula rows (`reused_g`, `virgin_g`,
`sold_g`, `scrap_value`) and every step is traced. Your own edited formula rows are kept on update.

## Several countries per part, traces for admin, tool life per part (stage 50)

- **Producing country + "Also cost in"** (part panel → *RM inputs, country and month*, now above the RM cost table). The producing
  country (default India) is yours: its costs are stored as versions and used by BOM, dashboard and PO pack. Tick other countries
  in *Also cost in* (several with Ctrl / Shift). The default is the Register settings `compare_country` (China), so a part shows
  India + China until you change it. The **RM cost, Cost build-up and Part cost** tables get two columns per country (its currency,
  INR; an INR country gets one), a **forex row** (INR per 1 unit), and the landed rows under the tool and part cost. Every
  country is costed live with its own approved rates. A part produced in China now shows China in its own column and India
  next to it; before, the China values were shown under "India". Downloads are named after the countries:
  `<part>_cost_India_vs_China_Vietnam.xlsx / .pdf`, with RM, tool and part cost sheets.
- **Opening a trace needs the permission "Open traces"** (admin by default; Admin → permissions can give it to another role or
  user). Other users see the plain values, with no click and no rate table.
- **Tool / mould life (shots)** in the part data block, next to Programme life. Blank = Master data → Parameters. It sets the
  tools over the programme and the part-cost amortisation (parts per tool life = shots × cavities), and is traced as your input.
- **Suppliers removed** from the menu, the Suppliers page and the part panel (the `/suppliers` page goes to Parts). The supplier
  data and its API stay in the database.

## Country rate book: RM, labour, process, electricity, transport per country (stage 51)

One Excel workbook per country (all countries of Master data → Countries), last **24 months**, INR first, every value with its source.

- **Run it monthly:** `python -m backend.app.country_rate_book` (all countries) or `--countries CN,IN`; `--offline` builds from the
  saved history without downloading. Windows kit: **DTC_Country_Rates.bat** → `DTC_Data\country_rates\`. GitHub Actions: the monthly
  rate update builds them and attaches them to the run (Actions → run → Artifacts, kept 90 days). File: `Country_Rates_China_2026-10.xlsx`.
- **Sheets:** *Summary* (latest, Δ 12 months, Δ since the first month, data gaps, count of EXAMPLE rates) · *RM_Price* (A: world
  market prices per month in USD, INR/kg and the local currency/kg, price indices; B: every part RM grade, tool / mould steel and
  scrap rate of the tool per month, **grouped by family** (carbon & alloy steel, sheet steel, stainless, aluminium casting /
  wrought, zinc, magnesium, copper alloys, cast iron, plastics, tool & mould, scrap) with the market index it follows and that
  index's change; C: **about 60 more common grades** not yet in the tool (EN24, EN31, 20MnCr5, SS 316 / 202 / 409L, D3, M2, LM2,
  LM25, ALDC2, AlSi9Cu3, 6063, Zamak 5, AM60B, HDPE, PMMA, EPDM …) with equivalents and the index they follow, yellow monthly
  cells for your quotes - add a grade on Master data → Price master and it moves to B); **B2 / B3: indicative 24-month price trend of every grade** in the local currency and INR = latest approved rate × (market index × local currency per USD) of the month ÷ the same in the base month (latest month with index data up to the rate month). Excel formulas, lilac cells, marked *indicative, not a quote*; based on EXAMPLE rates until you replace them; grades without a market index (e.g. magnesium) are left out; a currency without a free monthly forex (VND) follows the index ratio in USD only) · *Labour* (ILOSTAT hourly earnings by
  skill level 1 / 2 / 3-4 and manufacturing monthly earnings, yearly; the tool's fully loaded labour rate per grade and its inputs) ·
  *Process_Cost* (machine hour rate of every machine and the process rates of the tool; cost drivers) · *Electricity* (the tool's
  power rate; Eurostat half-yearly industrial price for EU countries; official tariff publisher; yellow entry rows; gas / coal /
  power index) · *Transport* (the tool's freight rates; Brent, diesel, sea and truck freight indices; yellow entry rows for your
  container and diesel quotes) · *Forex* (INR per USD, local currency per USD, INR per local currency, check against the tool's
  approved forex) · *Sources* (publisher, link, frequency, latest period, MARKET / APP / GAP, refresh log).
- **Colours:** green = downloaded market data, blue = approved rate of the tool, orange = EXAMPLE or fallback, yellow = your entry.
- **Sources (free, official):** FRED of the St. Louis Fed (IMF primary commodity prices = LME metals, iron ore, rubber, Brent, gas,
  coal; US BLS producer price indices for steel mill products, plastic resins, electric power, deep-sea and truck freight; US EIA
  diesel; Federal Reserve H.10 forex), ILOSTAT (ILO), Eurostat `nrg_pc_205`, World Bank `PA.NUS.FCRF`. The downloads are kept in
  `country_rate_book_history.json` next to the workbooks: append-only, a value revised by the source is replaced and logged, a
  source that fails is logged and the history stays in use.
- **ILOSTAT** may refuse automatic downloads (HTTP 403). Then open these two links in your browser (each saves a CSV in Downloads):
  - hourly earnings by skill level: `https://sdmx.ilo.org/rest/data/ILO,DF_EAR_EHRA_SEX_OCU_CUR_NB/IND+CHN+KOR+JPN+THA+VNM+DEU+USA.A..SEX_T..?startPeriod=2018&format=csvfile`
  - monthly earnings by activity: `https://sdmx.ilo.org/rest/data/ILO,DF_EAR_EMTA_SEX_ECO_CUR_NB/IND+CHN+KOR+JPN+THA+VNM+DEU+USA.A..SEX_T.ECO_ISIC4_C.?startPeriod=2018&format=csvfile`

  and run `DTC_Country_Rates.bat --ilo-file "C:\Users\<you>\Downloads"` - a folder takes every ILO earnings CSV in it with the
  names the ILO gives them (or give each file with its own `--ilo-file`). A CSV saved from the ILOSTAT data explorer (codes, or codes and labels) or the older ILOSTAT bulk CSV works too. A file
  that is not found or not an ILOSTAT earnings CSV is reported (NOT FOUND / 0 values) and the workbooks are still built. Once
  imported, the figures stay in the history: import again only when ILO publishes a new year.
- **What is not free:** steel and plastic grade prices per country (only the US PPI as a trend), machine hour rates, industrial
  electricity tariffs outside the EU, container freight indices. These come from the tool's own rates (replace the EXAMPLE
  values on the Rates page; approved rates fill the month columns at the next refresh) or the yellow entry rows. Nothing is
  filled in or guessed: a month without data stays empty. Master data is never changed by the rate book.

## Monthly automatic country rates (stage 52)

Every month each country gets **new approved rates** by itself, and an admin can still change any of them.

- **When:** the Windows kit starts the app with `DTC_AUTO_RATES=1`; the first start in a new month runs the update in the
  background (about a minute). Also: Admin → **Monthly rates** → *Update rates now* (admin), or `DTC_Country_Rates.bat`
  (`python -m backend.app.auto_rates [--ilo-file …]`). The country rate book workbooks are built in the same run.
- **What is written** (user *Auto monthly update*, origin `auto monthly`, approved, source text and link on every value):
  - **Forex:** INR per CNY / USD / EUR / JPY / KRW / THB / TWD = market monthly average (FRED); VND from the World Bank yearly rate.
  - **RM grades, tool & mould steels, scrap values:** last approved rate × (market index × local currency per USD) of the latest
    published month ÷ the same in the month the last rate stands for (an auto rate says it: `index 2026-10→2026-11 ×1.0312`).
    The index per grade is the one shown in the country rate book (LME aluminium / copper / nickel / zinc / tin / lead, iron ore,
    US steel and resin price indices). No newer index month → no new version that month.
  - **Electricity:** Germany = Eurostat half-yearly industrial price (EUR/kWh); other countries × the US PPI electric power ratio
    (no free tariff series).
  - **Salaries:** × the ILOSTAT yearly wage change of the country when ILO publishes a newer year (the year seen first is the
    baseline). Machine hour and labour rates are formulas over these, so they follow.
- **Admin stays in charge:** change any value on the Rates page (a new version). A rate that already has a version in a month is
  never written again by the update, and the next month starts from the latest approved value - so your value becomes the base.
  Results built on EXAMPLE rates stay EXAMPLE until you replace the base.
- **Log:** Admin → Monthly rates (last runs) and the Rates page update log. A failing source is logged; the last approved rates
  stay in use and costing never breaks. ILOSTAT refuses automatic downloads by design: the saved wage files are used.

## Unique codes, live prices from the Price master, main and sub materials (stage 53)

- **A unique code on every row** of General master data, Mould & die database, Countries, machines & formulas and Part register
  setup (first column *Code*), and on every Price master item. A code is never changed or reused: it belongs to what the row
  is (its material, steel, machine, process, name …), so changing a value keeps the code and a new row gets the next number.
  Part materials are coded by family - RM-STL carbon / alloy steel, RM-SHT sheet steel, RM-SS stainless, RM-ALC aluminium
  casting, RM-ALW aluminium wrought, RM-ZN zinc, RM-MG magnesium, RM-CU copper / brass / bronze, RM-CI cast iron, RM-PLC /
  RM-PLE commodity / engineering plastics, RM-RUB rubber - tool steels TS-, machines MC-, process rates PR- / PU-, parameters
  PA-, every other table by its initials (e.g. DR- design rules). One material has one code in Materials, the flow and process
  tables and the Price master. Search by code on every page; codes are kept per installation.
- **Prices are linked, not copied.** Materials, Tool materials, Machines and Process rates show a *Price* column with the latest
  approved Price master / Rates value for the country and month you pick above the table (default India, this month), with its
  month and EXAMPLE / approved status. Change a price in the Price master (or let the monthly update do it) and every page shows
  it at once; *edit* opens the Price master on that code. The old "Rate / kg (India)" columns of Tool materials and Process
  rates were copies from the first set-up: they are labelled "not used".
- **Main material → sub material.** The part's material is picked in two steps: *Main material* (Master data → Materials →
  Material type, e.g. ABS, Polypropylene (PP), Coated steel sheet) and *Sub material (grade)* with its code (e.g. ABS Colour
  White · RM-PLE-015). The Price master shows *Code · main material* and *Sub material*.
- **More grades** (EXAMPLE until you replace them): PP CaCO3 10 / 20 / 30 / 40 % (= talc / mineral filled; the 40 % grade, 29 Dec 2026, has the flow data and process window of PP talc filled 20 %), PP GF 10 / 20 / 30 %;
  ABS Colour White, Black, Sparkle; GI D, DD, EDD, IF; zinc Zamak 2 / 5 / 7, ZA-8 / 12 / 27; aluminium die casting ALDC1,
  ALDC2, ADC10, AlSi9Cu3, LM2, LM24, casting LM4, LM25, AC4C, sheet 1100, 3003, 5083, 6061, bar 6082, 6063, 7075, 2014; brass
  bar CW617N, CW508L, CW602N (DZR), CW712R, brass sheet CuZn37, CuZn30; gunmetal LG2, brass casting CuZn39Pb1Al-C, phosphor
  bronze PB1; tool steels D3, O1, A2, M2, DC53, 1.2767, 1.2714, H11, 718H, 1.2085, EN31, EN24. Each starts with the price of
  its reference grade in every country ("EXAMPLE: same as ABS until you enter your price"), typical density, and a copy of the
  reference's flow-simulation, process-window, sheet-metal and machining data - so costing and simulation work at once.
  Replace prices in the Price master and densities in Materials with your supplier's values.

## 24-month price history for every rate, and more grades (stage 54)

- **Every rate gets the last 24 months.** The first monthly update on your PC (app start, Admin → Monthly rates → *Update rates
  now*, or `DTC_Country_Rates.bat`) fills the months before each rate's first version, back 24 months, once:
  - **forex** - market monthly averages (FRED; VND World Bank yearly) and **Germany power** - Eurostat half-years: real data;
  - **part RM grades, scrap values, tool & mould steels** - INDICATIVE: first rate × (the grade's market index × local
    currency per USD) of the month ÷ the same in the first rate's month (LME aluminium / copper / nickel / zinc, iron ore, US
    steel and resin price indices; tool steels without an own index follow the US steel index);
  - **salaries** - INDICATIVE: × the ILOSTAT yearly wage ratio; **power** in other countries by the US power price index;
    **sea freight** by the US deep-sea freight index;
  - **everything else** (machine prices, process rates, consumables, rent, utilities, overheads, duties, hours, % settings) -
    INDICATIVE flat: the first value dated back once (there is no free index for them).
  INDICATIVE rows are approved (costing for an earlier month can use them), marked EXAMPLE and say how they were made, by the
  user *Indicative history*. A month that already has a version (yours or the update's) is never written. The Price master then
  shows 24 filled months. Note: steel grades follow the US steel index (tariff-driven rise in 2025) and the forex - treat the
  history as indicative and replace it with your purchase prices where you have them.
- **More grades** (EXAMPLE, price = reference grade until you enter yours): stainless sheet 201 / 202 / 304L / 316 / 316L /
  409L / 410 / 441 / 310S and bar 303 / 304L / 316 / 316L / 410 / 420 / 431 / 17-4PH; EN3B, EN9, EN14, EN18, EN24, EN31, EN36,
  EN353, EN354, EN41B, EN45, EN47, 20MnCr5, 16MnCr5, SAE 8620, SAE 1018 bar; CRCA CR1 / CR2 / CR4, HR D, HRPO, E250, E350,
  HSLA, electro-galvanised, galvannealed, CRNO sheet; PP homopolymer / random / UV, HDPE, LDPE, LLDPE, PVC rigid / flexible,
  HIPS, GPPS, ABS high heat / plating / GF20, SAN, ASA, PMMA, PC GF10 / V0, PC/PBT, PPO, PA6 GF30, PA66, PA66 GF15, PA12, POM
  copolymer / homopolymer, PBT, PET GF30, PPS GF40, TPE, TPU (new main materials: Polyethylene (PE), PVC, Polystyrene (PS),
  SAN / ASA, Acrylic (PMMA), PPO / PPE, PPS, Thermoplastic elastomer); tool steels EN19 / EN36 / EN353, SS 420, 440C,
  SS 304, 1.2311+S, 1.2344 ESR, 1.2379 ESR, ASP 23, Vanadis 4E, tungsten carbide, Ampcoloy 940.

## Cost change report of a project (stage 55)

**Project page → Cost changes.** Pick a date (default: today minus Parameters → all / `cost_change_lookback_days`, EXAMPLE
30 days) and press *Show changes*; the report is shown again after *Recalculate part costs*. For every part of the project
(only your tool groups if your login is limited):

| Column | What it is |
|---|---|
| Part cost on the date | the latest stored part cost version made on or before that day (version, date) |
| Part cost now | the latest stored version |
| Change | ₹ per part and %; ⚑ when it is ±`cost_change_flag_pct` (EXAMPLE 5 %) or more: listed first |
| Status | changed · new since the date (no cost then) · unchanged · no part cost yet |
| Why | the cost lines then / now / change: RM, process, rejection, overhead, profit, packing, tool amortisation, logistics … |

The cost lines come from each stored version's own trace: the terms of the part cost formula (Cost formulas, scope piece),
with every step that is only a sum of other steps (e.g. cost before profit) opened up, so they always add up to the part
cost and follow your formulas. The report only reads stored versions; it changes nothing.

**One click:** *Recalculate part costs (RM + tool + part)* on the project page first recalculates the RM cost and the tool
cost of every part with the latest approved rates (new Price master prices, tool steels, tool life), then the part cost that
uses them - so a price change reaches the part cost and the Cost changes report at once. Only parts whose cost really changed
get a new version. The separate *Recalculate RM* and *Recalculate tools* buttons still work alone. Values in INR (other currencies
at the forex rate stored with each version).

**Excel and PDF (stage 56).** The card's *Excel* and *PDF* buttons download the same report for the chosen date, with your
logo and company name (stage 35): Excel sheets *Summary* (date, threshold, counts), *Parts* (cost then / now with version,
date, change ₹ and %, status, highlighted rows shaded, stored reason, who, rate month) and *Cost lines* (every part's lines
then / now / change, moved lines marked); the PDF (A4 landscape, for management) has the counts, the parts table with
highlighted rows shaded and FLAG, and the cost lines of the changed parts with the moved lines in bold. EXAMPLE rates are
flagged as everywhere else. API: `/api/projects/{id}/cost-changes.xlsx?since=YYYY-MM-DD` and `.pdf`.

## Heat-exchanger fin dies: fin die cost and fin part cost (stage 57)

**Menu → Fin dies.** A generic progressive fin die for AC / heat-exchanger coil fins: any tube Ø, hole (collar) Ø, row pitch,
hole pitch, rows across the strip and progressions per stroke, for the fin patterns **plain, louver, slit and wavy**. Type the
fin spec (or keep the default = your DTC φ5 × 66R × 4P louver die, spec INFB02M-20250807), press *Calculate* (live, nothing
saved) or *Save & calculate*; *Excel* and *PDF* download the cost sheet with your logo. Every value is clickable to its
formula, inputs and rate versions (admin, as everywhere).

| Result | How it is worked out |
|---|---|
| Fin die cost (₹, one die) | the tool cost engine (stage 4) with part type **fin**: fin die set (Mould bases, priced by weight × `base_make_factor`), BOM elements of part type fin (draw sub-dies, draw / pierce & burring / ironing / reflare punches, die buttons, louver / slit sets, wave dies, edge trim, row slit blades, cut-off, strippers, pilots, hitch-finger feed, digital wedges, auto-oiling & air-blow, springs / posts / screws, spare punches and blades) × grades HAP40 / SKH51 / PX-5 / P20 / SK3 × approved steel rates, processes (wire cut, jig and profile grinding, CNC, surface grinding, vacuum and plate heat treatment, fitting, design) × MHR + labour, try-out on the fin press with ≈ 500 kg foil, overhead, profit, packing, transport, warranty; CAPEX = × dies over the programme |
| Stations | draw steps + ironing + louver + slit + wave stations (Mould & die database → **Fin patterns**) + `fin_fixed_stations` (pierce & burr, reflare, edge trim, pilot, row slit, feed, cut-off); die length = stations × max(feed, `station_min_mm`) + 2 × `die_end_mm`, width = foil + 2 × `die_side_mm` |
| Fin press | the smallest fin press (Parameters fin → `trial_machine_process` = *Fin press*) whose tonnage ≥ the die force (Cost formulas **fin_force**: pierce + cut-off / edge trim / row slit, × forming factor × safety), whose foil width (Mould & die database → **Fin presses**) ≥ the strip and whose bed takes the die set; or the press you pick (a warning says when it does not suit). The die height range of the press is checked |
| Fin pack cost (₹) | Cost formulas **fin_part**: foil used = strokes × foil width × feed × t × density; RM = foil × rate − scrap × scrap value; fin oil; press hours = strokes ÷ (SPM × OEE) with SPM = `fin_spm` × pattern speed factor ≤ press SPM max; × (MHR + operators × labour rate); stacking; regrinding (`fin_regrind_pct` of the die every `fin_regrind_strokes`); rejection, overhead, profit, packing; die amortisation over min(die life, programme strokes); logistics |
| Per fin, per kg | pack cost ÷ fins per pack (pack length ÷ 25.4 × FPI) and ÷ net fin weight |

**Inputs per fin die:** the **machine** (a fin press from the press database; blank = the default press, *smallest that fits* =
the smallest whose tonnage, foil width and bed take the die), the **SPM** (typed; 0 = `fin_spm` × pattern speed factor ≤ the
press SPM max; outside the press range = warning), the **RM grade** (fin foil) and the fin geometry (stage 58 reads it from your
part drawing). Fin oil **YBL**: 1 litre per 4 AC sets (indoor + outdoor), Parameters fin → `fin_oil_l_per_ac_set` = 0.25 L,
shared by foil kg: oil per pack = foil kg of the pack × 0.25 ÷ foil kg of one AC set (typed, default 5 kg) × the YBL rate.

**Press database (Mould & die database → Fin presses, one row per machine, add as many as you have):** capacity, stroke,
SPM min / max, die height, slide lift, slide and table size, max foil width, feed (sucking) length, coil ID / OD, motor,
machine size, stroke / SPM variants, source, *default press* (one). Seeded: **YKC-48SH-125 = your machine specification
(default press)** and the YKC H-type series from the manufacturer's table (https://www.yadonpress.com/shop/ykc-series-h-type-fin-press-line):
YKC-18-45, 24-63, 24A-63, 36-80, 36A-100, 48A-125, 48H-125, 60A-160, 160, 200. Each press is also a Machines row (tonnage,
motor kW, table = bed, floor = machine L × W) so its MHR comes from the MHR formulas; load factor, life, residual,
maintenance and the machine price (= PRESS-200) are EXAMPLE until you enter yours.

**Other master data added (rows only, EXAMPLE unless said):** Mould & die database: *Fin patterns*, fin Sizing rules,
Process time parameters, Mould bases (fin die sets), BOM elements, tool steels HAP40, SKH51, PX-5, SK3 (rates = ASP 23, M2,
P20, O1 until you enter yours). Parameters of part type fin (try-out, OEE, SPM, stacking, edge trim, shear, regrind, default
press; die life 200 M and regrind 40 M strokes from your die spec; oil 1 L per 4 AC sets from your experience). Materials:
main material *Aluminium fin foil* with 132 sub-grades (1050, 1100, 1145, 1200, 3003, 3005, 3102, 7072, 8006, 8011, 8079 ×
O / H22 / H24 / H26 × plain / hydrophilic coated / epoxy coated) and *Copper fin foil* (C1100-O, C1100-H, C1220-O); RM and
scrap rates = Aluminium 1100 sheet / Copper in every country until you enter supplier prices (foil premium and coating not yet
in it); *Fin oil YBL (per litre)* EXAMPLE ₹180, other countries by forex, until you enter the YBL price.

**24-month history:** the new rates get their history like every rate (stage 54: foil by the aluminium index × forex, tool steels
by the steel index, machine prices flat, all marked *Indicative history*). On your PC, rates that reach you with an update after
the history was written are filled at the next start from the saved market history (no download); `price_history.missing()`
counts the rates still without it.

**Fin dies are your data** (table `fin_dies`: name, project, fin spec, last cost summary); the master data is only added to. API:
`GET /api/fin-dies`, `GET /api/fin-dies/options`, `POST /api/fin-dies/calculate {spec}`, `POST /api/fin-dies`,
`GET|PUT|DELETE /api/fin-dies/{id}`, `GET /api/fin-dies/{id}/cost`, `/export.xlsx`, `/export.pdf`. Stage 58 = the fin die design (next section), stage 59 = FEA of the fin die.

## Fin die design from the part file (stage 58)

**Fin dies page → Part file.** Upload the fin as **STEP** (best), **DXF** or **PDF** and press *Read the fin from the file*:

| File | What is read |
|---|---|
| STEP (3D fin) | the round holes across the plate: collar / hole Ø, hole centres → row pitch, hole pitch, fin rows, holes per fin, staggered or in line; collar wall → foil thickness; collar height → fin pitch → FPI; fin length × width; tilted faces → *louver* hint (else *plain*) |
| DXF (2D fin) | circles and outline: the same except thickness, FPI and pattern (you type them) |
| PDF | the drawing's text (vector PDF): collar Ø, tube Ø, pitches, thickness, FPI, pattern, "Ø5 × 66R"; every value is marked to check. A scanned PDF has no text: type the values. DWG: save it as DXF |

Tested on your real Creo fin OU220ALALF010_16P (louver, one row, 35 collars Ø5.2 at 16 mm, 560 × 12.7 mm, 0.095 mm): the foil
thickness is the distance between the two largest flat faces (not the collar circles: real collars have fillets and a flare), only the
groups with the collar Ø count as holes (not round edge notches), the fin pitch is from the plate to the collar tip (louvers raised on
the other side are measured apart, `louver_h_mm`), and a one-row fin gets its width as the row pitch. FPI is always marked to confirm.
The tube Ø is the largest standard tube that fits the collar (to confirm). The values fill the form, the ones to check are marked ⚠;
nothing is used until you save. **Die size proposed from the press** (you can change it): rows across the strip = press foil width ×
`fin_foil_use_pct` (EXAMPLE 80 %) − 2 × edge trim, ÷ row pitch, in whole fins; progressions by tube Ø (`fin_prog_small` 4 up to
`fin_tube_small_mm` 5.5, `fin_prog_mid` 3 up to 7.5, else `fin_prog_large` 2). Your Ø5 fin on the YKC-48SH-125 gives
**66 rows × 4P, foil 848 mm** = your DTC die. The part file is kept with the fin die (and what was read from it).

**Fin die design** (after *Save & calculate*), drawing numbers FD-<id>-nn:

| Output | Content |
|---|---|
| Strip / station layout (PDF, DXF) | every station along the die (draw steps, pierce & burr, ironing, louver / slit / wave, reflare, edge trim, pilot, row slit, feed, cut-off) with the hole pattern of one stroke, edge trim, row slits, cut-off, die length and foil width |
| 3D fin die (viewer, STEP, STL) | die set plates, a sub-die plate, stripper and punch holder per station, the punch arrays, row slit blades, cut-off punch, guide posts and the strip; the offline 3D viewer (explode, select, see-through) |
| Detail drawings (PDF set, DXF per part) | every die part: views at one scale, dimensions, hole patterns with tolerances (`hole_tol`, `pitch_tol`, `punch_tol`, `die_opening_tol`, `position_tol`, `plate_thk_tol`, `fit_punch`, `finish_working`), quantity, grade and hardness, heat treatment of the HSS / powder steel parts, title block with your logo |
| Fin drawing (PDF, DXF, STEP) | the fin with its collared holes, pitches, FPI, foil |
| Die BOM (Excel) | the stage 57 die BOM with grade, hardness, make, drawing numbers; sheets Drawings and Stations |
| PO pack (PDF) | technical specification (object, fin pattern, material, die structure and size, cutting-part steels, trial material, YBL oil, guarantee, documents, accessories, standard parts), BOM, list of drawings, signature block, then every drawing |
| Everything (ZIP) | all of the above + `design.json` |

Sizes come from the Sizing rules fin (stage 57) and the new Design rules fin (stage 58): EXAMPLE until you replace them - the design
is a proposal for your die maker to check, like every tool design of the software. API: `POST /api/fin-dies/read-part` (file),
`POST /api/fin-dies/propose {spec}`, `GET /api/fin-dies/{id}/design`, `GET /api/fin-dies/{id}/design/{strip.pdf | strip.dxf | fin.pdf |
fin.dxf | fin.step | drawings.pdf | drawings-dxf.zip | die.step | die.stl | viewer.html | bom.xlsx | po-pack.pdf | all.zip}`.
Stage 59 = the FEA of the fin die (next section).

## FEA of the fin die at the full press capacity (stage 59)

**Fin dies page → Fin die design → FEA at the full press capacity → Run FEA** (a few minutes in the background, with progress;
Gmsh + CalculiX of stage 45 - without them the button says how to install them). Load = the **full press capacity** of the
design's fin press (YKC-48SH-125: 125 t × g = 1,226 kN), your choice.

| Part | Check |
|---|---|
| Pierce sub-die plate, first draw sub-die plate | real FEA of a slice of `fea_slice_rows` rows (EXAMPLE 4) with its button holes, carrying its share of the press force (slice width ÷ foil width): the holes repeat row by row and the load is even, so the slice deflects and is stressed as the whole plate (the whole plate would need ~2 million elements). Sits on its back face |
| Lower die plate (die set) | real FEA under the whole press force on the die area; support `fea_lower_support`: **full** (EXAMPLE: the press table is bigger than the die set and the slugs are blown out) or **strips** (two `fea_support_strip_mm` strips along the long edges, on parallels) |
| Draw, pierce & burr, ironing, reflare punches | buckling by formula: load per punch = press capacity ÷ every working punch; free length = punch length × `fea_punch_free_share`; Euler P = π²EI ÷ (KL)² or Johnson below the transition slenderness (`fea_punch_yield_mpa`); safety ≥ `fea_punch_sf_min`, compressive stress ≤ `fea_punch_allow_mpa` |

Limits `fea_max_deflection_mm` (EXAMPLE 0.02 mm) and `fea_allow_stress_mpa` (300 MPa), Design rules fin. A plate that fails is
analysed again at `fea_thicken_steps` × its thickness (1.25, 1.5, 2, rounded up to 5 mm) and the first thickness that passes is
**suggested** (you change the Sizing rule / die set); a punch that fails gets the longest free length that passes. Your DTC die
at 125 t: pierce plate 0.0048 mm / 26 MPa, draw plate 0.0050 mm / 27 MPa, lower plate 0.0003 mm / 0.7 MPa (full table), pierce
punch safety 21 - all OK. Every run is stored (table `fin_fea_runs`, append only, with its picture); a changed fin spec marks the
FEA out of date. The latest FEA of the current spec is in the **PO pack** and the ZIP (pictures + `fea_results.json`).
API: `GET|POST /api/fin-dies/{id}/fea`, `GET /api/fin-dies/{id}/fea-jobs/{job}`, `GET /api/fin-dies/{id}/fea/{run}.png`.

## Fin parts in Parts, like moulded and pressed parts (stage 60)

The separate *Fin dies* tab is gone: a heat-exchanger **fin pack is a part** of a project, exactly like a plastic or sheet-metal part.

| Step | Fin part |
|---|---|
| Add the part | Import / Parts: upload the **fin STEP** (one fin) in a project, process **Fin press (heat exchanger fin pack)**, material = a fin foil grade (main material *Aluminium fin foil* / *Copper fin foil*) |
| One part | **one fin pack** (one coil's fins): annual volume = packs per year, BOM quantity = packs per product (indoor 1, outdoor 1), part cost = ₹ per pack (per fin and per kg in the trace) |
| Fin spec | read from the STEP (stage 58), die size proposed from the press; **Fin die** box on the part panel → *Fin inputs*: blank = from the file (shown as the grey value), typed = yours (pattern, press, pack length, FPI, rows, progressions, SPM, foil of one AC set …); saving recalculates the costs. No STEP: upload a fin DXF / PDF there |
| RM | the foil RM step of the fin pack cost (gross foil × rate − scrap), stored as RM versions |
| Tool cost | the fin die (stage 57), stored as tool cost versions with its BOM (grades, makes, prices) and CAPEX = × dies |
| Part cost | the fin pack cost (Cost formulas fin_part) with the stored fin die version, stored as part cost versions |
| Design, FEA | the fin die design (stage 58: strip layout, 3D, drawings, BOM, PO pack, release ZIP) and the FEA (stage 59) in the Fin die box; every file is saved with revisions (stage 47) |
| Everything else | BOM roll-up, dashboard, CAPEX plan, cost change report, India vs other countries and landed cost, tool group **Fin dies (heat exchanger)** for user access, like every part |

Fin dies saved on the old page are **moved** at the first start: project *FINDIES · Fin dies (moved from the Fin dies page)*, one fin part
`FIN-<id>` each, with its spec as Fin inputs and its fin STEP (the uploaded one, else one made from the spec) as revision A; /fin-dies
opens Parts. API: `GET|PUT /api/parts/{id}/fin`, `POST /api/parts/{id}/fin/drawing`, `GET /api/parts/{id}/fin-design[/<file>]`,
`GET|POST /api/parts/{id}/fin-fea`, `GET /api/parts/{id}/fin-fea/{run}.png`. Stage 61 = the fin simulation (next section).

## Fin simulation: strip progression, collar forming checks and FEA (stage 61)

**Fin part → Fin die box → Fin simulation → Run fin simulation** (a few seconds in the background; saved as a simulation run of the
part with a **PDF report** and a **video**, like every simulation). The checks are shown live above the button.

| Part | What it does |
|---|---|
| Collar forming checks (formula) | hole-edge strain ln((collar Ø + t) ÷ pierce Ø) ≤ `fin_edge_strain_max`; draw depth per draw step ≤ `fin_draw_step_max` × collar Ø; collar height (25.4 ÷ FPI − t) ≥ `fin_collar_min_mm` |
| Press checks | die force ≤ press tonnage; SPM in the press range; feed per stroke ≤ press feed (sucking) length; foil width ≤ press material width |
| Collar forming FEA | CalculiX, nonlinear (large deformation) axisymmetric model of the foil around one hole: pierce Ø to half the smaller pitch (`fin_form_rings` × `fin_form_layers` elements), elastic-plastic foil σ = K (ε0 + εp)^n (`fin_foil_*`), outer edge held (symmetry in the hole array), the pierced edge drawn up into the collar wall. Results: largest equivalent plastic strain and collar wall thinning (the smaller principal strain in the r-z plane) against `fin_form_strain_max` and `fin_thinning_max_pct`; the first `fin_form_skip_rings` ring at the drawn edge carries the boundary condition and is left out; deformed-mesh picture coloured by plastic strain |
| Strip progression | a picture per station (the strip with the current station highlighted and the collar section after it: dome while drawing, pierced, collar wall, flare after the reflare) and a video of the strip feeding through the die |
| Report | result (correction required or not), every check with its formula, the FEA table and picture, the station pictures, your logo |

Your DTC fin (Ø5.2 collar from a Ø3.12 pierce, 0.095 mm, FPI 21): edge strain 0.53 (≤ 0.6), draw step 0.37 mm, collar 1.11 mm, FEA plastic
strain 0.89 (≤ 1.2), collar thinning 47 % (≤ 50 %) - all OK. Foil data and limits are EXAMPLE (Design rules fin): replace them with your
foil supplier's data and your trials. API: `GET|POST /api/parts/{id}/fin-sim`, files `/api/parts/{id}/sim-runs/{run}/pdf|video`.

## Oil and air system of the fin die (stage 62)

How the fin oil reaches the punches: the fin die now has a designed **mist oil and air blow system**, as your fin die spec asks
(4-4 draw-stage oil, 4-5 pierce oil and air blow, 4-7 edge trim, 4-12 a-c forced oiling, quick couplers). Most of the oil film is put
on the foil by the press line's roll oiler; the die adds mist oil on the punches and blows the slugs out.

| Item | Quantity (traced, Sizing rules fin, EXAMPLE) | In |
|---|---|---|
| Oiled stations | draw steps + ironing + `fin_oil_fixed_stations` (pierce, edge trim) | cost, design |
| Mist oil nozzles | oiled stations × ceil(foil width ÷ `fin_oil_nozzle_pitch_mm`) | BOM, 3D die, strip layout (O marks), schematic |
| Air blow nozzles | `fin_air_stations` (pierce, edge trim) × ceil(foil width ÷ `fin_air_nozzle_pitch_mm`) | BOM, 3D die, strip layout (A marks), schematic |
| Manifold blocks | one per oiled / air-blow station | BOM, 3D (oil and air manifolds along the die) |
| Piping & fittings | 2 × (die length + 2 × die width) ÷ 1000 m | BOM |
| Solenoid valves (oil, air), stroke timer, quick couplers, oil tank & mist regulator | 2, 1, 4 halves, 1 | BOM, schematic |
| Fitting | `oil_air_fit_h_base` + `oil_air_fit_h_per_nozzle` × nozzles (Fitting & assembly) | BOM |

These BOM elements replace the stage 57 lump sum *Auto oiling & air-blow system* (₹85,000), which is set to quantity 0 only while it is
still the shipped row (a price you typed there stays). Your DTC die: 36 mist nozzles on 6 stations, 18 air nozzles on 2 stations,
7 m piping: ₹2.34 lakh with fitting (EXAMPLE prices); the fin die ₹57.97 → ₹59.89 lakh, the fin pack ₹539.75 → ₹539.96.
**Drawing FD-…-OA, oil & air system schematic** (PDF page and DXF) in the drawing set, the PO pack (spec item 11) and the release ZIP.
**Fin simulation checks:** air use = air nozzles × `fin_air_nl_per_pulse` × SPM ≤ `fin_air_supply_nl_min`; mist oil per pack = oil
nozzles × `fin_oil_ml_per_pulse` × strokes per pack ≤ the oil per pack of the part cost (1 L per 4 AC sets).

## Search on long dropdowns (stage 63)

Every dropdown with **12 or more choices** (material grades: ~300 on the Import page, processes, machines, presses, countries,
master-data pickers) opens a list with a **search box** on every page. Short lists stay the normal browser list.

| You do | What happens |
|---|---|
| Click the dropdown (or Tab to it and press Enter / Space / Alt+↓) | List opens with the cursor in *Search…*, the current choice highlighted, "304 choices" |
| Type words, e.g. `gf30`, `alum a380`, a code (`M-108`) or a group (`insert`) | Only lines that hold **every** word (name, value / code or group heading; case does not matter) stay; "5 of 304" |
| ↑ ↓, Page ↑ ↓, Enter or click | Picks the line; the page reacts as before (process suggestion, costs) |
| Esc or click outside | Closes; the value stays as it was |

Only the screen changed: the dropdown itself keeps the value, so no cost, rate or stored version changes (₹0 effect).
Multi-select lists (*Also cost in*) are not changed.
Part panel: the recommended-grade hint names at most 3 other grades of the type and counts the rest (fin foil: "+ 128 more");
*choose* opens the searchable Sub material list. File: `frontend/select-search.js` (style in `style.css`, `.ss-*`).
Test: `tests/test_select_search.py` (every page loads it; browser check in Chromium: search by word, code, group, inside a
scrolling table and a modal dialog).

## Fin parts in the country comparison and landed cost (stage 64)

Fin packs and fin dies now cost in every country, side by side with India, with landed cost at your factory, like every other part
(part panel → *Also cost in*, the all-country table and the downloads `<part>_cost_India_vs_….xlsx / .pdf`).

| What was missing | Now |
|---|---|
| Import duty heading of the fin | Mould & die database → HS codes: fin pack **7616** (articles of aluminium), fin die **8207** (press tools), EXAMPLE, check with your customs broker. Both use the duty rates that exist (BCD, FTA, IGST) |
| Fin pack cost of another country | The fin die worked out in that country line by line, the country's own foil, oil, press MHR and labour rates |
| 24-month history of fin foils | Al fin foils follow the **aluminium** index, Cu fin foils the **copper** index (× forex), like the other grades; the monthly update moves them too |
| Fin foil history already written flat on your PC | At the next start (or Admin → Monthly rates) every month that holds only the flat copy gets an indexed version on top (system user *Indicative history*, EXAMPLE). Append-only: the flat row stays, a rate you typed is never touched |

Example (default fin, EXAMPLE rates, sea freight): fin pack landed in India — India ₹538, Vietnam ₹597, China ₹593, Thailand ₹624,
Korea ₹664, Germany ₹840, USA ₹819; fin die landed — India ₹55.7 lakh, Vietnam ₹61.7 lakh, China ₹75.2 lakh, Germany ₹1.94 crore.
India is the cheapest for both here, because the foil and the die are EXAMPLE values: replace them first.

## Fin die set made to size: 2400 × 1600 × 650 mm, ~4700 kg (stage 65)

The fin die is now designed and costed at the size of your real tool. Before, it was a catalogue die set of two flat plates
(DTC 66R × 4P: 1500 × 1100 mm, 300 mm high, 2,795 kg, ₹59.9 lakh).

| Die size | Where it comes from |
|---|---|
| Length | typed on the part (fin inputs *Die set length*), else die area + 2 × `fin_set_end_mm` (550: hitch feed, cut-off, stacker), rounded up to `fin_set_round_mm` (100) |
| Width | typed, else die area + 2 × `fin_set_side_mm` (300: guide posts, stoppers, manifolds), rounded up |
| Die height in closed condition | typed (*Die shut height*), else `fin_shut_h_mm` (650) |
| Riser block height | die height − (lower shoe 55 + backing 30 + sub-die 45 + stripper 25 + spring gap 10 + punch holder 35 + backing 25 + upper shoe 45) = 380 mm |

All values are Mould & die database → Sizing rules fin (EXAMPLE), traced on screen. A typed size wins; a size smaller than
the die area, or a height lower than the plate stack, is refused with the minimum to type.

**Die parts** (drawings, 3D, STEP / STL, BOM, PO pack): lower and upper die shoe (2400 × 1600 × 55 / 45), 2 riser blocks
(2400 × 45 × 380), die backing plate (lower) and punch backing plate (upper) over the die area, 4 stopper blocks (100 × 100 × 170),
4 guide posts Ø80 with bushes, stripper springs / gas springs (4 per station = 48), 4 lifting eye bolts, plus the station parts as before.

**Weight and cost** (DTC φ5 × 66R × 4P, EXAMPLE rates): die set (shoes + risers) 3,659 kg priced by weight × `base_make_factor`;
whole die **4,702 kg** (your tool ~4,700 kg, `fin_target_kg`). Fin die cost by country:

| Made in | Fin die cost | Weight |
|---|---|---|
| India | ₹76.8 lakh (was ₹59.9 lakh: +₹16.9 lakh) | 4,702 kg |
| Vietnam | ₹78.6 lakh | 4,702 kg |
| China | ₹89.9 lakh | 4,702 kg |
| Germany | ₹2.22 crore | 4,702 kg |

**Your own changes on a fin part are used (fix after testing, 26 Nov 2026):** the price, steel grade or make you change on a
fin die BOM line, a value you correct *for this part only* in the trace, and a catalogue die set you choose with *Use for this
part* are now in the fin die cost, the fin pack cost (every country) and the fin die design (before they were saved but not used).
A die set you choose from Mould bases replaces the made-to-size set, with its own weight. A die height in closed condition
lower than the plate stack is refused when you save it ("type at least 270 mm").

**Press check:** your YKC-48SH-125 (bed 2000 × 1360 mm, die height 280–330 mm, your spec sheet) is kept as it is; the design
warns that the die set overhangs the bed and that the die height in closed condition (650 mm) is outside the press range.
*Smallest that fits* checks the die area on the bed (the die set may overhang) and warns.

## Output packs: every output of a part in one ZIP, in the background, with revisions (stage 66)

One click makes **every output of a part** and saves it in the database: part panel → *Output packs* → **Make output pack**,
or the new page **Output packs** (menu, after Parts) → *Make output pack*. The app makes it in the background: close the part
window or the page, open it again later and the progress is there (e.g. 20 % → 30 % … 100 %). **Stop** ends it after the output
being made. A pack cut short by closing the app runs again when the app starts.

| Column (= folder in the ZIP) | Plastic / die casting / foundry / EPS / blow | Press parts (sheet metal) | Fin press die |
|---|---|---|---|
| Tool design pack | release pack ZIP, drawing set PDF, picture | die design pack PDF, release ZIP, drawing set | release pack ZIP, PO pack PDF |
| 2D drawings (PDF, DXF) | tool drawing, part drawing | tool drawing, part drawing | all die part drawings PDF / DXF, fin drawing |
| 3D (STEP, STL, viewer) | tool STEP, STL, 3D viewer | die STEP, STL, viewer | fin die STEP, STL, viewer, fin STEP |
| Strip layout | – | strip DXF, developed blank DXF | strip layout PDF, DXF |
| Simulation | flow simulation (= Simulation 2, taken from its step), report PDF, video, first-trial process parameters PDF / Excel, saved runs | forming simulation PDF, video | fin simulation (collar forming FEA, strip video), saved runs |
| FEA | FEA of the tool parts (taken from the FEA step), results Excel | FEA of the die parts (taken from the FEA step), results Excel | fin die FEA at the full press capacity, results Excel |
| Tool cost – all countries | tool cost Excel / PDF, all-country comparison (part and tool landed) Excel / PDF | same | same |
| Tool breakdown & raw material | RM cost Excel / PDF | RM cost | fin die BOM Excel, RM cost |
| Part cost – all countries | part cost Excel / PDF, cost by country line by line Excel / PDF | same | same |
| PO pack & production | PO pack ZIP, production data, drawing data | same | – |

**Data from the steps only (1 Jan 2027, owner: "use data from step only with revision, no duplication"):** the pack never runs
Simulation 2 or FEA itself. It takes the **final revision** of each step (e.g. Simulation 2 Rev.02 when Rev.00-02 exist; FEA with its
decisions per line), so no new run is stored next to the approved one and a Go with risk is never lost. A step with no revision on the
part's current data shows *n/a: run it in its step*. The saved Simulation 2 report / video in the pack is the run of that final
revision (not simply the newest flow run). The Files tab and the Output packs page offer only files made from the final revisions:
an older pack's simulation / FEA file made from an earlier step revision is not shown while a new pack waits (older revisions stay
on the step's Revisions page). The separate "Simulation & analysis video" job is gone: it was the same video as *Simulation video*.
A pack started again after a restart also takes the steps (before, its FEA started again from zero). Fin dies have no steps: their
simulation / FEA run in the pack as before.

Columns *Revision* (Rev.00, Rev.01 …, date, who, what changed), *Stage* (the part's design stage when it was made), *Progress*
(bar, % and the output being made; *Yes · 100 %* when ready) and **⬇ ZIP** (`<part>_Rev.00_output_pack.zip`: one folder per
column, `00 Index.txt` lists every output and why one is missing). Each file can also be downloaded on its own. An output that
does not apply to the part shows *n/a* (hover for the reason); one that fails never stops the pack.

**Page (stage 70):** part picture in the *Part* column; the table no longer jumps or scrolls back every 5 s while a pack runs;
when a new revision waits or runs (e.g. auto after an update), the **last finished revision stays shown under it** with its files.

**Revisions:** after your first click, *Auto* is on for the part: every saved change (new STEP revision, material, cavities,
press, inputs, rates or master data) makes the next revision by itself once the part has not changed for 2 minutes. The pack's
own simulation and FEA runs do not count as a change. Switch *Auto* off per part; *Make a new revision now* always works. Every
revision stays in the table and in the database (backups include them). One pack runs at a time; the others wait in line
(order and *Make this pack next*: stage 77j below).
With logins on, a pack runs as the user who started it (their permissions and tool groups); the page lists only your tool groups.

**Faster packs (stage 66b):**

| | Before | Now |
|---|---|---|
| New part (Rev.00), ZIP to download | after everything, ~5.5 min | **first ZIP after ~55 s** (all drawings, 3D, costs, PO pack); simulation and FEA run after it and the full ZIP of the same revision replaces it (~5.5 min) |
| Next revision after a change that leaves the tool as it was (volume, rates, costs, notes) | ~5.5 min (simulation and FEA again) | **~47 s, complete**: simulation and FEA of the earlier revision are used (table shows "✓ Rev.00") |
| Change of the tool (3D revision, material, cavities, machine, design inputs, flow / FEA rules, software) | – | simulation and FEA run again |

How "the tool as it was" is decided: a key of the designed tool itself (every tool part with its size, place and material, gates,
cooling, die set, shut height; for a fin die its spec and sizing rules), the part's 3D revision, material, process and machine,
the flow / FEA rules of master data and the software version. Videos, ZIPs, pictures and Excel files go into the ZIP without
being compressed again; the all-countries comparison is calculated once for its Excel and PDF.

Example: plastic cover, Rev.00 = 31-32 outputs in ~4.5 min (FEA ~3.3 min of it), ZIP ~5.5 MB. Files: `output_pack.py`,
`frontend/output-pack.js`, `output-packs.html` / `.js`; tables `output_packs`, `output_pack_auto`.

## Header and copyright footer on every PDF and Excel (stage 67)

| File | Header | Footer |
|---|---|---|
| PDF (every page) | logo + company name top left (a page that already shows the name, e.g. a drawing title block, keeps its own) | "Copyright © 2026 Design to Cost, all rights reserved", bottom centre |
| Excel (every sheet) | **two new rows at the top**: logo + company name in row 1, the sheet's own title / table from row 3 (before: a floating picture to the right of the table on the first sheet only); also in the printed page header | the copyright line under the data, and in the printed page footer |
| Excel you fill in and upload again (master data, mould & die database, costing setup, rates, register setup, import template, price master, drawing data) | printed page header only: **cells stay where they are**, so the upload keeps working | printed page footer only |
| ZIP packs (PO pack, release pack, output packs) | the same for every PDF and Excel inside | |

When the rows move, everything that points at the cells moves with them: formulas (also those on other sheets), merged cells,
frozen panes, filters, validations, conditional formats and pictures. A workbook with charts keeps its cells (its picture and
footer are still added). Nothing is recalculated: ₹0 effect. File: `branding.py` (`FOOTER`, `UPLOAD`).

## Family tools: one mould / die for 2–4 parts (stage 68)

Menu **Family tools** (`/family-tools`). Each part is uploaded and costed as usual (own RM, drawings, simulation, outputs stay as they are);
then you group 2–4 parts of one tool type into a family tool.

| Tool type | Mode | What the tool is | How it is costed |
|---|---|---|---|
| Plastic, EPS, die casting, blow, foundry moulds | **Same shot** | every shot makes all parts; one mould base takes the cavity blocks of every part | each part's own cavity / core lines (its own engine, with its family cavities) + **one** base: every side-by-side arrangement (each block straight or turned) is tried, the smallest standard base wins; clamp force and try-out machine from Σ cavities × area |
| Sheet metal (stage or progressive) | **Same stroke** | every stroke makes all parts; one die plate per stage takes the work areas of every part | per stage: work areas side by side with `family_gap_mm` (new Sizing rule, EXAMPLE 25 mm) → die set; press force = Σ |
| Sheet metal (stage or progressive) | **Swap inserts** | one common die set; parts run one after another, only inserts / changed stations are swapped | every BOM line starts **common** (counted once at the largest part's value); you tick the lines each part needs of its own (e.g. 1–2 changed stations, or all inserts) |

Then the same tool formulas as a single tool (try-out, overhead, profit, packing, transport, warranty); tools over the programme =
the most any part needs. Every value is traced (family nodes + each part's embedded trace).

**Split back to the parts:** share % per part = your % or, when blank, part weight × cavities ÷ Σ (the rest of 100 % after the parts
you typed; all typed must add to 100 %). Share of tool cost and CAPEX = family value × share %.

| Example (sample parts, EXAMPLE rates) | Family tool CAPEX | Own tools Σ | ₹ effect |
|---|---|---|---|
| 2 brackets, swap inserts, all lines common | ₹1.85 lakh | ₹3.70 lakh | **₹1.85 lakh saved** |
| 2 brackets, same stroke | ₹4.08 lakh | ₹3.70 lakh | ₹0.38 lakh more (bigger die set + press) |
| 2 covers 2 + 1 cavities, same shot | ₹5.54 lakh | ₹3.34 lakh (1 cavity each) | ₹2.21 lakh more, but 3 cavities instead of 2 |

**Switch per part** (Family tools page and the part panel): *family tool* (default) or *own tool*. With *family tool* the part register,
Dashboard, CAPEX and part cost use its share; in **same shot** the part cost also uses the family's machine, the longest cycle of the
family and the machine hour × share % (each part carries its part of every shot). Swap inserts: own machine time, only the tool is shared.
A part is in one family at most; deleting the family gives every part its own tool back.

**Versions:** *Calculate & store version* stores a numbered version (unchanged inputs → no new version); a changed part, rate, tick,
share or master data shows "changed since version n". **Outputs:** Layout & split PDF (cavity blocks / work areas on the base, the split
table, saving), tool cost PDF and Excel (sheet *Family split* + the usual tool cost sheets), family pack ZIP (both PDFs, Excel, BOM CSV,
read-me, and **Parts tool design/<part>/**: the tool / mould design pack, 2D drawings, 3D and strip layout of every part, from
its latest finished output pack; the read-me names a part with no finished pack yet). Header and copyright footer as on every file. API: `/api/families…`. Files: `family_tool.py` (engine), `families.py`
(storage, switch, outputs), `frontend/family-tools.*`.

## Gross weight from the actual tool design (stage 69)

No runner % and no casting yield % any more: the gross weight is what the part's own tool design pours or cuts per part.

| Tool type | Gross weight per part | From the tool design |
|---|---|---|
| Plastic injection | net + (sprue + runner + gates) ÷ cavities | sprue: A plate + ½ clamp plates of the chosen mould base, cone `sprue_top_d_mm` → runner Ø; runner: Ø (stage 46) × length of the cavity layout (min `runner_min_len_mm`); gates: n × thickness × width × land. **Hot runner: feed = 0, gross = net** |
| Die casting | net + (biscuit + runner + gates + overflows) ÷ cavities | shot sleeve Ø sized from the metal of the shot (`sleeve_fill_pct`, `sleeve_len_d_ratio`, between `sleeve_d_min_mm` and `shot_sleeve_d_mm`) × `biscuit_mm`; runner and gates from the gate area; overflows of the die |
| Foundry | net + (sprue + runner + ingates + risers) ÷ cavities | sprue Ø (choke area) × cope height; square runner; ingates × `ingate_len_mm`; `risers_per_cavity` risers, H = Ø |
| EPS, PET stretch blow | net (nothing is cut off) | bead / steam / trim loss stays the loss % |
| Sheet metal, stage dies | one pitch of a **blank strip** = (blank along the feed + bridge) × (blank across + 2 × edge) × t × density | Strip rules (bridge, edge); both feed directions tried, smaller strip area wins; no carrier |
| Sheet metal, progressive | one pitch of the coil strip, **with carrier** = pitch × strip width × t × density | Strip rules: `carrier_mm = progressive × max(carrier_min_mm, carrier_t_factor × t)` (Parameters, EXAMPLE 5 mm and 3.5; stage 74c) |
| Fin, machined | unchanged (fin: foil per stroke; machined: bar stock) | |

The **process / melt loss %** stays a separate traced line: material used = gross × (1 + loss %). Every step is a formula row of
*Mould & die database → Mould systems*, system **feed** (sheet metal: *Strip rules*) and opens to its inputs in the trace: cavities,
layout, mould base, hot runner from the part's tool cost, Design rules (new EXAMPLE rows above), flow data of the material. A feed weight,
strip pitch or strip width typed under *RM inputs* wins (traced as your input). A new tool design (cavities, hot runner, rule) makes a
new RM version. The Estimate page (no tool yet) asks for the feed weight in grams (empty = gross = net) and stage / progressive.

| Sample part (EXAMPLE rates) | Before (%) | Now (design) | ₹ effect per part |
|---|---|---|---|
| Plastic cover ABS, 1 cavity (net 55.9 g) | 64.3 g (runner 15 %) | 57.8 g (sprue 1.4 cm³, runner, gate) | **₹1.19 less** |
| Same, 4 cavities cold runner | 64.3 g | 64.3 g (runner 696 mm) | ₹0 |
| Die-cast cover ADC12 (net 147 g) | 246 g (yield 60 %) | 268 g (biscuit Ø40 × 25, overflows) | **₹6.03 more** |
| Grey iron cover FG260 (net 387 g) | 596 g (yield 65 %) | 453 g (sprue, runner, ingate, riser) | **₹6.66 less** |
| Bracket CRCA, stage dies (net 92.6 g) | 106.2 g (gap 5 mm) | 102.0 g (pitch 52.4 × strip 124 mm) | **₹0.27 less** |

Stored RM versions show "changed since version n" until recalculated. Shipped Cost formulas `gross_g` were moved to the design formula
only where they were still the shipped formula (your own formulas stay); `runner_pct` / `yield_pct` are no longer used.
Files: `feed_weight.py`, `register._rm_feed`, `gross_weight.py` (Estimate page).

## Forged parts: forging weight, press, sequence, heating and die set (stage 71a)

New part type **Forging** with 4 processes (Master data → *Mould & die database → Forging processes*): hot closed-die steel,
hot closed-die aluminium / brass, cold / warm forming, open-die / ring rolling. 8 forging materials (C45, 42CrMo4, 20MnCr5, 16MnCr5,
SAE 1010 wire, SS304, Al 6082, brass CW617N) with flow stress, forging temperature, scale loss, heating kWh/kg, die life and
forgeability in *Forging data*. 11 machines: hot presses FP-400 … FP-4000, cold formers CF-100 / 250 / 400, open-die presses
OD-1000 / 2500. All new rows are **EXAMPLE** until you replace them.

| Step | How it is calculated (every value is a formula row of *Cost formulas*, scope `rm_forging` / `forging`) |
|---|---|
| Forging weight | 3D volume; if the 3D is the **machined part** (default, Parameters `forging_model_default`) + machining allowance on the surface + draft % |
| Gross weight | forging + flash (land thickness = `flash_t_factor` × √projected area, width ratio) + pierced webs + scale loss %, + bar end loss % |
| RM cost | gross × forging material rate − flash / web / scale returns × scrap rate (`flash_recovery_pct`) |
| Forging force → press | flow stress × projected area (along the stroke; cold forming along the length) × shape factor + `press_reserve_pct` → smallest press of the process that fits |
| Sequence | heat → bust / blocker (fill ratio) / fuller (L/D) → finisher → trim → pierce (if holes) → heat treatment → shot blasting |
| Cycle, lines | stations × stroke time + handling ÷ OEE → presses needed for the annual volume |
| Process extra per part | induction heating (kWh × power rate) + heat treatment + shot blasting per kg → added to the part cost **utilities** |
| Die set | die block (die steel ₹/kg × block weight) + sinking (CNC h) + EDM + heat treatment + design + trim / pierce dies + margin |
| Die life, CAPEX | parts per die set (material die life × process factor × resinks) → die sets over the programme → CAPEX; part cost amortises over the die life |

The part panel shows **Forging & die** (process, sequence, force, press, checks, cycle, extras, die set, CAPEX); inputs: 3D model is
machined / forging, heat treatment yes / no, shot blasting yes / no, country. Checks warn on a too-thin web, poor forgeability,
low fill ratio, slenderness and holes the process cannot pierce. Exports: tool Excel / PDF *Forging & die sheet*, part cost PDF,
PO pack. A piece-cost formula `utility_cost` was extended by `+ process_extra_cost` only where it was still the shipped text
(other parts: ₹0, unchanged).

| Sample (EXAMPLE rates) | Weights | Press | Die | Part cost |
|---|---|---|---|---|
| C45 flange Ø120, hot closed-die, 50,000 / yr | forged 2.63 kg, gross 3.03 kg (yield 69 %) | 847 t → FP-1600, 30 s, 5 stations | set ₹2.55 lakh, 30,000 parts / set, CAPEX ₹36.75 lakh | **₹414** (heating + HT + blast ₹89) |
| Same in Al 6082 | forged 0.86 kg | 318 t → FP-400 | | ₹390 |
| Shaft SAE 1010, cold formed | 0.58 kg | 173 t → CF-250, 2.4 s | | ₹71 |

Files: `forging.py`, `forging_items.py`, `register._forging_compute`, `piece_cost` (process_extra_cost, die life), sample
`samples/forged_flange.step`. Next (71b): forging die 3D, drawings, sequence drawing, fill simulation.

## Forging die design: die set, drawings, sequence, fill check and die FEA (stage 71b)

Part page → **Forging** box → *Forging die design*. The die set is built in 3D **from the die cost's sizes**, so design and cost agree.

| Die | What is built (all sizes from *Cost formulas* scope `forging` and *Design rules* part type `forging`) |
|---|---|
| Finisher | top + bottom die blocks L × W × die_h ÷ 2; impression = part scaled to the forging volume × hot shrinkage (`hot_shrink_pct`); parting plane through the largest section; flash land + gutter rings; webs left in pierced holes; knock-out pin; dowels, clamp bolts, die holders |
| Blocker | same blocks, impression spread by `blocker_spread_pct` (when the cost's check adds a blocker) |
| Fuller | half-round groove (when the cost adds a fuller) |
| Trim & pierce | trim die plate (opening = forging outline + `trim_clear_mm`), trim punch, one pierce punch per hole, holder, bolts |
| Flat dies | open-die forging: flat top / bottom dies |

**Design drives cost** (formulas changed only where still the 71a text): flash land width, gutter width / depth, land + gutter volume
→ `impression_cm3`; die block L / W / H rounded up to `die_block_step_mm` from part + 2 × (land + gutter) + 2 × wall, height from the
deeper die half (`deep_half_mm` from the 3D) + backing; sinking hours from the sunk volume + finished area.

Downloads: forging drawing (with parting line, flash, weights), sequence drawing (billet → bust → fuller → blocker → finisher → trimmed,
size + weight each), die drawings / STEP / STL / 3D viewer / release ZIP (holds the forging PDFs), production data, **fill check**
(24 slices: does the preform bring enough metal within `flow_reach_mm`? fill %, underfill and lap risk, picture, video, PDF) and
**die stress FEA** (CalculiX on the finisher top / bottom die, forging force; limits 700 MPa / 0.2 mm EXAMPLE).

₹ effect, C45 flange, hot closed-die, 50,000 / yr, EXAMPLE rates:

| Item | 71a | 71b | Change |
|---|---:|---:|---:|
| Die block (each half) | smaller, no gutter | 270 × 270 × 100 mm | land 7.5 mm + gutter 15.1 mm added |
| Die set cost | ₹2.55 lakh | ₹3.94 lakh | +₹1.39 lakh |
| Die CAPEX (programme, 9 sets) | ₹36.75 lakh | ₹56.67 lakh | +₹19.92 lakh |
| Die amortisation per part | ₹8.50 | ₹13.12 | +₹4.62 per part (≈ ₹2.3 lakh / yr) |

New master data, all **EXAMPLE**: 3 Parameters (`gutter_w_ratio`, `gutter_d_ratio`, `die_block_step_mm`), 7 new + 4 changed forging
formulas, 4 inputs, 49 Design rules (part type forging) incl. die / trim / holder steels, fill-check and FEA limits.

## Part page with tabs, family tool from Import, post processes and the should-cost report (stage 71c)

**What changed for you**
- **Parts → click a row:** the part opens in a **new browser tab** (`/part?id=…`). Tabs (only the ones that apply to the part):
  Input (drawing rev, RM, cavities, machine, process, other inputs) → Simulation → Strip layout (press parts only) → Tool design →
  FEA analysis → Tool / mould cost → Gross weight → Part costing → Output pack. A **revision selector** on top: an older revision is
  read only and lists the RM / tool / part cost versions stored for it. Tiles on top: net RM, tool cost, CAPEX, part cost (click = tab).
- **Family tool in Import:** choose the process, tick **Family tool**, add the 2nd (3rd, 4th) STEP or pick a registered part, cavities and
  share % (blank = by weight × cavities, traced; typed = traced as typed). The family then shows in the part page **Tool / mould cost** tab
  ("Save share % and calculate" stores a new family version at once). The separate *Family tools* menu item is gone (old links still work).
- **Post processes (Part costing tab):** gate trimming, deflashing, deburring, drilling and tapping (per hole, holes counted from the 3D),
  heat treatment and passivation (per kg net weight), zinc plating, powder coating, painting, anodising (per dm²), inspection. Machine
  processes = (MHR + operators × labour rate) × cycle ÷ parts per cycle; bought-in treatments = rate-library price × kg / dm² / piece.
  Master data: Mould & die database → **Post processes**, machines PP-TRIM / PP-GRIND / PP-VIBRO / PP-DRILL / PP-TAP / PP-BENCH, Cost
  formulas scope `post_process`, Rates `process_unit / Post: …`. Every line has its own trace; the part cost adds `post_process_cost`.
- **Should-cost report (PDF)** in your format, in the Output pack and Part costing tab: 1 Executive summary, 2 Assumptions & basis,
  3 Cost breakdown, 4 Price levers what-if (RM, cycle, MHR, labour, tool, post processes ±5 / 10 %, re-run of the part cost formulas),
  5 Raw material, 6 Process + post processes, 7 Tooling, 8 Packaging, 9 Logistics, 10 Mark-ups vs agreed norm, and a list of data the
  software does not hold (marked MISSING, never guessed). Should-cost only, no supplier quote columns.
- **Output pack tab:** one row per output (status, revision, made on, download, make again), Make all and ZIP.

**₹ effect (examples, EXAMPLE rates)**

| Part | Before | Post processes chosen | After | Change |
|---|---|---|---|---|
| Any part, none chosen | – | – | same | **₹0** (no output changes) |
| Forged flange PP-1 | ₹419.05 | drilling 4 holes ₹2.05, tapping 4 ₹1.73, zinc ₹4.95, heat treatment ₹62.79 | ₹501.49 | +₹82.44 / pc (incl. profit + packing) |
| Sheet bracket SB-2 | ₹19.34 | zinc plating ₹3.27 | ₹22.99 | +₹3.65 / pc |

All new master-data rows are EXAMPLE (12 post processes, 6 machines, 4 formulas, 14 inputs, 162 rates) until you replace and approve them.
The piece formula `before_profit` gets `+ post_process_cost` only if it is still the shipped text.

## Welded and assembled parts: joints, line balancing and the landed cost (stage 72a)

An assembly (a part with child parts) now has its own cost, built up to the **landed cost**:

| Figure | What it is |
|---|---|
| Value-add | Joining / assembly line + consumables + fixture amortisation |
| Roll-up | Child parts (made + bought + sub-assemblies) + value-add |
| Ex-works | Roll-up + rejection + overhead + R&D + profit + packing |
| **Landed cost** | Ex-works + logistics to the plant |

**Where each number comes from.** Nothing is typed in the code; every number opens its trace.

- **Child parts:**
  - a made part uses its latest part cost version;
  - a bought part uses its buy price (converted to INR);
  - a sub-assembly uses its own assembly cost.
  - Quantities come from the variant BOM, or from the 3D structure of the import.
- **Joints**, by priority:
  1. a joint list you type on the **Joints** tab, or upload as Excel (template download);
  2. otherwise, joints found in the 3D. Faces touching edge-on give a seam. A tube or bar end on a face gives a butt joint, welded all round. Faces lying on each other give a lap. Bolts, screws, pins and parts in holes give fasteners.
  - A sub-assembly is searched inside the file of the assembly above it.
  - The process for each joint comes from **Mould & die database → Joint rules** (material pair + contact → process, pitch, sides).
- **Joining processes** (Mould & die database → Joining processes):
  - Welding: MIG, TIG, brazing, spot and projection welding, each manual or robotic.
  - Assembly: screws, rivets, clinching, press-fit, snap-fit, ultrasonic welding, adhesive, coil winding, crimping, soldering, stapling, upholstery.
  - Final: balancing, labelling, end-of-line test, final inspection.
  - Each process has its machine, so the machine hour rate (MHR) is fully traced. It also has speed or time per joint, handling time, operators and consumables.
- **Cost of one joint** (scope `joining`): (MHR + operators × labour rate) × joint time + consumables. Joint time = length × sides ÷ speed, or count × time per joint, + handling.
- **Line balancing:**
  - Takt time = working days × shifts × hours × 3600 × OEE ÷ annual volume.
  - Joints run in sequence. A new station starts when the machine changes or the takt is full.
  - A station that is longer than the takt runs in parallel. The line cycle is the slowest station.
  - Each station is charged for the line cycle (Parameters `charge_idle_time` = 1).
- **Roll-up** (scope `assembly`, Parameters part type `assembly`):
  - Overhead and profit are on the value-add only, unless `markup_on_children` = 1.
  - R&D = `rd_pct` % of the cost before profit.
  - Rejection is on the whole roll-up.
  - Logistics = weight × transport rate.

**Part page of an assembly.** Tabs: **Joints** (edit, add, remove, Excel, back to the 3D), **Line balancing** (takt, cycle, balance, station layout), **Part costing** (the build-up, child parts by group, report).

**Assembly costing report (PDF):** summary, landed cost build-up, child parts by group, joints, line and station layout, and where each mark-up comes from.

**Complete examples:** `POST /api/assembly-examples` (or `python -m backend.app.assembly_demo`) builds two products:

| Example | What it contains |
|---|---|
| **DC motor** | Rotor and brush-holder sub-assemblies. Die-cast housing and pulley; pressed end cover, laminations and brass terminals; machined shaft; moulded holder and gear. Bought magnets, bearings, brushes, commutator, wire and screws. |
| **3-seater couch** | Welded frame sub-assembly (joints from the 3D). Moulded legs. Bought foam, cushions, springs and fabric. |

The 3D files are `samples/dc_motor.step` and `samples/sofa_3_seater.step`. Every buy price, process, machine and rate is **EXAMPLE** until you replace it.

Stage 72b adds the fixtures (next section); a fixture cost typed on the Joints tab still replaces them.

## Weld and assembly fixtures: one per station, designed and costed from its BOM (stage 72b)

Every station of the assembly line that holds **two or more parts** gets a fixture (welding and assembly stations; loading, labelling,
inspection, test and balancing stations have none). Open the assembly → **Fixtures** tab.

**The design** (from the 3D of the assembly, Z up):

| Element | Rule (Master data → Parameters, part type assembly) |
|---|---|
| Base plate | parts outline + `fixture_margin_mm` each side, at least `fixture_min_plate_mm`, `fixture_plate_t_mm` thick, C45 / S50C |
| Rest pads | `fixture_pads_per_part` under each part at the base level (3-2-1); parts sitting on other parts rest on them |
| Locators | `fixture_locators_per_part` on two sides of each part (a part on top of others: a post outside the outline with an arm in) |
| Clamps | `fixture_clamps_per_part` on the outer side of each part + `fixture_clamps_per_weld_joint`; arms reach only `fixture_clamp_reach_mm` over the outer edge, so the joints stay clear for the torch / gun; pneumatic clamps on robotic stations |

Pieces of one part touching each other (a lamination stack, two magnets) are held as one stack; a part inside another (a bearing in
its housing) is located by that part and has no pads, locators or clamps of its own. A part not placed in the assembly 3D uses its own
3D size, laid beside the others (the note says so).

**The cost** (Master data → Cost formulas, scope `fixture`, run per station on the design's BOM):

| Line | Formula |
|---|---|
| Plate steel | plate L × W × t × density × Rates tool_material **C45 / S50C** |
| Machining | (`fixture_mach_base_h` + plate m² × `fixture_mach_h_per_m2` + items × `fixture_mach_h_per_item`) × process_hour **CNC milling** |
| Standard parts | pads, locators, clamps × Mould & die database → Standard parts (elements *Fixture rest pad / locator / clamp / clamp (pneumatic)*) |
| Design, build, try-out | hours from Parameters × process_hour **Design**, **Fitting & assembly**, **Tryout** |
| Robotic factor | direct cost × `fixture_robot_factor` on a robotic station |
| Overhead, profit | Rates tool_commercial **tool_overhead_pct**, **tool_profit_pct** |
| Station fixtures | one set × **copies** (a station running in parallel needs a copy each) |

Σ station fixtures = the assembly's fixture cost → **amortised** over annual volume × programme years in the landed cost, and each
station fixture is a **'fixture' line of the project CAPEX plan** (Project dashboard → Build CAPEX plan; tile "Weld / assembly fixtures").
A fixture cost typed on the Joints tab replaces the rules (one CAPEX line).

**Outputs** per station: 3D (STEP), drawing (PDF with top / front view, BOM, cost, 3D picture; DXF); for all stations: the fixture
BOM and cost (Excel) and the release pack (ZIP). The assembly's **Output pack** now holds the fixture pack, the BOM, the assembly
costing report (new section 6 "Weld / assembly fixtures") and the assembly cost Excel.

EXAMPLE values shipped (replace with your fixture maker's numbers): 19 Parameters `fixture_*`, 4 standard parts (toggle clamp ₹1,800,
pneumatic clamp ₹9,500, locating pin ₹650, rest pad ₹450). Effect on the examples: DC motor ₹484.28 → ₹485.28 per motor
(fixtures ≈ ₹19.7 lakh over 25 lakh motors); couch ₹8,550.55 → ₹8,592.02 (fixtures ≈ ₹8.3 lakh over 25,000 couches).

## Part page: 5 tabs, Tool BOM, Output files and History (stage 73)

The main menu is now **Dashboard · Import · Parts · Output packs · Harness & PCB · Estimate · Rates · Master data · Help · Admin**.
Click a row in Parts: the part opens on its own page with five tabs.

| Tab | What it shows |
|---|---|
| **Input data** | 3D file, material, volume, revisions (as before) |
| **Tool & mould parts** | second row: Tool design · Strip layout · Simulation · FEA · Tool / mould cost · Gross weight (only those of the part's process); for an assembly Joints · Line balancing · Fixtures |
| **Tool BOM** | the full tool bill of material in one place: **Cost BOM** (name, type, qty, grade, weight each, make, standard-part code, price each, total, source *calculated / typed*, EXAMPLE flag) and **Design BOM** (every part of the 3D tool design: name, grade, size L×W×H, qty, hardness, make / standard code). Grade, make and price each are edited in place: Save keeps them as *typed*, the tool cost is calculated again (new version) and History records it. Excel and PDF downloads. For an assembly: the fixture BOM of each station |
| **Output** | Files: every output of the part's process grouped as in the Output pack (tool design pack, 2D, 3D, simulation, costing…), green = ready in the latest pack, grey = not possible with the reason; Open makes the file now; **Make output pack** at the top. Part costing and Output pack sub-tabs as before |
| **History** | one timeline, newest first: 3D revisions, RM / tool / part cost versions with the ₹ and % change, every change in the change log, output packs; filter by type; **Compare two cost versions** line by line with the rates that changed; Excel download |

No rate or value is new: the Tool BOM is the stored tool cost trace (master data grades, makes, standard parts) and the design
summary; History reads the stored versions and the change log. `GET /api/parts/{id}/tool-bom`, `/tool-bom.xlsx|pdf`,
`/timeline`, `/timeline.xlsx`, `/timeline/compare?kind=rm_cost|tool_cost|part_cost&a=&b=`, `/outputs`. Old links
`/part?id=…&tab=tool` still open the same sub-tab.

## 3D / 2D viewer, progressive die with a draw station, blank yield (stage 74)

- **Viewer in a new window** (`/viewer?src=…`): click **🧊 View** next to any STEP, STL or DXF file – part 3D (Input data),
  strip layout 3D and 2D, blank 2D, tool assembly, tool / part drawings (DXF), and every 3D / DXF file of an output pack (part
  page Output tab and the Output packs tables). 3D: rotate, move, zoom, top / front / iso, wireframe, size in mm. 2D: zoom and
  move. A Download button is always there. STEP is turned into a 3D mesh and DXF into a drawing by the app; works offline.
- **3D strip** `sheet-layout/strip.stl`: the strip (stations × pitch × width × thickness) with the pilot holes, the holes pierced
  from station 1 and the blank cut out at the last station, from the strip layout.
- **Every file opened is kept** under the part's Saved files (with its revision), as all part files are; the converted view is
  kept too, so opening it again is instant, also after a restart.
- **Progressive die with a draw station on an open part** (L / U / channel): the die design no longer fails ("encloses no punch
  region"); the draw depth is formed in the forming stations of the strip and the design says so. The tool design, its 3D
  viewer, drawings, release pack and FEA are made again for such parts.
- **Material yield above 100 %**: a blank option smaller than the flat part (e.g. the rectangle keeping the formed width of an
  L part) is shown as **not possible** with the reason, never as a yield above 100 %. The chosen blank was already a valid one,
  so no cost changes.

## Blank on the strip for stage and progressive tools, FEA on big dies, faster backup (stage 74b)

- **Material per part** table (Strip layout tab, under the Blank table, and in the strip layout): one row for the **stage tool**
  (blank strip, no carrier) and one for the **progressive die** (strip with carrier), each with pitch × strip width, bridge /
  edge / carrier, strip area per part and **material yield = part net area ÷ (pitch × strip width)**. One rule for both: the
  Strip rules of the RM cost. The row of the part's process is marked ✔ and shows the yield of the stored RM cost version;
  a difference means typed RM inputs or an older cost (recalculate). (Since stage 74c the carrier is a Strip rule, below.) The carrier came from Parameters → sheet_metal →
  `carrier_mm` (EXAMPLE value 0: the screen says so). Display only: no ₹ change.
- **FEA on large dies**: when the mesh would pass `fea_max_elements`, the mesh is made coarser by itself (up to 5 times) and the
  result says which mesh size was used, instead of stopping. The output pack of a large progressive die now finishes.
- **Update kit**: the backup prints what it does and a file count, and leaves out `storage\kept\` (the re-buildable 3D / FEA
  / drawing cache), so an update no longer looks frozen at the start.

## Saved files after an update, tool designer's die check, carrier rule (stage 74c)

- **Saved files stay after an update.** A software update or a master-data merge alone no longer makes every saved file
  (drawings, FEA, release pack, output pack) again. A file is made again only when the part's own data changes (a recalculated
  cost is new data of the part), or when you click **↻ Make again** under Saved files, which shows when a file was made with
  older software / master data. Output packs made before keep working (their stored state is compared).
- **Die design checked like a tool designer** (sheet metal):
  - round holes of a flat part were lost (a circle's end point came back 0.00000000000003 mm off its start), so the die had
    no piercing punch and could not make the part: fixed - every hole gets its piercing punch and die opening;
  - **pilots** (bullet nose, Ø = hole − 2 × `pilot_clearance_mm`) in the pierced holes at every later station of a
    progressive die, through the blanking punch at the last station; tip `pilot_lead_t_factor` × t below the punch faces;
  - the **blanking punch has a head** held between punch holder and backing plate; a profiled piercing punch is named so;
  - a progressive die uses the blank **turned as the strip layout feeds it** (stations no longer overlap);
  - holes added late (stop pin, forming-station pocket) are cut in the die plate; the forming punch has a stripper opening;
    the top screws are drawn head up;
  - **Design review** (first note of every die): every hole pierced, outline cut, strip piloted, every bend formed, every
    punch held, **no clashing parts** (3D overlap check of all tool parts in the closed die).
  - New Design rules (EXAMPLE): `pilot_clearance_mm` 0.02, `pilot_die_relief_mm` 0.5, `pilot_lead_t_factor` 1.5.
- **Carrier rule (editable)**: Strip rules → `carrier_mm = progressive × max(carrier_min_mm, carrier_t_factor × t)`, Parameters
  `carrier_min_mm` 5 and `carrier_t_factor` 3.5 (EXAMPLE). Stage dies stay at 0. A recalculated RM cost of a progressive part
  goes up (e.g. 60 × 60 × 1.2 mm part: strip 64 → 69 mm wide, about +₹0.10 per piece); stored versions stay as they are.
- **Coil**: the progressive row says "coil slit to X mm" (the strip is the coil; no extra coil losses are added).

## A die for every operation: notch, carrier tab, wipe forming with a pad, cut-off (stage 75)

- **Station plan** (`station_plan.py`): from the flat pattern (outline, holes, bend lines) the die designer finds each bend's
  flange and the flat web, groups the bends (parallel bends in one station; a bend that lies on another bend's flange is
  formed first) and lays out the stations:

  | Progressive die | Stage tools |
  |---|---|
  | 1 pierce: part holes + **pilot holes in the carrier** (Ø = Strip rules → `pilot_dia_mm`) | one die per operation |
  | 2 **notch** (bent part): the scrap round the part is cut, the part rides on a **tab** to the carrier | bending: **one die per bend group** |
  | idle stations (Parameters → `idle_stations`) | |
  | one **wipe-forming station per bend group**: forming die steel, **pressure pad on die springs**, wiping punch, flange relief / channel | wipe + pad, blank in a nest plate |
  | last: **cut-off** of the tab (bent part) or blank-through (flat part) | |
- **Pilots**: a flat part is piloted in its own round holes (as before); a bent part (it hangs on the tab after the notch) or a
  part without a round hole is piloted in the carrier pilot holes. The design notes say when the carrier is too narrow for the
  pilot hole (`pilot_ligament_t_factor`) or a notching-punch wall too thin (`notch_wall_t_factor`).
- **Design review** now also checks: outline cut by notch + cut-off, every bend clamped by a pad. All example dies pass
  (bracket, small bracket, large channel, flat plate; stage dies).
- **Design drives the cost**: the strip layout uses the designed station count (`stations = designed operations + idle`), and
  the bending BOM is the wipe die as drawn (Mould & die database → BOM elements, EXAMPLE):
  - new rows **Die plate (forming)** (4140), **Forming die steel** (D2, one per bend), **Pressure pad (wipe)** (one per bend);
  - **Bending punch** = the wiping punch: one per bend, weight = bend-line length × `wiper_w_mm` × (punch length + flange);
  - **Bending die (V-block)** quantity 0 (give it a quantity to cost a V-block instead), **Pressure pad** for draw dies only,
    **Stripper plate** also in bending dies;
  - new rule variables `die_bends`, `die_bend_len`, `flange_len` (from the bend lines of the flat pattern, per bend group), and
    every Design rule can be used in a BOM rule.
  Shipped rows change only if you never edited them. Effect on the example parts (Galvanised steel GI, recalculated):

  | Part | Before | Now |
  |---|---|---|
  | example bracket, progressive (1 bend, 6 holes) | 4 stations, ₹2.32 lakh | 5 stations, ₹2.40 lakh (+₹7,711) |
  | small bracket, progressive (1 bend, no holes) | 3 stations, ₹1.47 lakh | 5 stations, ₹1.87 lakh (+₹39,283) |
  | large channel, progressive (2 bends) | 4 stations, ₹65.3 lakh | 5 stations, ₹71.4 lakh (+₹6.06 lakh) |
  | example bracket, stage bending die | ₹1,63,813 | ₹1,62,807 (−₹1,006) |
  | large channel, stage bending die | ₹20.25 lakh | ₹20.67 lakh (+₹42,089) |
  | flat plate with hole / blanking and piercing dies | - | no change |

  Stored tool costs stay as they are until you recalculate.
- New Design rules (EXAMPLE): `tab_w_min_mm` 4, `tab_w_t_factor` 2, `pilot_ligament_t_factor` 0.75, `notch_wall_t_factor` 1,
  `wipe_clearance_pct` 10, `wiper_w_mm` 20, `wiper_w_min_mm` 6, `forming_steel_w_mm` 25, `pad_w_mm` 40, `pad_h_min_mm` 12,
  `spring_closed_factor` 0.75.

## Crack checks per feature: bend, draw wall, box corner, flange, hole edge (stage 76)

- **Where**: part page → Forming simulation → **Crack check per feature → Check**; the forming simulation PDF has the same
  table, the bend zones coloured on the part after every stage and the bend lines / holes coloured on the flat pattern.
  API: `GET /api/parts/{id}/crack-check`.
- **What is checked** (Mould & die database → **Crack rules**, one row per feature, value and limit are formulas):

  | Feature | Value | Limit |
  |---|---|---|
  | Bend | outer-fibre strain `100 × t / (2R + t)` % | larger of the strain at the datasheet minimum bend radius and FLC0 (Keeler, from n-value and t) |
  | Draw wall | `100 × ln(draw ratio)` % | `100 × ln(LDR)` |
  | Box corner | `100 × ln(√(1 + 2h / r_corner))` % (corner radii read from the 3D model) | cup limit × `corner_relief` |
  | Flange | length needed `flange_min_t_factor × t + R` (mm) | the flange length |
  | Hole edge | bend strain × `hole_kt` when the hole is inside the bend zone (`hole_zone_t_factor × t + R`) | hole expansion λ |
- **Red / amber / green**: utilisation = value ÷ limit; red above 100 %, amber from Parameters → `crack_amber_pct` (80 %).
  A red feature is also listed under "corrections required" in the simulation PDF.
- **Material limits** (new table **Sheet formability**: n-value, r-value, elongation A80, hole expansion λ) for all 38 sheet
  materials, EXAMPLE typical values - put in your mill-certificate values. New Parameters (EXAMPLE): `crack_amber_pct` 80,
  `corner_relief` 1.25, `flange_min_t_factor` 2.5, `hole_kt` 2, `hole_zone_t_factor` 2.
- Example results: bracket R0.5 on 2 mm GI bend = 66.7 % vs limit 49.1 % → **red** (R ≥ 1.1 mm makes it amber, R ≥ 1.6 mm green);
  channel R6 on 3 mm = 20 % → green; deep-drawn tray corners ≈ 80 % of the limit → amber.
- No ₹ change: the checks do not change any cost. Analytical estimate, not a finite-element forming simulation.

## Perforated drawn parts: drawing die no longer stops (stage 76a)

A drawn part with pierced holes (a 0.5 mm filter, a grille) stopped the stage tool design with
"Die 3: Drawing: The drawn shape encloses no punch region (is the part open on one side?)". The holes link the inside of
the part with the outside, so the punch could not be separated from the die.

| What | Now |
|---|---|
| Drawing die, trimming die | pierced holes (wall no deeper than 2 t) are closed in the punch and die; the open side of the part stays open; note on the drawing |
| Piercing die | gets the holes of the drawn part's flat bottom, placed on the blank about its centre (before: no punches) |
| Part really open on one side | drawing die designed as a forming die, trim die as a cutting die from the flat pattern, with a note - no error |
| Tool cost (₹) | unchanged - the cost already counted the holes from the part features (test filter tray: ₹7.96 L for 4 dies) |

## Faster part page and tool design (stage 76b)

After the 76a update the part page of a drawn part (OM00123, 0.5 mm filter panel 389 × 287 mm with 39 pressed ribs and
6 holes) took 40–75 s to settle and its tool design about 3 minutes.

| Step (OM00123) | Before | Now |
|---|---|---|
| Part data (opens with the page) | 6.1 s | 1.0 s (2.3 s first time after a restart) |
| Whole part page, tabs Input / Tool design / Tool cost | 42–77 s | 4.5–6.6 s |
| Tool design (4 dies) | 77 s alone, ~170 s with the page open | 25 s |

- The 3D file is read once and kept in memory (last 4 files) until it changes; sheet analyses are kept with it.
- The holes of a drawn part's bottom no longer need the exact bounding box (2.9 s each time on a curved part).
- Drawing die: holes closed first, punch / die split once; the trim die reuses "no punch region" from the drawing die.
- Press direction = square to the part's largest flat face (OM00123 is modelled 14 mm deep along Y).
- Only holes through the sheet are closed; the rounded edge of a pressed rib or bead is not a hole.
- Tool cost (₹) unchanged.

## Holes and open corners by rule, for every part (stage 76c)

Fixed as rules that work for any new part of the same kind, not only OM00123.

| Rule | What it does | OM00123 |
|---|---|---|
| Press direction | square to the largest flat face (model may be along X, Y or Z) | Y |
| Hole through the sheet | wall reaches the other skin `hole_skin_min_t_factor`–`hole_skin_max_t_factor` × t away, wall area ≤ length × `hole_wall_area_t_factor` × t | 2 × Ø6.5 |
| Pressed rib / bead | wall leads to a face at another height: not a hole, never pierced | 39 ribs skipped |
| Formed hole (countersunk / extruded) | wall deeper, but ≤ `hole_form_depth_t_factor` × t: pierced at its smallest diameter, then formed | 4 × Ø5.0 (Ø8.45 at top) |
| Open-corner / flanged panel | forming punch = inside of the part within its outline seen along the press; trim die = cutting die | Die 3 has a draw punch |

New Parameters (sheet_metal, EXAMPLE): `hole_skin_min_t_factor` 0.5, `hole_skin_max_t_factor` 1.5, `hole_wall_area_t_factor` 2,
`hole_form_depth_t_factor` 6. Piercing die of OM00123: 6 punches (before: 0); tool design 30 s. Tool cost (₹) unchanged
(the cost counts holes from the part features).

## Design analysis tab and Parts filters in two lines (stage 77)

**Part page → Tool & mould parts → Design analysis** (first sub-tab, before Tool design; `GET /api/parts/{id}/design-analysis`,
PDF `…/design-analysis.pdf`, module `design_analysis.py`, page script `frontend/design-analysis.js`). It explains the design,
it changes no cost:

| Block | What it shows |
|---|---|
| Part from the 3D model | size, volume, weight (volume × density), surface, projected area along the pull direction, wall / sheet thickness |
| Sheet-metal features | thickness, press direction, developed blank, holes (plain by Ø, formed / countersunk with the Ø pierced), smallest hole against `min_hole_factor` × t, pressed ribs / beads, bends (folds) with angles, bend radius against `min_bend_r_factor` × t, flanges at the part edge, flange corners closed / open, draw depth, box-corner radii, crack check (worst of each kind), operations and press force |
| Moulding features (plastic, die casting, foundry, EPS, blow) | opening direction (ranked by undercut area), undercut regions → slides / lifters, low-draft / thin / thick areas, holes and pins / bosses by Ø, corner radii |
| Machined / forging | route, turned size, drilled holes; forging outline along the stroke |
| How the tool will be designed | every rule with its formula and the value for this part: Sheet rules, Sheet checks, operations and force, Crack rules, hole rules (Parameters), Concept rules, Simulation rules, mould base / die set, tool sizes (Sizing / Design rules), tool parts and quantities (BOM rules), force and machine. Values from the tool cost trace open the trace; rows the same in several dies are shown once with the dies named |
| Design rules | all Design rules of the part type that the 3D tool design reads |

New Parameters (EXAMPLE, added by `design_analysis.seed()`): sheet_metal `analysis_flange_min_t_factor` 3,
`analysis_corner_near_mm` 25, `analysis_corner_closed_t_factor` 4; plastic `analysis_round_min_span_deg` 320.
Assemblies have no Design analysis (their tabs are Joints, Line balancing, Fixtures).

**Parts page:** the filters take two lines: search, project, process, status, sourcing, rev, sort on line 1; target / RM / tool
₹ from – to, the three tick boxes, Export Excel and + Import parts on line 2 (fits from 1366 px wide).

**Parts page without the title block (stage 77e).** The "Part register / Parts / Every part with its revisions…" block above
the filters is removed: the filters sit right under the menu and the table starts under them (the page title stays for
screen readers).

## Pressed ribs and formed holes are formed, not bent (stage 77b)

Found with the Design analysis tab: a ribbed panel's rib walls were unfolded as bend lines, so the flat pattern had 19 bends
and 15 false holes, and the bend groups gave one bending die per rib wall. Fixed as a rule for every part, saved and new:

| Rule | What it does |
|---|---|
| Rib / bead / emboss | an opening of the main flat face that is not a hole through the sheet (Parameters `hole_*`, stage 76c) and is closed over by steel (the rib top). A deep collar / flanged hole is empty across its middle: it stays a hole |
| Filled flat first | `tool_design.flatten_ribs`: the ribs (and the formed holes, re-pierced at their smallest Ø) are filled flat before the unfold, the developed blank (cache key v3), the bend count and the drawn check; once per 3D file |
| Rib / bead forming | new Sheet operation `form` (seq 3.5, applies when `ribs > 0`, force `rib_len × t × tensile_mpa`, EXAMPLE): one stage die, or a progressive station before the bending stations (the sheet is still flat) |
| Its die | new BOM elements (EXAMPLE): Die plate (rib forming), Rib forming punch and Rib forming die insert (one per rib, from the rib area and height), Pressure pad (rib forming); new rule names `ribs`, `rib_len`, `rib_area`, `rib_h` |

Synthetic 0.5 mm panel 200 × 150, 3 ribs, 4 flanges with open corners, 4 holes: stage dies 19 → 5 (blank, pierce, rib forming,
2 bending dies), tool ₹32.5 lakh → ₹8.67 lakh; progressive 21 → 7 stations, ₹53.4 lakh → ₹9.23 lakh (EXAMPLE rates).
A part without ribs or formed holes is unchanged. The open point on panels flanged on all four sides is fixed in stage 77c.

## Progressive die for parts flanged on both strip sides (stage 77c)

A panel flanged on all four sides has a flat web that reaches neither strip edge. Thin slivers along the web edges made it
look full, so the carrier went on one edge, the carrier tab came out 0 mm wide (the notch ring split into 2 overlapping
punches) and the carrier-side flange was wiped down in a middle station on top of the carrier pilots (clash). Fixed as a
rule for every such part, saved and new:

| Rule | What it does |
|---|---|
| Web edge | `station_plan.carrier_side` opens the web by 0.25 mm first, so edge slivers do not count as web |
| Tab on the flange tip | the part hangs on a tab at the free edge of its carrier-side flange (tab width = Design rules `tab_w_min_mm`, `tab_w_t_factor`) |
| Cut-off and form | that flange is formed at the last station after the tab is cut: the cut-off punch is longer (flange lift + t + 1.5 mm) so it leads, the wiping punch is relieved round it (punch head + stripper gap), no pilot at that station |
| Stage dies | unchanged: the bend groups of the stage dies stay one die per flange direction |

Synthetic 0.5 mm panel 200 × 150, 4 flanges, 4 holes (with and without ribs): progressive review now 7 of 7 checks ok (the "No parts clash" check failed before),
no clashes, carrier tab 0 → 4 mm. Station count and tool cost (₹) unchanged - only the order of the bends changes.

**Faster and correct flattening of formed holes and ribs (stage 77g).** A part with many countersunk / extruded holes kept
the part page on "Loading the part..." for minutes the first time it was opened after stage 77b: every opening was cut and
filled with its own 3D boolean on the whole part. Now all openings go in one cut, one fuse and one pierce, and "is the
opening closed over" is a ray test - 100 formed holes 2 s (was > 5 min), 225 holes 7 s. Two older faults found on the way
are fixed too: a hole outline whose edges carry a location (moved shapes, STEP assemblies) was widened at twice its
position, and the widening of an inner (hole) outline shrank it - the flattening was given up and the formed holes stayed
in the part. Test: a 0.5 mm panel flanged all round with 100 moved countersinks (4 bends, 100 holes pierced at Ø4.0).

**A finished output pack is used again (stage 77h).** "Make output pack" on a part that did not change returns the
finished pack - no new revision, nothing made again ("Make again anyway" forces one). While a newer pack waits or runs (or
failed / was stopped), the Files tab shows the last finished file of every item ("from Rev.xx") instead of "waiting".

**Every output shows % done; right-click a tool part for its 3D viewer (stage 77i).** In the Files tab each output card shows its
state with "· NN %" and a bar (0 % waiting, the live % while it is made, 100 % ready); the header shows the pack % and "x of N files
ready". While a newer pack runs, the earlier file stays downloadable ("Rev.xx file meanwhile"). On the 3D tool design page, right-click
a part in the right-hand tool BOM list → "🧊 Open 3D viewer in new window" (or ⬇ STEP / ⬇ STL of that part).

**The line of output packs: the pack you asked for first, and it says where it is (stage 77j).** The app makes one pack at
a time. Before, the line was strictly oldest first, also after a restart (update, PC restart): a pack you clicked waited
behind every older automatic revision of other parts and every pack started again after the restart, and its cards only
said "waiting · 0 %" (a sheet-metal part waited a day at 0 of 30 files). Now the order is: a pack moved to the front with
**Make this pack next** (the newest press first), then the packs a person asked for, then the automatic revisions - oldest
first within each, and the same after a restart. A waiting pack says "Waiting in line: 3 packs before this one. Now making
<part> Rev.06 (82 %)" (Files tab, Output pack tab, Output packs page; each card "in line, place 4"), and **Make this pack next**
runs it right after the pack being made now. A part outside your tool groups is shown as "another part". The pack being made
is never interrupted; a restart still makes again the one output that was being made (the finished ones stay).
The output cards on the Files tab take their colour from the percent shown: 100 % green with white text, 1 % to 99.99 %
dark grey with white text, below 1 % white with black text.

**No new revision after an update alone, and finished files stay green (stage 77k).** An update unpacks the program
again, so the drawing logo file got a new file time; the part state counted the logo by that time, so after every update
every part with Auto on looked changed and got a new revision two minutes later (those automatic packs then filled the
line). Now the logo counts by what it holds (a new logo is still a change), and packs made before keep counting as up to
date. While a newer pack waits or runs, the files of the finished earlier pack count as ready on the Files tab (green,
"from Rev.00 · Rev.01 in line" or "Rev.01 making 40 %"), the count says "29 of 30 files ready (29 from an earlier pack
...)", and the button of a waiting pack says *Waiting in line* (it said "Making… 0 %").

**The FEA analysis tab is never an empty card (stage 77l).** The strength check needs the tool design, and after an update
the tool design is worked out again; while an output pack of the same part is being made, the page waits for that design.
The FEA card stayed empty all that time. Now it says *Working… getting the tool design ready for the strength check* (with
the minutes so far after one minute) and fills in by itself; if the app does not answer it says why, with a *Try again*
button.

**CalculiX stopping without a message (stage 77l).** "CalculiX stopped: alpha=0.000000" was not a reason: *alpha=0.000000* is a
normal line CalculiX prints just before it solves, and the solver was stopped from outside right after it (on a large die
plate most often because the PC ran out of memory). Now the reason is said in words (mesh size, exit code, what to do), and the
part is solved again by itself on a coarser mesh (at most twice); the result then says *CalculiX stopped on the finer mesh …
solved again on a coarser mesh*. The FEA tab shows a check that is running (also one an output pack started) or why the last one
stopped, and an output pack started again after a restart no longer shows the reason of its last try while it runs
(*trying again*).

**Output packs are made in their own process (stage 77m).** After an update, the pack that was waiting at the restart starts at
once and draws its tool design again (the kept designs belong to the old software). That 3D work (CadQuery / OpenCascade)
holds Python's lock for seconds at a time, so a pack made inside the app froze every page: *Log in* did not answer for minutes.
Now each pack is made in a separate Python process; the app (log in, pages) answers at once while it runs. *Stop* reaches the
pack through a small file, and a pack process that ends early (e.g. the PC ran out of memory) leaves the pack *failed* with
the reason instead of *running*. `DTC_PACK_PROCESS=0` makes packs inside the app again.

**A pack is never stuck (30 Dec 2026).** An output that is not ready after `DTC_PACK_ITEM_MAX_S` (1800 s) is left out with the reason and the pack goes on; a simulation / FEA is ended only when it shows no progress for 60 min; Stop ends a pack within about 20 s, also in the middle of an output. The part 3D corrections ("List for CAD") work at most `fix_time_max_s` (Master data → Parameters, 180 s, EXAMPLE); what is not made by then is on the list for CAD.

**The tool design is kept over restarts and updates (stage 77m).** The kept tool design used to belong to one software version
and to the master file dates, and an update rewrites both, so every update threw all kept designs away and opening *Tool design*
made it again inside the app (minutes of a stuck page). Now a kept design is used until the **part's own data** changes, after a
restart or an update too; the tab says when it was made. *Make the tool design* (your own press) makes a fresh one. When a design
must be made, it is made in its own process: the *Tool design* and *FEA* tabs show *Working…* (or *output pack Rev.x is making it*)
and fill in by themselves; a failure shows the reason with *Try again*. Files the output pack already saved are not made again
when the part page opens. The parts list and the top menu never stay empty: *Loading…*, then the list, or the reason with
*Try again*; the menu asks again until it has your name. The app also gets more request threads, so one slow page does not hold
the quick ones.

**Every die gets its strength check, in minutes (stage 77n).** One part that could not be checked used to stop the whole FEA,
so Dies 2-4 stayed *not checked on this revision*; and the slug escapes of a slotted part (a few tenths of a mm apart) made
meshes of 150,000-380,000 elements that CalculiX could not solve in 10 minutes. Now every part is checked: a part that cannot
be is shown with its reason (*NOT CHECKED*) and the others still get their result. Through openings closer to each other than
half of `fea_mesh_mm` are taken as one opening in the check (the thin webs left out: the plate is a little weaker in the check
than in the tool, on the safe side; the note says so). Only single webs in a row: the net of webs of a perforated part is
checked as designed (25 Dec 2026: joined, the steel between 360 holes hung loose and the solver never ended). A mesh or solve that takes longer than 5 minutes is made coarser and
solved again by itself (at most twice). A part that is the same as one already solved in the check (same shape, outline and
support) is not solved again: its result is scaled to its own force (a linear check). The time per part is shown. On the
slotted test part all five parts took 2 min 12 s (before: stopped after 12 min with two checked). A strength check result,
a saved simulation, a worked-out cost, a supplier or a tool review no longer makes the kept tool design out of date.

**Design analysis is kept, with a Calculation column (stage 77n).** The *Design analysis* tab used to read the 3D model and
go over every face again on every opening (about 8 s for a slotted sheet part, longer while a pack runs), inside the app. Now
it is kept until the part's own data, the master data or the software changes; one not kept yet is worked out in its own
process while the tab shows *Working…*. Every table with *Formula / rule* and *Value for this part* has a **Calculation**
column between them: the formula with this part's own numbers, ending on the value (e.g. *blank_dia 54.9 ÷ max(draw_dia 50,
0.001) = 1.098*); an if / else rule says which branch was used and why (*draw_depth 4 > 0 is true, so …*); the design force
says how it comes from the stages. The PDF has the column too.
The tab says which tool design revision it shows and what was corrected (25 Dec 2026); after an FEA correction or a mould fix it loads
the new design when you open it again, and leaves an unchanged one as it is.

**Master data edits reach the kept tool designs (stage 77n).** A master data change saved or uploaded on a *Master data* page
(mould & die database, master data, costing setup, register setup) makes the tool designs fresh the next time they are
opened; an update, which only merges the master data files outside the app, still keeps them. PDFs get their logo and name
again with the newer PDF library (pypdf 6 refused the old way of merging the stamp, so downloads went out without it).

**The Dashboard after log in, a part opens at once, the strength check side by side (stage 77o).** The app's start address
(`/`) now opens the **Dashboard**, also after the log in; the Estimate page has its own address, `/estimate` (old links to
`/?part=…` still open it). A part used to show *Loading the part…* for 17-25 s on every click of its row, because the sheet
tools, the strip layout (twice) and the whole tool cost were worked out again each time. These results are now kept, in memory
and on disk, until something they come from changes: the part's own data, its files, a revision, the master data (also a
master data edit in the app; the master data files are compared by content, so an update that writes them again with
the same content keeps the results), the learned BOM, the date (rates go by date) or the software. A strength check result, a saved
simulation or a worked-out cost does not count. On the slotted filter part the first open takes about 6 s and every later
open, also after closing the app, about 0.1 s (strip layout tab 14.5 s → 0.01 s). The strength check now meshes and solves
up to 3 parts at the same time (half the CPU cores, and only as many as the free memory holds at `fea_max_elements` each),
with the same meshes, solver and results, stored in page order; CalculiX gets the cores left free. On the 5 parts of the
test part, 134 s → 75 s on a 4-core PC (two at a time); `DTC_FEA_PARALLEL=1` checks one after the other as before. The red
*stopped* note of an older output pack goes when *Run* is pressed and when a newer check has results.

## Strength check failed: correct the tool design (stage 78a)

**What Amit saw (OM00123, 4 stage dies):** every die plate passed the strength check, every bottom shoe failed: 0.32 mm (Blanking,
31.8 t), 1.27 mm and 341 MPa (Piercing, 136.9 t), 0.12 mm (Drawing, 12 t), 0.15 mm (Trimming, 14.5 t) against 0.05 mm and 300 MPa.

**Root cause:** the bottom shoe rested only on two 60 mm strips along its long edges (`fea_support_strip_mm`) with nothing under its
middle; every catalogue die set has a 40 mm shoe (Mould bases, EXAMPLE) and the die set is chosen by size only, so nothing sized the
shoe for the press force. The check gave about 0.01 mm per tonne: a 40 mm shoe on that span holds 0.05 mm only up to about 5 t. The
die plates passed because they sit on their whole back face.

**The fix (flow chart: FEA fail → Fix tool design → Rev n+1 → FEA again).** When a bottom shoe is over a limit, the FEA tab shows
*Strength check failed - choose the next step* with **Correct the tool design → Rev01**. It first shows, per die, the shoe now (thickness,
support, span, deflection, stress against the limits) and the correction with the reason; nothing changes until **Apply**:
- **Parallels:** 2 to `shoe_support_max_parallels` support blocks (`shoe_support_parallel_w_mm` × `shoe_support_parallel_h_mm`, the
  length of the shoe) under the bottom shoe along its long side, `shoe_support_gap_mm` clear of every slug escape, flange relief and
  cushion-pin hole through the shoe (the slugs fall between them), `shoe_support_edge_mm` in from the edge, placed for the shortest
  unsupported span under the part's outline.
- **Thicker shoe** where the span alone is not enough: worked out from the failed run (deflection ~ span³ / h², stress ~ span / h^1.5
  for a shoe with slug escapes; a later correction of the same die learns the real rate from its two checks) to `shoe_fix_target`
  (1.0 = the limits themselves) in steps of `shoe_step_mm`, at most `shoe_max_mm`. The shoe grows downwards: nothing above it moves.
- **Apply** stores the correction on the part as **tool design Rev01** (Rev02 … for the next ones, with who, the note, before / after
  and the run it came from: *Tool design revisions* on the FEA tab), makes a new tool cost version with the BOM lines *Parallel
  (support under the bottom shoe)* and *Bottom shoe extra thickness* (C45, priced by weight), the part cost follows, and the tool
  design is made again with them (3D, 2D stack, shut height + extra + parallels).
- The runs of the older tool design show **OUT OF DATE** until **Run strength check** is pressed again; the check then rests the shoe
  on its parallels. If a shoe is still just over (the thickness is an estimate), the correction is offered again: one more step.
- The limits (`fea_max_deflection_mm`, `fea_allow_stress_mpa`) are never changed by the correction. All new rules are Mould & die
  database → Design rules (sheet_metal, EXAMPLE). Code `die_support.py`; test `tests/test_bottom_shoe_fix.py` (a thin-shoe die fails,
  is corrected from the page API and passes: 0.219 mm / 783 MPa at 15 mm → 0.048 mm / 230 MPa at 35 mm on two parallels).
- **The supports follow the die set:** when the die set size or its openings change after a correction (a new tool cost chose another
  set), the stored parallels are placed again on the shoe that is really used, with a note to run the strength check again. The
  support pillars of a mould do the same when the mould base, its span or the pins change.

## Part page as the process flow, with the revisions of every step (25 Dec 2026)

- **Left side, top to bottom** (`part-page.js`, `FLOW`): Input data, Design analysis, Simulation 1, Strip layout, Tool design, Simulation 2, FEA
  analysis, Tool / mould cost, Tool BOM, Gross weight, Part costing, Output pack. The open step is dark. Below a line: Joints, Line balancing,
  Fixtures (assemblies), Files, Revisions, History. Steps a process does not have are hidden. `?tab=` links still work; Simulation 2 is `sim2`.
- **Above the step, its revisions**: `Rev.00 - Obsolete`, `Rev.01 - Pass`. Every step keeps its own numbers. When the tool design changed, the
  FEA / Simulation 2 made on the old one is Obsolete and the next revision waits as `Run again`. *Go with risk* keeps the revision: `Risk accepted`.
- **An Obsolete revision is viewed and downloaded only** (`step_view.py`; `GET /api/parts/{id}/steps/{step}/{rev}`, `/report.pdf`,
  `/steps/tool_design/{rev}/file/{png|html|step|stl|pdf}?die=`). What a step showed is stored when its revision is made (table `step_snapshots`), the
  tool design with its 3D (CAD storage, so in every backup), for ever. Files of an Obsolete revision say OBSOLETE in their name, PDFs on every page.
  A tool design replaced before this update has its result and numbers only, and says so.
- **Only a step that changed gets a new revision**: Simulation 1, Strip layout and Design analysis are compared by content. Before, an FEA correction
  of the die (stored with the part's sheet inputs) gave Simulation 1 a Rev01 with nothing in it changed.
- **Output pack = final revision only**: a simulation run or FEA result of an earlier design is left out and the pack says why (before, it went in when
  the check could not be run again, e.g. FEA programs missing). Nothing is calculated differently.
- Tests: `tests/test_part_page_flow.py` (browser: `tests/js/part_page_flow_check.js`).

## Pages answer while the steps run again (25 Dec 2026)

The automatic re-run of out-of-date steps, the FEA, Fix until pass and the flow simulation do their 3D work in their own process (`apart.py`), as output packs
and the Tool design tab already did. Before, they held Python's GIL inside the app and every page waited: a sample part opened in 14.5 s instead of 0.9 s.
Two heavy processes at most run side by side, below the priority of the pages. The part page shows the part's name and picture at once.
`DTC_PACK_PROCESS=0` works everything out inside the app as before. Test: `tests/test_pages_answer_while_busy.py`.

## Revisions: count, numbers, opening (25 Dec 2026)

- **Perforated parts**: the hole check measured the whole face again for every hole; now once per face (`tool_design._hole_walls`). The crack check is kept
  (`register.crack_check_result`), so reading the steps works nothing out from the 3D. Test part with 360 holes, steps running again: page 48 s → 4 s.
- **One check = one revision**: while an FEA runs the FEA step is *Not run* ("2 of 7 parts checked"); before, every finished die made a Fail revision.
- **A tool design whose content is the same** (parts, sizes, 3D corner points) keeps its revision when only a cost version was stored.
- A **Tool BOM** made from an out-of-date tool cost is out of date too.
- **One number on the page**: the tool design is named by its step (*Rev.02*); the number in the drawings' title block follows only where it differs
  (*Rev.02 (drawing Rev01)*). Revisions recorded before are kept. Tests: `tests/test_revision_counts.py`, `tests/test_part_page_flow.py`.

## FEA decided line by line, release button (25 Dec 2026)

- **Stop / Start again** of the strength check: finished lines are kept, *Start again* checks the open ones only.
- **A decision on every failed line**: *Correct the tool design* or *Go with risk* (reason needed). Tool BOM, tool cost and output open when every line is decided.
- **Simulation 2** says *Not needed* for press tools. Tool BOM comes before Tool / mould cost. The Design loop table is replaced by the buttons
  *Release tool design* and *Open again* (with a reason). Tests: `tests/test_fea_decisions.py`.

## Die type, stage drawings, clamp slots and the tooling-head audit (25 Dec 2026)

- **Die type** (Strip layout, large and bold): *Stage type* or *Progressive*; one is suggested, both can be chosen (`parts.sheet_inputs.mode`). Tool design,
  stage drawings, strip, material, tool and part cost follow it: the change works the costs out again (before, the dies and costs of the other type stayed).
- **Stage drawings have their own revisions** (26 Dec 2026, step `stage_drawings` in `step_revs.py`): Rev.00 when they are first made, a new one
  only when a stage, size, weight or the die type changes; the earlier one is marked Obsolete and stays to view and download (PDF, ZIP). Out of
  date ones are made again by themselves. The finished stages are kept on disk: 360 holes, first time about a minute, then under a second.
- **Stage drawings tab** (`stage_parts.py`, `stage_drawings.py`, `frontend/stage-drawings.js`): every stage / station with what goes in, what comes out, weight, scrap
  and the sizes to check with the part's general tolerance; per stage PDF (drawing + inspection sheet), DXF, STEP of input and output; progressive: strip by
  station (PDF, DXF). `GET /api/parts/{id}/stage-drawings[/{n}.pdf|dxf|step|input.step|png, strip.pdf|dxf, all.pdf|zip]`. Weights add up: in = out + scrap.
- **Each stage shows the part as it is after that stage** (26 Dec 2026, `stage_body.py`): no holes before piercing, no rim notches before trimming, in the
  3D, 2D and PDF alike. Before, when a hole could not be closed (loose body in the file, split faces, slot over an edge) the finished part was shown without
  a word. Now the openings are read from cuts through the part; what still cannot be drawn, or a 3D that weighs over 2 % more or less than the table, is said on the stage.
- **More sizes per stage**: centre distances, X / Y of every hole from the left and lower side (sheet *HOLE POSITIONS*, DXF layer `HOLES`), row distances, notches,
  body from the rim, draw depth and flange height inside (without the sheet thickness).
- **Old revisions**: *Show old files* lists the files made while that revision was the current one; *Compare revisions* shows any two side by side (numbers, only the
  lines that differ, why, pictures). `GET /api/parts/{id}/steps/{step}/{rev}/files`, `/steps/{step}/compare?a=&b=`, `/steps/{step}/latest`. The stage buttons open the viewer in a new page.
- **FEA / Files stayed empty for about a minute**: the page asked for too much at once and the browser sends six requests at a time. The steps are now asked for once
  at a time, slow cost requests only on the cost pages, and the stored FEA result is shown at once. Tests: `tests/test_stage_body.py`, `tests/test_old_revisions.py`.
- **Clamp slots** (`clamping.py`): each half of every press die, forging die and mould has U-slots (T-bolt by hand) with a pocket for the nut or a hydraulic clamp jaw, on
  the machine's T-slot pitch; a die on parallels gets clamp blocks. They are in the 3D, the drawings and the FEA mesh. Sizes: Design rules `clamp_*` (EXAMPLE).
- **The die is opened step by step** (`die_motion.py`): no steel in the part when closed, the part leaves the upper and the lower half, the strip can feed, the cams
  are back before the part lifts. The result is in the review rows of the tool design.
- **Every die part is held** (`die_fixing.py`): socket or countersunk screws for fixed parts, stop bolts (ISO 7379) for sprung ones, keeper blocks under lifter rails, a knock-out rod
  where springs cannot follow the draw, cushion pins under blank holders. No room = *Designer review needed* names the part. Moulds: `mould_seats.py`.
- **Folded, not drawn** (26 Dec 2026): a tray with turned-up slot edges was read as a drawn part (the round slot ends are curved both ways) and got a drawing
  and a trimming die. `tool_design.flatten_ribs` now flattens those edges (`_lipped`: pierced smaller, weight in = weight out), so the part unfolds: blank and pierce →
  edges, collars and tabs formed (`form`, tabs of a wall in the same die) → walls folded. A part that is still curved after that stays drawn. Blank of a part folded two
  ways = its unfolded outline. Holes are measured from the outside of the walls, not from a tab. The blanking stage shows the strip skeleton (STEP, PDF page, DXF
  layer `SKELETON`). After an update the stage buttons make the next revision (`saved_files.LIVE_FILES`).
- **Its design rules**: Parameters `lip_min_t_factor`; Design rules `tab_punch_gap_mm`, `tab_punch_min_mm`; Crack rules `lip` (stretch of the turned-up edge against the hole
  expansion limit); Design analysis rows for turned-up edges and tabs (all EXAMPLE). The same rule is used by the estimate page, blank, costs, strip, dies, stages,
  crack check: `tests/test_lipped_tray.py::test_a_new_tool_uses_the_same_rule_in_every_section`.
- **Limit**: the forming punches for the slot edges are costed and noted, not drawn in the 3D of the die.
- **Known limits, said on the design**: bends of more than 90° need one more operation; a progressive die for bends in both directions needs a form-up station; a lip
  that turns in under the web needs a cam or must be closed last.
- Tests: `tests/test_die_motion.py`, `tests/test_clamping.py`, `tests/test_stage_drawings.py` (parts: `tests/press_parts.py`).

## Clubbing rule: operations made together in one stage die (26 Dec 2026)
Before, every operation and every bend direction had its own stage die: a folded tray needed five dies and five strokes. Now one rule
(`die_club.py`) decides for every sheet-metal part on stage dies, and everything after it follows the same plan (`die_cost.plan`).

| Operations | Together? |
|---|---|
| Blanking + piercing | Yes, one compound die, when the walls hole to edge and hole to hole are at least `club_wall_t_factor` × t and `club_wall_min_mm` |
| Bends that go the same way, also on all four sides | Yes, one die, when the flanges do not touch in the flat sheet (`club_flange_gap_mm`, open corners) |
| Rib / edge forming + tabs that are bent while the sheet is flat | Yes, one die |
| Bends of opposite direction; a bend on another bend's flange | No |
| Holes pierced after a draw; drawing, trimming, side piercing with anything else | No |

- **Always checked:** the forces of the club added × press safety must fit a press, and that press must cost less per hour than the presses of the separate
  dies together. Limits: Master data → Parameters `club_*` (EXAMPLE); `club_on` = 0 switches the rule off for all parts.
- **Per part:** Strip layout → *Dies: which operations are made together* shows every die, its force and press, and the reason of every yes and no. The button
  *One die for each operation* switches it off for the part (`sheet_inputs.club`).
- **Compound die in 3D** (`die_compound.py`): cutting post below with the piercing openings, cutting ring, piercing punches and spring knock-out pad above, strip
  stripper on springs. One bending die for walls on all sides: steels and punches end before the neighbour's corner, the pad is a frame.
- **A clubbed die is a new die:** its key joins the old ones (`blank_pierce`, `bend_bend2`), so an FEA correction or a typed line of a single die never applies to it.
  A stored tool cost keeps the dies it was made with until it is calculated again.
- **Follows the rule:** design analysis, strip layout, stage drawings, forming report, tool design, FEA, tool BOM and cost (with dies and cost before / after), part
  cost, progressive comparison, machine need, family dies (dies are paired only when the parts have the same operations at each position), output pack.
- **Part cost of stage dies:** one stroke per die (before: one per operation, so two bending dies counted once), at the average hour rate of the dies' own presses
  (before: every stroke at the press of the first die). A production machine chosen on the part keeps its own rate.
- New BOM rows: *Knock-out pad*, *Die plate extra height*, *Stripper springs and stop bolts* (compound die, EXAMPLE). Tests: `tests/test_die_club.py`.

## Delete parts from the Parts list (27 Dec 2026)

- **One part:** *Delete* in the Action column, type the part code.
- **Several parts (admin only):** tick them (the box in the heading takes the whole page), *Delete selected*, type your own admin password once. A part that is moulded into a part that stays is not deleted; it is listed with the reason. `POST /api/parts/delete-many`; the password is only
  compared, never stored or logged.
- **Backup:** none when an admin deletes a part (owner's rule); any other user with *Delete parts* still gets a backup ZIP first. Deleting a project always makes one.
- **You see what happens:** the message is always on the screen. While the backup runs the part shows *Deleting…*, also after the page was opened again.
- **New pages after an update:** the browser asks for every page and script again (`Cache-Control: no-cache`), so an update no longer leaves old buttons.

## Forming steels for ribs, turned-up edges and collars (27 Dec 2026)

One rule (`die_forms.py`) for every sheet-metal part, stage dies and progressive dies:

- **Forming die:** every pressed rib, turned-up slot edge and collar gets its own forming punch and die insert. Their faces come from the part's 3D. They are screwed to
  the die set, and pressure pads hold the sheet flat round them. Features that stand up and features that hang down are both made.
- **Every later die** gets room for them: pads, wiping punches, die steels, stripper and die plate are relieved, so the edges are not pressed flat again.
- **BOM and tool cost:** the rows *Rib forming punch* and *Rib forming die insert* count every rib, turned-up edge and collar (`form_count`, `form_len`, `form_area`), the same as
  the 3D design. A row you changed yourself stays as you typed it.
- **Review:** new check *Every rib / turned-up edge formed*; the opening checks use the part with its real ribs and edges. A feature that could not be made fails the review.
- **Sheet shown in a cutting die:** a hole is shown only when this die or one before it pierces it.
- **One set of dies:** the tool design and the stage drawings both show the dies of the stored tool cost (`register.dies_in_use`). When today's rules give other dies, both
  pages and the stage drawing PDF say so until the tool cost is calculated again. Tests: `tests/test_die_forms.py`.

## Mould cooling: line layout, cycle and cost (29 Dec 2026)

Part page → **Tool design → Mould cooling**, for every injection mould (`cooling_design.py`, `frontend/cooling.js`, table `cooling_designs`).
It is worked out by itself in the background when the tool design is there (progress, Cancel). **No cost changes until "Use this
cooling design" is pressed**; then the part cost takes its cycle and the mould cost its lines; "Take it out of the cost" gives the
old costs back. It is refused while a clash or a failed circuit is left. Another 3D, material or cavity number: it is not counted any more.

- **Layout:** cavity and core side from the 3D surface (diameter, depth, gap, direction, circuits, water, flow: suggested, any can be typed);
  all lines of a side are placed together, clear of pins, hot runner, pillars and screws, with room for the fittings; joined lines have one
  height; the hot runner gate has its own circuit; baffles under a deep core and at the hot spots of Simulation 2 / thick areas of Simulation 1.
- **Clash check:** every line, baffle and cross channel. A group the tool design does not have is *not checked*, never a pass. Ejector pins in
  the fixed half (reverse ejection) can be typed.
- **Results:** length, flow, Reynolds, pressure, water rise per circuit; heat, steel temperatures, cooling and cycle time today / new / cored
  out; how the lines are made (machine, hours, ₹). Formulas and sources in the PDF and Excel; 3D view, STEP.
- **Message** when the costing cycle and Simulation 2 differ by more than `cl_cycle_gap_pct`; nothing is changed by it.
- **Master data (rows added, EXAMPLE):** Design rules `cl_*`, BOM elements "… (cooling design)". Hoses and leak test have no price: blank until typed.
- **Limits:** an estimate, not a Moldflow analysis. Lines round the side walls of a tall part (`cl_side_wall_mm`) are not laid out (said on
  screen); very deep cores can fail on pressure; the tool design drawings keep the first-cut lines.

Tests: `tests/test_cooling_design.py` (with a browser check).

## User guide

**Help → User guide (PDF)** (`frontend/docs/DTC_User_Guide.pdf`): every page of the tool (dashboard, cost changes, import, parts and the
part panel, master data with codes and live prices, Price master, Rates, monthly automatic rates and the 24-month history, country rate
book, estimate, harness & PCB, admin), the Windows kit, roles and tool groups, a monthly checklist, troubleshooting and the words used,
with fresh screenshots. Rebuild it after a change of the app: `python docs/user_guide/build_user_guide.py` (starts the app on a copy of the
master data, adds a small demo project, takes the screenshots with Playwright, writes the PDF and a Word copy to `data/DTC_User_Guide.docx`;
`--history <country_rate_book_history.json>` fills the 24-month history for the Price master screenshot). The text is in `CONTENT` at the
top of the script. The Work instruction stays the step-by-step worked example.

## Look & feel: Design to Cost theme

Every page uses the company theme in `theme/`, following `theme/THEME.md`:

- `theme/dtc-theme.css` holds the colours (navy `#152238` text, blue `#1f5fa8` primary, orange `#e07b1f` as a small
  accent), the Segoe UI font, the header, buttons, cards, form fields and costing tables.
- `theme/logo.png` is the DC logo, shown in the header and used as the browser-tab icon.
- Header: logo, **Design to Cost**, tagline *Part Cost Estimator*, and links Estimate · Master data · Help.
  Footer: *© Design to Cost*.
- Costing tables: dark navy sticky header and alternating light-blue rows. Cells you type into are yellow, calculated
  cells are grey italic, and totals rows are bold with a dark line above.
- `frontend/style.css`, `master-data.css` and `help.css` hold only page layout and use the theme's colour variables.
  To change a colour or font, edit `theme/dtc-theme.css`.
- The Excel exports have "Design to Cost" as their title and author, and use the theme's header and input-cell colours.

---

## How to run it on your computer (step by step)

You need **Python 3.10 or newer**. Check it by typing `python --version` in a terminal.
On Windows, use *Command Prompt* or *PowerShell*.

1. **Download the code**: on the GitHub page click **Code → Download ZIP** and unzip it.
   Or, if you have Git installed: `git clone https://github.com/amitkumarshukla1210/DTC_tool_Design.git`
2. **Open a terminal in the project folder**: `cd Tool_part_cost_estimator`
3. **Create a private Python environment** (this keeps the libraries for this project separate):
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   # macOS / Linux:
   source .venv/bin/activate
   ```
4. **Install the libraries** (CadQuery is large, about 200 MB, so the first install takes a few minutes):
   ```bash
   pip install -r requirements.txt
   ```
5. **Start the server**:
   ```bash
   uvicorn backend.app.main:app --reload
   ```
6. **Open** http://127.0.0.1:8100 in your browser (the tab shows "Design to Cost — Part Cost Estimator"). Upload a STEP file and click **Analyse part**.
   Sample parts to try are in the `samples/` folder.
7. To stop the server, press `Ctrl + C` in the terminal.

The page needs no internet connection. three.js is included in the project, so it works on restricted factory networks.

### Running the automated tests (optional)
```bash
pip install -r requirements-dev.txt
python -m pytest
```
The tests use sample parts whose volume, weight, box and projected area can be checked by hand.

---

## Project layout

```
backend/app/geometry.py       STEP reading and all geometry calculations (CadQuery)
backend/app/gross_weight.py   Estimate page Stage B: request model around the RM engine
backend/app/machining.py      Machined parts (stage 37): bar stock search, machining time, machine, fixture
backend/app/rm_cost.py        RM engine: gross weight, yield, RM cost, scrap credit from master-data formulas, fully traced
backend/app/capacity.py       Stage C: cavities, tools, tool life, machine hours
backend/app/master_data.py    Reads, checks and saves master_data.xlsx
backend/app/mould_db.py       Mould & die tables in the costing database
backend/app/mould.py          Mould sizing (layout, insert, base) from the database
backend/app/example_values.py Replace example values checklist: counts by category, replace / keep rates and rows
backend/app/price_master.py   Price master: month-wise price grid by country (tool materials, part materials, scrap), Excel
backend/app/tool_cost.py      Tool cost engine: BOM, process-wise cost with MHR + labour, try-out, overhead, profit, ... fully traced
backend/app/formula.py        Safe evaluation of the BOM rules and cost formulas
backend/app/costing_db.py     The shared SQLite file (costing_db.sqlite)
backend/app/table_set.py      Editable table sets: validation, Excel import/export
backend/app/costing_setup.py  Countries, machines, labour grades, cost formulas, formula inputs
backend/app/rates.py          Versioned country rate library with approval
backend/app/country_rates.py  Material & process rates by country: base values, proposals from the country index, grid
backend/app/rate_engine.py    MHR and labour rate per country, fully traced
backend/app/trace.py          Traceable calculations (formula, inputs, sources)
backend/app/projects_db.py    Project database (SQLAlchemy: SQLite now, PostgreSQL later)
backend/app/register.py       Part register: projects, variants, parts, revisions, BOM, history, search, dashboard, RM cost versions
backend/app/register_setup.py Master data of the register (processes, statuses, sourcing, code pattern, storage folder)
backend/app/cad_import.py     STEP reading: assembly tree (XCAF), quantities, look-alikes, thumbnails
backend/app/file_store.py     CAD file storage by checksum
backend/app/pdf_report.py     PDF exports in the Design to Cost style
backend/app/bot.py            AI assistant (Ask AI): read-only tools over the app's own GET routes, Claude API, settings
backend/app/main.py           FastAPI web server: all /api endpoints + serves the pages
master_data/                  master_data.xlsx and costing_db.sqlite (your editable data)
frontend/index.html           Estimator page (form + results + 3D viewer)
frontend/app.js               Estimator logic and three.js viewer
frontend/master-data.*        Master data page (editor for both data sets)
frontend/help.*               Help page
frontend/examples.*           Replace example values checklist (Master data)
frontend/prices.*             Price master (Master data): month-wise prices by country
frontend/rates.*              Rates page (MHR & labour, rate library, rate review)
frontend/dashboard.*          Project dashboard
frontend/parts.*              Part register (search, part details, revisions, history)
frontend/import.*             Import: STEP part / assembly split, Excel bulk upload
frontend/common.js, register.css  Shared helpers and layout of the register pages
frontend/trace.js             Traceability panel used by every page
frontend/bot.js, bot.css      AI assistant chat panel on every page (loaded by auth.js when switched on)
theme/                        Design to Cost theme: dtc-theme.css, logo.png, THEME.md
docs/                         The requirement briefs (MASTER_FLOW_PROMPT.txt, ROADMAP_PROMPT.txt)
ROADMAP.md                    Architecture, automation levels and stage plan
data/, storage/               Your project data and CAD files (created on first use, not in git)
frontend/style.css            Page styling
frontend/vendor/three/        three.js r160 (MIT licence), bundled for offline use
samples/                      Sample STEP parts and an assembly (demo_assembly.step) + the script that makes them
tests/                        Automated tests (pytest)
```

### API (for later integration with ERP / PLM / dashboards)
`POST /api/analyze` takes a multipart form with `file` (.step/.stp), `part_type` (`plastic` | `die_casting` | `foundry` | `sheet_metal`) and `density` (g/cm³).
It returns JSON with `metrics` (all the numbers above) and `mesh` (triangles for the viewer).
`POST /api/gross-weight` takes JSON with `part_type`, `net_weight_g`, `density_g_cm3`, `material` and optionally `country`,
`as_of` and the Stage B inputs from the table above (any you leave out use master data; the material rate comes from the approved
rate library). It returns gross weight, yield, nesting, cost and the full `nodes` trace. `GET /api/gross-weight/defaults` lists
the default values and `GET /api/rm/meta` the countries and inputs.
RM cost of registered parts: `GET /api/parts/{id}/rm-cost` (versions), `POST /api/parts/{id}/rm-cost` (calculate; with `rm_inputs`,
`country`, `costing_month` it saves them first), `GET /api/parts/{id}/rm-cost/trace?version=`, `…/export.xlsx`, `…/export.pdf`
and `POST /api/projects/{id}/rm-cost/recalculate`.
`POST /api/capacity` (Stage C) and `POST /api/mould/estimate` (mould size) work the same way.
Tool cost: `POST /api/tool-cost` (Estimate page; `…/export.xlsx` and `…/export.pdf` give the tool cost sheet), `GET /api/tool-cost/meta`,
and for registered parts `GET/POST /api/parts/{id}/tool-cost` (versions / calculate; with `tool_inputs` or `tool_country` it saves
them first), `GET /api/parts/{id}/tool-cost/trace?version=`, `…/export.xlsx`, `…/export.pdf` and `POST /api/projects/{id}/tool-cost/recalculate`.
`GET/PUT /api/master-data` and `GET/PUT /api/mould-db` read and save the data sets.
Example checklist: `GET /api/examples`, `GET /api/examples/export.xlsx`, `POST /api/examples/rate` (`rate_id`, optional `value`)
and `POST /api/examples/row` (`set`, `table`, `key`, optional `value`).
`…/download` and `…/upload` move them to and from Excel.
Interactive API docs are at http://127.0.0.1:8100/docs while the server runs.

---

© Design to Cost

## Shrinkage % per material, and the moulded part against the part (29 Dec 2026)

**One rule** (`shrinkage.py`, `used()`): the value typed on the part page (**Shrinkage %**), else the value of the material
(**Master data → Mould & die database → Material shrinkage**), else the Design rule of the process (`shrinkage_pct`, forging
`hot_shrink_pct`). The tool design, its drawings (title block, notes, cavity, core and pattern sheets), the DXF and the read-me of the
release pack say the value and where it comes from. A material without a value: the rule is used and a message says so.

- The table has one row per material: value, min, max, along and across the flow (optional), source, Example. A blank is a blank, never 0
  (column kind `optnumber`). 15 plastic grades have a starting value (Example); all other grades and processes are blank, to be filled.
- Along / across the flow are shown only: the cavity is made with the one value.
- Used by: moulds (plastic, die casting, EPS, blow), foundry patterns, hot forging dies. Cooling, strength check, the gate of Simulation 2
  and the shot weight follow the tool design. Not used by sheet metal, machining and fins.
- The search for slides and lifters of the tool cost stays on the Design rule, so no tool cost moves. The runner weight is measured on the
  tool design: made again with another shrinkage it can move the RM cost a little the next time that cost is calculated.
- A kept tool design is made again only when the shrinkage it uses changes (`stamp()`), not because of the update itself.
- `Flow materials → shrinkage_pct` is not used by anything.

**Compare part and moulded part** (Tool design tab, `mould_compare.py`; plastic, die casting, EPS, foundry): a block round one cavity minus
every steel part of the closed mould is the empty space; it is scaled back, turned back and compared with the part: size, volume, faces,
biggest difference, the places that differ, and a colour map (grey to dark blue). The gate is cut off first and its volume is said. A
foundry pattern is taken from its cope and drag halves. Up to 0.1 mm counts as the same (the measuring meshes are 0.05 mm fine). It
checks the design, not a real moulding: no warpage, no sink marks. It runs in the background with Cancel; table `mould_compares`.

Tests: `tests/test_shrinkage.py`.

## Adding and opening a part without waiting (31 Dec 2026)

A part with curved faces took about a minute to add and to open: the search for slides (`side_actions.py`) ran inside both.

- **Adding** (3D file or Excel): the part is in the list at once; `cost_later.py` works out its costs behind, one part after the other. The
  list says "working…" and fills in the numbers. Parts still to do are kept in `storage/costs_to_do.json`, so closing the app loses nothing.
- **Opening**: name and picture at once (`GET /api/parts/{id}?brief=true`), steps and costs when ready. A part still waiting goes first.
- **The search for slides** is kept on disk per 3D file, also over a restart or an update that does not change the search. It stops looking at a
  direction as soon as that direction can not win; the slides, strokes and costs are the same as before.

- **The search always ends** (31 Dec 2026, second part). A cup with a foot and a handle, made from a photo as a stack of thin rings, kept its
  page on "about 98 %": one exact cut of two curved faces did not end. Whether steel hits the part on its way out is now measured along upright
  lines (0.25 mm apart, 0.05 mm where both come close; `_Steel.meets`), not with exact cuts. Boxes come from a 0.02 mm mesh, made once per solid.
  Slides, directions and strokes are the same as before; the size shown for a step or slide is up to 0.4 mm different (the old one had a mesh error).

- **Slides of a cup on a foot** (31 Dec 2026). The block of a slide is joined with its shaped steel by `mould_features.joined`, which checks the
  answer of the 3D kernel (nothing, or a wrong volume, is not taken). The wall of a tapered part cuts the block in two: the piece inside the part
  stays with the core, the slide is the outer piece. A handle beside the foot is joined to the block too.
- **What is a thread** (`mould_design._climbs`): the lower edge must climb all the way round. A round face that only slopes (the inside of a foot)
  is a groove all round: no unscrewing core, but a review note "needs a collapsible core".

Tests: `tests/test_fast_import.py`, `tests/test_curved_part_search.py`, `tests/test_footed_cup_mould.py`.

## Separate pins, slots and ribs, and progress in % (30 Dec 2026)

**Separate inserts** (Tool design tab, `separate_inserts.py`; plastic moulds and die casting dies, Step 1 of 4). A small or a tall and thin
pin, slot or rib of the core or cavity is shown as its own piece with shoulder, key, fit and spare, so a broken pin is changed, not the
whole block. A large strong shape, or one with too little steel or a cooling line in the way, stays solid and the reason is said.

- Nothing changes by itself: cost, BOM, 3D, drawings and release pack have the inserts only after **Use separate inserts**; **Back to
  solid steel** undoes it. The limits are Design rules `ins_*` (Example); the hours the mould stands (`ins_stop_solid_h`,
  `ins_stop_separate_h`) are blank until typed.
- Ejector pins and core cooling lines keep clear of thin core pins. This moves their places in new designs also without inserts.
- A through hole in the top of a part is shut off by a pin of the core, so the part has a real core (`mould_design.top_holes`).

**Die buttons in press dies** (`die_buttons.py`, Step 2 of 4; stage, compound and progressive dies). Punches and forming steels were
separate parts already; the openings were cut into the die plate. A small hole, pilot hole, slot or notch now gets its own button: usual
outside size when round, a rectangle when shaped, held by a shoulder from below on the backing plate. It stays in the die plate, with
the reason, when it is large or long, or when another opening, a screw or the edge is too near (perforated fields).

- Same block, button and rule as above; the buttons are counted **die by die**. Limits: Design rules `ins_*` of part type sheet_metal,
  nine BOM lines "(separate inserts)" with spare buttons and spare piercing punches (Example).
- The repair table takes the die with the dearest die plate. Its solid side counts steel and wire cut only, not hardening and grinding.
- Progressive against stage dies, and clubbed against single dies, are compared without the buttons, like with like.
- Drawings: a round part now shows its outer lines in the side views (`tool_drawings._round_sides`).

**Forging dies** (`forging_inserts.py`, Step 3 of 4). Small pins of the finisher and blocker dies (top and bottom) get the same shoulder
insert as a mould pin; a large strong post stays solid, the trim die stays one plate, its punches were separate already. The forging formula
`die_set_cost` now adds `ins_cost`, which is 0 until **Use separate inserts**. If you wrote your own `die_set_cost`, it is not touched and the
page says that the insert cost is missing in it.

**Fin dies** (`fin_buttons.py`, Step 3 of 4; the block stands on the Tool cost tab under the fin die). Punches, pierce buttons and louver sets
were separate already; the holes of the draw, ironing and reflare stations were cut into the sub-die plate. Each hole gets its own button, with
spare buttons and spare punches. Where two buttons would be too close, or a button too near the edge, the hole stays in the plate, with the reason.

- Limits, hours and spares are Design rules / Formula inputs / BOM lines of part type forging and fin (Example).
- A strength check of a fin die made without the buttons is shown as out of date when they are used, and the other way round.
- The drawing of a separate insert shows the hardness of its steel (Tool materials), also in moulds and die casting dies.

**EPS moulds, blow moulds and foundry pattern sets** (`cast_inserts.py`, Step 4 of 4, 31 Dec 2026). The same rule, block and button.
Thin pins and ribs of the core and cavity blocks (EPS), of the two mould halves (blow), and of the cope and drag patterns and the core boxes
(foundry) can be their own pieces, held by a shoulder from the back. Your choices: the same material as the block (Aluminium 7075-T6 for EPS
and blow, Aluminium 6061-T6 for foundry), no hardening; the starting limits of the plastic moulds; a pattern piece is changed with the
pattern off the match plate, a core box piece from the back of the core box.

- Stays as it was: the neck and base (push-up) inserts of a blow mould; steam vents, fill guns and ejectors of an EPS mould; gating and
  riser patterns, match plate and flasks. The pattern body itself is never a piece. A piece stays solid, with the reason, when it is large,
  long, too near a cooling line, a bore, a steam vent or the edge, or when the pattern behind it is too thin or hollow.
- Limits: Design rules `ins_*` of part types eps, blow and foundry (Example). Allowed stress = Tool materials (Al 7075-T6 170 MPa,
  Al 6061-T6 90 MPa); pressure on a pin = Flow rules (steam 1.2 bar, blow 35 bar); foundry has no sand pressure yet, so its bending
  check says "not given yet". Seven BOM lines "(separate inserts)" per type, aluminium, no hardening line; the material of the inserts
  is the material of the line "Round insert ..." (master data).
- The repair table compares one new block, mould half, or pattern / core box with its machining (from the tool cost) against one insert.
- New designs: EPS steam vents and the cooling lines of EPS and blow moulds keep clear of thin pins (shank + shoulder + wall), as ejector
  pins and core lines do in plastic moulds. This moves their places also when the inserts are not used; their cost lines do not change.
- A pin on a curved face (the side of a bottle) carries the small bit of curved face round its foot: the moulding face stays the same.
- Root cause of an error found on the way: a drawing (and the crack check, fin reader, mould seats, stage parts) read a round face with
  `Face._geomAdaptor().Cylinder()`, which fails when the cylinder is a trimmed surface; `geometry.cylinder(face)` reads it in every case.

**Progress in %** (`frontend/wait-progress.js`, on every page): every waiting line ("Working…", "Making…", "Calculating…") gets a bar. A
background job shows its own number. Where the server cannot tell, the bar says **about n %**, from the time the same work took before in
this browser, and never 100 % before the work is done. A new tab needs only `class="status"` or `"note"` and such a text; a real number
goes in `data-wait-pct`. The strength check (`fea._Steady`) now moves during one part by the time that part took before.

Tests: `tests/test_separate_inserts.py`, `tests/test_die_buttons.py`, `tests/test_forging_inserts.py`, `tests/test_fin_buttons.py`, `tests/test_cast_inserts.py`, `tests/test_core_with_top_holes.py`, `tests/test_progress_percent.py`.

## Go with risk, then the outputs (30 Dec 2026)

- **Simulation 1 and Simulation 2** have the decision on their own page when they fail: reason + **Go with risk** (it was on the
  Revisions tab only, and still is there too). The FEA keeps its decision per line. A saved decision opens the next steps, in any revision.
- **Files:** a cost file that a failed check held back says *waiting for your decision* and names the check, not "not possible". After the
  decision **Make output pack** makes the next pack (before: "nothing changed"), and with automatic packs it is made by itself.
- **FEA page:** when its lines are decided but another check still blocks the outputs, the page names that check.

Code: `output_pack.blocked_items` / `_decided`, `part_pages.outputs`, `GET /api/parts/{id}/gate`, `decide()` in `part-page.js`.
Tests: `tests/test_outputs_after_decision.py`.

## Next Rev. and run: Simulation 1 and 2 (30 Dec 2026)

- **Simulation 2:** *Next Rev. and run* moves the gate of the mould design and / or adds hot-runner nozzles, edge gates or fill guns. It is the
  real gate: mould 3D, drawings, tool BOM and cost follow (tool design Rev. n+1), then Simulation 2 runs on it as the next Rev.
  A place off the part, or on a cooling line, is refused with the reason and nothing is changed. Vents, overflows, coolers and an added edge
  gate stay in *Fix mould design*. A blow mould has no gate.
- **Simulation 1:** another material grade; the shape is changed with *Fix part 3D* or a new 3D file.
- Nothing changed = no new Rev. The earlier Rev. and its decision are kept. **A new Rev. of Simulation 1 or 2 that fails too needs its own
  decision** (before, the old one was carried over). A Simulation 2 made with another grade is now *Run again*.
- Master data: two BOM elements added (plastic, EXAMPLE prices): *Hot runner nozzle (added gate)*, *Hot runner manifold drops (added gate)*.

Code: `next_rev.py` (`tool_inputs.gate_place`), `mould_features._gating`, `frontend/next-rev.js`. Tests: `tests/test_next_rev.py`.

---

## Image to 3D.Step (31 Dec 2026)

Menu **Image to 3D.Step** (after Import). 3 to 10 photos of a part + length, height, thickness, actual weight and material
(Master data → Materials, with search) → a 3D **STEP**, a **2D CAD (DXF)** with numbered dimensions, a **2D PDF** with numbered
dimensions and ISO 2768-m tolerances, density, volume and the software weight. Works **offline**: plain image code, no AI.

- Photos: plain background of another colour, whole part in the photo. Round parts: one side photo and one top photo.
  Flat or box parts: top view first.
- Clean 3D: a round part is ONE closed profile (smooth outside and inside curves) and ONE revolve; a handle is one round bar
  swept along one arc, its ends inside the wall, nothing of it inside the cup; flat parts are a rectangle or a few lines,
  round holes are circles. No fillets are made.
- Checks shown before the STEP is used: 1 solid, closed and valid, volume, no edge under `image3d_min_edge_mm`, no face under
  `image3d_min_face_mm2`, faces up to `image3d_max_faces`, the saved STEP read back. A 3D that fails a check never goes to Parts.
- Weight: software weight = volume × density; % = (software − actual) ÷ actual × 100; within `image3d_weight_tol_pct` is OK.
  Outside it shows Not OK and opens the size comparison (2D size, your actual size, difference) → Create 3D makes Rev.01,
  Rev.02 ... Every Rev is kept. The software never changes a size, the density or the weight by itself.
- OK → part code (suggested from the part name, e.g. ABC011 after ABC010, editable), part name, project, process → the part
  goes through the normal Import to Parts.
- The four limits are rows of Master data → Parameters (part type `all`), added once if missing, never changed.
- Code: `backend/app/image_to_3d.py`, `frontend/image-to-3d.html/.js`. Tests: `tests/test_image_to_3d.py` (made-up photos only).

### Update 2 Jan 2027: 3D from the photos alone, check the outline, 5 sizes with pictures

- **Only the photos are needed.** Length, height, thickness, weight and material are optional. With no size the 3D is drawn
  100 mm across in the photo's proportions ("scale is not known"); the first real size typed (at the start or in a Rev) sets
  the scale of the whole part. No material: no weight check yet. Thickness not given: 3 % of the size (1 to 4 mm).
- **New outline method.** The part is found by its edges (watershed from the middle of the photo, the table light modelled as a
  smooth surface), so a white part on a grey table, light spots and shadows are read right; coloured bands of the part are kept,
  holes through the part stay holes. The old colour method is used when the edges are too weak.
- **Check the outline.** Each photo is shown with what was read; choose which photo is the side (round) or top (flat) view, or
  click the side outline yourself (one side foot to rim, one click on the other side, 3 clicks on a handle).
- **Clear messages.** "The inside closes up" now names the photo and says the wall is fine when the outline is the cause; the
  first 3D is then made solid instead of stopping.
- **Size comparison: always 5 sizes.** Round: D1 rim diameter, D2 foot diameter, D3 height, D4 wall, W weight. Flat: length,
  width, height, wall, weight. Each row shows the size marked on your photo and on the 3D, and the 2D size; fill as many as
  you know, the next Rev is still made. A wall typed on a solid part makes it hollow. Material can be chosen there too.
- **Shape check (2 Jan 2027).** When the photos look round but Shape is set to Flat / box (or the other way), a dark grey
  note says so: a flat part is the top view pushed straight up, so a cup comes out as a straight tube. Under Check the
  outline, choose the shape and press *Make it again with this shape* (next Rev, sizes kept). A round top view of a flat part
  is one circle, not many short lines.
- **Smooth 3D, handle joint (2 Jan 2027).** Small waves of the photo outline (a printed band, a light spot) are smoothed out
  of the profile, the foot and stem stay. The handle's lower end joins the wall above the inside floor (it used to leave a
  0.5 mm² face that stopped OK to Parts). View 3D draws a part under 400 mm with a finer mesh and smooth shading, so a
  round part no longer looks banded (large tools keep the fast mesh).
- **Handle and foot as in the photo (2 Jan 2027).** The handle is traced from the side photo: its middle line follows
  the opening it makes with the body (ear, D, ring), its thickness comes from the side photo and its width from the top
  photo. When the photo is too faint to trace the whole handle (a white handle on a grey table), the circle arc is used
  and you can click along the handle (3 to 12 clicks) under Check the outline. The foot's bottom edge, seen a little
  from above, no longer turns the foot into a bulb. A footed cup keeps an even wall down into the foot (the inside floor
  is moved up only when the stem is too narrow for the wall), so the mould of a footed cup gets its 2 slides again.
- **Shapes it makes today:** turned parts (cup, bowl, bottle, shaft; optional handle) as one revolve, and flat or box parts
  (plate, L bracket, odd outline, open box) as one outline pushed up, with round holes, slots and other through holes.
  Tested on made-up photos of 8 shapes. Not yet: parts that are neither (a bent bracket, a housing with ribs or side
  holes, a casting with pockets); a sharp step on a shaft comes out as a short taper; a curved edge of a flat part is a few
  straight lines.

## Done steps in their own colour (2 Jan 2027)

- In the step list on the left of the part page a step that is **done** (Pass, or Risk accepted: you went with the risk on its
  not-OK points) is light green with a green tick, so you see at a glance which steps are done.
- **Watch** (points to look at, no decision taken) has an amber bar and is not counted as done; **Fail** is dark grey with white
  text (no red); a step not run, out of date or without a result stays plain. The open step stays dark navy and keeps its tick.

Tests: `tests/test_done_steps_colour.py` (the list drawn from the steps, without a browser; the browser check runs where Chromium is installed).
