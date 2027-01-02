"""Project database: projects, variants, BOM, parts, revisions, files, history.

This is YOUR project data (not master data), so it lives outside git:
    data/projects.sqlite        default; set DATABASE_URL for another database
                                (e.g. postgresql+psycopg://user:pw@server/dtc; copy tool: projects_copy.py)

SQLAlchemy Core keeps the same code working on SQLite and on PostgreSQL.
"""

from __future__ import annotations

import json
import math
import os
import threading
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from sqlalchemy import (JSON, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, MetaData, String, Table,
                        Text, UniqueConstraint, create_engine, event, nulls_first, nulls_last)
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql import Join, Select, operators, visitors
from sqlalchemy.sql.functions import FunctionElement

ROOT = Path(__file__).resolve().parents[2]
meta = MetaData()


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


projects = Table(
    "projects", meta,
    Column("id", Integer, primary_key=True),
    Column("code", String(40), nullable=False, unique=True),
    Column("name", String(200), nullable=False),
    Column("customer", String(200), default=""),
    Column("description", Text, default=""),
    Column("capex_budget_inr", Float),
    Column("sop_date", String(10), default=""),        # start of production, YYYY-MM-DD: the CAPEX timeline hangs on it
    Column("limited", Boolean, default=False),         # R6-4a: only admin, head, the owner and the picked people see it
    Column("owner_login", String(80), default=""),     # R6-4a: login ID of who made it (created_by holds the display name)
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Column("updated_at", DateTime, default=now, onupdate=now),
)

