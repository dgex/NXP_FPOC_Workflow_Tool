#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""inputs_tables.py - BOM, netlist and schematic-PDF inputs of the user (Phase 1).

A BOM and a netlist give exact facts: which part is populated and which pins a net joins.
A schematic PDF only gives loose text (designators, net labels, part numbers) without the
connection between a pin and a net, so it is kept as leads and always marked unreliable.

Usage (normally reached as `fpoc.py inputs tables ...` and `fpoc.py inputs unverified`):
  inputs_tables.py [--out DIR] build [PATH ...] [--netlist F ...] [--bom F ...] [--pdf F ...]
                                     [--role R]
  inputs_tables.py [--out DIR] status
  inputs_tables.py [--out DIR] net NAME [--table REF]       nodes (REF.PIN) of a net
  inputs_tables.py [--out DIR] part REFDES [--table REF]    BOM entry and the nets of a part
  inputs_tables.py [--out DIR] pin REFDES.PIN [--table REF] the net of one pin
  inputs_tables.py [--out DIR] search TEXT                  nets, parts and PDF leads
  inputs_tables.py [--out DIR] unverified [--check]         the list for the plan gate

Netlist formats: KiCad .net, a generic CSV (columns net, refdes, pin), Telesis or Protel text
(Altium, OrCAD) and IPC-D-356. BOM: CSV or XLSX (XLSX needs openpyxl). A file that is none of
these is reported as "not parsed"; it is never skipped silently. Convert it to the CSV form.

Storage (derived data, local only):
  <out>/inputs_index/tables/index.json      the parsed files
  <out>/inputs_index/tables/<id>.json       nets / parts / PDF leads of one file
The id is the first 16 hex digits of the sha256 of the file. Every table carries a
`reliability`: netlist, bom or pdf_unreliable.

Facts in net_pin_map.json and hardware_inventory.json carry `reliability` too. A fact that
rests only on a PDF (pdf_unreliable) or on a document that could not be indexed (unindexed)
goes to <out>/unverified_facts.md; the user confirms that list once at the plan gate.

Output is KEY=VALUE lines. Exit codes: 0 done, 1 a file could not be parsed or a check
failed, 2 usage or input problem, 3 a library is missing (install hint printed).
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inputs_index as ii  # noqa: E402

SCHEMA_VERSION = "1.0"
TABLE_DIR = "tables"
INDEX_FILE = "index.json"
UNVERIFIED_FILE = "unverified_facts.md"
FACT_FILES = ("analysis/net_pin_map.json", "analysis/hardware_inventory.json")

RELIABILITY_VALUES = ("netlist", "bom", "structured", "chip_docs", "document", "declared",
                      "pdf_unreliable", "unindexed")
UNVERIFIED_VALUES = ("pdf_unreliable", "unindexed")
NETLIST_EXT = (".net", ".netlist", ".ipc", ".d356", ".ipc356", ".asc", ".tel")
CSV_EXT = (".csv", ".tsv")
XLSX_EXT = (".xlsx",)
HEAD_BYTES = 200000
HEADER_SCAN_ROWS = 40
RANGE_CAP = 500
LEAD_CAP = 3000
LEAD_PAGES = 10
WARN_CAP = 20
SHOWN_CAP = 25
NO_TABLE_MESSAGE = ("No BOM or netlist found. Export both from your CAD tool for reliable "
                    "results. Continuing with the PDF, marked unreliable.")

EXIT_OK, EXIT_FAIL, EXIT_USAGE, EXIT_LIB = 0, 1, 2, 3

say = ii.say


class TableError(Exception):
    """A file that cannot be parsed (reported, never skipped silently)."""


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def tables_root(out):
    return os.path.join(ii.index_root(out), TABLE_DIR)


def load_tables(out):
    data = ii.read_json(os.path.join(tables_root(out), INDEX_FILE))
    if isinstance(data, dict) and isinstance(data.get("tables"), list):
        return data
    return None


def save_tables(out, idx):
    os.makedirs(tables_root(out), exist_ok=True)
    idx["schema_version"] = SCHEMA_VERSION
    idx["updated"] = ii.now()
    ii.write_json(os.path.join(tables_root(out), INDEX_FILE), idx)


def read_text_file(path, limit=None):
    with open(path, "rb") as f:
        data = f.read(limit) if limit else f.read()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace")


def norm_h(cell):
    return re.sub(r"[^a-z0-9]", "", str(cell or "").lower())


def pick(cols, names):
    for i, c in enumerate(cols):
        if c in names:
            return i
    return None


def split_node(token):
    """('U1', '5') for U1-5 or U1.5 (the last separator splits); None when there is none."""
    t = token.strip().strip("\"'")
    for sep in ("-", "."):
        if sep in t:
            ref, pin = t.rsplit(sep, 1)
            if ref and pin:
                return ref.strip(), pin.strip()
    return None


def add_node(nets, net, ref, pin):
    nodes = nets.setdefault(net, [])
    node = "%s.%s" % (ref, pin)
    if node not in nodes:
        nodes.append(node)


# ----------------------------------------------------------------------------
# netlist parsers: each returns {"nets": {name: ["U1.5", ...]}, "parts": {ref: {...}},
# "warnings": [...]}
# ----------------------------------------------------------------------------
SEXPR_TOKEN = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+')


def sexpr_parse(text):
    """The first top-level list of an S-expression as nested Python lists."""
    stack, cur = [], []
    for m in SEXPR_TOKEN.finditer(text):
        tok = m.group(0)
        if tok == "(":
            stack.append(cur)
            cur = []
        elif tok == ")":
            if not stack:
                break
            done, cur = cur, stack.pop()
            cur.append(done)
        elif tok.startswith('"'):
            cur.append(tok[1:-1].replace('\\"', '"').replace("\\\\", "\\"))
        else:
            cur.append(tok)
    return cur[0] if cur and isinstance(cur[0], list) else []


