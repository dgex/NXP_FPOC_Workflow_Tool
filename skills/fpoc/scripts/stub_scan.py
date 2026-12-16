#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# Scan all authored files in the standalone project for incomplete implementations.
import argparse
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)



SCAN_EXT = (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx")
# __repo__ is the link that a freestanding MCUXpresso project uses to reach the EVK SDK
# (read-only, not written by the FPOC).
PRUNE_DIRS = (".git", ".fpoc", "__pycache__", "node_modules", "__repo__")
REPARSE_POINT = 0x400  # Windows FILE_ATTRIBUTE_REPARSE_POINT (junctions, symlinks)
REPORT_NAME = "stub_scan.md"
GENERATED_RX = re.compile(r"generated\s+by|auto-?generated|automatically\s+generated|!!GlobalInfo",
                          re.I)
GENERATED_HEAD_LINES = 60

MARKER_RX = re.compile(
    r"\b(?:TODO|FIXME|XXX|HACK)\b|not\s+(?:yet\s+)?implemented|\bunimplemented\b"
    r"|\bstub(?:s|bed|bing)?\b|\bplace[- ]?holders?\b", re.I)
ALLOW_RX = re.compile(r"fpoc:\s*allow-empty(?:\s+reason\s*=\s*\"([^\"]*)\")?")
IDENT_MARKER_PARTS = frozenset(("stub", "stubs", "stubbed", "todo", "fixme", "xxx", "hack",
                                "placeholder", "placeholders", "unimplemented"))
PART_RX = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")

NUM_RX = re.compile(r"\.?[0-9](?:[eEpP][+-]|[0-9A-Za-z_.'])*")
ID_RX = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MACRO_RX = re.compile(r"^[A-Z_][A-Z0-9_]*$")
CONST_ID_RX = re.compile(r"^k[A-Z][A-Za-z0-9]*_[A-Za-z0-9_]+$")
CONST_IDS = frozenset(("NULL", "true", "false", "TRUE", "FALSE"))

KEYWORDS = frozenset(("if", "else", "for", "while", "do", "switch", "case", "return", "sizeof",
                      "goto"))
ATTR_IDS = frozenset(("__attribute__", "__declspec"))
QUALIFIERS = frozenset(("static", "inline", "extern", "const", "volatile", "__inline",
                        "__inline__", "__WEAK", "WEAK", "__weak", "__STATIC_INLINE",
                        "__STATIC_FORCEINLINE", "__RAMFUNC", "register", "__noreturn"))

BLOCKING = ("STUB_MARKER", "STUB_EMPTY_BODY", "STUB_CONSTANT_RETURN", "STUB_ALLOW_NO_REASON",
            "STUB_FILE_UNPARSEABLE", "STUB_FILE_NOT_FOUND", "STUB_NO_SOURCE_FILES")


# ----------------------------------------------------------------------------
# lexer: tokens (code only) and comments, line numbers kept
# ----------------------------------------------------------------------------
def lex(src):
    """Return (tokens, comments, problems).

    tokens   : (kind, text, line); kind is id, num, str, chr, p (punctuation) or
               dir (a preprocessor directive starts here; its tokens are dropped)
    comments : (first_line, last_line, text)
    problems : (line, text)"""
    toks, comments, problems = [], [], []
    i, n, line = 0, len(src), 1
    bol, in_dir = True, False
    while i < n:
        c = src[i]
        if c == "\\" and src[i + 1:i + 2] == "\n":
            i += 2
            line += 1
            continue
        if c == "\n":
            line += 1
            i += 1
            bol = True
            in_dir = False
            continue
        if c in " \t\f\v":
            i += 1
            continue
        two = src[i:i + 2]
        if two == "//":
            j = i + 2
            while j < n and not (src[j] == "\n" and src[j - 1] != "\\"):
                j += 1
            text = src[i + 2:j]
            nl = text.count("\n")
            comments.append((line, line + nl, text))
            line += nl
            i = j
            continue
        if two == "/*":
            j = src.find("*/", i + 2)
            if j < 0:
                problems.append((line, "unterminated comment"))
                text = src[i + 2:]
                nxt = n
            else:
                text = src[i + 2:j]
                nxt = j + 2
            nl = text.count("\n")
            comments.append((line, line + nl, text))
            line += nl
            i = nxt
            continue
        if c == '"' or c == "'":
            j = i + 1
            closed = False
            while j < n:
                d = src[j]
                if d == "\\":
                    j += 2
                    continue
                if d == c:
                    closed = True
                    break
                if d == "\n":
                    break
                j += 1
            j = min(j, n)
            end = j + 1 if closed else j
            seg = src[i:end]
            if not closed and not in_dir:
                problems.append((line, "unterminated literal"))
            if not in_dir:
                toks.append(("str" if c == '"' else "chr", seg, line))
            line += seg.count("\n")
            i = end
            bol = False
            continue
        if c == "#" and bol and not in_dir:
            in_dir = True
            toks.append(("dir", "#", line))
            i += 1
            bol = False
            continue
        bol = False
        if c.isdigit() or (c == "." and src[i + 1:i + 2].isdigit()):
            m = NUM_RX.match(src, i)
            if not in_dir:
                toks.append(("num", m.group(0), line))
            i = m.end()
            continue
        m = ID_RX.match(src, i)
        if m:
            if not in_dir:
                toks.append(("id", m.group(0), line))
            i = m.end()
            continue
        if not in_dir:
            toks.append(("p", c, line))
        i += 1
    return toks, comments, problems


# ----------------------------------------------------------------------------
# function bodies
# ----------------------------------------------------------------------------
def _is_p(tok, text):
    return tok[0] == "p" and tok[1] == text


def match_open(toks, close_idx):
    """Index of the '(' that matches the ')' at close_idx, or -1."""
    depth = 0
    k = close_idx
    while k >= 0:
        t = toks[k]
        if t[0] == "p":
            if t[1] == ")":
                depth += 1
            elif t[1] == "(":
                depth -= 1
                if depth == 0:
                    return k
        k -= 1
    return -1


def detect_function(toks, i, boundary):
    """The '{' at index i opens a function body when it follows ')' of a
    declarator: name '(' ... ')' [__attribute__((...))] '{'."""
    if i == 0 or not _is_p(toks[i - 1], ")"):
        return None
    j = i - 1
    while True:
        o = match_open(toks, j)
        if o <= 0:
            return None
        nm = toks[o - 1]
        if nm[0] != "id":
            return None
        if nm[1] in ATTR_IDS:
            j = o - 2
            if j < 0 or not _is_p(toks[j], ")"):
                return None
            continue
        break
    if nm[1] in KEYWORDS:
        return None
    name_idx = o - 1
    boundary = min(boundary, name_idx)
    return {
        "name": nm[1],
        "name_line": nm[2],
        "rt": toks[boundary:name_idx],
        "decl_line": toks[boundary][2] if boundary < name_idx else nm[2],
    }


def find_functions(toks):
    """Return (functions, unbalanced). Each function dict has open and close
    token indexes; functions inside functions are not looked for."""
    funcs, stack = [], []
    func_open = None
    boundary = 0
    unbalanced = False
    for i, t in enumerate(toks):
        kind, text = t[0], t[1]
        if kind == "dir":
            if func_open is None:
                boundary = i + 1
            continue
        if kind != "p":
            continue
        if text == "{":
            if func_open is not None:
                stack.append(None)
                continue
            rec = detect_function(toks, i, boundary)
            if rec:
                rec["open"] = i
                stack.append(rec)
                func_open = rec
            else:
                stack.append(None)
            boundary = i + 1
        elif text == "}":
            if not stack:
                unbalanced = True
                boundary = i + 1
                continue
            top = stack.pop()
            if top is not None:
                top["close"] = i
                funcs.append(top)
                func_open = None
            if func_open is None:
                boundary = i + 1
        elif text == ";" and func_open is None:
            boundary = i + 1
    if stack:
        unbalanced = True
    return funcs, unbalanced


def return_kind(rt):
    """'void', 'nonvoid' or 'unknown' from the tokens before the function name."""
    texts = []
    k = 0
    while k < len(rt):
        kind, text = rt[k][0], rt[k][1]
        if kind == "id" and text in ATTR_IDS:
            k += 1
            depth = 0
            while k < len(rt):
                if _is_p(rt[k], "("):
                    depth += 1
                elif _is_p(rt[k], ")"):
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
                k += 1
            continue
        if kind == "id" and text in QUALIFIERS:
            k += 1
            continue
        texts.append(text)
        k += 1
    core = [t for t in texts if not MACRO_RX.match(t)]
    if not core:
        return "unknown"
    if "void" in core and "*" not in core:
        return "void"
    return "nonvoid"


def is_const_expr(ts):
    """True for a constant: a literal, NULL/true/false or a kStatus_Xxx style
    enumerator, optionally negated, cast or in parentheses. An ALL_CAPS macro is
    NOT treated as a constant: a getter may return a board macro legitimately."""
    ts = list(ts)
    while ts:
        if _is_p(ts[0], "("):
            depth, close = 0, -1
            for k, t in enumerate(ts):
                if _is_p(t, "("):
                    depth += 1
                elif _is_p(t, ")"):
                    depth -= 1
                    if depth == 0:
                        close = k
                        break
            if close < 0:
                return False
            if close == len(ts) - 1:
                ts = ts[1:-1]
                continue
            inner = ts[1:close]
            if inner and all(t[0] == "id" or _is_p(t, "*") for t in inner):
                ts = ts[close + 1:]
                continue
            return False
        if ts[0][0] == "p" and ts[0][1] in "-+~!":
            ts = ts[1:]
            continue
        break
    if len(ts) != 1:
        return False
    kind, text = ts[0][0], ts[0][1]
    if kind in ("num", "str", "chr"):
        return True
    return kind == "id" and (text in CONST_IDS or bool(CONST_ID_RX.match(text)))


def classify_body(body, ret_kind):
    """'EMPTY_BODY', 'CONSTANT_RETURN' or None (a real body)."""
    if any(t[0] == "p" and t[1] in "{}" for t in body):
        return None
    stmts, cur = [], []
    for t in body:
        if _is_p(t, ";"):
            stmts.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        return None
    ret_const = False
    for s in stmts:
        if not s:
            continue
        texts = [t[1] for t in s]
        if (len(s) == 4 and texts[0] == "(" and texts[1] == "void" and texts[2] == ")"
                and s[3][0] == "id"):
            continue
        if s[0][0] == "id" and texts[0] == "return":
            if len(s) == 1:
                continue
            if is_const_expr(s[1:]):
                ret_const = True
                continue
        return None
    if ret_const:
        return "CONSTANT_RETURN" if ret_kind == "nonvoid" else None
    return "EMPTY_BODY"


def ident_is_marker(name):
    parts = []
    for chunk in name.split("_"):
        parts.extend(p.lower() for p in PART_RX.findall(chunk))
    if any(p in IDENT_MARKER_PARTS for p in parts):
        return True
    for a, b in zip(parts, parts[1:]):
        if a == "not" and b == "implemented":
            return True
    return False


# ----------------------------------------------------------------------------
# one file
# ----------------------------------------------------------------------------
def norm_line(text):
    return " ".join(text.split())


def display(text, limit=120):
    text = norm_line(text).encode("ascii", "replace").decode("ascii")
    if len(text) > limit:
        text = text[:limit - 3] + "..."
    return text.replace("|", "/")


def scan_text(text):
    """Scan one file's text. Returns a dict with findings, allowed, warnings,
    problems and the signatures (name, body) of every function."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")

    def src_line(n):
        return lines[n - 1] if 1 <= n <= len(lines) else ""

    toks, comments, problems = lex(text)
    funcs, unbalanced = find_functions(toks)
    findings, allowed, warnings = [], [], []

    def add(lst, cls, line, detail, name=None, **extra):
        rec = {"cls": cls, "line": line, "detail": detail, "name": name,
               "snippet": display(src_line(line)), "raw": norm_line(src_line(line))}
        rec.update(extra)
        lst.append(rec)

    allow_comments = {}
    for idx, (sl, el, ctext) in enumerate(comments):
        m = ALLOW_RX.search(ctext)
        if m:
            allow_comments[idx] = (sl, (m.group(1) or "").strip())
            continue
        seen = set()
        for mm in MARKER_RX.finditer(ctext):
            ln = sl + ctext.count("\n", 0, mm.start())
            if ln in seen:
                continue
            seen.add(ln)
            add(findings, "STUB_MARKER", ln, "comment says '%s'" % mm.group(0).strip(), kind="line")

    seen_ident = set()
    for t in toks:
        if t[0] == "id" and ident_is_marker(t[1]) and (t[2], t[1]) not in seen_ident:
            seen_ident.add((t[2], t[1]))
            add(findings, "STUB_MARKER", t[2], "identifier '%s' says stub or not implemented"
                % t[1], kind="line")

    used = set()
    signatures = set()
    for f in funcs:
        body = toks[f["open"] + 1:f["close"]]
        signatures.add((f["name"], " ".join(t[1] for t in body)))
        cls = classify_body(body, return_kind(f["rt"]))
        if cls is None:
            continue
        close_line = toks[f["close"]][2]
        window = [idx for idx, (sl, _r) in sorted(allow_comments.items())
                  if f["decl_line"] - 1 <= sl <= close_line]
        body_text = " ".join(t[1] for t in body)
        if cls == "CONSTANT_RETURN":
            for idx in window:
                used.add(idx)
            extra = " (allow-empty does not apply to a constant return)" if window else ""
            add(findings, "STUB_CONSTANT_RETURN", f["name_line"],
                "function '%s' only returns a constant%s" % (f["name"], extra),
                f["name"], kind="func", body=body_text)
            continue
        if window:
            idx = window[0]
            used.add(idx)
            reason = allow_comments[idx][1]
            if not reason:
                add(findings, "STUB_ALLOW_NO_REASON", f["name_line"],
                    "allow-empty on '%s' has no reason=\"...\"" % f["name"], f["name"],
                    kind="func", body=body_text)
            else:
                add(allowed, "STUB_EMPTY_BODY", f["name_line"], reason, f["name"], kind="func",
                    body=body_text)
            continue
        add(findings, "STUB_EMPTY_BODY", f["name_line"],
            "function '%s' has an empty body" % f["name"], f["name"], kind="func",
            body=body_text)
    for idx, (sl, _reason) in sorted(allow_comments.items()):
        if idx not in used:
            warnings.append(("STUB_ALLOW_UNUSED", sl,
                             "allow-empty comment is not attached to an empty function"))
    if unbalanced:
        warnings.append(("STUB_BRACES_UNBALANCED", 0,
                         "braces do not balance (conditional compilation?); function checks "
                         "may be incomplete"))
    return {"findings": findings, "allowed": allowed, "warnings": warnings,
            "problems": problems, "signatures": signatures,
            "lines": set(norm_line(x) for x in lines)}


# ----------------------------------------------------------------------------
# the project
# ----------------------------------------------------------------------------
def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def is_generated(text):
    head = "\n".join(text.split("\n", GENERATED_HEAD_LINES)[:GENERATED_HEAD_LINES])
    return bool(GENERATED_RX.search(head))


def is_link(path):
    """True for a symbolic link or a Windows junction (os.walk follows junctions)."""
    if os.path.islink(path):
        return True
    try:
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & REPARSE_POINT)


def project_files(project, exts=SCAN_EXT):
    """Posix relative paths of every file with one of the extensions (default: C and
    C++ sources and headers). Build folders, links to other trees (such as the SDK)
    and the folders in PRUNE_DIRS are not entered."""
    exts = tuple(e.lower() for e in exts)
    res = []
    for dirpath, dirs, files in os.walk(project):
        if dirpath != project and ("CMakeCache.txt" in files or "build.ninja" in files
                                   or "CMakeFiles" in dirs):
            dirs[:] = []
            continue
        dirs[:] = sorted(d for d in dirs if d not in PRUNE_DIRS
                         and not is_link(os.path.join(dirpath, d)))
        for fn in sorted(files):
            if fn.lower().endswith(exts):
                res.append(os.path.relpath(os.path.join(dirpath, fn), project).replace("\\", "/"))
    return res


class Scanner(object):
    def __init__(self, project, files):
        self.project = project
        self.files = files

    def run(self):
        blocking, allowed, warnings = [], [], []
        scanned, skipped_gen = [], []
        tree = hashlib.sha256()
        for rel in self.files:
            full = os.path.join(self.project, rel)
            try:
                with open(full, "rb") as f:
                    raw = f.read()
            except (IOError, OSError) as e:
                blocking.append(self._finding(rel, 0, "STUB_FILE_UNPARSEABLE",
                                              "cannot read the file: %s" % e))
                continue
            text = raw.decode("utf-8", "replace")
            if is_generated(text):
                skipped_gen.append(rel)
                continue
            scanned.append(rel)
            tree.update(rel.encode("utf-8") + b"\0" + sha256_bytes(raw).encode("ascii") + b"\n")
            info = scan_text(text)
            for ln, why in info["problems"]:
                blocking.append(self._finding(rel, ln, "STUB_FILE_UNPARSEABLE", why))
            for rec in info["findings"]:
                item = self._finding(rel, rec["line"], rec["cls"], rec["detail"], rec["snippet"])
                blocking.append(item)
            for rec in info["allowed"]:
                allowed.append(self._finding(rel, rec["line"], rec["cls"], rec["detail"],
                                             rec["snippet"], name=rec["name"]))
            for code, ln, why in info["warnings"]:
                warnings.append((code, rel, ln, why))
        key = lambda x: (x["file"], x["line"], x["cls"])  # noqa: E731
        return {
            "blocking": sorted(blocking, key=key),
            "allowed": sorted(allowed, key=key),
            "warnings": sorted(warnings, key=lambda w: (w[1], w[2], w[0])),
            "scanned": scanned,
            "skipped_generated": skipped_gen, "tree_hash": tree.hexdigest(),
        }

    @staticmethod
    def _finding(rel, line, cls, detail, snippet="", name=None):
        return {"file": rel, "line": line, "cls": cls, "detail": detail, "snippet": snippet,
                "name": name}


# ----------------------------------------------------------------------------
# output
# ----------------------------------------------------------------------------
def build_report(project, scope, res, extra_blocking):
    L = []
    a = L.append
    a("# Stub scan")
    a("")
    a("Generated by scripts/stub_scan.py. Do not edit by hand.")
    a("")
    a("This is a pattern check on the lexical level. It cannot tell that a long function quietly")
    a("does less than its acceptance criteria; phase 7.5 checks acceptance.")
    a("The scan excludes generated files and build folders.")
    a("")
    a("- Project: `%s`" % project.replace("\\", "/"))
    a("- Scope: %s" % scope)
    a("- Files scanned: %d" % len(res["scanned"]))
    a("- Skipped (generated): %d" % len(res["skipped_generated"]))
    a("- Blocking findings: %d" % (len(res["blocking"]) + len(extra_blocking)))
    a("- Allowed empty hooks: %d" % len(res["allowed"]))
    a("- Warnings: %d" % len(res["warnings"]))
    a("- Tree hash: `%s`" % res["tree_hash"])
    a("")

    def table(title, rows, cols):
        a("## %s" % title)
        a("")
        if not rows:
            a("None.")
            a("")
            return
        a("| " + " | ".join(cols) + " |")
        a("|" + "|".join("---" for _ in cols) + "|")
        for r in rows:
            a("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |")
        a("")

    table("Blocking findings",
          [(f["file"], f["line"], f["cls"], display(f["detail"]), f["snippet"])
           for f in res["blocking"]] + [("-", 0, c, display(t), "") for c, t in extra_blocking],
          ("File", "Line", "Class", "Detail", "Source line"))
    table("Allowed empty hooks (reviewer: check each reason)",
          [(f["file"], f["line"], f["name"], display(f["detail"])) for f in res["allowed"]],
          ("File", "Line", "Function", "Reason"))
    table("Warnings",
          [(w[1] or "-", w[2] or "-", w[0], display(w[3])) for w in res["warnings"]],
          ("File", "Line", "Code", "Text"))
    if res["skipped_generated"]:
        a("## Skipped generated files")
        a("")
        for rel in res["skipped_generated"]:
            a("- `%s`" % rel)
        a("")
    return "\n".join(L) + "\n"


def write_atomic(path, text):
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        os.makedirs(folder)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(text.encode("ascii", "replace"))
    os.replace(tmp, path)


def journal_record(out, phase, payload, project=None):
    """Best effort: record the event when a journal exists. The event carries the
    hash of the project tree (the one journal.py computes), so the quality gates
    can tell that the project changed after the scan."""
    try:
        import journal  # noqa
        j = journal.Journal(out)
        if j.exists():
            if project:
                payload = dict(payload)
                payload["project_hash"] = journal.tree_hash(project, skip_links=True)
            j.append("stub.scan", phase, payload, src="script")
    except Exception as e:  # never let bookkeeping break the scan
        print("WARN: not journaled: %s" % e, file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Scan the new project for stubs (rule 16)")
    ap.add_argument("--out", default=os.environ.get("FPOC_OUT", "./output"))
    ap.add_argument("--project")
    ap.add_argument("--files", nargs="+")
    ap.add_argument("--report")
    ap.add_argument("--phase", default="7")
    ap.add_argument("--no-journal", action="store_true")
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    project = os.path.abspath(args.project) if args.project else None
    if not project or not os.path.isdir(project):
        print("ERROR[STUB_PROJECT_MISSING]: project folder not found (use --project)")
        print("RESULT=fail")
        return 2

    extra_blocking = []
    all_files = project_files(project)
    if args.files:
        scope = "files"
        files = []
        known = dict((f.lower(), f) for f in all_files)
        for given in args.files:
            rel = given
            if os.path.isabs(given):
                try:
                    rel = os.path.relpath(given, project)
                except ValueError:
                    pass
            rel = os.path.normpath(rel).replace(os.sep, "/")
            if rel.lower() in known:
                files.append(known[rel.lower()])
            elif os.path.isfile(os.path.join(project, rel)) and rel.lower().endswith(SCAN_EXT):
                files.append(rel)
            else:
                extra_blocking.append(("STUB_FILE_NOT_FOUND",
                                       "not a C or C++ file of the project: %s" % given))
        files = sorted(set(files))
    else:
        scope = "all"
        files = all_files
        if not files:
            extra_blocking.append(("STUB_NO_SOURCE_FILES",
                                   "no C or C++ file found under %s" % project))

    scanner = Scanner(project, files)
    res = scanner.run()

    report_path = os.path.abspath(args.report or os.path.join(out, REPORT_NAME))
    report = build_report(project, scope, res, extra_blocking)
    write_atomic(report_path, report)
    report_sha = sha256_bytes(report.encode("ascii", "replace"))

    n_block = len(res["blocking"]) + len(extra_blocking)
    n_allowed = len(res["allowed"])
    print("STUB_PROJECT=%s" % project)
    print("STUB_SCOPE=%s" % scope)
    print("STUB_FILES_SCANNED=%d" % len(res["scanned"]))
    print("STUB_SKIPPED_GENERATED=%d" % len(res["skipped_generated"]))
    print("STUB_BLOCKING=%d" % n_block)
    print("STUB_ALLOWED=%d" % n_allowed)
    print("STUB_WARNINGS=%d" % len(res["warnings"]))
    print("STUB_FINDINGS=%d" % (n_block + n_allowed))
    print("STUB_TREE_HASH=%s" % res["tree_hash"])
    print("STUB_REPORT=%s" % report_path)
    for code, text in extra_blocking:
        print("ERROR[%s]: %s" % (code, text))
    for f in res["blocking"]:
        where = "%s:%d" % (f["file"], f["line"]) if f["line"] else f["file"]
        print("ERROR[%s]: %s: %s" % (f["cls"], where, f["detail"]))
        if f["snippet"]:
            print("    %s" % f["snippet"])
    for f in res["allowed"]:
        print("ALLOWED[%s]: %s:%d: %s" % (f["cls"], f["file"], f["line"], f["detail"]))
    for code, rel, ln, text in res["warnings"]:
        where = ("%s:%d: " % (rel, ln) if ln else "%s: " % rel) if rel else ""
        print("WARN[%s]: %s%s" % (code, where, text))
    result = "fail" if n_block else "pass"
    print("RESULT=%s" % result)

    if not args.no_journal:
        journal_record(out, args.phase, {
            "result": result, "scope": scope, "files_scanned": len(res["scanned"]),
            "blocking": n_block, "allowed": n_allowed,
            "warnings": len(res["warnings"]), "tree_hash": res["tree_hash"],
            "report": os.path.basename(report_path), "report_sha256": report_sha,
            "first_blocking": [{"file": f["file"], "line": f["line"], "class": f["cls"]}
                               for f in res["blocking"][:50]] +
                              [{"file": "-", "line": 0, "class": c} for c, _t in extra_blocking],
        }, project=project)
    return 1 if n_block else 0


if __name__ == "__main__":
    sys.exit(main())