variants = Table(
    "variants", meta,
    Column("id", Integer, primary_key=True),
    Column("project_id", ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    Column("code", String(40), nullable=False),
    Column("name", String(200), nullable=False),
    Column("target_bom_cost_inr", Float),
    Column("annual_volume", Integer),
    Column("notes", Text, default=""),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("project_id", "code"),
)

files = Table(
    "files", meta,
    Column("id", Integer, primary_key=True),
    Column("sha256", String(64), nullable=False, unique=True),
    Column("original_name", String(300), nullable=False),
    Column("stored_path", String(500), nullable=False),  # relative to the storage folder
    Column("size_bytes", Integer, nullable=False),
    Column("kind", String(30), nullable=False),          # step, thumbnail, drawing, ...
    Column("created_at", DateTime, default=now),
)

parts = Table(
    "parts", meta,
    Column("id", Integer, primary_key=True),
    Column("part_code", String(80), nullable=False, unique=True),
    Column("name", String(300), nullable=False),
    Column("project_id", ForeignKey("projects.id"), nullable=False),
    Column("material", String(200), default=""),
    Column("process", String(60), default=""),
    Column("sourcing", String(40), default=""),
    Column("status", String(60), default=""),
    Column("annual_volume", Integer),
    Column("programme_life_years", Float),
    Column("tool_life_shots", Float),                    # stage 50: tool / mould life typed for the part (blank = Parameters)
    Column("shrinkage_pct", Float),                      # typed for the part (blank = the material, then the Design rule: shrinkage.py)
    Column("compare_countries", JSON),                   # stage 50: countries costed next to the producing country
    Column("target_piece_cost_inr", Float),
    Column("is_assembly", Boolean, default=False),
    Column("current_revision_id", Integer),
    Column("notes", Text, default=""),
    # bought-out price (inserts and other BOP parts): value, currency, where it came from, month
    Column("unit_price", Float),
    Column("price_currency", String(10), default=""),
    Column("price_source", String(200), default=""),
    Column("price_month", String(7), default=""),
    Column("price_is_example", Boolean, default=False),
    # simple shape + dimensions for a part without a 3D file, e.g. {"shape": "bush", "od_mm": 6, ...}
    Column("dimensions", JSON),
    # RM cost: producing country and costing month (blank = default country / current month), your typed inputs
    Column("country", String(10), default=""),
    Column("costing_month", String(7), default=""),
    Column("rm_inputs", JSON),
    # latest RM cost version (kept here too for fast search, filters and dashboards)
    Column("rm_cost_id", Integer),
    Column("rm_cost_inr", Float),
    # tool cost (stage 4): tool country (blank = producing country), typed tool features, latest version
    Column("tool_country", String(10), default=""),
    Column("tool_inputs", JSON),
    Column("tool_cost_id", Integer),
    Column("tool_cost_inr", Float),      # per tool
    Column("tool_capex_inr", Float),     # per tool × tools over the programme
    # part (piece) cost (stage 8): typed inputs (cycle, cavities, secondary ops %), latest version
    Column("piece_inputs", JSON),
    # sheet-metal tools (stage 9): die type, edited operation sequence, draw depth / bend radius typed over the model
    Column("sheet_inputs", JSON),
    Column("fin_inputs", JSON),          # stage 60: fin part inputs typed over the fin STEP / proposal (pack length, FPI, rows, press ...)
    Column("piece_cost_inr", Float),
    # your changes of traced values for this part (traceability panel): {"rm" | "tool" | "piece": {node id: {...}}}
    Column("trace_overrides", JSON),
    Column("machine", JSON),             # production machine typed before the tool design (stage 33): {spec, skipped}
    Column("cavity_check", JSON),
    Column("mould_typed", JSON),         # Mould systems values typed over the formulas (stage 46): {name: value}        # cavities asked before the mould design (stage 46): {asked, typed, recommended, by, at}
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Column("updated_at", DateTime, default=now, onupdate=now),
    Index("ix_parts_project", "project_id"),
    Index("ix_parts_status", "status"),
    Index("ix_parts_process", "process"),
    Index("ix_parts_name", "name"),
)

revisions = Table(
    "revisions", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("rev", String(20), nullable=False),
    Column("file_id", ForeignKey("files.id")),
    Column("thumbnail_file_id", ForeignKey("files.id")),
    Column("change_note", Text, default=""),
    Column("geometry", JSON),        # volume, area, bbox, projected areas, solids (from the CAD file)
    Column("source", String(200), default=""),  # e.g. "assembly demo.step / bracket_L", "Excel row 4"
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("part_id", "rev"),
)

bom_lines = Table(
    "bom_lines", meta,
    Column("id", Integer, primary_key=True),
    Column("variant_id", ForeignKey("variants.id", ondelete="CASCADE"), nullable=False),
    Column("parent_part_id", ForeignKey("parts.id")),  # NULL = top level of the variant
    Column("child_part_id", ForeignKey("parts.id"), nullable=False),
    Column("quantity", Float, nullable=False),
    Column("position", Integer, default=0),
    UniqueConstraint("variant_id", "parent_part_id", "child_part_id"),
)

# Moulded-in inserts: the insert is a part of its own (usually bought-out), moulded into the body part.
part_inserts = Table(
    "part_inserts", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),         # the moulded / cast body
    Column("insert_part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),  # the insert
    Column("quantity", Float, nullable=False),
    Column("detected", Boolean, default=False),   # found in the 3D assembly (and confirmed) rather than typed in
    Column("notes", Text, default=""),
    Column("places", JSON),                       # stage 80 R6: [[xmin, ymin, zmin, xmax, ymax, zmax], ...] in the body's 3D (import)
    Column("created_at", DateTime, default=now),
    UniqueConstraint("part_id", "insert_part_id"),
)

# RM cost versions: never overwritten. Each keeps its full trace and the rate versions it used.
rm_costs = Table(
    "rm_costs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("version", Integer, nullable=False),
    Column("revision_id", ForeignKey("revisions.id")),
    Column("rev", String(20), default=""),
    Column("family", String(30), nullable=False),      # plastic, die_casting, foundry, sheet_metal
    Column("process", String(60), default=""),
    Column("material", String(200), default=""),
    Column("country", String(10), nullable=False),
    Column("currency", String(10), nullable=False),
    Column("as_of", String(7), nullable=False),        # costing month
    Column("inputs", JSON),                            # your typed inputs used
    Column("key", JSON),                               # what the result depends on, to skip identical recalculations
    Column("net_weight_g", Float),
    Column("gross_weight_g", Float),
    Column("net_rm_cost", Float),                      # in the country's currency
    Column("net_rm_cost_inr", Float),
    Column("rates_used", JSON),                        # [{id, category, item, country, month, value}]
    Column("trace", JSON),
    Column("reason", String(300), default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("part_id", "version"),
    Index("ix_rm_costs_part", "part_id"),
)

# Tool cost versions (stage 4): never overwritten, like the RM cost versions.
tool_costs = Table(
    "tool_costs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("version", Integer, nullable=False),
    Column("revision_id", ForeignKey("revisions.id")),
    Column("rev", String(20), default=""),
    Column("part_type", String(30), nullable=False),   # plastic, die_casting
    Column("country", String(10), nullable=False),     # tool country
    Column("currency", String(10), nullable=False),
    Column("as_of", String(7), nullable=False),        # costing month
    Column("inputs", JSON),                            # tool features used (cavities, slides, ...)
    Column("key", JSON),                               # what the result depends on, to skip identical recalculations
    Column("cavities", Integer),
    Column("tools_count", Integer),
    Column("tool_cost", Float),                        # per tool, in the tool country's currency
    Column("tool_cost_inr", Float),
    Column("tool_capex_inr", Float),
    Column("rates_used", JSON),
    Column("example", JSON),                           # EXAMPLE rates and master-data rows used
    Column("trace", JSON),
    Column("reason", String(300), default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("part_id", "version"),
    Index("ix_tool_costs_part", "part_id"),
)

# Family tools (stage 68): one mould / die for 2-4 parts; members = [{part_id, cavities, share_pct, use_family}]
tool_families = Table(
    "tool_families", meta,
    Column("id", Integer, primary_key=True),
    Column("code", String(80), nullable=False, unique=True),
    Column("name", String(300), default=""),
    Column("part_type", String(30), nullable=False),
    Column("mode", String(30), nullable=False),        # same_shot, swap_inserts
    Column("country", String(10), default=""),         # tool country (blank = the parts' tool country)
    Column("members", JSON),
    Column("common", JSON),                            # your ticks: {line key: true = common, false = per part}
    Column("bom", JSON),                               # your changes of the family base / die set lines
    Column("notes", Text, default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Column("updated_at", DateTime, default=now, onupdate=now),
)

family_costs = Table(
    "family_costs", meta,
    Column("id", Integer, primary_key=True),
    Column("family_id", ForeignKey("tool_families.id", ondelete="CASCADE"), nullable=False),
    Column("version", Integer, nullable=False),
    Column("country", String(10), nullable=False),
    Column("currency", String(10), nullable=False),
    Column("as_of", String(7), nullable=False),
    Column("key", JSON),
    Column("tool_cost", Float),
    Column("tool_cost_inr", Float),
    Column("tool_capex_inr", Float),
    Column("shares", JSON),                            # per part: pct, cost_inr, capex_inr, own tool
    Column("example", JSON),
    Column("trace", JSON),
    Column("reason", String(300), default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("family_id", "version"),
    Index("ix_family_costs_family", "family_id"),
)

piece_costs = Table(
    "piece_costs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("version", Integer, nullable=False),
    Column("revision_id", ForeignKey("revisions.id")),
    Column("rev", String(20), default=""),
    Column("country", String(10), nullable=False),
    Column("currency", String(10), nullable=False),
    Column("as_of", String(7), nullable=False),
    Column("key", JSON),                               # RM / tool versions, typed inputs and rates it depends on
    Column("piece_cost", Float),
    Column("piece_cost_inr", Float),
    Column("rates_used", JSON),
    Column("trace", JSON),
    Column("reason", String(300), default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("part_id", "version"),
    Index("ix_piece_costs_part", "part_id"),
)

capex_items = Table(
    "capex_items", meta,
    Column("id", Integer, primary_key=True),
    Column("project_id", ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    Column("kind", String(20), nullable=False),        # tool, machine, other
    Column("description", String(300), nullable=False),
    Column("part_id", Integer),
    Column("supplier", String(200), default=""),
    Column("supplier_id", Integer),                    # from the supplier master (the name is kept in `supplier` too)
    Column("country", String(10), default=""),
    Column("amount_inr", Float, nullable=False),
    Column("need_by", String(10), default=""),         # blank = the project's SOP date
    Column("payments", JSON),                          # {milestone name: paid date}
    Column("source_key", String(80), default=""),      # set for lines built from costed tools / machines
    Column("notes", Text, default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Index("ix_capex_project", "project_id"),
)

bom_extracts = Table(
    "bom_extracts", meta,
    Column("id", Integer, primary_key=True),
    Column("project_id", ForeignKey("projects.id", ondelete="SET NULL")),
    Column("name", String(200), nullable=False),
    Column("kind", String(20), nullable=False),        # harness, pcb
    Column("format", String(60), default=""),
    Column("file_id", ForeignKey("files.id")),
    Column("board", JSON),                             # PCB: typed layers / size / thickness
    Column("status", String(20), default="draft"),     # draft, reviewed
    Column("reviewed_by", String(100), default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
)

# Heat-exchanger fin dies (roadmap stage 57): the fin spec typed on the Fin dies page and the last cost summary
fin_dies = Table(
    "fin_dies", meta,
    Column("id", Integer, primary_key=True),
    Column("project_id", ForeignKey("projects.id", ondelete="SET NULL")),
    Column("name", String(200), nullable=False),
    Column("spec", JSON, nullable=False),               # fin_die.SPEC keys + pattern, material, country, press
    Column("result", JSON),                             # last cost summary: die / pack / per fin / per kg in INR, press, month
    Column("part_file", JSON),                          # stage 58: the uploaded part file {file_id, name}
    Column("moved_part_id", Integer),                    # stage 60: the fin part this fin die was moved to (the Fin dies page is gone)
    Column("read", JSON),                               # stage 58: what the software read from it (before you confirmed)
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Column("updated_at", DateTime, default=now, onupdate=now),
)

# FEA of a fin die (roadmap stage 59): one row per plate run (with its picture) and one for the punch buckling, append only
fin_fea_runs = Table(
    "fin_fea_runs", meta,
    Column("id", Integer, primary_key=True),
    Column("fin_die_id", ForeignKey("fin_dies.id", ondelete="CASCADE"), nullable=False),
    Column("spec_hash", String(20), nullable=False),     # the fin spec the run was made for (a changed spec = out of date)
    Column("item", String(40), nullable=False),          # drawing number, or PUNCHES
    Column("name", String(200), default=""),
    Column("kind", String(20), default="plate"),         # plate | punches
    Column("result", JSON),
    Column("png", LargeBinary),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_fin_fea_runs_die", "fin_die_id"),
)

# FEA of a fin part's die (roadmap stage 60): as fin_fea_runs, per part of the register
fin_fea_part_runs = Table(
    "fin_fea_part_runs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("spec_hash", String(20), nullable=False),
    Column("item", String(40), nullable=False),
    Column("name", String(200), default=""),
    Column("kind", String(20), default="plate"),
    Column("result", JSON),
    Column("png", LargeBinary),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_fin_fea_part_runs_part", "part_id"),
)

bom_extract_lines = Table(
    "bom_extract_lines", meta,
    Column("id", Integer, primary_key=True),
    Column("extract_id", ForeignKey("bom_extracts.id", ondelete="CASCADE"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("data", JSON, nullable=False),              # category, ref, part_number, ..., confidence, flags, source, edited
    Index("ix_bom_extract_lines", "extract_id", "position"),
)

# Supplier master: code from Register settings → supplier_code_pattern, status, capability, rating.
suppliers = Table(
    "suppliers", meta,
    Column("id", Integer, primary_key=True),
    Column("code", String(40), nullable=False, unique=True),
    Column("name", String(200), nullable=False),
    Column("country", String(10), default=""),
    Column("city", String(100), default=""),
    Column("address", Text, default=""),
    Column("commodities", String(300), default=""),    # e.g. plastic moulding, sheet metal, tooling
    Column("contact_person", String(200), default=""),
    Column("email", String(200), default=""),
    Column("phone", String(60), default=""),
    Column("tax_id", String(60), default=""),          # GST / VAT number
    Column("payment_terms", String(100), default=""),
    Column("currency", String(10), default=""),
    Column("status", String(30), default=""),          # Register settings → supplier_statuses
    Column("certifications", String(200), default=""),  # IATF 16949, ISO 9001, ISO 14001, ...
    Column("quality_score", Float),                    # 0-100
    Column("delivery_score", Float),                   # 0-100
    Column("cost_score", Float),                       # 0-100
    Column("capacity", String(200), default=""),
    Column("audit_date", String(10), default=""),
    Column("notes", Text, default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Column("updated_at", DateTime, default=now, onupdate=now),
)

# Suppliers of a part (main / alternate) with their quoted piece and tool price, compared with our should-cost.
part_suppliers = Table(
    "part_suppliers", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("supplier_id", ForeignKey("suppliers.id"), nullable=False),
    Column("role", String(20), default="main"),        # main, alternate
    Column("piece_price", Float),                      # quoted, in `currency`
    Column("tool_price", Float),
    Column("currency", String(10), default="INR"),
    Column("quote_ref", String(100), default=""),
    Column("quote_date", String(10), default=""),
    Column("notes", Text, default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("part_id", "supplier_id"),
)

# What you chose on tool BOM lines (grade, make, standard part): the next new parts of the same type are suggested the same.
bom_learning = Table(
    "bom_learning", meta,
    Column("id", Integer, primary_key=True),
    Column("part_type", String(30), nullable=False),
    Column("element", String(200), nullable=False),
    Column("part_material", String(200), default=""),
    Column("grade", String(100), default=""),
    Column("make", String(200), default=""),
    Column("std_part", String(100), default=""),
    Column("part_id", Integer),
    Column("part_code", String(80), default=""),
    Column("user", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_bom_learning", "part_type", "element"),
)

# Technical data of the tool drawings changed by the designer (roadmap stage 31): one row per tool and item of a part.
tool_drawing_data = Table(
    "tool_drawing_data", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("tool_key", String(80), nullable=False),
    Column("item_no", String(20), nullable=False),
    Column("fields", JSON),
    Column("notes", JSON),
    Column("edited_by", String(100), default=""),
    Column("edited_at", DateTime, default=now),
    UniqueConstraint("part_id", "tool_key", "item_no", name="uq_tool_drawing_data"),
)

tool_drawing_edits = Table(
    "tool_drawing_edits", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("tool_key", String(80), nullable=False),
    Column("item_no", String(20), nullable=False),
    Column("summary", String(500), default=""),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
)

# Toolmaker review of the tool design (roadmap stage 43): append only, the latest row of a tool and checklist item counts.
tool_reviews = Table(
    "tool_reviews", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("tool_key", String(80), nullable=False),
    Column("item", String(300), nullable=False),
    Column("status", String(20), nullable=False),
    Column("comment", String(500), default=""),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_tool_reviews_part", "part_id"),
)

# Design skills (roadmap stage 44): every drawing-data correction (append only) and the on / off switches of learned values.
design_skill_events = Table(
    "design_skill_events", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("part_type", String(40), nullable=False),
    Column("component", String(200), nullable=False),
    Column("field", String(40), nullable=False),
    Column("value", String(200), nullable=False),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_design_skill_events", "part_type", "component", "field"),
)

design_skill_status = Table(
    "design_skill_status", meta,
    Column("id", Integer, primary_key=True),
    Column("part_type", String(40), nullable=False),
    Column("component", String(200), nullable=False),
    Column("field", String(40), nullable=False),
    Column("value", String(200), nullable=False),
    Column("active", Boolean, nullable=False),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
)

# Structural check (FEA) of the load-carrying tool parts (roadmap stage 45): append only, the latest run of a revision counts.
tool_fea_runs = Table(
    "tool_fea_runs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("rev", String(20), nullable=False),
    Column("tool_key", String(80), nullable=False),
    Column("item", String(20), nullable=False),
    Column("name", String(200), default=""),
    Column("result", JSON),
    Column("png", LargeBinary),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_tool_fea_runs_part", "part_id"),
)

# Saved files (roadmap stage 47): every file made for a part (drawings, tool design, release pack, cost sheets, simulation
# reports and videos …) is kept with a revision number. The latest revision is handed out again while the data it was made
# from has not changed (state_hash); after a change the next revision is made when asked for, the earlier ones stay.
saved_files = Table(
    "saved_files", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("file_key", String(400), nullable=False),     # the download path after /api/parts/{id}/ with its query
    Column("rev_no", Integer, nullable=False),
    Column("filename", String(300), default=""),
    Column("media_type", String(120), default=""),
    Column("disposition", String(20), default="attachment"),
    Column("file_id", ForeignKey("files.id"), nullable=False),
    Column("size_bytes", Integer, default=0),
    Column("state_hash", String(64), nullable=False),
    Column("state", JSON),                               # hash of each input group, to say what changed
    Column("changed", String(500), default=""),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Index("ix_saved_files_part_key", "part_id", "file_key"),
)

# Simulation runs saved with their reports (roadmap stage 39): flow simulation, analysis video, attached reports of other programs.
sim_runs = Table(
    "sim_runs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("rev", String(20), default=""),
    Column("kind", String(20), nullable=False),        # flow, analysis_video, external
    Column("title", String(200), default=""),
    Column("summary", JSON),                           # results, corrections, settings (no per-face arrays)
    Column("pdf_file_id", ForeignKey("files.id")),
    Column("video_file_id", ForeignKey("files.id")),
    Column("is_example", Boolean, default=False),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Index("ix_sim_runs_part", "part_id"),
)

# Cooling design of an injection mould (cooling_design.py): one row per part, the latest result with its inputs. The design in use
# for the cost is the tool input `cooling` of the part, not this row.
cooling_designs = Table(
    "cooling_designs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("rev", String(20), default=""),
    Column("sig", String(40), default=""),             # what the result was worked out from
    Column("inputs", JSON),
    Column("result", JSON),
    Column("hidden", Boolean, default=False),          # the add-on is switched off for this part
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
)

# Part and moulded part compared (mould_compare.py): one row per part, the latest result.
mould_compares = Table(
    "mould_compares", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("rev", String(20), default=""),
    Column("sig", String(40), default=""),             # state of the tool design the result was made from
    Column("result", JSON),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
)

# Shot of a mould / casting tool (stage 78b): the parts of every cavity with the feed system (sprue, runner, gates, biscuit,
# overflows, risers) of the tool design, measured in 3D. The gross weight of the RM cost uses the feed per part of the latest
# row of the current revision (the tool design writes a row when the shot changed); no row: the feed-system formulas (stage 69).
shot_weights = Table(
    "shot_weights", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("revision_id", Integer, nullable=False),
    Column("tool_key", String(80), default=""),
    Column("cavities", Integer, default=1),
    Column("part_cm3", Float, default=0.0),            # one part
    Column("feed_cm3", Float, default=0.0),            # the whole feed system of one shot (outside the parts)
    Column("shot_cm3", Float, default=0.0),            # parts × cavities + feed
    Column("items", JSON),                             # [{name, cm3}] each feed piece (before the overlaps are taken out)
    Column("method", String(200), default=""),
    Column("created_at", DateTime, default=now),
    Index("ix_shot_weights_part", "part_id"),
)

# Output packs (stage 66): every output of a part in one ZIP, made in the background, one row per revision (Rev.00, Rev.01 …)
output_packs = Table(
    "output_packs", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("rev_no", Integer, nullable=False),
    Column("status", String(20), default="queued"),     # queued, running, done, failed, stopped
    Column("progress", Float, default=0.0),
    Column("step", String(300), default=""),
    Column("items", JSON),                              # [{group, kind, path, label, status, file_id | files, reason …}]
    Column("zip_file_id", ForeignKey("files.id")),
    Column("zip_name", String(300), default=""),
    Column("zip_size", Integer, default=0),
    Column("zip_stage", String(10), default=""),        # quick = the files only (simulation / FEA still running), full
    Column("state", JSON),
    Column("state_hash", String(64), default=""),
    Column("auto_hash", String(64), default=""),
    Column("end_hash", String(64), default=""),
    Column("changed", String(500), default=""),
    Column("design_stage", String(60), default=""),
    Column("part_type", String(30), default=""),
    Column("auto", Boolean, default=False),
    Column("priority", Integer, default=0),             # stage 77j: > 0 = moved to the front of the line (newest press first)
    Column("error", String(500), default=""),
    Column("steps", JSON),                              # stage 78b: set revision = the step revisions this pack was made from
    Column("gate", JSON),                               # stage 78b: risks accepted / checks not run when it was made (warnings)
    Column("user_id", Integer),
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Column("started_at", DateTime),
    Column("finished_at", DateTime),
    Index("ix_output_packs_part", "part_id"),
)
# Design loop in revisions (stage 78b, part A): one row per revision of a step of the part's flow (Design analysis … Output),
# kept for ever, with the revisions of the earlier steps it was made from, what changed and why, its numbers, who and when.
step_revisions = Table(
    "step_revisions", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("step", String(30), nullable=False),
    Column("rev", Integer, nullable=False),
    Column("part_rev", String(20), default=""),
    Column("result", String(20), nullable=False),      # Pass, Watch, Fail
    Column("sig", String(64), default=""),             # the step's own inputs: a new revision only when they (or its result) change
    Column("made_from", JSON),                         # {earlier step: its revision}
    Column("change", String(500), default=""),
    Column("detail", Text, default=""),
    Column("numbers", JSON),
    Column("source", JSON),                            # run / cost version / pack ids
    Column("created_by", String(100), default=""),
    Column("created_at", DateTime, default=now),
    Column("confirmed_at", DateTime, default=now),
    UniqueConstraint("part_id", "step", "rev"),
    Index("ix_step_revisions_part", "part_id"),
)

# What a step showed when its revision was made (step_view.py, 25 Dec 2026): its tables, and for the tool design the design itself
# (file_id). Kept for ever: an earlier revision is opened read only.
step_snapshots = Table(
    "step_snapshots", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("step", String(30), nullable=False),
    Column("rev", Integer, nullable=False),
    Column("data", JSON),
    Column("file_id", ForeignKey("files.id")),
    Column("created_at", DateTime, default=now),
    UniqueConstraint("part_id", "step", "rev"),
)

# Go with risk (stage 78b, owner's decision): a failed check accepted with a reason by a logged-in user; never deleted. Closed by
# itself when a later revision of that check is not Fail.
risk_acceptances = Table(
    "risk_acceptances", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("step", String(30), nullable=False),
    Column("step_rev_id", Integer),
    Column("step_rev", Integer),
    Column("part_rev", String(20), default=""),
    Column("reason", Text, default=""),
    Column("detail", Text, default=""),
    Column("numbers", JSON),
    Column("accepted_by", String(100), default=""),
    Column("accepted_at", DateTime, default=now),
    Column("closed_at", DateTime),
    Column("closed_note", String(300), default=""),
    Index("ix_risk_acceptances_part", "part_id"),
)

# Decision table of a step (owner, 2 Jan 2027, rule 2): Design analysis, Simulation 1, Tool design, Simulation 2 and FEA end with a
# table of the points found, one dropdown per point (OK / Go with risk / Part 3D change / Mould design change / Tool design correction),
# an optional reason, and Apply. A row belongs to one step revision; only added, never changed; the newest row of a revision counts.
# rows: [{key, text, level, choice, reason}]; closed: every point is OK or Go with risk (the step is done).
step_decisions = Table(
    "step_decisions", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("step", String(30), nullable=False),
    Column("step_rev_id", Integer),
    Column("step_rev", Integer),
    Column("rows", JSON),
    Column("closed", Boolean, default=False),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_step_decisions_part", "part_id"),
)

# Decision per line of the FEA table (owner, 25 Dec 2026: "out of 12 lines, 10 go with risk, 2 need correction"): added only, never
# changed; the newest row of a run counts. decision: correct | risk | "" (taken back). A line not calculated again keeps its run,
# and so its decision.
fea_decisions = Table(
    "fea_decisions", meta,
    Column("id", Integer, primary_key=True),
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), nullable=False),
    Column("run_id", Integer, nullable=False),
    Column("tool_key", String(80), default=""),
    Column("item", String(20), default=""),
    Column("name", String(200), default=""),
    Column("design_rev", Integer),
    Column("decision", String(20), default=""),
    Column("reason", Text, default=""),
    Column("by", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_fea_decisions_part", "part_id"),
)

output_pack_auto = Table(
    "output_pack_auto", meta,
    Column("part_id", ForeignKey("parts.id", ondelete="CASCADE"), primary_key=True),
    Column("enabled", Boolean, default=True),
)

# Admin: the lowest role allowed for each action (rows missing = the default in auth.PERMISSIONS).
role_permissions = Table(
    "role_permissions", meta,
    Column("action", String(40), primary_key=True),
    Column("min_role", String(20), nullable=False),
    Column("updated_by", String(100), default=""),
    Column("updated_at", DateTime, default=now, onupdate=now),
)

user_permission_overrides = Table(
    "user_permission_overrides", meta,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("action", String(40), primary_key=True),
    Column("effect", String(10), nullable=False),
    Column("updated_by", String(100), default=""),
    Column("updated_at", DateTime, default=now, onupdate=now),
)

# R6-4a: the people picked for a limited project, each with View (see only) or Edit (their role decides what they change).
project_members = Table(
    "project_members", meta,
    Column("project_id", ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("level", String(10), nullable=False, default="view"),       # view, edit
    Column("added_by", String(100), default=""),
    Column("added_at", DateTime, default=now),
)

users = Table(
    "users", meta,
    Column("id", Integer, primary_key=True),
    Column("username", String(80), nullable=False, unique=True),
    Column("name", String(200), default=""),
    Column("password_hash", String(300), nullable=False),
    Column("password_view", String(500)),              # encrypted copy, shown only to an admin (key: auth.key_file())
    Column("role", String(20), nullable=False),        # viewer, engineer, approver, head, admin
    Column("active", Boolean, default=True),
    Column("groups", JSON),                            # tool groups the user sees (scope.py); empty = all
    Column("created_at", DateTime, default=now),
    Column("last_login", DateTime),
)

sessions = Table(
    "sessions", meta,
    Column("token_hash", String(64), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("expires_at", DateTime, nullable=False),
    Column("created_at", DateTime, default=now),
)

# App settings that belong to this installation and never go to GitHub (e.g. the AI assistant's API key, stage 36).
app_settings = Table(
    "app_settings", meta,
    Column("key", String(60), primary_key=True),
    Column("value", Text, default=""),
    Column("updated_by", String(100), default=""),
    Column("updated_at", DateTime, default=now, onupdate=now),
)

history = Table(
    "history", meta,
    Column("id", Integer, primary_key=True),
    Column("entity", String(30), nullable=False),     # project, variant, part, revision, bom
    Column("entity_id", Integer, nullable=False),
    Column("action", String(40), nullable=False),     # created, updated, revision_added, ...
    Column("detail", JSON),                           # e.g. {"field": {"old": .., "new": ..}}
    Column("user", String(100), default=""),
    Column("at", DateTime, default=now),
    Index("ix_history_entity", "entity", "entity_id"),
)


def database_url() -> str:
    return os.environ.get("DATABASE_URL") or f"sqlite:///{ROOT / 'data' / 'projects.sqlite'}"


def where() -> str:
    """Where the projects are, for the screens (no password)."""
    url = database_url()
    if url.startswith("sqlite"):
        return "SQLite file " + url.removeprefix("sqlite:///")
    from sqlalchemy.engine import make_url
    u = make_url(url)
    return f"PostgreSQL {u.username or ''}@{u.host or ''}:{u.port or 5432}/{u.database or ''}"


def is_pg() -> bool:
    return database_url().startswith("postgres")


# ---------- the same behaviour on PostgreSQL as on the file ----------
# The app was written on the SQLite file; PostgreSQL differs in ways that show no error, only another result:
#   text length   SQLite never enforced String(40); PostgreSQL refuses longer text           -> TEXT without a limit
#   whole numbers the file takes any size, INTEGER ends at 2,147,483,647 (output_packs.priority
#                 is a time in milliseconds: "Make this pack next" failed)                   -> BIGINT
#   sorting       "a" / "B" / "É" by the server's language, differently on every PC          -> COLLATE "C", as SQLite
#   times         now() (UTC) was stored in the server's own time zone: 5:30 h off in India  -> every connection is UTC
#   row order     without ORDER BY the file gives the order the rows were made; PostgreSQL
#                 moves a changed row to the end                                             -> ordered by the key
#   empty values  the smallest on the file, the largest on PostgreSQL                       -> as on the file
#   NaN in JSON   PostgreSQL refuses it                                                      -> null

@compiles(String, "postgresql")
@compiles(Text, "postgresql")
def _pg_text(type_, compiler, **kw):
    return 'TEXT COLLATE "C"' if kw.get("type_expression") is not None else "TEXT"


@compiles(Integer, "postgresql")
def _pg_integer(type_, compiler, **kw):
    return "BIGINT"


def no_nan(v):
    """v with every NaN / infinity replaced by None (JSON has no such numbers)."""
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {k: no_nan(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [no_nan(x) for x in v]
    return v


def _json_text(v) -> str:
    try:
        return json.dumps(v, allow_nan=False)
    except ValueError:
        return json.dumps(no_nan(v))


def _row_order(conn, clause, multiparams, params, execution_options):
    """Rows in the order the file gives them: empty values are the smallest, and rows that are otherwise equal (or a list
    without its own order) come in the order they were made (by key)."""
    if not isinstance(clause, Select):
        return clause, multiparams, params
    order = [_nulls(c) for c in clause._order_by_clauses]
    if not clause._group_by_clauses and not clause._distinct and not any(
            isinstance(e, FunctionElement) for c in clause.selected_columns for e in visitors.iterate(c)):
        order += [c for f in clause.get_final_froms() for t in _tables_of(f) for c in t.primary_key]
    if order:
        clause = clause.order_by(None).order_by(*order)
    return clause, multiparams, params


def _nulls(c):
    how = getattr(c, "modifier", None)
    if how in (operators.nulls_first_op, operators.nulls_last_op):
        return c
    return nulls_last(c) if how is operators.desc_op else nulls_first(c)


def _tables_of(f) -> list:
    if isinstance(f, Join):
        return _tables_of(f.left) + _tables_of(f.right)
    return [f] if isinstance(f, Table) else []


def _pg_session(dbapi_con, _):
    was, dbapi_con.autocommit = dbapi_con.autocommit, True
    dbapi_con.execute("SET TIME ZONE 'UTC'")
    dbapi_con.autocommit = was


def make_engine(url: str) -> Engine:
    """A new engine on the database, with every table and column this version needs."""
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    if url.startswith("sqlite"):
        engine = create_engine(url, future=True)

        @event.listens_for(engine, "connect")
        def _fk(dbapi_con, _):
            dbapi_con.execute("PRAGMA foreign_keys = ON")
    else:
        # pre_ping: after a restart of the PostgreSQL service the app connects again by itself
        engine = create_engine(url, future=True, json_serializer=_json_text, pool_pre_ping=True)
        event.listen(engine, "connect", _pg_session)
        event.listen(engine, "before_execute", _row_order, retval=True)
    meta.create_all(engine)
    _add_new_columns(engine)
    return engine


@lru_cache(maxsize=4)
def _engine(url: str) -> Engine:
    return make_engine(url)


def _add_new_columns(engine: Engine) -> None:
    """Columns added in a newer version of the app are added to an existing database (data kept)."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in meta.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for c in table.columns:
                if c.name not in have:
                    kind = engine.dialect.type_compiler_instance.process(c.type, type_expression=c)
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {c.name} {kind}'))


_ENGINE_LOCK = threading.Lock()


def engine() -> Engine:
    # one thread at a time sets a new database up (create_all): two threads opening a new database together (a request
    # and the output-pack watcher) both created the tables and the second failed with "table ... already exists"
    with _ENGINE_LOCK:
        return _engine(database_url())