def sx_child(node, key):
    for c in node[1:]:
        if isinstance(c, list) and c and c[0] == key:
            return c
    return None


def sx_val(node, key):
    c = sx_child(node, key)
    return c[1] if c is not None and len(c) > 1 and not isinstance(c[1], list) else ""


def parse_kicad(text):
    root = sexpr_parse(text)
    if not root or root[0] != "export":
        raise TableError("not a KiCad netlist (no (export ...) form)")
    nets, parts, warns = {}, {}, []
    comps = sx_child(root, "components")
    for comp in (comps[1:] if comps else []):
        if isinstance(comp, list) and comp and comp[0] == "comp":
            ref = sx_val(comp, "ref")
            if not ref:
                continue
            lib = sx_child(comp, "libsource")
            parts[ref] = {"value": sx_val(comp, "value"), "footprint": sx_val(comp, "footprint"),
                          "part": sx_val(lib, "part") if lib else ""}
    nets_node = sx_child(root, "nets")
    if nets_node is None:
        raise TableError("the KiCad netlist has no (nets ...) section")
    for net in nets_node[1:]:
        if not (isinstance(net, list) and net and net[0] == "net"):
            continue
        name = sx_val(net, "name")
        if not name:
            warns.append("a net without a name was skipped")
            continue
        for node in net[1:]:
            if isinstance(node, list) and node and node[0] == "node":
                ref, pin = sx_val(node, "ref"), sx_val(node, "pin")
                if ref and pin:
                    add_node(nets, name, ref, pin)
        nets.setdefault(name, [])
    return {"nets": nets, "parts": parts, "warnings": warns}


def csv_rows(text):
    head = text[:4096]
    delim = max((",", ";", "\t"), key=lambda d: head.count(d))
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


NET_COLS = ("net", "netname", "signal", "signalname", "networkname")
REF_COLS = ("refdes", "ref", "reference", "designator", "component", "refdesignator",
            "referencedesignator", "partreference", "partdesignator")
PIN_COLS = ("pin", "pinnumber", "pinno", "pinname", "pad", "padnumber", "pinid")
NODE_COLS = ("node", "nodes", "connection", "pinref")


def csv_netlist_header(rows):
    """(row index, net col, ref col, pin col, node col) of the header row, or None."""
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        cols = [norm_h(c) for c in row]
        net = pick(cols, NET_COLS)
        if net is None:
            continue
        ref, pin, node = pick(cols, REF_COLS), pick(cols, PIN_COLS), pick(cols, NODE_COLS)
        if (ref is not None and pin is not None) or node is not None or pin is not None:
            return i, net, ref, pin, node
    return None


def parse_csv_netlist(text):
    rows = csv_rows(text)
    hdr = csv_netlist_header(rows)
    if hdr is None:
        raise TableError("no header row with a net column and a pin column (need net, refdes, pin)")
    start, c_net, c_ref, c_pin, c_node = hdr
    nets, warns, bad = {}, [], 0
    for row in rows[start + 1:]:
        if not any(str(c).strip() for c in row):
            continue

        def cell(i):
            return row[i].strip() if i is not None and i < len(row) else ""
        net = cell(c_net)
        ref, pin = cell(c_ref), cell(c_pin)
        if not ref or not pin:
            both = split_node(cell(c_node) or cell(c_pin))
            if both:
                ref, pin = both
        if not net or not ref or not pin:
            bad += 1
            continue
        add_node(nets, net, ref, pin)
    if bad:
        warns.append("%d row(s) without net, refdes and pin were skipped" % bad)
    if not nets:
        raise TableError("the CSV netlist has no usable row")
    return {"nets": nets, "parts": {}, "warnings": warns}


def parse_telesis(text):
    nets, parts, warns = {}, {}, []
    section, current = "", None
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line or line.startswith(("#", "%")):
            continue
        if line.startswith("$"):
            section = line.upper()
            current = None
            continue
        if section == "$PACKAGES":
            left, _sep, right = line.partition(";")
            pkg, _s, dev = left.partition("!")
            for ref in right.split():
                parts[ref] = {"footprint": pkg.strip().strip("'\""), "part": dev.strip().strip("'\""),
                              "value": ""}
        elif section == "$NETS":
            if ";" in line:
                name, _sep, rest = line.partition(";")
                current = name.strip().strip("'\"")
                nets.setdefault(current, [])
            else:
                rest = line
            if current is None:
                continue
            for tok in rest.split():
                if "." in tok:
                    ref, pin = tok.rsplit(".", 1)
                    add_node(nets, current, ref, pin)
                else:
                    warns.append("node '%s' of net '%s' has no pin" % (tok, current))
    if not nets:
        raise TableError("no $NETS section with nets")
    return {"nets": nets, "parts": parts, "warnings": warns[:WARN_CAP]}


def parse_protel(text):
    nets, parts, warns = {}, {}, []
    block, kind = [], ""
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if kind == "":
            if line == "[":
                kind, block = "part", []
            elif line == "(":
                kind, block = "net", []
            continue
        if (kind == "part" and line == "]") or (kind == "net" and line == ")"):
            if kind == "part" and block:
                parts[block[0]] = {"footprint": block[1] if len(block) > 1 else "",
                                   "value": block[2] if len(block) > 2 else "", "part": ""}
            elif kind == "net" and block:
                name = block[0]
                nets.setdefault(name, [])
                for tok in block[1:]:
                    both = split_node(tok)
                    if both:
                        add_node(nets, name, both[0], both[1])
                    else:
                        warns.append("node '%s' of net '%s' has no pin" % (tok, name))
            kind = ""
        elif line:
            block.append(line)
    if not nets:
        raise TableError("no net block ( ... ) found")
    return {"nets": nets, "parts": parts, "warnings": warns[:WARN_CAP]}


IPC_REC = re.compile(r"^\s*(\S+?)\s*-\s*([A-Za-z0-9]+)")


