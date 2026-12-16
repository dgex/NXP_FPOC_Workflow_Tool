#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# FPOC - FPOC config loader (Phase 0)
# =============================================================================
#
# Validate the full FPOC configuration and emit tool and environment settings.
# Usage:
#   python load_config.py --config <path.json>            # human + KEY=VALUE
#   python load_config.py --config <path.json> --quiet     # KEY=VALUE only
#   eval "$(python load_config.py --config cfg.json --quiet)"   # bash import
#
# Exit codes:
#   0  = config parsed (may still have missing REQUIRED fields - see
#        MISSING_REQUIRED; the agent prompts for those).
#   40 = config path was given but could not be read or is not valid JSON.
#
# Machine-readable stdout (KEY=VALUE, shell-eval-safe):
#   CONFIG_LOADED=1|0
#   Input paths (only for keys present in the file):
#     EVK_SDK, REQUIREMENTS, TARGET_DOCS, TARGET_NETLIST, TARGET_BOM
#   Project identity (only if present):
#     DEMO_NAME, TARGET_IS_EVK
#   Tool paths (only if present): TOOL_ARM_GCC_BIN, TOOL_CMAKE, TOOL_NINJA,
#     TOOL_MAKE, TOOL_PYTHON, TOOL_CONFIG_TOOLS_PATH, TOOL_JLINK
#   Env to apply (one per var, only if not already set in the environment):
#     ENV_APPLY_<NAME>=<value>
#   Additional hardware (attached shields / click boards / breakouts / etc.):
#     ADDITIONAL_HARDWARE_COUNT=<n>
#     ADDITIONAL_HARDWARE_<i>=name|type|interface|connection|part_number  (1-based i)
#   Extra guideline files (OPTIONAL; the shipped default is always used):
#     GUIDELINES_FILES_COUNT=<n>
#     GUIDELINES_FILE_<i>=<path>  (1-based i; a path that is not a file goes to INVALID_PATHS)
#   Debug budget limits (OPTIONAL; the defaults are 15 minutes and 5 iterations):
#     DEBUG_MAX_MINUTES=<n>       (debug.max_minutes, a number above 0; the clock of a
#                                  milestone starts at its first flash)
#     DEBUG_MAX_ITERATIONS=<n>    (debug.max_iterations, an integer from 1)
#                                 A key that is absent or not valid is not emitted, and a
#                                 warning names it; the agent then uses the default.
#   Shared memory (OFF by default; a missing "memory" block is fine):
#     MEMORY_ENABLED=1|0          (1 only if memory.enabled is true and $FPOC_MEMORY is
#                                  not "off"; a missing block, a missing key or any other
#                                  value gives 0)
#     MEMORY_REPO=<path>          (only when a local clone is configured: memory.repo_path,
#                                  else $FPOC_MEMORY_REPO; it must exist)
#     MEMORY_REPO_URL=<url>       (when no local clone: memory.repo_url; the agent runs
#                                  'memory.py sync' to clone it)
#     MEMORY_PROBLEM=repo_url_missing  (memory.enabled is true but there is neither a local
#                                  clone nor memory.repo_url: MEMORY_ENABLED is 0 and the
#                                  run goes on without memory)
#     MEMORY_CACHE_DIR=<path>     (only if memory.cache_dir is set)
#     MEMORY_PUBLISH=branch|off   (memory.publish; default branch)
#     MEMORY_PR_LINK_TEMPLATE=<url>  (only if memory.pr_link_template is a non-empty string: the
#                                  pull-request URL with {host} {owner} {repo} {branch}
#                                  {branch_urlencoded}, used when the server prints no link)
#     MEMORY_SCRUB_TERMS_COUNT=<n>, MEMORY_SCRUB_TERM_<i>=<name>  (1-based i)
#   Diagnostics:
#     MISSING_REQUIRED=comma,separated (empty if none)
#     INVALID_PATHS=comma,separated (provided paths that do not exist)
#     Invalid configurations fail before tools are applied.
import argparse
import json
import os
import sys

