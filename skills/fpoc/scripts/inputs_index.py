#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""inputs_index.py - page index of the user's documents (Phase 1).

Large reference manuals, datasheets and schematic exports cannot be read in one go by an
agent. This script turns each document into an index that can be searched and read one page
at a time, with a coverage report, so that every fact can cite a document and a page.

Usage (normally reached as `fpoc.py inputs ...`):
  inputs_index.py build PATH [PATH ...] [--role R] [--out DIR] [--cache DIR]
                          [--budget-seconds S] [--max-files N] [--force]
  inputs_index.py status [--out DIR] [--verify]
  inputs_index.py search "terms" [--doc REF ...] [--role R] [--top N] [--any] [--out DIR]
  inputs_index.py page --doc REF --page N [--to M] [--out DIR]
  inputs_index.py outline --doc REF [--grep TEXT] [--max N] [--out DIR]
  inputs_index.py cite --doc REF --page N [--out DIR]
  inputs_index.py check-citations FILE [FILE ...] [--out DIR]

Storage (derived data, local only; never sent anywhere, never put in shared memory):
  <out>/inputs_index/index.json             the list of documents and their status
  <out>/inputs_index/<doc-id>/meta.json      pages, coverage, outline of one document
  <out>/inputs_index/<doc-id>/doc.sqlite     the page text (FTS5 search table, or a plain
                                             table when this Python has no FTS5)
The doc id is the first 16 hex digits of the sha256 of the file, so a changed input gets a
new id. A shared cache folder (--cache, set by the config only) holds finished documents by
id so that a large manual is indexed once.

Supported: text PDF (needs pypdf), HTML, Markdown, plain text. A PDF page without
extractable text is reported as empty (needs OCR); nothing is skipped silently. BOM and
netlist tables are listed as not page-indexed.