def parse_ipc(text):
    nets, warns, bad = {}, [], 0
    for line in text.replace("\r\n", "\n").split("\n"):
        if line[:3] not in ("317", "327", "367"):
            continue
        net = line[3:17].strip()
        m = IPC_REC.match(line[17:])
        if not net or not m:
            bad += 1
            continue
        add_node(nets, net, m.group(1), m.group(2))
    if bad:
        warns.append("%d IPC-D-356 record(s) could not be read" % bad)
    if not nets:
        raise TableError("no IPC-D-356 test record (317, 327 or 367) found")
    return {"nets": nets, "parts": {}, "warnings": warns}


def sniff_netlist(path, head):
    """'kicad', 'telesis', 'ipc356', 'protel', 'csv' or None."""
    ext = os.path.splitext(path)[1].lower()
    if re.match(r"^\s*\(\s*export\b", head):
        return "kicad"
    if "$NETS" in head.upper() or "$PACKAGES" in head.upper():
        return "telesis"
    lines = head.replace("\r\n", "\n").split("\n")
    if any(re.match(r"^(317|327|367)\S", ln) for ln in lines):
        return "ipc356"
    stripped = [ln.strip() for ln in lines]
    if "[" in stripped and "(" in stripped and ("]" in stripped or ")" in stripped):
        return "protel"
    if ext in CSV_EXT or ext in (".net", ".netlist", ".txt", ".asc"):
        if csv_netlist_header(csv_rows(head)) is not None:
            return "csv"
    return None


NETLIST_PARSERS = {"kicad": parse_kicad, "telesis": parse_telesis, "ipc356": parse_ipc,
                   "protel": parse_protel, "csv": parse_csv_netlist}


def parse_netlist(path):
    text = read_text_file(path)
    fmt = sniff_netlist(path, text[:HEAD_BYTES])
    if fmt is None:
        raise TableError("not a netlist format this script reads (KiCad .net, CSV with net, "
                         "refdes and pin, Telesis or Protel text, IPC-D-356); export the "
                         "netlist from the CAD tool as CSV with the columns net, refdes, pin")
    res = NETLIST_PARSERS[fmt](text)
    res["format"] = fmt
    return res


# ----------------------------------------------------------------------------
# BOM
# ----------------------------------------------------------------------------
BOM_REF = REF_COLS + ("references", "refs", "designators", "locations")
BOM_PART = ("mpn", "manufacturerpartnumber", "manufacturerpart", "mfrpartnumber",
            "manufacturerpn", "mfrpn", "partnumber", "partno", "pn", "part", "partname",
            "device", "libref", "libraryref")
BOM_VALUE = ("value", "val", "comment", "designvalue")
BOM_DESC = ("description", "desc")
BOM_FP = ("footprint", "package", "pattern", "case", "packagecase")
BOM_QTY = ("quantity", "qty", "count")
BOM_DNP_NEG = ("dnp", "dni", "donotplace", "donotpopulate", "donotinstall", "nopop",
               "notfitted", "nofit", "dnf")
BOM_DNP_POS = ("populate", "populated", "fit", "fitted", "mount", "assemble", "assembly",
               "place", "placed")
FALSE_WORDS = ("", "0", "no", "n", "false", "-", "none", "na", "n/a")
NOT_FITTED_WORDS = ("no", "n", "0", "false", "dnp", "dni", "nf", "notfitted", "nofit")
DNP_TEXT = re.compile(r"\b(DNP|DNI|DNF|NOT\s+(?:FITTED|POPULATED|PLACED|MOUNTED)|"
                      r"DO\s+NOT\s+(?:POPULATE|PLACE|FIT|INSTALL))\b", re.I)


def bom_header(rows):
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        cols = [norm_h(c) for c in row]
        ref = pick(cols, BOM_REF)
        if ref is None:
            continue
        found = {"ref": ref, "part": pick(cols, BOM_PART), "value": pick(cols, BOM_VALUE),
                 "desc": pick(cols, BOM_DESC), "fp": pick(cols, BOM_FP),
                 "qty": pick(cols, BOM_QTY), "dnp_neg": pick(cols, BOM_DNP_NEG),
                 "dnp_pos": pick(cols, BOM_DNP_POS)}
        if any(found[k] is not None for k in ("part", "value", "desc")):
            return i, found
    return None


RANGE_RE = re.compile(r"^([A-Za-z]+)(\d+)[-~]([A-Za-z]*)(\d+)$")


def expand_refs(text):
    """['R1', 'R2', 'R3'] for 'R1, R2 R3' and 'R1-R3'."""
    text = re.sub(r"\s*([-~])\s*", r"\1", str(text or ""))
    out = []
    for tok in re.split(r"[,;\s]+", text):
        if not tok:
            continue
        m = RANGE_RE.match(tok)
        if m and (not m.group(3) or m.group(3) == m.group(1)):
            lo, hi = int(m.group(2)), int(m.group(4))
            if lo <= hi and hi - lo < RANGE_CAP:
                out.extend("%s%d" % (m.group(1), n) for n in range(lo, hi + 1))
                continue
        out.append(tok)
    return out


def xlsx_rows(path):
    try:
        import openpyxl
    except ImportError:
        raise ImportError("openpyxl")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            rows = [["" if c is None else str(c) for c in r]
                    for r in ws.iter_rows(values_only=True, max_row=200000)]
            if bom_header(rows) is not None:
                return rows
    finally:
        wb.close()
    raise TableError("no sheet has a header row with a designator column and a part, value "
                     "or description column")