# Map of inputs.<key> -> emitted KEY name.
INPUT_KEYS = {
    "requirements": "REQUIREMENTS",
    "evk_sdk": "EVK_SDK",
    "target_board_config": "TARGET_BOARD_CONFIG",
    "target_docs": "TARGET_DOCS",
    "evk_design": "EVK_DESIGN",
    "target_netlist": "TARGET_NETLIST",
    "target_bom": "TARGET_BOM",
}

REQUIRED_INPUTS = ["evk_sdk"]

TOOL_KEYS = {
    "arm_gcc_bin": "TOOL_ARM_GCC_BIN",
    "cmake": "TOOL_CMAKE",
    "ninja": "TOOL_NINJA",
    "make": "TOOL_MAKE",
    "python": "TOOL_PYTHON",
    "config_tools_path": "TOOL_CONFIG_TOOLS_PATH",
    "jlink": "TOOL_JLINK",
}


def log(msg, quiet):
    # Human text goes to stderr in quiet mode so stdout stays eval-safe.
    print(msg, file=(sys.stderr if quiet else sys.stdout))


def emit(key, value):
    # Single-quote the value for safe bash eval; escape embedded single quotes.
    safe = str(value).replace("'", "'\\''")
    print("{}='{}'".format(key, safe))


def schema_pass(cfg, quiet):
    """Return an error count or None if validation is unavailable."""
    schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                               "references", "fpoc_config.schema.json")
    try:
        from jsonschema import Draft7Validator
    except ImportError:
        log("[INFO] jsonschema not installed; schema pass skipped (pip install jsonschema)", quiet)
        return None
    try:
        with open(schema_path, "r", encoding="utf-8") as f:
            schema = json.load(f)
        errs = sorted(Draft7Validator(schema).iter_errors(cfg), key=lambda e: list(e.absolute_path))
    except Exception as e:  # noqa: BLE001 - a broken schema must not break loading
        log("[INFO] schema pass skipped: {}".format(e), quiet)
        return None
    for e in errs[:10]:
        loc = "/".join(str(p) for p in e.absolute_path) or "(root)"
        log("[WARN] schema: {}: {}".format(loc, e.message), quiet)
    if len(errs) > 10:
        log("[WARN] schema: ... and {} more".format(len(errs) - 10), quiet)
    return len(errs)