Output is KEY=VALUE lines. Exit codes: 0 done (INDEX_RESULT=pass or warn), 1 a check failed,
2 usage or input problem, 3 pypdf missing (install hint printed), 4 build not finished (the
time budget ended; run the same command again to continue).
"""
import argparse
import datetime
import hashlib
import html.parser
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import time

SCHEMA_VERSION = "1.0"
INDEX_DIR = "inputs_index"
INDEX_FILE = "index.json"
PDF_EXT = (".pdf",)
HTML_EXT = (".html", ".htm")
TEXT_EXT = (".md", ".txt", ".rst", ".text")
TABLE_EXT = (".csv", ".tsv", ".xlsx", ".xls", ".net", ".netlist", ".ipc", ".asc", ".d356")
SKIP_DIRS = ("node_modules", "__pycache__", "venv", "site-packages")
MIN_TEXT_CHARS = 20        # a page with fewer characters than this has no usable text
OCR_SHARE = 0.5            # this share of empty pages (or more) makes the document needs_ocr
LINES_PER_PAGE = 100       # text and HTML documents are cut into pages of this many lines
DEFAULT_MAX_FILES = 500
SKIPPED_CAP = 200
OUTLINE_CAP = 5000
COMMIT_EVERY = 100
EMPTY_LIST_CAP = 200
PAGE_RANGE_CAP = 5
COMPLETE_STATUSES = ("ok", "partial_text", "needs_ocr")
ATTENTION_STATUSES = ("partial_text", "needs_ocr", "incomplete", "error")

EXIT_OK, EXIT_FAIL, EXIT_USAGE, EXIT_LIB, EXIT_INCOMPLETE = 0, 1, 2, 3, 4


class DocError(Exception):
    """A document that cannot be opened or read (reported, never skipped silently)."""


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def say(line=""):
    sys.stdout.write(str(line) + "\n")


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(1 << 20)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def index_root(out):
    return os.path.join(out, INDEX_DIR)


def load_index(out):
    """The index of a run, or None when there is none yet."""
    data = read_json(os.path.join(index_root(out), INDEX_FILE))
    if isinstance(data, dict) and isinstance(data.get("docs"), list):
        return data
    return None


def save_index(out, index):
    os.makedirs(index_root(out), exist_ok=True)
    index["schema_version"] = SCHEMA_VERSION
    index["updated"] = now()
    write_json(os.path.join(index_root(out), INDEX_FILE), index)


def index_sha256(out):
    path = os.path.join(index_root(out), INDEX_FILE)
    return sha256_file(path) if os.path.isfile(path) else None


_FTS5 = []


def has_fts5():
    if not _FTS5:
        try:
            con = sqlite3.connect(":memory:")
            con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
            con.close()
            _FTS5.append(True)
        except sqlite3.Error:
            _FTS5.append(False)
    return _FTS5[0]


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in PDF_EXT:
        return "pdf"
    if ext in HTML_EXT:
        return "html"
    if ext in TEXT_EXT:
        return "text"
    if ext in TABLE_EXT:
        return "table"
    return None


def clean_text(text):
    text = str(text or "").replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ----------------------------------------------------------------------------
# document sources: one object per file with .total, .outline, .title, .get(i)
# ----------------------------------------------------------------------------
class PdfSource(object):
    unit = "page"

    def __init__(self, path):
        try:
            import pypdf
        except ImportError:
            raise DocError("pypdf is not installed")
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        try:
            self.reader = pypdf.PdfReader(path, strict=False)
            if self.reader.is_encrypted:
                try:
                    ok = self.reader.decrypt("")
                except Exception:
                    ok = 0
                if not ok:
                    raise DocError("encrypted PDF (a password is needed)")
            self.total = len(self.reader.pages)
        except DocError:
            raise
        except Exception as e:
            raise DocError("cannot open the PDF: %s" % e)
        self.title = ""
        try:
            self.title = str((self.reader.metadata or {}).get("/Title") or "")[:200]
        except Exception:
            pass
        self.outline = self._outline()

    def _outline(self):
        found = []

        def walk(items, level):
            for item in items:
                if len(found) >= OUTLINE_CAP:
                    return
                if isinstance(item, list):
                    walk(item, level + 1)
                    continue
                title = str(getattr(item, "title", "") or "").strip()
                try:
                    page = self.reader.get_destination_page_number(item) + 1
                except Exception:
                    page = None
                found.append([level, title[:200], page])
        try:
            walk(self.reader.outline, 1)
        except Exception:
            pass
        return found

    def get(self, i):
        return self.reader.pages[i].extract_text() or ""


class _HtmlText(html.parser.HTMLParser):
    BLOCK = ("p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table",
             "pre", "section", "article", "ul", "ol", "dt", "dd", "hr")

    def __init__(self):
        html.parser.HTMLParser.__init__(self, convert_charrefs=True)
        self.parts = []
        self.skip = 0
        self.in_title = False
        self.title = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        if tag in self.BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        elif tag == "title":
            self.in_title = False
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title.append(data)
        self.parts.append(data)


def decode_bytes(data):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace")


class LinesSource(object):
    """Text, Markdown and HTML documents: pages are blocks of LINES_PER_PAGE lines."""
    unit = "lines"

    def __init__(self, path, kind):
        try:
            with open(path, "rb") as f:
                raw = decode_bytes(f.read())
        except OSError as e:
            raise DocError("cannot read the file: %s" % e)
        self.title = ""
        if kind == "html":
            parser = _HtmlText()
            try:
                parser.feed(raw)
                parser.close()
            except Exception as e:
                raise DocError("cannot parse the HTML: %s" % e)
            self.title = " ".join("".join(parser.title).split())[:200]
            text = clean_text("".join(parser.parts))
        else:
            text = raw.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
        lines = [ln.rstrip() for ln in text.split("\n")]
        while lines and not lines[-1]:
            lines.pop()
        self.pages = ["\n".join(lines[i:i + LINES_PER_PAGE])
                      for i in range(0, len(lines), LINES_PER_PAGE)]
        self.total = len(self.pages)
        self.outline = []
        if kind == "text":
            for n, line in enumerate(lines):
                m = re.match(r"^(#{1,6})\s+(.+)$", line)
                if m and len(self.outline) < OUTLINE_CAP:
                    self.outline.append([len(m.group(1)), m.group(2).strip()[:200],
                                         n // LINES_PER_PAGE + 1])

    def get(self, i):
        return self.pages[i]


def open_source(path, kind):
    if kind == "pdf":
        return PdfSource(path)
    return LinesSource(path, kind)


# ----------------------------------------------------------------------------
# the per-document database
# ----------------------------------------------------------------------------
def open_db(ddir, mode):
    con = sqlite3.connect(os.path.join(ddir, "doc.sqlite"))
    if mode == "fts5":
        con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5("
                    "text, tokenize='unicode61 remove_diacritics 0')")
    else:
        con.execute("CREATE TABLE IF NOT EXISTS pages(page INTEGER PRIMARY KEY, text TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS pstat("
                "page INTEGER PRIMARY KEY, chars INTEGER, err INTEGER)")
    con.commit()
    return con


def db_pages_done(con):
    row = con.execute("SELECT COALESCE(MAX(page), 0) FROM pstat").fetchone()
    return int(row[0])


def db_insert(con, mode, page, text, err):
    if mode == "fts5":
        con.execute("INSERT INTO fts(rowid, text) VALUES (?, ?)", (page, text))
    else:
        con.execute("INSERT OR REPLACE INTO pages(page, text) VALUES (?, ?)", (page, text))
    con.execute("INSERT OR REPLACE INTO pstat(page, chars, err) VALUES (?, ?, ?)",
                (page, len(text), err))


def db_page_text(con, mode, page):
    if mode == "fts5":
        row = con.execute("SELECT text FROM fts WHERE rowid = ?", (page,)).fetchone()
    else:
        row = con.execute("SELECT text FROM pages WHERE page = ?", (page,)).fetchone()
    return row[0] if row else None


def classify(total, done, empty):
    if total <= 0:
        return "error", "the document has no pages or no text"
    if done < total:
        return "incomplete", "indexed %d of %d pages" % (done, total)
    if empty == 0:
        return "ok", ""
    if float(empty) / total >= OCR_SHARE:
        return "needs_ocr", "%d of %d pages have no extractable text" % (empty, total)
    return "partial_text", "%d of %d pages have no extractable text" % (empty, total)


# ----------------------------------------------------------------------------
# build
# ----------------------------------------------------------------------------
def copy_doc_dir(src, dst):
    tmp = dst + ".tmp"
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp)
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    os.replace(tmp, dst)


def build_doc(path, root, cache_dir, deadline, force):
    """Index one file. Returns (meta, source) where source is built, unchanged or cache."""
    kind = kind_of(path)
    sha = sha256_file(path)
    doc_id = sha[:16]
    ddir = os.path.join(root, doc_id)
    meta_path = os.path.join(ddir, "meta.json")
    meta = read_json(meta_path)
    if force and os.path.isdir(ddir):
        shutil.rmtree(ddir)
        meta = None
    if meta and meta.get("sha256") == sha and meta.get("status") in COMPLETE_STATUSES:
        return meta, "unchanged"
    if meta and meta.get("status") == "error":
        shutil.rmtree(ddir, ignore_errors=True)
        meta = None
    if not meta and cache_dir:
        cdir = os.path.join(cache_dir, doc_id)
        cmeta = read_json(os.path.join(cdir, "meta.json"))
        if (cmeta and cmeta.get("sha256") == sha and cmeta.get("status") in COMPLETE_STATUSES
                and os.path.isfile(os.path.join(cdir, "doc.sqlite"))):
            os.makedirs(root, exist_ok=True)
            copy_doc_dir(cdir, ddir)
            return cmeta, "cache"
    os.makedirs(ddir, exist_ok=True)
    base = {"schema_version": SCHEMA_VERSION, "id": doc_id, "name": os.path.basename(path),
            "size": os.path.getsize(path), "sha256": sha, "kind": kind}
    try:
        src = open_source(path, kind)
    except DocError as e:
        meta = dict(base, status="error", status_reason=str(e), pages=0, pages_done=0,
                    mode="none", empty_count=0, empty_pages=[], error_count=0, outline=[],
                    page_unit="page", built=now())
        write_json(meta_path, meta)
        return meta, "built"
    mode = (meta or {}).get("mode") or ("fts5" if has_fts5() else "scan")
    try:
        con = open_db(ddir, mode)
        done = db_pages_done(con)
    except sqlite3.Error:
        shutil.rmtree(ddir, ignore_errors=True)
        os.makedirs(ddir, exist_ok=True)
        con = open_db(ddir, mode)
        done = 0
    total = src.total
    i = done
    while i < total:
        if deadline and time.time() > deadline:
            break
        err = 0
        try:
            text = clean_text(src.get(i)) if kind == "pdf" else src.get(i)
        except Exception:
            text, err = "", 1
        db_insert(con, mode, i + 1, text, err)
        i += 1
        if i % COMMIT_EVERY == 0:
            con.commit()
            if total >= 500:
                sys.stderr.write("PROGRESS %s page=%d/%d\n" % (base["name"], i, total))
                sys.stderr.flush()
    con.commit()
    empty_rows = con.execute("SELECT page FROM pstat WHERE chars < ? ORDER BY page LIMIT ?",
                             (MIN_TEXT_CHARS, EMPTY_LIST_CAP)).fetchall()
    empty = con.execute("SELECT COUNT(*) FROM pstat WHERE chars < ?",
                        (MIN_TEXT_CHARS,)).fetchone()[0]
    errors = con.execute("SELECT COUNT(*) FROM pstat WHERE err = 1").fetchone()[0]
    con.close()
    status, reason = classify(total, i, empty)
    meta = dict(base, status=status, status_reason=reason, pages=total, pages_done=i,
                mode=mode, empty_count=int(empty), empty_pages=[r[0] for r in empty_rows],
                error_count=int(errors), outline=src.outline, title=src.title,
                page_unit=src.unit, built=now())
    write_json(meta_path, meta)
    if cache_dir and status in COMPLETE_STATUSES:
        cdir = os.path.join(cache_dir, doc_id)
        if not os.path.isfile(os.path.join(cdir, "meta.json")):
            try:
                os.makedirs(cache_dir, exist_ok=True)
                copy_doc_dir(ddir, cdir)
            except OSError as e:
                sys.stderr.write("WARN: could not write the cache entry %s: %s\n" % (cdir, e))
    return meta, "built"


def collect_files(paths, max_files):
    """(files, skipped, over_cap) for the given files and folders."""
    files, skipped, state = [], [], {"over_cap": 0, "skipped_total": 0}

    def skip(path, reason):
        state["skipped_total"] += 1
        if len(skipped) < SKIPPED_CAP:
            skipped.append({"path": path, "reason": reason})

    def consider(path):
        kind = kind_of(path)
        if kind in ("pdf", "html", "text"):
            if len(files) >= max_files:
                state["over_cap"] += 1
                skip(path, "over the --max-files limit (%d)" % max_files)
            else:
                files.append(path)
        elif kind == "table":
            skip(path, "BOM or netlist table: not page-indexed; parse it with "
                       "'fpoc.py inputs tables build'")
        else:
            skip(path, "unsupported file type (%s)" % (os.path.splitext(path)[1] or "none"))

    for p in paths:
        p = os.path.abspath(p)
        if os.path.isfile(p):
            consider(p)
        elif os.path.isdir(p):
            for dirpath, dirs, names in os.walk(p):
                dirs[:] = sorted(d for d in dirs
                                 if d not in SKIP_DIRS and not d.startswith("."))
                for n in sorted(names):
                    if not n.startswith("."):
                        consider(os.path.join(dirpath, n))
        else:
            raise DocError("path does not exist: %s" % p)
    return files, skipped, state


def merge_doc(index, root, meta, path, role, source):
    """Add or update one document in the index; drop an older id of the same path."""
    docs = index["docs"]
    for e in list(docs):
        if e["id"] != meta["id"] and path in e.get("paths", []):
            e["paths"] = [x for x in e["paths"] if x != path]
            if not e["paths"]:
                docs.remove(e)
                shutil.rmtree(os.path.join(root, e["id"]), ignore_errors=True)
    entry = next((e for e in docs if e["id"] == meta["id"]), None)
    if entry is None:
        entry = {"id": meta["id"], "paths": [], "roles": []}
        docs.append(entry)
    if path not in entry["paths"]:
        entry["paths"].append(path)
    if role and role not in entry["roles"]:
        entry["roles"].append(role)
    for key in ("name", "kind", "size", "sha256", "status", "status_reason", "pages",
                "pages_done", "empty_count", "mode", "page_unit"):
        entry[key] = meta.get(key)
    entry["source"] = source
    return entry


def print_doc_line(n, entry):
    say("DOC[%d]=%s name=%s kind=%s pages=%s/%s status=%s source=%s roles=%s" % (
        n, entry["id"], entry["name"], entry["kind"], entry.get("pages_done"),
        entry.get("pages"), entry["status"], entry.get("source", "-"),
        ",".join(entry.get("roles") or []) or "-"))


def print_attention(index):
    for e in index["docs"]:
        st = e["status"]
        if st == "ok":
            continue
        if st == "needs_ocr":
            say("WARN: %s: %s. It needs OCR or a text export; ask the user for text, a BOM or "
                "a netlist. Facts taken from it are not verified." % (e["name"], e["status_reason"]))
        elif st == "partial_text":
            meta = read_json(os.path.join(INDEX_ROOT_HINT[0], e["id"], "meta.json")) or {}
            pages = ",".join(str(p) for p in (meta.get("empty_pages") or [])[:12])
            say("WARN: %s: %s (pages %s%s)" % (
                e["name"], e["status_reason"], pages, "..." if e["empty_count"] > 12 else ""))
        elif st == "incomplete":
            say("WARN: %s: build not finished (%s); run the same build command again"
                % (e["name"], e["status_reason"]))
        else:
            say("WARN: %s: %s" % (e["name"], e["status_reason"]))


INDEX_ROOT_HINT = [""]


def overall_result(index, pending=0):
    if pending or any(e["status"] == "incomplete" for e in index["docs"]):
        return "incomplete"
    if not index["docs"]:
        return "none"
    if any(e["status"] in ATTENTION_STATUSES for e in index["docs"]):
        return "warn"
    return "pass"


def print_summary(index, pending=0):
    docs = index["docs"]
    say("INDEX_DOCS=%d" % len(docs))
    say("INDEX_PAGES=%d" % sum(int(e.get("pages_done") or 0) for e in docs))
    say("INDEX_OK=%d" % sum(1 for e in docs if e["status"] == "ok"))
    say("INDEX_ATTENTION=%d" % sum(1 for e in docs if e["status"] in ATTENTION_STATUSES))
    say("INDEX_SKIPPED=%d" % int(index.get("skipped_total") or 0))
    result = overall_result(index, pending)
    say("INDEX_RESULT=%s" % result)
    return result


def cmd_build(args):
    paths = args.paths
    try:
        files, skipped, state = collect_files(paths, args.max_files)
    except DocError as e:
        say("ERROR[PATH]: %s" % e)
        return EXIT_USAGE
    if any(kind_of(f) == "pdf" for f in files):
        try:
            import pypdf  # noqa: F401
        except ImportError:
            say("ERROR[PYPDF_MISSING]: reading PDF files needs the pypdf package")
            say("HINT=pip install pypdf")
            return EXIT_LIB
    out = args.out
    root = index_root(out)
    INDEX_ROOT_HINT[0] = root
    os.makedirs(root, exist_ok=True)
    index = load_index(out) or {"docs": [], "skipped": [], "skipped_total": 0}
    cache = os.path.abspath(args.cache) if args.cache else None
    deadline = (time.time() + args.budget_seconds) if args.budget_seconds else 0
    say("INDEX_DIR=%s" % os.path.abspath(root))
    if cache:
        say("INDEX_CACHE=%s" % cache)
    say("FILES_FOUND=%d" % len(files))
    pending = 0
    for n, path in enumerate(files):
        if deadline and time.time() > deadline:
            pending = len(files) - n
            break
        meta, source = build_doc(path, root, cache, deadline, args.force)
        merge_doc(index, root, meta, path, args.role, source)
        save_index(out, index)
    known = set((s["path"], s["reason"]) for s in index.get("skipped", []))
    for s in skipped:
        if (s["path"], s["reason"]) not in known and len(index["skipped"]) < SKIPPED_CAP:
            index["skipped"].append(s)
    # the count is kept per role, so running the same build again does not count twice
    by_role = index.setdefault("skipped_by_role", {})
    by_role[args.role or "docs"] = state["skipped_total"]
    index["skipped_total"] = sum(int(v) for v in by_role.values())
    save_index(out, index)
    for n, e in enumerate(index["docs"], 1):
        print_doc_line(n, e)
    for s in skipped[:10]:
        say("SKIPPED: %s: %s" % (s["path"], s["reason"]))
    if state["skipped_total"] > 10:
        say("SKIPPED_MORE=%d" % (state["skipped_total"] - 10))
    if state["over_cap"]:
        say("WARN: %d file(s) were left out by --max-files %d; raise it or index a "
            "narrower folder" % (state["over_cap"], args.max_files))
    print_attention(index)
    result = print_summary(index, pending)
    if result == "incomplete":
        say("PENDING_FILES=%d" % pending)
        say("NEXT=run the same build command again to continue")
        return EXIT_INCOMPLETE
    return EXIT_OK


# ----------------------------------------------------------------------------
# documents by reference
# ----------------------------------------------------------------------------
def resolve_doc(index, ref):
    """(entry, None) for an id, a unique id prefix or a unique file name; else (None, why)."""
    ref = str(ref).strip()
    docs = index.get("docs") or []
    if not ref:
        return None, "empty document reference"
    for e in docs:
        if e["id"] == ref:
            return e, None
    low = ref.lower()
    if len(low) >= 4:
        pref = [e for e in docs if e["id"].startswith(low)]
        if len(pref) == 1:
            return pref[0], None
        if len(pref) > 1:
            return None, "ambiguous document id '%s'" % ref
    named = [e for e in docs if e["name"].lower() == low]
    if len(named) == 1:
        return named[0], None
    if len(named) > 1:
        return None, "ambiguous document name '%s' (use the id)" % ref
    return None, "unknown document '%s' (not in the index)" % ref


def check_page(entry, page):
    """None when the page exists in the index, else the reason."""
    if page is None:
        return "no page is given for '%s' (cite the page number)" % entry["name"]
    try:
        n = int(page)
    except (TypeError, ValueError):
        return "page '%s' is not a number" % (page,)
    if isinstance(page, bool) or n < 1:
        return "page %s is not a valid page number" % (page,)
    total = int(entry.get("pages") or 0)
    done = int(entry.get("pages_done") or 0)
    if entry.get("status") == "error":
        return "document '%s' could not be indexed (%s)" % (
            entry["name"], entry.get("status_reason") or "error")
    if n > total:
        return "page %d is beyond the end of '%s' (%d pages)" % (n, entry["name"], total)
    if n > done:
        return "page %d of '%s' is not indexed yet (%d of %d done)" % (
            n, entry["name"], done, total)
    return None


def iter_citations(obj, where="$"):
    """Every object that has a 'doc' and a 'page' (or 'pages') key."""
    if isinstance(obj, dict):
        doc = obj.get("doc")
        if doc is not None and not isinstance(doc, (dict, list)):
            if "page" in obj:
                yield where, doc, obj["page"]
            if isinstance(obj.get("pages"), list):
                for p in obj["pages"]:
                    yield where, doc, p
            if "page" not in obj and not isinstance(obj.get("pages"), list):
                yield where, doc, None   # a document is named but no page is given
        for key in sorted(obj, key=str):
            for item in iter_citations(obj[key], "%s.%s" % (where, key)):
                yield item
    elif isinstance(obj, list):
        for n, value in enumerate(obj):
            for item in iter_citations(value, "%s[%d]" % (where, n)):
                yield item


def check_citation_files(out, files):
    """(checked, errors) for the citations found in the given JSON files."""
    index = load_index(out)
    checked, errors = 0, []
    for path in files:
        if not os.path.isfile(path):
            continue
        data = read_json(path)
        if data is None:
            errors.append("%s: not valid JSON, citations were not checked" % path)
            continue
        for where, doc, page in iter_citations(data):
            checked += 1
            label = "%s %s" % (os.path.basename(path), where)
            if index is None:
                errors.append("%s: cites '%s' page %s but there is no input index "
                              "(run fpoc.py inputs build)" % (label, doc, page))
                continue
            entry, why = resolve_doc(index, doc)
            if entry is None:
                errors.append("%s: %s" % (label, why))
                continue
            why = check_page(entry, page)
            if why:
                errors.append("%s: %s" % (label, why))
    try:
        import inputs_tables  # noqa: WPS433 - late, the two modules import each other
        t_checked, t_errors = inputs_tables.check_table_citations(out, files)
        checked += t_checked
        errors.extend(t_errors)
    except ImportError:
        pass
    return checked, errors


def summarize(index):
    """Counts of an index, for the journal event."""
    docs = index.get("docs") or []
    by = {}
    for e in docs:
        by[e["status"]] = by.get(e["status"], 0) + 1
    return {"docs": len(docs), "pages": sum(int(e.get("pages_done") or 0) for e in docs),
            "ok": by.get("ok", 0), "partial_text": by.get("partial_text", 0),
            "needs_ocr": by.get("needs_ocr", 0), "incomplete": by.get("incomplete", 0),
            "error": by.get("error", 0)}


# ----------------------------------------------------------------------------
# status, search, page, outline, cite
# ----------------------------------------------------------------------------
def need_index(args):
    index = load_index(args.out)
    if index is None:
        say("ERROR[NO_INDEX]: no input index in %s (run: fpoc.py inputs build <docs folder>)"
            % index_root(args.out))
    return index


def cmd_status(args):
    index = need_index(args)
    if index is None:
        return EXIT_USAGE
    root = index_root(args.out)
    INDEX_ROOT_HINT[0] = root
    stale = 0
    for n, e in enumerate(index["docs"], 1):
        print_doc_line(n, e)
        if not os.path.isfile(os.path.join(root, e["id"], "doc.sqlite")):
            say("MISSING[%s]=the index data of '%s' is gone; run build again" % (e["id"], e["name"]))
            stale += 1
        if args.verify:
            path = (e.get("paths") or [""])[0]
            if not os.path.isfile(path):
                say("STALE[%s]=the file is gone: %s" % (e["id"], path))
                stale += 1
            elif sha256_file(path) != e["sha256"]:
                say("STALE[%s]=the file changed since it was indexed: %s" % (e["id"], path))
                stale += 1
    print_attention(index)
    print_summary(index)
    say("INDEX_STALE=%d" % stale)
    return EXIT_OK


def fts_query(query, any_term):
    parts = []
    for tok in re.findall(r'[^\s"]+', query):
        star = tok.endswith("*")
        tok = tok.rstrip("*").replace('"', "")
        if tok:
            parts.append('"%s"%s' % (tok, "*" if star else ""))
    return (" OR " if any_term else " ").join(parts)


def snippet_of(text, terms, width=70):
    flat = " ".join(text.split())
    low = flat.lower()
    pos = min([low.find(t) for t in terms if t and low.find(t) >= 0] or [0])
    start = max(0, pos - width)
    return ("..." if start else "") + flat[start:pos + width * 2] + "..."


def search_doc(root, entry, query, terms, any_term, limit):
    """[(score, page, snippet)] for one document; lower score is better."""
    ddir = os.path.join(root, entry["id"])
    if not os.path.isfile(os.path.join(ddir, "doc.sqlite")) or entry["status"] == "error":
        return []
    con = sqlite3.connect(os.path.join(ddir, "doc.sqlite"))
    hits = []
    try:
        if entry.get("mode") == "fts5":
            q = fts_query(query, any_term)
            rows = con.execute(
                "SELECT rowid, snippet(fts, 0, '[', ']', ' ... ', 16), bm25(fts) FROM fts "
                "WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?", (q, limit)).fetchall()
            hits = [(float(r[2]), int(r[0]), " ".join(str(r[1]).split())) for r in rows]
        else:
            for page, text in con.execute("SELECT page, text FROM pages ORDER BY page"):
                low = (text or "").lower()
                counts = [low.count(t) for t in terms]
                ok = any(counts) if any_term else all(counts)
                if ok:
                    hits.append((-float(sum(counts)), int(page), snippet_of(text, terms)))
            hits.sort()
            hits = hits[:limit]
    except sqlite3.Error as e:
        say("WARN: search failed in %s: %s" % (entry["name"], e))
    finally:
        con.close()
    return hits


def cmd_search(args):
    index = need_index(args)
    if index is None:
        return EXIT_USAGE
    terms = [t.lower().rstrip("*") for t in re.findall(r'[^\s"]+', args.query)]
    terms = [t for t in terms if t]
    if not terms:
        say("ERROR[QUERY]: the query has no search terms")
        return EXIT_USAGE
    docs = index["docs"]
    if args.doc:
        picked = []
        for ref in args.doc:
            entry, why = resolve_doc(index, ref)
            if entry is None:
                say("ERROR[DOC]: %s" % why)
                return EXIT_USAGE
            picked.append(entry)
        docs = picked
    if args.role:
        docs = [e for e in docs if args.role in (e.get("roles") or [])]
    root = index_root(args.out)
    allhits = []
    for e in docs:
        for score, page, snip in search_doc(root, e, args.query, terms, args.any, args.top):
            allhits.append((score, e, page, snip))
    allhits.sort(key=lambda h: (h[0], h[1]["name"], h[2]))
    say("SEARCH_QUERY=%s" % args.query)
    say("SEARCH_DOCS=%d" % len(docs))
    for n, (score, e, page, snip) in enumerate(allhits[:args.top], 1):
        say("HIT[%d]=doc=%s page=%d file=%s" % (n, e["id"], page, e["name"]))
        say("  SNIPPET: %s" % snip)
    say("SEARCH_HITS=%d" % min(len(allhits), args.top))
    return EXIT_OK


def cmd_page(args):
    index = need_index(args)
    if index is None:
        return EXIT_USAGE
    entry, why = resolve_doc(index, args.doc)
    if entry is None:
        say("ERROR[DOC]: %s" % why)
        return EXIT_USAGE
    last = args.to or args.page
    if last < args.page or last - args.page + 1 > PAGE_RANGE_CAP:
        say("ERROR[RANGE]: ask for at most %d pages at a time" % PAGE_RANGE_CAP)
        return EXIT_USAGE
    root = index_root(args.out)
    con = None
    try:
        for n in range(args.page, last + 1):
            why = check_page(entry, n)
            if why:
                say("ERROR[PAGE]: %s" % why)
                return EXIT_FAIL
            if con is None:
                con = sqlite3.connect(os.path.join(root, entry["id"], "doc.sqlite"))
            text = db_page_text(con, entry.get("mode"), n)
            say("PAGE_DOC=%s name=%s page=%d/%s unit=%s" % (
                entry["id"], entry["name"], n, entry.get("pages"), entry.get("page_unit")))
            if not (text or "").strip():
                say("PAGE_EMPTY=1 (no extractable text on this page; it may need OCR)")
            say("PAGE_TEXT_BEGIN")
            say(text or "")
            say("PAGE_TEXT_END")
    except (sqlite3.Error, OSError) as e:
        say("ERROR[DB]: cannot read the index data of '%s': %s" % (entry["name"], e))
        return EXIT_FAIL
    finally:
        if con is not None:
            con.close()
    return EXIT_OK


def cmd_outline(args):
    index = need_index(args)
    if index is None:
        return EXIT_USAGE
    entry, why = resolve_doc(index, args.doc)
    if entry is None:
        say("ERROR[DOC]: %s" % why)
        return EXIT_USAGE
    meta = read_json(os.path.join(index_root(args.out), entry["id"], "meta.json")) or {}
    items = meta.get("outline") or []
    if args.grep:
        needle = args.grep.lower()
        items = [i for i in items if needle in str(i[1]).lower()]
    say("OUTLINE_DOC=%s name=%s" % (entry["id"], entry["name"]))
    if meta.get("title"):
        say("DOC_TITLE=%s" % meta["title"])
    say("OUTLINE_COUNT=%d" % len(items))
    for n, (level, title, page) in enumerate(items[:args.max], 1):
        say("OUTLINE[%d]=level=%s page=%s title=%s" % (n, level, page if page else "?", title))
    if len(items) > args.max:
        say("OUTLINE_MORE=%d" % (len(items) - args.max))
    return EXIT_OK


def cmd_cite(args):
    index = need_index(args)
    if index is None:
        return EXIT_USAGE
    entry, why = resolve_doc(index, args.doc)
    if entry is not None:
        why = check_page(entry, args.page)
    if why:
        say("CITATION=bad")
        say("ERROR[CITATION]: %s" % why)
        return EXIT_FAIL
    say("CITATION=ok doc=%s name=%s page=%d" % (entry["id"], entry["name"], args.page))
    return EXIT_OK


def cmd_check_citations(args):
    checked, errors = check_citation_files(args.out, args.files)
    say("CITATIONS_CHECKED=%d" % checked)
    say("CITATION_ERRORS=%d" % len(errors))
    for e in errors:
        say("ERROR[CITATION]: %s" % e)
    say("RESULT=%s" % ("fail" if errors else "pass"))
    return EXIT_FAIL if errors else EXIT_OK


# ----------------------------------------------------------------------------
# command line
# ----------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(prog="inputs_index.py", description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("FPOC_OUT", "./output"),
                    help="the ./output folder of the run (default ./output)")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("build")
    p.add_argument("paths", nargs="+", help="files or folders to index")
    p.add_argument("--role", default="docs",
                   help="a label such as source_docs, target_docs, evk_design")
    p.add_argument("--cache", default=None, help="shared cache folder (set by the config)")
    p.add_argument("--budget-seconds", type=float, default=0.0,
                   help="stop after this long and report INDEX_RESULT=incomplete (resume by "
                        "running the same command again)")
    p.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    p.add_argument("--force", action="store_true", help="rebuild even when the file is unchanged")
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("status")
    p.add_argument("--verify", action="store_true", help="re-hash the source files")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--doc", action="append")
    p.add_argument("--role")
    p.add_argument("--top", type=int, default=8)
    p.add_argument("--any", action="store_true", help="match any term (default: all terms)")
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("page")
    p.add_argument("--doc", required=True)
    p.add_argument("--page", type=int, required=True)
    p.add_argument("--to", type=int, default=None)
    p.set_defaults(fn=cmd_page)

    p = sub.add_parser("outline")
    p.add_argument("--doc", required=True)
    p.add_argument("--grep")
    p.add_argument("--max", type=int, default=200)
    p.set_defaults(fn=cmd_outline)

    p = sub.add_parser("cite")
    p.add_argument("--doc", required=True)
    p.add_argument("--page", type=int, required=True)
    p.set_defaults(fn=cmd_cite)

    p = sub.add_parser("check-citations")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_check_citations)
    return ap


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return EXIT_USAGE
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