def parse_bom(path):
    ext = os.path.splitext(path)[1].lower()
    rows = xlsx_rows(path) if ext in XLSX_EXT else csv_rows(read_text_file(path))
    hdr = bom_header(rows)
    if hdr is None:
        raise TableError("no header row with a designator column and a part, value or "
                         "description column")
    start, c = hdr
    parts, warns, dups = {}, [], 0
    for row in rows[start + 1:]:
        if not any(str(x).strip() for x in row):
            continue

        def cell(key):
            i = c[key]
            return row[i].strip() if i is not None and i < len(row) else ""
        refs = expand_refs(cell("ref"))
        if not refs:
            continue
        reason = ""
        neg, pos = cell("dnp_neg").lower(), cell("dnp_pos").lower()
        if c["dnp_neg"] is not None and neg not in FALSE_WORDS:
            reason = "column marks it do-not-populate"
        elif c["dnp_pos"] is not None and pos in NOT_FITTED_WORDS:
            reason = "column marks it not fitted"
        elif DNP_TEXT.search(" ".join([cell("value"), cell("desc"), cell("part")])):
            reason = "the value or description says do-not-populate"
        for ref in refs:
            if ref in parts:
                dups += 1
                continue
            parts[ref] = {"part": cell("part"), "value": cell("value"),
                          "description": cell("desc"), "footprint": cell("fp"),
                          "populated": not reason, "dnp_reason": reason}
    if dups:
        warns.append("%d designator(s) were listed more than once; the first entry is kept"
                     % dups)
    if not parts:
        raise TableError("the BOM has no usable row")
    return {"parts": parts, "warnings": warns, "format": "xlsx" if ext in XLSX_EXT else "csv",
            "columns": dict((k, v) for k, v in c.items() if v is not None)}