def main():
    ap = argparse.ArgumentParser(description="Load a fpoc FPOC config JSON.")
    ap.add_argument("--config", required=True, help="Path to the FPOC config JSON file.")
    ap.add_argument("--quiet", action="store_true", help="Emit only KEY=VALUE lines on stdout.")
    args = ap.parse_args()
    quiet = args.quiet

    cfg_path = args.config
    if not os.path.isfile(cfg_path):
        log("[FAIL] config file not found: {}".format(cfg_path), quiet)
        print("CONFIG_LOADED=0")
        sys.exit(40)

    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        log("[FAIL] could not parse config JSON: {}".format(e), quiet)
        print("CONFIG_LOADED=0")
        sys.exit(40)

    if not isinstance(cfg, dict):
        log("[FAIL] config root must be a JSON object", quiet)
        print("CONFIG_LOADED=0")
        sys.exit(40)

    log("========================================", quiet)
    log(" FPOC - FPOC config load", quiet)
    log("========================================", quiet)

    n_schema = schema_pass(cfg, quiet)
    if n_schema != 0:
        print("CONFIG_LOADED=0")
        sys.exit(40)
    print("CONFIG_LOADED=1")
    emit("TARGET_IS_EVK", "1")
    for key, value in (cfg.get("target") or {}).items():
        if value is not None:
            emit("TARGET_" + key.upper(), value)

    invalid_paths = []

    # --- project identity -------------------------------------------------
    project = cfg.get("project") or {}
    if isinstance(project, dict):
        if project.get("demo_name"):
            emit("DEMO_NAME", project["demo_name"])
            log("[OK]   DEMO_NAME={}".format(project["demo_name"]), quiet)

    # --- inputs -----------------------------------------------------------
    inputs = cfg.get("inputs") or {}
    if not isinstance(inputs, dict):
        inputs = {}
    for jkey, out_key in INPUT_KEYS.items():
        val = inputs.get(jkey)
        if not val:
            continue
        emit(out_key, val)
        # A path that is provided but does not exist is INVALID (worth flagging);
        # an absent optional path is silent (normal).
        if os.path.exists(val):
            log("[OK]   {}={}".format(out_key, val), quiet)
        else:
            invalid_paths.append(out_key)
            log("[WARN] {} path does not exist: {}".format(out_key, val), quiet)

    missing_required = [k for k in REQUIRED_INPUTS if not inputs.get(k)]

    # --- tools ------------------------------------------------------------
    tools = cfg.get("tools") or {}
    if isinstance(tools, dict):
        for jkey, out_key in TOOL_KEYS.items():
            val = tools.get(jkey)
            if not val:
                continue
            emit(out_key, val)
            if os.path.exists(val):
                log("[OK]   {}={}".format(out_key, val), quiet)
            else:
                invalid_paths.append(out_key)
                log("[WARN] {} path does not exist: {}".format(out_key, val), quiet)

    # --- env --------------------------------------------------------------
    env = cfg.get("env") or {}
    if isinstance(env, dict):
        for name, value in env.items():
            if value is None:
                continue
            if os.environ.get(str(name)):
                log("[INFO] env {} already set; not overriding".format(name), quiet)
                continue
            emit("ENV_APPLY_{}".format(name), value)
            log("[OK]   env {}={} (apply if unset)".format(name, value), quiet)

    # --- additional hardware ----------------------------------------------
    # Extra attached parts (shields / click boards / breakouts / etc.) that the
    # board docs would not reveal. Only 'name' is required
    # per entry; a docs path, if given, is existence-checked like other paths.
    hw = cfg.get("additional_hardware") or []
    if isinstance(hw, list):
        valid_hw = [h for h in hw if isinstance(h, dict) and h.get("name")]
        print("ADDITIONAL_HARDWARE_COUNT={}".format(len(valid_hw)))
        for i, h in enumerate(valid_hw, start=1):
            # A '|'-joined summary; drop '|' from field values so the record parses.
            fields = [
                str(h.get("name", "")),
                str(h.get("type", "")),
                str(h.get("interface", "")),
                str(h.get("connection", "")),
                str(h.get("part_number", "")),
            ]
            summary = "|".join(f.replace("|", "/") for f in fields)
            emit("ADDITIONAL_HARDWARE_{}".format(i), summary)
            log("[OK]   additional hardware [{}] {}".format(i, summary), quiet)
            docs = h.get("docs")
            if docs:
                key = "ADDITIONAL_HARDWARE_{}_DOCS".format(i)
                if os.path.exists(docs):
                    log("[OK]   {}={}".format(key, docs), quiet)
                else:
                    invalid_paths.append(key)
                    log("[WARN] {} path does not exist: {}".format(key, docs), quiet)
    else:
        print("ADDITIONAL_HARDWARE_COUNT=0")

    # --- shared memory (OFF by default; opt in with memory.enabled=true) -----
    mem = cfg.get("memory")
    if not isinstance(mem, dict):
        mem = {}
    mem_on = 0
    off_env = os.environ.get("FPOC_MEMORY", "").strip().lower() == "off"
    if mem.get("enabled") is True and not off_env:
        mem_on = 1
        local = mem.get("repo_path") or os.environ.get("FPOC_MEMORY_REPO")
        have_url = bool(mem.get("repo_url"))
        if local and not os.path.isdir(local):
            invalid_paths.append("MEMORY_REPO")
            log("[WARN] MEMORY_REPO path does not exist: {} (using the repo URL instead)".format(
                local), quiet)
            local = None
        if local:
            emit("MEMORY_REPO", local)
            log("[OK]   MEMORY_REPO={}".format(local), quiet)
        elif have_url:
            url = mem["repo_url"]
            emit("MEMORY_REPO_URL", url)
            log("[OK]   MEMORY_REPO_URL={}".format(url), quiet)
        else:
            mem_on = 0
            emit("MEMORY_PROBLEM", "repo_url_missing")
            log("[WARN] memory.enabled is true but memory.repo_url (or memory.repo_path) is "
                "not set; shared memory stays off", quiet)
    if mem_on:
        if mem.get("cache_dir"):
            emit("MEMORY_CACHE_DIR", mem["cache_dir"])
        publish = mem.get("publish", "branch")
        if publish not in ("branch", "off"):
            log("[WARN] memory.publish must be 'branch' or 'off' (got {!r}); using 'branch'".format(
                publish), quiet)
            publish = "branch"
        emit("MEMORY_PUBLISH", publish)
        tpl = mem.get("pr_link_template")
        if isinstance(tpl, str) and tpl.strip():
            emit("MEMORY_PR_LINK_TEMPLATE", tpl.strip())
        elif tpl is not None:
            log("[WARN] memory.pr_link_template must be a non-empty string; ignored", quiet)
        terms = [str(t) for t in (mem.get("scrub_terms") or []) if t]
        print("MEMORY_SCRUB_TERMS_COUNT={}".format(len(terms)))
        for i, t in enumerate(terms, start=1):
            emit("MEMORY_SCRUB_TERM_{}".format(i), t)
    print("MEMORY_ENABLED={}".format(mem_on))

    # --- page index of the documents (optional shared cache) ----------------
    idx = cfg.get("index")
    if isinstance(idx, dict) and idx.get("cache_dir"):
        emit("INDEX_CACHE_DIR", idx["cache_dir"])
        log("[OK]   INDEX_CACHE_DIR={}".format(idx["cache_dir"]), quiet)

    # --- extra guideline files (the shipped default is always used) --------
    gl = cfg.get("guidelines")
    gl_files = []
    if isinstance(gl, dict) and isinstance(gl.get("files"), list):
        gl_files = [str(p) for p in gl["files"] if p]
    print("GUIDELINES_FILES_COUNT={}".format(len(gl_files)))
    for i, p in enumerate(gl_files, start=1):
        key = "GUIDELINES_FILE_{}".format(i)
        emit(key, p)
        if os.path.isfile(p):
            log("[OK]   {}={}".format(key, p), quiet)
        else:
            invalid_paths.append(key)
            log("[WARN] {} is not an existing file: {}".format(key, p), quiet)

    # --- debug budget limits (optional) -------------------------------------
    dbg = cfg.get("debug")
    if isinstance(dbg, dict):
        minutes = dbg.get("max_minutes")
        if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) and minutes > 0:
            emit("DEBUG_MAX_MINUTES", "{:g}".format(minutes))
            log("[OK]   DEBUG_MAX_MINUTES={:g}".format(minutes), quiet)
        elif "max_minutes" in dbg:
            log("[WARN] debug.max_minutes must be a number above 0 (got {!r}); "
                "the default of 15 is used".format(minutes), quiet)
        iters = dbg.get("max_iterations")
        if isinstance(iters, int) and not isinstance(iters, bool) and iters >= 1:
            emit("DEBUG_MAX_ITERATIONS", str(iters))
            log("[OK]   DEBUG_MAX_ITERATIONS={}".format(iters), quiet)
        elif "max_iterations" in dbg:
            log("[WARN] debug.max_iterations must be an integer from 1 (got {!r}); "
                "the default of 5 is used".format(iters), quiet)

    # --- diagnostics ------------------------------------------------------
    print("MISSING_REQUIRED={}".format(",".join(missing_required)))
    print("INVALID_PATHS={}".format(",".join(invalid_paths)))
    print("SCHEMA_ERRORS={}".format("skipped" if n_schema is None else n_schema))

    log("", quiet)
    if missing_required:
        log("[WARN] REQUIRED inputs still missing (prompt the user): {}".format(
            ", ".join(missing_required)), quiet)
    else:
        log("[OK]   Required SDK provided.", quiet)
    if invalid_paths:
        log("[WARN] Provided paths that do not exist: {}".format(
            ", ".join(invalid_paths)), quiet)
    log("[INFO] Missing OPTIONAL fields (e.g. target_board_config) "
        "are normal - the agent uses the documented fallbacks.", quiet)

    sys.exit(1 if missing_required or invalid_paths or n_schema != 0 else 0)


if __name__ == "__main__":
    main()
