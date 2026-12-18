#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
import argparse
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


CONFIG_NAME = "fpoc_config.json"
ARCHIVE_RE = re.compile(r"[.](zip|tar|tgz|tar.gz|tar.xz|tar.bz2)$", re.I)

# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def say(text="", err=False):
    stream = sys.stderr if err else sys.stdout
    line = text + "\n"
    try:
        stream.write(line)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        stream.write(line.encode(enc, "replace").decode(enc, "replace"))
    stream.flush()


def norm(path):
    return os.path.normcase(os.path.realpath(path))


def read_json(path):
    """(data, error). The error is a short text, or None."""
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f), None
    except (OSError, ValueError) as exc:
        return None, "%s: %s" % (path, exc)


def sdk_form(path):
    """'west_workspace' (.west + mcuxsdk), 'mcuxsdk_repo' (west.yml + examples + devices), or ''."""
    if os.path.isdir(os.path.join(path, ".west")) and os.path.isdir(os.path.join(path, "mcuxsdk")):
        return "west_workspace"
    if (os.path.isfile(os.path.join(path, "west.yml"))
            and os.path.isdir(os.path.join(path, "examples"))
            and os.path.isdir(os.path.join(path, "devices"))):
        return "mcuxsdk_repo"
    return ""


def map_repositories(entries):
    """MCUXpresso SDK entries of listRepositories (Zephyr and others are dropped)."""
    out = []
    seen = set()
    for e in entries:
        kind = str(e.get("type") or "")
        path = str(e.get("repoPath") or "")
        if not path or not kind.lower().startswith("mcuxpresso sdk"):
            continue
        if norm(path) in seen:
            continue
        seen.add(norm(path))
        out.append({"path": path, "version": str(e.get("version") or ""),
                    "name": os.path.basename(path.rstrip("/\\")), "exists": os.path.isdir(path)})
    return out


def repo_matches(a, b):
    """True when two paths name the same SDK: the outer folder and its inner mcuxsdk folder
    count as the same."""
    na, nb = norm(a), norm(b)
    if na == nb:
        return True
    return na == norm(os.path.join(b, "mcuxsdk")) or nb == norm(os.path.join(a, "mcuxsdk"))


def sdk_registered(sdk, repos_data):
    """The registered repository (dict) that matches the SDK path, or None."""
    for r in map_repositories(repos_data):
        if repo_matches(sdk, r["path"]):
            return r
    return None


def load_repos(path):
    """The repository entries from a saved listRepositories result (or the whole detect
    file). None when the file is missing or unreadable."""
    if not path:
        return None
    data, err = read_json(path)
    if err or data is None:
        return None
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict) and isinstance(data.get("repositories"), list):
        return [x for x in data["repositories"] if isinstance(x, dict)]
    return None

def sdk_repo_path(path):
    """The folder to hand to the MCUXpresso 'install local repository' tool."""
    if os.path.isdir(os.path.join(path, ".west")):
        return path
    parent = os.path.dirname(path.rstrip("/\\"))
    if os.path.basename(path.rstrip("/\\")) == "mcuxsdk" and os.path.isdir(
            os.path.join(parent, ".west")):
        return parent
    return path


def check_sdk(sdk, repos, workspace=None):
    """Pure core of sdk-check. repos is a list of listRepositories entries or None (no
    MCUXpresso server). Returns a dict with state, action and details."""
    res = {"sdk": sdk or "", "state": "missing", "action": "ask", "repo_path": "", "archive": "",
           "registered_as": "", "version": "", "mcp": "available" if repos is not None else "none"}
    exists = bool(sdk) and os.path.isdir(sdk)
    archives = []
    if workspace and os.path.isdir(workspace):
        archives = [os.path.join(workspace, f) for f in os.listdir(workspace) if ARCHIVE_RE.search(f)]
    if repos is not None and sdk:
        reg = sdk_registered(sdk, repos)
        if reg:
            res.update(state="registered", action="none", registered_as=reg["path"],
                       version=reg["version"])
            return res
    if exists and not sdk_form(sdk) and not sdk_form(sdk_repo_path(sdk)):
        res.update(state="not_sdk", action="ask")
        return res
    if repos is None:
        if exists:
            res.update(state="local_unchecked", action="warn_no_mcp",
                       repo_path=sdk_repo_path(sdk))
        elif len(archives) == 1:
            res.update(state="archive", action="warn_no_mcp", archive=archives[0])
        else:
            res.update(state="missing", action="warn_no_mcp")
        return res
    if exists:
        res.update(state="local_unregistered", action="install_local_repo",
                   repo_path=sdk_repo_path(sdk))
    elif len(archives) == 1:
        res.update(state="archive", action="install_local_archive", archive=archives[0])
    elif len(archives) > 1:
        res.update(state="archive", action="ask")
    else:
        res.update(state="missing", action="offer_download")
    return res


