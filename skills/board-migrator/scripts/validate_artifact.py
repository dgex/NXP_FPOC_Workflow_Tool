#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - artifact validator
# =============================================================================
#
# Purpose: Check the migration artifacts the agent writes against their JSON
#          schemas AND against each other, so a malformed or inconsistent
#          layer map / manifest / pin_info / config is caught by a script with
#          an exit code instead of by the agent re-reading its own prose.
#
# Usage:
#   python validate_artifact.py layer_map <layer_map.json> [--source-project DIR]
#                                         [--manifest FILE]
#   python validate_artifact.py manifest  <migration_manifest.json> [--layer-map FILE]
#   python validate_artifact.py pin_info  <pin_info.json>
#   python validate_artifact.py config    <migration_config.json>
#   python validate_artifact.py feature_inventory  <analysis/feature_inventory.json>
#   python validate_artifact.py hardware_inventory <analysis/hardware_inventory.json>
#                                         [--require-reliability]
#   python validate_artifact.py net_pin_map <analysis/net_pin_map.json> [--require-reliability]
#   (--require-reliability: every pin, net or inventory fact must carry a valid
#    `reliability` and the citation that value needs; guards 9, Step 15b)
#   python validate_artifact.py work_order     <handoffs/H-001/work_order.json>
#   python validate_artifact.py handoff_result <handoffs/H-001/result.json> [--work-order FILE]
#   python validate_artifact.py all [<output dir>] [--config FILE]
#                                   [--source-project DIR]
#
#   'all' reads layer_map.json, migration_manifest.json and (if present)
#   pin_info.json and the two Phase 1 inventories (analysis/feature_inventory.json,
#   analysis/hardware_inventory.json) from the output dir (default ./output),
#   runs every check and the cross-checks between them (a feature id of the
#   Phase 1 inventory that is missing from the manifest is an error).
#
# Needs the 'jsonschema' package (pip install jsonschema). If it cannot be
# imported the run FAILS with an install hint; it never skips the schema check.
#
# Schemas are found next to this skill (board-migrator/references/) and, for
# the layer map, in the layer-labeler skill (the folder next to this skill's folder).
# --layer-schema FILE overrides the lookup.
#
# Machine-readable stdout (one block per artifact; KEY=VALUE, then details):
#   VALIDATE_KIND=<kind>
#   VALIDATE_FILE=<path>
#   <extra keys, e.g. ENTRIES, SOURCE_PROJECT, COVERAGE, AMBIGUOUS_COUNT>
#   SCHEMA_ERRORS=<n>
#   ERRORS=<n>
#   WARNINGS=<n>
#   ERROR[CODE]: message          (at most 15 lines per code, then "... and N more")
#   WARN[CODE]: message
#   INFO[CODE]: message
#   RESULT=pass|fail              (with several blocks: RESULT_<kind>=... per
#                                  block and one final RESULT=... line)
#
# Exit codes:
#   0  all checks passed (warnings do not fail a run)
#   1  at least one ERROR
#   2  usage error (bad arguments)
#   3  the jsonschema package is missing, or a schema file was not found
# =============================================================================

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Folders that hold version-control data, never source files.
VCS_SKIP = (".git", ".svn", ".hg", ".boardmig", "__pycache__")
MAX_SHOWN = 15
GAP_RESOLUTIONS = ("substitute_ip", "drop_feature", "external_part",
                   "other_board", "accepted_risk")
FILE_TOKEN = re.compile(r"([A-Za-z0-9_\-]+)\.(?:c|h|cpp|cc|hpp|s|S)\b")

# pin_info has no schema file in the repository. This is the shape that
# pin-clock-config/scripts/gen_config.py reads ({ip, pins, signal?, options?})
# plus the 'description' field that pin-clock-config/references/pin_info_prompt.md asks for.
PIN_INFO_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "array",
    "minItems": 1,
    "items": {
        "type": "object",
        "required": ["ip", "pins"],
        "additionalProperties": False,
        "properties": {
            "ip": {"type": "string", "minLength": 1},
            "pins": {"type": "array", "minItems": 1,
                     "items": {"type": "string", "minLength": 1}},
            "signal": {"type": "string"},
            "description": {"type": "string"},
            "options": {"type": "object"},
        },
    },
}