# ----------------------------------------------------------------------------
# classify a file by extension and content (also used by the config draft)
# ----------------------------------------------------------------------------
def classify_table_file(path):
    """('netlist'|'bom'|None, format, why). Reads at most HEAD_BYTES of a text file."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in XLSX_EXT:
            try:
                import openpyxl  # noqa: F401
            except ImportError:
                return None, "xlsx", "reading XLSX needs openpyxl"
            try:
                xlsx_rows(path)
                return "bom", "xlsx", ""
            except TableError as e:
                return None, "xlsx", str(e)
        if ext not in NETLIST_EXT + CSV_EXT + (".txt",):
            return None, "", "not a table file type"
        head = read_text_file(path, HEAD_BYTES)
    except (OSError, ValueError) as e:
        return None, "", "cannot read the file: %s" % e
    fmt = sniff_netlist(path, head)
    if fmt:
        return "netlist", fmt, ""
    if ext in CSV_EXT and bom_header(csv_rows(head)) is not None:
        return "bom", "csv", ""
    return None, "", "no netlist or BOM structure found"


# ----------------------------------------------------------------------------
# schematic PDF leads
# ----------------------------------------------------------------------------
DESIGNATOR_RE = re.compile(r"\b(?:R|C|L|D|Q|U|J|X|Y|F|SW|TP|LED|FB|IC|CN|JP|BT|RN|DS|ZD|VR|RV|"
                           r"SP|H)\d{1,4}[A-Z]?\b")
NET_RE = re.compile(r"(?<![A-Za-z0-9_])/?[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+(?![A-Za-z0-9_])")
POWER_RE = re.compile(r"\b(?:VDD|VCC|VSS|GND|AGND|DGND|VBUS|VBAT|VREF|3V3|5V0|1V8|1V2)[A-Z0-9_]*\b")
PIN_RE = re.compile(r"\b(?:P[A-K]\d{1,2}|P\d_\d{1,2}|PIO\d_\d{1,2}|PT[A-E]\d{1,2})\b")
PART_RE = re.compile(r"\b(?=[A-Z0-9\-]{6,20}\b)(?=[A-Z0-9\-]*[A-Z])(?=[A-Z0-9\-]*\d)"
                     r"[A-Z][A-Z0-9\-]*\b")


def add_lead(bucket, value, page):
    entry = bucket.get(value)
    if entry is None:
        if len(bucket) >= LEAD_CAP:
            return False
        entry = bucket[value] = {"count": 0, "pages": []}
    entry["count"] += 1
    if page not in entry["pages"] and len(entry["pages"]) < LEAD_PAGES:
        entry["pages"].append(page)
    return True


def parse_pdf_leads(path):
    src = ii.open_source(path, "pdf")
    cats = {"designators": {}, "net_labels": {}, "pin_names": {}, "part_numbers": {}}
    empty, capped = [], False
    for i in range(src.total):
        try:
            text = ii.clean_text(src.get(i))
        except Exception:  # a page that cannot be read is listed as empty
            text = ""
        if len(text) < ii.MIN_TEXT_CHARS:
            empty.append(i + 1)
            continue
        page = i + 1
        for m in DESIGNATOR_RE.finditer(text):
            capped |= not add_lead(cats["designators"], m.group(0), page)
        for rx in (NET_RE, POWER_RE):
            for m in rx.finditer(text):
                capped |= not add_lead(cats["net_labels"], m.group(0), page)
        for m in PIN_RE.finditer(text):
            capped |= not add_lead(cats["pin_names"], m.group(0), page)
        for m in PART_RE.finditer(text):
            tok = m.group(0)
            if tok not in cats["designators"]:
                capped |= not add_lead(cats["part_numbers"], tok, page)
    warns = []
    if empty:
        warns.append("%d of %d page(s) have no extractable text (needs OCR): pages %s%s" % (
            len(empty), src.total, ",".join(str(p) for p in empty[:12]),
            "..." if len(empty) > 12 else ""))
    if capped:
        warns.append("a lead list reached the cap of %d entries; the rest is not listed" % LEAD_CAP)
    return {"leads": cats, "pages": src.total, "empty_pages": empty[:200],
            "warnings": warns}


# ----------------------------------------------------------------------------
# build
# ----------------------------------------------------------------------------
def counts_of(kind, res):
    if kind == "netlist":
        nets = res["nets"]
        return {"nets": len(nets), "nodes": sum(len(v) for v in nets.values()),
                "parts": len(res.get("parts") or {})}
    if kind == "bom":
        parts = res["parts"]
        pop = sum(1 for p in parts.values() if p.get("populated"))
        return {"parts": len(parts), "populated": pop, "dnp": len(parts) - pop}
    return dict((k, len(v)) for k, v in res["leads"].items())


def reliability_of(kind):
    return {"netlist": "netlist", "bom": "bom", "pdf_leads": "pdf_unreliable"}[kind]


def build_one(path, kind, role, root):
    """Parse one file and write its table. Returns the index entry."""
    sha = ii.sha256_file(path)
    tid = sha[:16]
    if kind == "netlist":
        res = parse_netlist(path)
    elif kind == "bom":
        res = parse_bom(path)
    else:
        res = parse_pdf_leads(path)
    doc = {"schema_version": SCHEMA_VERSION, "id": tid, "kind": kind,
           "reliability": reliability_of(kind), "name": os.path.basename(path), "sha256": sha,
           "role": role or "", "built": ii.now(), "warnings": res.get("warnings", [])}
    for key in ("format", "nets", "parts", "columns", "leads", "pages", "empty_pages"):
        if key in res:
            doc[key] = res[key]
    doc["counts"] = counts_of(kind, res)
    os.makedirs(root, exist_ok=True)
    ii.write_json(os.path.join(root, tid + ".json"), doc)
    return {"id": tid, "name": doc["name"], "path": os.path.abspath(path), "kind": kind,
            "format": doc.get("format") or ("pdf" if kind == "pdf_leads" else ""),
            "reliability": doc["reliability"], "role": role or "", "sha256": sha,
            "counts": doc["counts"], "warnings": len(doc["warnings"]), "built": doc["built"]}


def merge_table(idx, entry):
    idx["tables"] = [t for t in idx["tables"]
                     if not (t["id"] == entry["id"] and t["kind"] == entry["kind"])
                     and not (t["path"] == entry["path"] and t["kind"] == entry["kind"])]
    idx["tables"].append(entry)


def print_table_line(n, e):
    c = e.get("counts") or {}
    say("TABLE[%d]=%s name=%s kind=%s format=%s reliability=%s role=%s %s" % (
        n, e["id"], e["name"], e["kind"], e.get("format") or "-", e["reliability"],
        e.get("role") or "-", " ".join("%s=%s" % kv for kv in sorted(c.items()))))


def collect_table_files(paths):
    """(found, skipped): files of the given paths that are netlists or BOMs, by content."""
    found, skipped = [], []

    def consider(p):
        kind, fmt, why = classify_table_file(p)
        if kind:
            found.append((p, kind))
        elif os.path.splitext(p)[1].lower() in NETLIST_EXT + CSV_EXT + XLSX_EXT:
            skipped.append((p, why))

    for p in paths:
        p = os.path.abspath(p)
        if os.path.isfile(p):
            consider(p)
        elif os.path.isdir(p):
            for dirpath, dirs, names in os.walk(p):
                dirs[:] = sorted(d for d in dirs
                                 if d not in ii.SKIP_DIRS and not d.startswith("."))
                for n in sorted(names):
                    if not n.startswith("."):
                        consider(os.path.join(dirpath, n))
        else:
            raise TableError("path does not exist: %s" % p)
    return found, skipped


def cmd_build(args):
    explicit = [(p, "netlist") for p in args.netlist] + [(p, "bom") for p in args.bom] \
        + [(p, "pdf_leads") for p in args.pdf]
    for p, _k in explicit:
        if not os.path.isfile(p):
            say("ERROR[PATH]: file does not exist: %s" % p)
            return EXIT_USAGE
    try:
        found, skipped = collect_table_files(args.paths)
    except TableError as e:
        say("ERROR[PATH]: %s" % e)
        return EXIT_USAGE
    jobs = [(os.path.abspath(p), k, True) for p, k in explicit] \
        + [(p, k, False) for p, k in found if p not in [os.path.abspath(x) for x, _ in explicit]]
    if not jobs:
        say("ERROR[NOTHING]: no netlist, BOM or PDF given (use --netlist, --bom, --pdf, or a "
            "folder that holds them)")
        for p, why in skipped[:SHOWN_CAP]:
            say("NOT_PARSED=%s: %s" % (p, why))
        return EXIT_USAGE
    if any(k == "pdf_leads" for _p, k, _e in jobs):
        try:
            import pypdf  # noqa: F401
        except ImportError:
            say("ERROR[PYPDF_MISSING]: reading PDF files needs the pypdf package")
            say("HINT=pip install pypdf")
            return EXIT_LIB
    root = tables_root(args.out)
    idx = load_tables(args.out) or {"tables": []}
    failed, warn_count, n = 0, 0, 0
    for path, kind, is_explicit in jobs:
        try:
            entry = build_one(path, kind, args.role, root)
        except ImportError as e:
            say("ERROR[LIB_MISSING]: reading %s needs the %s package" % (path, e))
            say("HINT=pip install %s" % e)
            return EXIT_LIB
        except (TableError, ii.DocError, OSError, ValueError) as e:
            say("NOT_PARSED=%s: %s" % (path, e))
            failed += 1 if is_explicit else 0
            warn_count += 1
            continue
        merge_table(idx, entry)
        n += 1
        print_table_line(n, entry)
        warn_count += entry["warnings"]
    for p, why in skipped[:SHOWN_CAP]:
        say("NOT_PARSED=%s: %s" % (p, why))
        warn_count += 1
    save_tables(args.out, idx)
    for t in idx["tables"]:
        doc = ii.read_json(os.path.join(root, t["id"] + ".json")) or {}
        for w in (doc.get("warnings") or [])[:WARN_CAP]:
            if t.get("path") in [j[0] for j in jobs]:
                say("WARN: %s: %s" % (t["name"], w))
    summarize_tables(idx, args.role)
    say("TABLES_RESULT=%s" % ("fail" if failed else ("warn" if warn_count else "pass")))
    return EXIT_FAIL if failed else EXIT_OK


def summarize_tables(idx, role=None):
    tabs = [t for t in idx["tables"] if not role or t.get("role") == role]
    have_exact = any(t["kind"] in ("netlist", "bom") for t in tabs)
    have_pdf = any(t["kind"] == "pdf_leads" for t in tabs)
    say("TABLES_NETLIST=%d" % sum(1 for t in tabs if t["kind"] == "netlist"))
    say("TABLES_BOM=%d" % sum(1 for t in tabs if t["kind"] == "bom"))
    say("TABLES_PDF=%d" % sum(1 for t in tabs if t["kind"] == "pdf_leads"))
    if have_pdf and not have_exact:
        say("TABLES_ONLY_PDF=1")
        say("WARN: " + NO_TABLE_MESSAGE)
        say("NEXT=record it as an assumption (journal.py assumption --topic schematic_pdf_only)")


# ----------------------------------------------------------------------------
# lookups
# ----------------------------------------------------------------------------
def need_tables(args):
    idx = load_tables(args.out)
    if idx is None or not idx["tables"]:
        say("ERROR[NO_TABLES]: no parsed BOM or netlist in %s (run: fpoc.py inputs tables build "
            "--netlist F --bom F)" % tables_root(args.out))
        return None
    return idx


def resolve_table(idx, ref, kind=None):
    """(entry, None) for an id, a unique id prefix or a unique file name; else (None, why)."""
    ref = str(ref or "").strip()
    pool = [t for t in idx["tables"] if kind is None or t["kind"] == kind]
    if not ref:
        return None, "empty file reference"
    low = ref.lower()
    for t in pool:
        if t["id"] == low:
            return t, None
    pref = [t for t in pool if len(low) >= 4 and t["id"].startswith(low)]
    if len(pref) == 1:
        return pref[0], None
    named = [t for t in pool if t["name"].lower() == low]
    if len(named) == 1:
        return named[0], None
    if len(pref) > 1 or len(named) > 1:
        return None, "ambiguous reference '%s' (use the id)" % ref
    return None, "unknown %s file '%s' (not parsed; run fpoc.py inputs tables build)" % (
        kind or "table", ref)


def load_table_doc(out, entry):
    return ii.read_json(os.path.join(tables_root(out), entry["id"] + ".json")) or {}


def selected(idx, args, kind):
    if getattr(args, "table", None):
        e, why = resolve_table(idx, args.table, kind)
        return ([e] if e else []), why
    return [t for t in idx["tables"] if t["kind"] == kind], None


def find_name(mapping, name):
    if name in mapping:
        return name
    low = name.lower()
    for k in mapping:
        if k.lower() == low:
            return k
    return None


def cmd_status(args):
    idx = need_tables(args)
    if idx is None:
        return EXIT_USAGE
    for n, t in enumerate(idx["tables"], 1):
        print_table_line(n, t)
        if not os.path.isfile(os.path.join(tables_root(args.out), t["id"] + ".json")):
            say("MISSING[%s]=the parsed data of '%s' is gone; run build again" % (t["id"], t["name"]))
        elif os.path.isfile(t["path"]) and ii.sha256_file(t["path"]) != t["sha256"]:
            say("STALE[%s]=the file changed since it was parsed: %s" % (t["id"], t["path"]))
    summarize_tables(idx)
    return EXIT_OK


def cmd_net(args):
    idx = need_tables(args)
    if idx is None:
        return EXIT_USAGE
    tabs, why = selected(idx, args, "netlist")
    if why:
        say("ERROR[TABLE]: %s" % why)
        return EXIT_USAGE
    hits = 0
    for t in tabs:
        nets = load_table_doc(args.out, t).get("nets") or {}
        name = find_name(nets, args.name)
        if name is None:
            near = [k for k in nets if args.name.lower() in k.lower()][:10]
            say("NET_NOT_FOUND=%s in %s%s" % (args.name, t["name"],
                                             (" (similar: %s)" % ", ".join(near)) if near else ""))
            continue
        hits += 1
        say("NET=%s table=%s nodes=%d reliability=netlist" % (name, t["name"], len(nets[name])))
        for node in nets[name][:200]:
            say("NODE=%s" % node)
    return EXIT_OK if hits else EXIT_FAIL


def cmd_pin(args):
    idx = need_tables(args)
    if idx is None:
        return EXIT_USAGE
    tabs, why = selected(idx, args, "netlist")
    if why:
        say("ERROR[TABLE]: %s" % why)
        return EXIT_USAGE
    want = args.node.strip().lower()
    hits = 0
    for t in tabs:
        for net, nodes in sorted((load_table_doc(args.out, t).get("nets") or {}).items()):
            if any(n.lower() == want for n in nodes):
                hits += 1
                say("PIN=%s net=%s table=%s reliability=netlist" % (args.node, net, t["name"]))
    if not hits:
        say("PIN_NOT_FOUND=%s" % args.node)
    return EXIT_OK if hits else EXIT_FAIL


def cmd_part(args):
    idx = need_tables(args)
    if idx is None:
        return EXIT_USAGE
    found = 0
    for t in idx["tables"]:
        doc = load_table_doc(args.out, t)
        if t["kind"] == "bom":
            parts = doc.get("parts") or {}
            ref = find_name(parts, args.refdes)
            if ref:
                found += 1
                p = parts[ref]
                say("PART=%s table=%s part=%s value=%s footprint=%s populated=%s%s "
                    "reliability=bom" % (ref, t["name"], p.get("part") or "-",
                                         p.get("value") or "-", p.get("footprint") or "-",
                                         "yes" if p.get("populated") else "no",
                                         (" (%s)" % p["dnp_reason"]) if p.get("dnp_reason") else ""))
        elif t["kind"] == "netlist":
            ref = args.refdes.lower()
            rows = []
            for net, nodes in sorted((doc.get("nets") or {}).items()):
                for node in nodes:
                    r, _dot, pin = node.rpartition(".")
                    if r.lower() == ref:
                        rows.append((pin, net))
            if rows:
                found += 1
                say("PART_NETS=%s table=%s pins=%d reliability=netlist" % (
                    args.refdes, t["name"], len(rows)))
                for pin, net in sorted(rows)[:200]:
                    say("PINNET=%s.%s net=%s" % (args.refdes, pin, net))
    if not found:
        say("PART_NOT_FOUND=%s" % args.refdes)
    return EXIT_OK if found else EXIT_FAIL


def cmd_search(args):
    idx = need_tables(args)
    if idx is None:
        return EXIT_USAGE
    text, shown = args.text.lower(), 0
    for t in idx["tables"]:
        doc = load_table_doc(args.out, t)
        if t["kind"] == "netlist":
            for net in sorted(doc.get("nets") or {}):
                if text in net.lower() and shown < args.top:
                    shown += 1
                    say("HIT=net:%s table=%s nodes=%d reliability=netlist" % (
                        net, t["name"], len(doc["nets"][net])))
        elif t["kind"] == "bom":
            for ref, p in sorted((doc.get("parts") or {}).items()):
                hay = " ".join([ref, p.get("part", ""), p.get("value", ""),
                                p.get("description", "")]).lower()
                if text in hay and shown < args.top:
                    shown += 1
                    say("HIT=part:%s table=%s part=%s value=%s populated=%s reliability=bom" % (
                        ref, t["name"], p.get("part") or "-", p.get("value") or "-",
                        "yes" if p.get("populated") else "no"))
        else:
            for cat, bucket in sorted((doc.get("leads") or {}).items()):
                for val, info in sorted(bucket.items()):
                    if text in val.lower() and shown < args.top:
                        shown += 1
                        say("HIT=lead:%s kind=%s table=%s pages=%s reliability=pdf_unreliable"
                            % (val, cat, t["name"], ",".join(str(p) for p in info["pages"])))
    say("HITS=%d" % shown)
    return EXIT_OK if shown else EXIT_FAIL


# ----------------------------------------------------------------------------
# table citations: {"netlist": "<file>", "net": "NAME"} and {"bom": "<file>", "refdes": "U1"}
# ----------------------------------------------------------------------------
def iter_table_citations(obj, where="$"):
    """(where, kind, file, key) for every netlist or BOM citation of a JSON value."""
    if isinstance(obj, dict):
        for kind, field in (("netlist", "net"), ("bom", "refdes")):
            val = obj.get(kind)
            if isinstance(val, str) and val.strip():
                yield where, kind, val, obj.get(field)
        for key in sorted(obj, key=str):
            for item in iter_table_citations(obj[key], "%s.%s" % (where, key)):
                yield item
    elif isinstance(obj, list):
        for n, value in enumerate(obj):
            for item in iter_table_citations(value, "%s[%d]" % (where, n)):
                yield item


def check_table_citations(out, files):
    """(checked, errors) for the netlist and BOM citations found in the given JSON files."""
    idx = load_tables(out)
    checked, errors = 0, []
    for path in files:
        if not os.path.isfile(path):
            continue
        data = ii.read_json(path)
        if data is None:
            continue
        for where, kind, ref, key in iter_table_citations(data):
            checked += 1
            label = "%s %s" % (os.path.basename(path), where)
            if idx is None:
                errors.append("%s: cites the %s '%s' but nothing was parsed (run fpoc.py inputs "
                              "tables build)" % (label, kind, ref))
                continue
            entry, why = resolve_table(idx, ref, kind)
            if entry is None:
                errors.append("%s: %s" % (label, why))
                continue
            if not isinstance(key, str) or not key.strip():
                errors.append("%s: the %s citation of '%s' has no %s" % (
                    label, kind, entry["name"], "net" if kind == "netlist" else "refdes"))
                continue
            doc = load_table_doc(out, entry)
            pool = doc.get("nets" if kind == "netlist" else "parts") or {}
            if find_name(pool, key.strip()) is None:
                errors.append("%s: '%s' is not in %s" % (label, key, entry["name"]))
    return checked, errors


# ----------------------------------------------------------------------------
# facts and the unverified list
# ----------------------------------------------------------------------------
def is_fact(obj):
    """A pin or net fact: a dict with a 'pin' value, or with a 'net' value that is not a
    netlist or BOM citation (a citation object has a 'netlist' or 'bom' key)."""
    if not isinstance(obj, dict):
        return False

    def has(key):
        val = obj.get(key)
        return isinstance(val, (str, int)) and not isinstance(val, bool) and str(val) != ""
    if has("pin"):
        return True
    return has("net") and "netlist" not in obj and "bom" not in obj


def iter_facts(obj, where="$"):
    """(where, fact) for every pin or net fact (a dict with a 'pin' or 'net' value)."""
    if is_fact(obj):
        yield where, obj
        return
    if isinstance(obj, dict):
        for key in sorted(obj, key=str):
            for item in iter_facts(obj[key], "%s.%s" % (where, key)):
                yield item
    elif isinstance(obj, list):
        for n, value in enumerate(obj):
            for item in iter_facts(value, "%s[%d]" % (where, n)):
                yield item


def iter_inventory_items(data):
    items = data.get("items") if isinstance(data, dict) else None
    for n, item in enumerate(items if isinstance(items, list) else []):
        if isinstance(item, dict):
            yield "$.items[%d]" % n, item


def cite_kinds(fact):
    """Which kinds of citation a fact carries: 'doc' (doc and page), 'netlist', 'bom'."""
    kinds = set()

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("doc"), str) and o.get("doc") and "page" in o:
                kinds.add("doc")
            if isinstance(o.get("netlist"), str) and o.get("netlist"):
                kinds.add("netlist")
            if isinstance(o.get("bom"), str) and o.get("bom"):
                kinds.add("bom")
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(fact)
    return kinds


def fact_label(fact):
    bits = []
    for key in ("board", "kind", "name", "net", "pin", "signal", "peripheral", "function",
                "part", "refdes"):
        val = fact.get(key)
        if isinstance(val, (str, int)) and not isinstance(val, bool) and str(val):
            bits.append("%s=%s" % (key, val))
    return " ".join(bits)[:120]


def fact_source(fact):
    srcs = []

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("doc"), str) and "page" in o:
                srcs.append("%s p.%s" % (o["doc"], o["page"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(fact)
    return ", ".join(srcs[:3])


def unverified_facts(out):
    """The facts of the Phase 1 analysis files that rest only on a PDF or on a document that
    was not indexed. A sorted list of plain dicts (stable, so it can be hashed)."""
    found = []
    for rel in FACT_FILES:
        data = ii.read_json(os.path.join(out, *rel.split("/")))
        if data is None:
            continue
        pairs = iter_inventory_items(data) if rel.endswith("hardware_inventory.json") \
            else iter_facts(data)
        for where, fact in pairs:
            if fact.get("reliability") in UNVERIFIED_VALUES:
                found.append({"file": rel, "where": where, "item": fact_label(fact),
                              "reliability": fact["reliability"], "source": fact_source(fact)})
    found.sort(key=lambda f: (f["file"], f["where"]))
    return found


def unverified_hash(facts):
    blob = json.dumps(facts, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def render_unverified(facts):
    lines = ["# Unverified facts (confirm at the plan gate)", "",
             "These facts rest only on a schematic PDF (`pdf_unreliable`) or on a document that "
             "could not be indexed (`unindexed`). A PDF shows labels and part names but not "
             "which pin is joined to which net. Confirm the list as a whole, or name the rows "
             "that are wrong. A netlist or BOM from the CAD tool replaces this list.", "",
             "UNVERIFIED_COUNT=%d" % len(facts),
             "UNVERIFIED_SHA256=%s" % unverified_hash(facts), "",
             "| # | File | Item | Reliability | Source |", "|---|---|---|---|---|"]
    for n, f in enumerate(facts, 1):
        lines.append("| %d | %s %s | %s | %s | %s |" % (
            n, f["file"], f["where"], f["item"].replace("|", "/"), f["reliability"],
            (f["source"] or "-").replace("|", "/")))
    return "\n".join(lines) + "\n"


def unverified_status(out):
    """(facts, current, why): current is True when unverified_facts.md matches the facts."""
    facts = unverified_facts(out)
    if not facts:
        return facts, True, ""
    path = os.path.join(out, UNVERIFIED_FILE)
    if not os.path.isfile(path):
        return facts, False, "%s is missing" % UNVERIFIED_FILE
    text = read_text_file(path)
    m = re.search(r"^UNVERIFIED_SHA256=([0-9a-f]{64})\s*$", text, re.M)
    if not m or m.group(1) != unverified_hash(facts):
        return facts, False, "%s is out of date" % UNVERIFIED_FILE
    return facts, True, ""


def cmd_unverified(args):
    facts, current, why = unverified_status(args.out)
    if args.check:
        say("UNVERIFIED_COUNT=%d" % len(facts))
        say("UNVERIFIED_CURRENT=%s" % ("yes" if current else "no"))
        if why:
            say("WARN: %s (run: fpoc.py inputs unverified)" % why)
        return EXIT_OK if current else EXIT_FAIL
    path = os.path.join(args.out, UNVERIFIED_FILE)
    if not facts:
        if os.path.isfile(path):
            os.remove(path)
        say("UNVERIFIED_COUNT=0")
        say("UNVERIFIED_RESULT=none")
        return EXIT_OK
    os.makedirs(args.out, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_unverified(facts))
    os.replace(tmp, path)
    say("UNVERIFIED_FILE=%s" % os.path.abspath(path))
    say("UNVERIFIED_COUNT=%d" % len(facts))
    say("UNVERIFIED_SHA256=%s" % unverified_hash(facts))
    for f in facts[:SHOWN_CAP]:
        say("UNVERIFIED=%s %s | %s | %s" % (f["file"], f["where"], f["item"], f["reliability"]))
    if len(facts) > SHOWN_CAP:
        say("UNVERIFIED_MORE=%d" % (len(facts) - SHOWN_CAP))
    say("UNVERIFIED_RESULT=pending_confirmation")
    say("NEXT=show %s to the user and bind it with the plan approval (--artifact)"
        % UNVERIFIED_FILE)
    return EXIT_OK


# ----------------------------------------------------------------------------
# command line
# ----------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(prog="inputs_tables.py", description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="output", help="output folder of the run (default ./output)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="parse netlists, BOMs and schematic PDFs")
    b.add_argument("paths", nargs="*", help="files or folders; netlists and BOMs are found by content")
    b.add_argument("--netlist", action="append", default=[], help="a netlist file (repeatable)")
    b.add_argument("--bom", action="append", default=[], help="a BOM file (repeatable)")
    b.add_argument("--pdf", action="append", default=[], help="a schematic PDF (leads only)")
    b.add_argument("--role", default="", help="source, target, evk or additional")
    sub.add_parser("status", help="list the parsed files")
    n = sub.add_parser("net", help="nodes of a net")
    n.add_argument("name")
    n.add_argument("--table")
    p = sub.add_parser("pin", help="the net of one pin (REFDES.PIN)")
    p.add_argument("node")
    p.add_argument("--table")
    r = sub.add_parser("part", help="BOM entry and nets of a part")
    r.add_argument("refdes")
    s = sub.add_parser("search", help="find nets, parts and PDF leads by text")
    s.add_argument("text")
    s.add_argument("--top", type=int, default=30)
    u = sub.add_parser("unverified", help="write the unverified-facts list for the plan gate")
    u.add_argument("--check", action="store_true", help="only report; write nothing")
    return ap


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    args = build_parser().parse_args(argv)
    handler = {"build": cmd_build, "status": cmd_status, "net": cmd_net, "pin": cmd_pin,
               "part": cmd_part, "search": cmd_search, "unverified": cmd_unverified}[args.cmd]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