def cmd_sdk_check(args):
    sdk = args.sdk
    workspace = args.workspace
    if args.config:
        cfg, err = read_json(args.config)
        if err or not isinstance(cfg, dict):
            say("ERROR: cannot read the config: %s" % (err or "the root must be an object"),
                err=True)
            return 2
        inputs = cfg.get("inputs") if isinstance(cfg.get("inputs"), dict) else {}
        sdk = sdk or inputs.get("evk_sdk")
        workspace = workspace or os.path.dirname(os.path.abspath(args.config))
    if not (sdk or args.config):
        say("ERROR: give --config or --sdk", err=True)
        return 2
    repos = load_repos(args.repos)
    res = check_sdk(sdk, repos, workspace)
    say("SDK_PATH=%s" % res["sdk"])
    say("SDK_MCP=%s" % res["mcp"])
    say("SDK_STATE=%s" % res["state"])
    say("SDK_ACTION=%s" % res["action"])
    if res["repo_path"]:
        say("SDK_REPO_PATH=%s" % res["repo_path"])
    if res["archive"]:
        say("SDK_ARCHIVE=%s" % res["archive"])
    if res["registered_as"]:
        say("SDK_REGISTERED_AS=%s" % res["registered_as"])
        say("SDK_VERSION=%s" % res["version"])
    return 0



def main():
    from pathlib import Path
    from validate_artifact import validate, read
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('find')
    draft = commands.add_parser('draft')
    for key in ('board', 'core', 'demo-name', 'sdk'):
        draft.add_argument('--' + key, required=True)
    draft.add_argument('--feature', nargs=3, action='append', required=True,
                       metavar=('ID', 'DESCRIPTION', 'ACCEPTANCE'))
    draft.add_argument('--out', default='fpoc_config.draft.json')
    docs = draft.add_mutually_exclusive_group()
    docs.add_argument('--document', action='append', help='Planning file or folder, repeat as needed')
    docs.add_argument('--no-documents', action='store_true', help='User confirmed no extra planning documents')
    write = commands.add_parser('write')
    write.add_argument('--draft', default='fpoc_config.draft.json')
    sdk = commands.add_parser('sdk-check')
    for key in ('sdk', 'config', 'repos', 'workspace'):
        sdk.add_argument('--' + key)
    args = parser.parse_args()
    try:
        if args.command == 'sdk-check':
            return cmd_sdk_check(args)
        if args.command == 'find':
            validate(read(CONFIG_NAME), 'fpoc_config')
            print(Path(CONFIG_NAME).resolve())
            return 0
        if args.command == 'draft':
            data = dict(project=dict(demo_name=args.demo_name),
                        target=dict(board=args.board, core=args.core),
                        inputs=dict(evk_sdk=str(Path(args.sdk).resolve())),
                        features=[dict(id=i, description=d, acceptance=a) for i, d, a in args.feature])
            if args.document or args.no_documents:
                data['inputs']['planning_docs'] = args.document or []
            if not args.no_documents:
                for name, folder in [('target_docs', 'target_board_docs'), ('requirements', 'requirements')]:
                    if Path(folder).is_dir():
                        data['inputs'][name] = folder
            dest = args.out
        else:
            data, dest = read(args.draft), CONFIG_NAME
        validate(data, 'fpoc_config')
        with open(dest, 'x', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
            f.write('\n')
        print(Path(dest).resolve())
        return 0
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    sys.exit(main())