class Report(object):
    def __init__(self, kind, path):
        self.kind = kind
        self.path = path
        self.keys = []
        self.items = []

    def key(self, name, value):
        self.keys.append((name, value))

    def error(self, code, msg):
        self.items.append(("ERROR", code, msg))

    def warn(self, code, msg):
        self.items.append(("WARN", code, msg))

    def info(self, code, msg):
        self.items.append(("INFO", code, msg))

    def count(self, level, code=None):
        return len([1 for lv, cd, _ in self.items
                    if lv == level and (code is None or cd == code)])

    @property
    def passed(self):
        return self.count("ERROR") == 0


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def norm(p):
    p = str(p).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def glob_regex(pat):
    out, i = [], 0
    while i < len(pat):
        c = pat[i]
        if c == "*":
            if pat[i:i + 2] == "**":
                out.append(".*")
                i += 2
                if i < len(pat) and pat[i] == "/":
                    i += 1
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c in ".^$+{}()[]|\\":
            out.append("\\" + c)
        else:
            out.append(c)
        i += 1
    return re.compile("^" + "".join(out) + "$", re.IGNORECASE)


def walk_files(root):
    res = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in VCS_SKIP)
        for fn in sorted(files):
            res.append(os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/"))
    return res


def load_json(path, rep):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (IOError, OSError) as e:
        rep.error("FILE_UNREADABLE", "cannot read %s: %s" % (path, e))
    except ValueError as e:
        rep.error("JSON_PARSE", "%s is not valid JSON: %s" % (path, e))
    return None


def schema_dirs_layer_labeler():
    skills_root = os.path.dirname(os.path.dirname(HERE))
    return [os.path.join(skills_root, "layer-labeler", "references")]


def find_schema(filename, dirs):
    for d in dirs:
        p = os.path.join(d, filename)
        if os.path.isfile(p):
            return os.path.abspath(p)
    return None


def run_schema(rep, instance, schema):
    from jsonschema import Draft7Validator
    errs = sorted(Draft7Validator(schema).iter_errors(instance),
                  key=lambda e: [str(x) for x in e.absolute_path])
    for e in errs:
        loc = "/".join(str(x) for x in e.absolute_path) or "(root)"
        msg = e.message.splitlines()[0] if e.message else ""
        if len(msg) > 200:
            msg = msg[:197] + "..."
        rep.error("SCHEMA", "%s: %s" % (loc, msg))


# ----------------------------------------------------------------------------
# layer map
# ----------------------------------------------------------------------------
def layer_map_entries(lm):
    if isinstance(lm, dict) and isinstance(lm.get("files"), list):
        return [e for e in lm["files"] if isinstance(e, dict)]
    return []


def check_layer_map(rep, lm, source):
    entries = layer_map_entries(lm)
    rep.key("ENTRIES", len(entries))

    # a scan draft is a starting point, not the reviewed map (layer-labeler/scripts/scan_layers.py)
    gen = lm.get("generated_by") if isinstance(lm, dict) else None
    if isinstance(gen, str) and gen.strip().lower().startswith("scan_layers.py"):
        rep.error("LAYER_MAP_UNREVIEWED", "generated_by is '%s': this is the unreviewed scan draft. Read "
                  "the files, correct the labels, and write your own generated_by (for example "
                  "'board-migrator <version>') when the map is reviewed" % gen.strip())

    # Expand the producer's grouped 'a/ , b/' form (reported, not fatal).
    specs = []  # (lower-case normalized path, original text, entry)
    seen = {}
    for i, e in enumerate(entries):
        raw = e.get("path")
        if not isinstance(raw, str) or not raw.strip():
            continue
        parts = [raw]
        if "," in raw:
            parts = [p.strip() for p in raw.split(",") if p.strip()]
            rep.warn("GROUPED_PATH", "entry %d holds several paths in one 'path' (%r); "
                     "write one entry per path" % (i + 1, raw))
        for p in parts:
            n = norm(p)
            k = n.lower()
            if k in seen:
                rep.error("DUPLICATE_PATH", "%s appears in more than one entry" % n)
                continue
            seen[k] = e
            specs.append((k, n, e))

    # summary counts must match the entries
    summary = lm.get("summary") if isinstance(lm, dict) else None
    if isinstance(summary, dict):
        counts = {}
        for e in entries:
            counts[e.get("layer")] = counts.get(e.get("layer"), 0) + 1
        for layer in sorted(set(list(summary.keys()) + list(counts.keys())),
                            key=lambda x: str(x)):
            if summary.get(layer, 0) != counts.get(layer, 0):
                rep.error("SUMMARY_MISMATCH", "summary says %s=%s but the files list has %s"
                          % (layer, summary.get(layer, 0), counts.get(layer, 0)))

    # ambiguous entries are listed for the plan gate
    amb = [e for e in entries if e.get("ambiguous") is True]
    rep.key("AMBIGUOUS_COUNT", len(amb))
    for e in amb:
        rep.info("AMBIGUOUS", "%s (%s, %s)" % (e.get("path"), e.get("layer"), e.get("action")))

    # an APPLICATION file that is not preserved needs a conscious decision
    for e in entries:
        if e.get("layer") == "APPLICATION" and e.get("action") != "preserve":
            rep.warn("APP_NOT_PRESERVED", "%s: APPLICATION file has action '%s' "
                     "(confirm this at the plan gate)" % (e.get("path"), e.get("action")))

    # every source file is covered exactly once
    if not source:
        rep.key("COVERAGE", "skipped (no source project)")
        return
    if not os.path.isdir(source):
        rep.key("COVERAGE", "skipped (source project not found)")
        rep.warn("SOURCE_NOT_FOUND", "source project directory not found: %s" % source)
        return
    disk = walk_files(source)
    rep.key("SOURCE_PROJECT", source.replace("\\", "/"))
    rep.key("FILES_ON_DISK", len(disk))
    rep.key("COVERAGE", "checked")

    exact = {}
    dirs, globs = [], []
    for k, n, e in specs:
        if "*" in k or "?" in k:
            globs.append((k, glob_regex(k)))
        elif k.endswith("/"):
            dirs.append(k)
        else:
            exact[k] = n
    used = set()
    uncovered, multi = [], []
    for f in disk:
        fl = f.lower()
        hits = []
        if fl in exact:
            hits.append(exact[fl])
            used.add(fl)
        for d in dirs:
            if fl.startswith(d):
                hits.append(d)
                used.add(d)
        for k, rx in globs:
            if rx.match(f):
                hits.append(k)
                used.add(k)
        if not hits:
            uncovered.append(f)
        elif len(hits) > 1:
            multi.append("%s (%s)" % (f, ", ".join(hits)))
    for f in uncovered:
        rep.error("UNCOVERED", "%s is in the source project but not in the layer map" % f)
    for m in multi:
        rep.error("COVERED_TWICE", "%s is covered by more than one entry" % m)
    for k, n, e in specs:
        if k.split("/")[0] in VCS_SKIP:
            continue  # version-control folders are never walked, naming them is fine
        if k not in used:
            rep.warn("ENTRY_NO_MATCH", "%s matches no file under the source project" % n)


# ----------------------------------------------------------------------------
# manifest
# ----------------------------------------------------------------------------
def adapter_stems(text):
    return sorted(set(m.group(1).lower() for m in FILE_TOKEN.finditer(str(text))))


def layer_map_stems(lm):
    stems = set()
    for e in layer_map_entries(lm):
        for part in str(e.get("path", "")).split(","):
            base = os.path.basename(norm(part).rstrip("/"))
            stem = os.path.splitext(base)[0].lower()
            if stem:
                stems.add(stem)
        stems.update(adapter_stems(e.get("maps_to", "")))
    return stems


def check_manifest(rep, mf, lm):
    if not isinstance(mf, dict):
        return
    feats = [f for f in (mf.get("feature_inventory") or []) if isinstance(f, dict)]
    rep.key("FEATURES", len(feats))

    ids = {}
    for f in feats:
        fid = f.get("id")
        if fid in ids:
            rep.error("DUPLICATE_FEATURE_ID", "feature id '%s' is used more than once" % fid)
        ids[fid] = f
        if f.get("status") == "in_scope":
            if not str(f.get("acceptance", "")).strip():
                rep.error("ACCEPTANCE_EMPTY", "in_scope feature '%s' has an empty acceptance" % fid)
            if not str(f.get("description", "")).strip():
                rep.error("DESCRIPTION_EMPTY", "in_scope feature '%s' has an empty description" % fid)

    gaps = [g for g in (mf.get("capability_gaps") or []) if isinstance(g, dict)]
    gap_feats = [f for f in feats if f.get("status") == "capability_gap"]
    linked, any_linked = set(), False
    for i, g in enumerate(gaps):
        res = str(g.get("resolution", "")).strip()
        if not res:
            rep.error("GAP_NO_RESOLUTION", "capability_gaps entry %d has no resolution" % (i + 1))
        elif res not in GAP_RESOLUTIONS:
            rep.warn("GAP_RESOLUTION_VALUE", "capability_gaps entry %d: resolution '%s' is not one of %s"
                     % (i + 1, res, " | ".join(GAP_RESOLUTIONS)))
        fids = g.get("feature_ids")
        if isinstance(fids, list):
            any_linked = True
            for x in fids:
                if x not in ids:
                    rep.error("GAP_UNKNOWN_FEATURE", "capability_gaps entry %d names feature '%s' "
                              "which is not in feature_inventory" % (i + 1, x))
                linked.add(x)
    if gap_feats:
        if any_linked:
            for f in gap_feats:
                if f.get("id") not in linked:
                    rep.error("GAP_DANGLING", "feature '%s' is capability_gap but no capability_gaps "
                              "entry lists it in feature_ids" % f.get("id"))
        elif len(gaps) < len(gap_feats):
            rep.error("GAP_DANGLING", "%d features are capability_gap but only %d capability_gaps "
                      "entries exist" % (len(gap_feats), len(gaps)))
        else:
            rep.warn("GAP_UNLINKED", "capability_gaps entries carry no feature_ids; add them so each "
                     "gap is tied to its feature")

    if lm is None:
        rep.key("CROSS_CHECK", "skipped (no layer map)")
        return
    rep.key("CROSS_CHECK", "layer map")

    if isinstance(lm, dict) and lm.get("demo_name") != mf.get("demo_name"):
        rep.error("DEMO_NAME_MISMATCH", "manifest demo_name '%s' differs from layer map demo_name '%s'"
                  % (mf.get("demo_name"), lm.get("demo_name")))

    entries = layer_map_entries(lm)
    if mf.get("migration_shape") == "B":
        if not any(e.get("action") == "preserve" for e in entries):
            rep.warn("SHAPE_B_NO_PRESERVE", "migration_shape is B (layered port that preserves "
                     "APPLICATION files) but the layer map has no 'preserve' entry; "
                     "is shape A intended?")

    stems = layer_map_stems(lm)
    for i, a in enumerate(mf.get("port_glue_plan") or []):
        if not isinstance(a, dict):
            continue
        toks = adapter_stems(a.get("adapter", ""))
        if not toks:
            rep.warn("PORT_GLUE_NO_FILE", "port_glue_plan entry %d ('%s') names no source or "
                     "header file, so it cannot be checked" % (i + 1, a.get("adapter")))
            continue
        for t in toks:
            if t not in stems:
                rep.error("PORT_GLUE_UNRESOLVED", "port_glue_plan adapter '%s' is not in the layer map "
                          "(no path or maps_to mentions '%s'); add it as maps_to of the file it replaces"
                          % (a.get("adapter"), t))


# ----------------------------------------------------------------------------
# pin_info
# ----------------------------------------------------------------------------
def pin_key(p):
    s = str(p).strip().upper()
    m = re.match(r"^PIO?(\d+_\d+)$", s)
    return "P" + m.group(1) if m else s


def check_pin_info(rep, data):
    if isinstance(data, dict) and "pin_info" in data:
        data = data["pin_info"]
    if not isinstance(data, list):
        return
    rep.key("ENTRIES", len(data))
    owner = {}
    for i, e in enumerate(data):
        if not isinstance(e, dict):
            continue
        if not str(e.get("description", "")).strip():
            rep.warn("PIN_NO_DESCRIPTION", "entry %d (%s) has no description naming the artifact "
                     "that justifies the pins" % (i + 1, e.get("ip")))
        for p in e.get("pins") or []:
            k = pin_key(p)
            if k in owner and owner[k] != i:
                rep.error("PIN_DUPLICATE", "pin %s is assigned in entry %d and entry %d"
                          % (p, owner[k] + 1, i + 1))
            owner.setdefault(k, i)


# ----------------------------------------------------------------------------
# Phase 1 inventories
# ----------------------------------------------------------------------------
def squash(text):
    return " ".join(str(text if text is not None else "").split())


def check_feature_inventory(rep, data, manifest=None):
    if not isinstance(data, dict):
        return
    feats = [f for f in (data.get("features") or []) if isinstance(f, dict)]
    rep.key("FEATURES", len(feats))
    seen = set()
    for f in feats:
        fid = f.get("id")
        if fid in seen:
            rep.error("DUPLICATE_FEATURE_ID", "feature id '%s' is used more than once" % fid)
        seen.add(fid)
    if not isinstance(manifest, dict):
        rep.key("CROSS_CHECK", "skipped (no manifest)")
        return
    rep.key("CROSS_CHECK", "manifest")
    mfeats = dict((f.get("id"), f) for f in (manifest.get("feature_inventory") or [])
                  if isinstance(f, dict))
    mids = set(mfeats)
    for f in feats:
        if f.get("id") not in mids:
            rep.error("FEATURE_LOST", "feature '%s' of the Phase 1 inventory is not in the manifest "
                      "feature_inventory (a feature is dropped only through the capability-gap gate)"
                      % f.get("id"))
    for f in feats:
        m = mfeats.get(f.get("id"))
        if m is None:
            continue
        if squash(f.get("acceptance")) != squash(m.get("acceptance")):
            if m.get("status") == "capability_gap":
                rep.info("ACCEPTANCE_CHANGED", "feature '%s': the acceptance differs from Phase 1 "
                         "(expected for a capability gap; the approved gap entry is the reason)"
                         % f.get("id"))
            else:
                rep.warn("ACCEPTANCE_CHANGED", "in_scope feature '%s': the manifest acceptance differs "
                         "from the Phase 1 inventory; show the change at the plan gate" % f.get("id"))
    for fid in sorted(str(x) for x in mids if x not in seen):
        rep.warn("FEATURE_NEW", "manifest feature '%s' is not in the Phase 1 inventory; "
                 "add it there so the two stay in step" % fid)


RELIABILITY_CITE = {"netlist": "netlist", "bom": "bom", "document": "doc",
                    "pdf_unreliable": "doc"}


def tables_module():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import inputs_tables
    return inputs_tables


def check_fact_reliability(rep, it, where, fact):
    """One pin, net or inventory fact: a valid reliability and the citation it needs."""
    rel = fact.get("reliability")
    label = "%s (%s)" % (where, it.fact_label(fact) or "no name")
    if rel is None or rel == "":
        rep.error("RELIABILITY_MISSING", "%s has no 'reliability' (one of %s)"
                  % (label, ", ".join(it.RELIABILITY_VALUES)))
        return
    if rel not in it.RELIABILITY_VALUES:
        rep.error("RELIABILITY_BAD", "%s: reliability '%s' is not one of %s"
                  % (label, rel, ", ".join(it.RELIABILITY_VALUES)))
        return
    need = RELIABILITY_CITE.get(rel)
    if need and need not in it.cite_kinds(fact):
        what = {"netlist": "a netlist citation {netlist, net}", "bom": "a BOM citation {bom, refdes}",
                "doc": "a document citation {doc, page}"}[need]
        rep.error("RELIABILITY_NO_CITATION", "%s: reliability '%s' needs %s in its citations"
                  % (label, rel, what))


def check_net_pin_map(rep, data, require):
    rep.key("REQUIRE_RELIABILITY", "yes" if require else "no")
    it = tables_module()
    facts = list(it.iter_facts(data))
    rep.key("FACTS", len(facts))
    if not facts:
        rep.warn("NO_FACTS", "no pin or net fact found (an object with a 'pin' or a 'net' "
                 "value); is the file empty of facts?")
    if not require:
        return
    for where, fact in facts:
        check_fact_reliability(rep, it, where, fact)


def check_hardware_inventory(rep, data, require=False):
    if not isinstance(data, dict):
        return
    items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
    rep.key("ITEMS", len(items))
    if require:
        rep.key("REQUIRE_RELIABILITY", "yes")
        it = tables_module()
        for n, item in enumerate(data.get("items") or []):
            if isinstance(item, dict):
                check_fact_reliability(rep, it, "$.items[%d]" % n, item)
    seen = set()
    for i in items:
        k = (i.get("board"), str(i.get("name", "")).strip().lower())
        if k in seen:
            rep.error("DUPLICATE_ITEM", "%s item '%s' is listed more than once"
                      % (i.get("board"), i.get("name")))
        seen.add(k)
    for board in ("source", "target"):
        if not any(i.get("board") == board for i in items):
            rep.warn("NO_%s_ITEMS" % board.upper(), "the inventory lists nothing for the %s board" % board)


def bad_scope_path(p):
    """Why a path or glob of a work order is not allowed, or None."""
    q = norm(p)
    if not q:
        return "empty"
    if os.path.isabs(q) or re.match(r"^[A-Za-z]:", q) or q.startswith("/"):
        return "absolute"
    if ".." in q.split("/"):
        return "contains '..'"
    return None


def scope_matches(patterns, rel):
    rel = norm(rel)
    for pat in patterns:
        if glob_regex(norm(pat)).match(rel):
            return True
    return False


def check_work_order(rep, data):
    if not isinstance(data, dict):
        return
    wid = data.get("id")
    rep.key("HANDOFF_ID", wid)
    rep.key("WORKER", data.get("worker"))
    rep.key("PHASE", data.get("phase"))
    for field in ("allowed_write_paths", "protected_paths", "expected_outputs"):
        for p in data.get(field) or []:
            why = bad_scope_path(p)
            if why:
                rep.error("BAD_SCOPE_PATH", "%s entry '%s' is %s (use a path relative to output/, "
                          "or @project/<path> for the project)" % (field, p, why))
    if data.get("journal_actor") != "worker:%s" % data.get("worker"):
        rep.error("ACTOR_MISMATCH", "journal_actor must be 'worker:%s'" % data.get("worker"))
    expected_result = "handoffs/%s/result.json" % wid
    if norm(data.get("result_path", "")) != expected_result:
        rep.error("RESULT_PATH", "result_path must be '%s'" % expected_result)
    allowed = data.get("allowed_write_paths") or []
    if not scope_matches(allowed, data.get("result_path", "")):
        rep.error("RESULT_NOT_WRITABLE", "result_path is not covered by allowed_write_paths")
    for p in data.get("expected_outputs") or []:
        if not scope_matches(allowed, p):
            rep.error("OUTPUT_NOT_ALLOWED", "expected output '%s' is not covered by "
                      "allowed_write_paths" % p)
    protected = data.get("protected_paths") or []
    for p in data.get("expected_outputs") or []:
        if scope_matches(protected, p):
            rep.error("OUTPUT_PROTECTED", "expected output '%s' is a protected path" % p)
    for pat in allowed:
        if norm(pat) in ("**", "*", "**/*", "@project/**"):
            rep.warn("BROAD_SCOPE", "allowed_write_paths entry '%s' allows nearly everything; "
                     "name the files or folders the worker needs" % pat)
    seen = set()
    for i in data.get("inputs") or []:
        k = norm(i.get("path", ""))
        if k in seen:
            rep.error("DUPLICATE_INPUT", "input '%s' is listed twice" % k)
        seen.add(k)
    rep.key("INPUTS", len(data.get("inputs") or []))


def check_handoff_result(rep, data, order=None):
    if not isinstance(data, dict):
        return
    rep.key("HANDOFF_ID", data.get("id"))
    rep.key("STATUS", data.get("status"))
    seen = set()
    for o in data.get("outputs") or []:
        k = norm(o.get("path", ""))
        if k in seen:
            rep.error("DUPLICATE_OUTPUT", "output '%s' is listed twice" % k)
        seen.add(k)
        why = bad_scope_path(k)
        if why:
            rep.error("BAD_OUTPUT_PATH", "output '%s' is %s" % (o.get("path"), why))
    topics = set()
    for q in data.get("open_questions") or []:
        t = q.get("topic")
        if t in topics:
            rep.error("DUPLICATE_QUESTION", "open question topic '%s' is used twice" % t)
        topics.add(t)
    if data.get("status") != "needs_decision" and data.get("open_questions"):
        rep.warn("QUESTIONS_IGNORED", "open_questions are only acted on when status is "
                 "needs_decision")
    if not isinstance(order, dict):
        rep.key("CROSS_CHECK", "skipped (no work order)")
        return
    if data.get("id") != order.get("id"):
        rep.error("ID_MISMATCH", "result id '%s' differs from work order id '%s'"
                  % (data.get("id"), order.get("id")))
    allowed = order.get("allowed_write_paths") or []
    for o in data.get("outputs") or []:
        if not scope_matches(allowed, o.get("path", "")):
            rep.error("OUTPUT_OUT_OF_SCOPE", "output '%s' is outside allowed_write_paths"
                      % o.get("path"))
    if data.get("status") == "done":
        for p in order.get("expected_outputs") or []:
            if norm(p) not in seen:
                rep.error("OUTPUT_MISSING", "status is done but expected output '%s' is not "
                          "listed in outputs" % p)


# ----------------------------------------------------------------------------
# driver
# ----------------------------------------------------------------------------
def render(rep, multi):
    print("VALIDATE_KIND=%s" % rep.kind)
    print("VALIDATE_FILE=%s" % str(rep.path).replace("\\", "/"))
    for k, v in rep.keys:
        print("%s=%s" % (k, v))
    print("SCHEMA_ERRORS=%d" % rep.count("ERROR", "SCHEMA"))
    print("ERRORS=%d" % rep.count("ERROR"))
    print("WARNINGS=%d" % rep.count("WARN"))
    totals, shown = {}, {}
    for lv, cd, _ in rep.items:
        totals[(lv, cd)] = totals.get((lv, cd), 0) + 1
    for lv, cd, msg in rep.items:
        k = (lv, cd)
        shown[k] = shown.get(k, 0) + 1
        if shown[k] <= MAX_SHOWN:
            print("%s[%s]: %s" % (lv, cd, msg))
        elif shown[k] == MAX_SHOWN + 1:
            print("%s[%s]: ... and %d more" % (lv, cd, totals[k] - MAX_SHOWN))
    res = "pass" if rep.passed else "fail"
    print(("RESULT_%s=%s" % (rep.kind, res)) if multi else ("RESULT=%s" % res))
    return rep.passed


def build_parser():
    ap = argparse.ArgumentParser(
        description="Validate board-migrator artifacts against their schemas and each other.")
    ap.add_argument("kind", choices=["layer_map", "manifest", "pin_info", "config",
                                       "feature_inventory", "hardware_inventory",
                                       "net_pin_map", "work_order", "handoff_result", "all"])
    ap.add_argument("--require-reliability", action="store_true",
                    help="With hardware_inventory or net_pin_map: every fact needs a valid "
                    "reliability and the citation it needs.")
    ap.add_argument("file", nargs="?", help="Artifact file (for 'all': the output directory, default ./output).")
    ap.add_argument("--source-project", help="Source project directory (layer map coverage check).")
    ap.add_argument("--manifest", help="With kind layer_map: also validate this manifest against the map.")
    ap.add_argument("--layer-map", help="With kind manifest: the layer map to cross-check.")
    ap.add_argument("--config", help="With kind all: also validate this migration config.")
    ap.add_argument("--pin-info", help="With kind all: pin_info file (default <out>/pin_info.json).")
    ap.add_argument("--manifest-file", help="With kind feature_inventory: manifest to cross-check "
                    "(default migration_manifest.json one folder above the file).")
    ap.add_argument("--work-order", help="With kind handoff_result: the work order to cross-check "
                    "(default work_order.json next to the file).")
    ap.add_argument("--layer-schema", help="Path to layer_map.schema.json (default: lookup).")
    return ap


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    args = build_parser().parse_args(argv)

    try:
        import jsonschema  # noqa: F401
    except ImportError:
        print("JSONSCHEMA=missing")
        print("HINT=install it with: pip install jsonschema")
        print("RESULT=fail")
        return 3

    ref_dir = os.path.join(HERE, "..", "references")
    layer_schema = args.layer_schema or find_schema("layer_map.schema.json", schema_dirs_layer_labeler())
    manifest_schema = find_schema("migration_manifest.schema.json", [ref_dir])
    config_schema = find_schema("migration_config.schema.json", [ref_dir])
    feature_schema = find_schema("feature_inventory.schema.json", [ref_dir])
    hardware_schema = find_schema("hardware_inventory.schema.json", [ref_dir])
    order_schema = find_schema("work_order.schema.json", [ref_dir])
    result_schema = find_schema("handoff_result.schema.json", [ref_dir])

    def load_schema(path, label):
        if not path or not os.path.isfile(path):
            print("SCHEMA_NOT_FOUND=%s" % label)
            print("RESULT=fail")
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    reports = []

    def do_layer_map(path, source):
        rep = Report("layer_map", path)
        data = load_json(path, rep)
        if data is not None:
            sch = load_schema(layer_schema, "layer_map.schema.json")
            if sch is None:
                return None, None
            run_schema(rep, data, sch)
            src = source or (data.get("source_project") if isinstance(data, dict) else None)
            if isinstance(src, str) and not source and not os.path.isdir(src):
                src = None
            check_layer_map(rep, data, src)
        reports.append(rep)
        return rep, data

    def do_manifest(path, lm):
        rep = Report("manifest", path)
        data = load_json(path, rep)
        if data is not None:
            sch = load_schema(manifest_schema, "migration_manifest.schema.json")
            if sch is None:
                return False
            run_schema(rep, data, sch)
            check_manifest(rep, data, lm)
        reports.append(rep)
        return True

    def do_pin_info(path):
        rep = Report("pin_info", path)
        data = load_json(path, rep)
        if data is not None:
            inst = data["pin_info"] if isinstance(data, dict) and "pin_info" in data else data
            run_schema(rep, inst, PIN_INFO_SCHEMA)
            check_pin_info(rep, data)
        reports.append(rep)

    def do_config(path):
        rep = Report("config", path)
        data = load_json(path, rep)
        if data is not None:
            sch = load_schema(config_schema, "migration_config.schema.json")
            if sch is None:
                return False
            run_schema(rep, data, sch)
        reports.append(rep)
        return True

    def do_feature_inventory(path, manifest):
        rep = Report("feature_inventory", path)
        data = load_json(path, rep)
        if data is not None:
            sch = load_schema(feature_schema, "feature_inventory.schema.json")
            if sch is None:
                return False
            run_schema(rep, data, sch)
            check_feature_inventory(rep, data, manifest)
        reports.append(rep)
        return True

    def do_hardware_inventory(path, require=False):
        rep = Report("hardware_inventory", path)
        data = load_json(path, rep)
        if data is not None:
            sch = load_schema(hardware_schema, "hardware_inventory.schema.json")
            if sch is None:
                return False
            run_schema(rep, data, sch)
            check_hardware_inventory(rep, data, require)
        reports.append(rep)
        return True

    def do_net_pin_map(path, require=False):
        rep = Report("net_pin_map", path)
        data = load_json(path, rep)
        if data is not None:
            check_net_pin_map(rep, data, require)
        reports.append(rep)
        return True

    def do_work_order(path):
        rep = Report("work_order", path)
        data = load_json(path, rep)
        if data is not None:
            sch = load_schema(order_schema, "work_order.schema.json")
            if sch is None:
                return False
            run_schema(rep, data, sch)
            check_work_order(rep, data)
        reports.append(rep)
        return True

    def do_handoff_result(path, order):
        rep = Report("handoff_result", path)
        data = load_json(path, rep)
        if data is not None:
            sch = load_schema(result_schema, "handoff_result.schema.json")
            if sch is None:
                return False
            run_schema(rep, data, sch)
            check_handoff_result(rep, data, order)
        reports.append(rep)
        return True

    def read_optional_map(path):
        if path and os.path.isfile(path):
            rep = Report("layer_map", path)
            return load_json(path, rep)
        return None

    ok = True
    if args.kind == "layer_map":
        if not args.file:
            print("ERROR[USAGE]: layer_map needs a file")
            return 2
        rep, data = do_layer_map(args.file, args.source_project)
        ok = rep is not None
        if ok and args.manifest:
            ok = do_manifest(args.manifest, data)
    elif args.kind == "manifest":
        if not args.file:
            print("ERROR[USAGE]: manifest needs a file")
            return 2
        lm_path = args.layer_map or os.path.join(os.path.dirname(os.path.abspath(args.file)), "layer_map.json")
        ok = do_manifest(args.file, read_optional_map(lm_path))
    elif args.kind == "feature_inventory":
        if not args.file:
            print("ERROR[USAGE]: feature_inventory needs a file")
            return 2
        mf_path = args.manifest_file or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(args.file))), "migration_manifest.json")
        ok = do_feature_inventory(args.file, read_optional_map(mf_path))
    elif args.kind == "hardware_inventory":
        if not args.file:
            print("ERROR[USAGE]: hardware_inventory needs a file")
            return 2
        ok = do_hardware_inventory(args.file, args.require_reliability)
    elif args.kind == "net_pin_map":
        if not args.file:
            print("ERROR[USAGE]: net_pin_map needs a file")
            return 2
        ok = do_net_pin_map(args.file, args.require_reliability)
    elif args.kind == "work_order":
        if not args.file:
            print("ERROR[USAGE]: work_order needs a file")
            return 2
        ok = do_work_order(args.file)
    elif args.kind == "handoff_result":
        if not args.file:
            print("ERROR[USAGE]: handoff_result needs a file")
            return 2
        wo_path = args.work_order or os.path.join(
            os.path.dirname(os.path.abspath(args.file)), "work_order.json")
        ok = do_handoff_result(args.file, read_optional_map(wo_path))
    elif args.kind == "pin_info":
        if not args.file:
            print("ERROR[USAGE]: pin_info needs a file")
            return 2
        do_pin_info(args.file)
    elif args.kind == "config":
        if not args.file:
            print("ERROR[USAGE]: config needs a file")
            return 2
        ok = do_config(args.file)
    else:
        out = args.file or "output"
        lm_path = os.path.join(out, "layer_map.json")
        mf_path = os.path.join(out, "migration_manifest.json")
        pin_path = args.pin_info or os.path.join(out, "pin_info.json")
        miss = Report("all", out)
        for label, p in (("layer_map.json", lm_path), ("migration_manifest.json", mf_path)):
            if not os.path.isfile(p):
                miss.error("MISSING_ARTIFACT", "%s not found in %s" % (label, out))
        if miss.items:
            reports.append(miss)
        else:
            rep, data = do_layer_map(lm_path, args.source_project)
            ok = rep is not None and do_manifest(mf_path, data)
            fi_path = os.path.join(out, "analysis", "feature_inventory.json")
            hi_path = os.path.join(out, "analysis", "hardware_inventory.json")
            if ok and os.path.isfile(fi_path):
                ok = do_feature_inventory(fi_path, read_optional_map(mf_path))
            if ok and os.path.isfile(hi_path):
                ok = do_hardware_inventory(hi_path)
        if os.path.isfile(pin_path):
            do_pin_info(pin_path)
        else:
            miss2 = Report("pin_info", pin_path)
            miss2.info("NOT_PRESENT", "no pin_info.json yet (it is written in Phase 6)")
            reports.append(miss2)
        if args.config:
            ok = do_config(args.config) and ok

    if not ok:
        return 3
    multi = len(reports) > 1
    all_pass = True
    for rep in reports:
        all_pass = render(rep, multi) and all_pass
    if multi:
        print("RESULT=%s" % ("pass" if all_pass else "fail"))
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
