"""Track approved local documents through feasibility and implementation review."""
from pathlib import Path

import inputs_index
from validate_artifact import require


def sources(cfg):
    inputs = cfg['inputs']
    roots = list(inputs.get('planning_docs', []))
    roots.extend(inputs[key] for key in ('requirements', 'target_docs', 'evk_design') if key in inputs)
    roots.extend(item['docs'] for item in cfg.get('additional_hardware', []) if 'docs' in item)
    roots.extend(cfg.get('guidelines', {}).get('files', []))
    require(roots or 'planning_docs' in inputs,
            'Ask about planning documents in Phase 0. Set inputs.planning_docs to paths or [] if declined.')
    tables = {Path(inputs[key]).resolve() for key in ('target_bom', 'target_netlist') if key in inputs}
    files = set()
    for root in roots:
        try:
            paths, skipped, state = inputs_index.collect_files([root], inputs_index.DEFAULT_MAX_FILES)
        except inputs_index.DocError as exc:
            raise ValueError(str(exc)) from exc
        require(len(skipped) == state['skipped_total'], f'Too many skipped inputs in {root}. Narrow the folder.')
        for item in skipped:
            path = item['path']
            if inputs_index.kind_of(path) == 'table' and Path(path).resolve() in tables:
                continue
            raise ValueError(f"Cannot index {path}: {item['reason']}. Configure BOM/netlist paths "
                             "separately or select individual documents.")
        require(paths, f'No planning documents found in {root}')
        files.update(paths)
    return sorted(files)


def inventory(cfg, out, run):
    files = sources(cfg)
    if not files:
        return []
    args = ['inputs_index.py', '--out', out, 'build', '--role', 'planning']
    cache = cfg.get('index', {}).get('cache_dir')
    if cache:
        args.extend(['--cache', cache])
    # Keep command lines short on Windows, including for deeply nested manuals.
    for offset in range(0, len(files), 32):
        run(*args, *files[offset:offset + 32])
    index = inputs_index.load_index(out)
    entries = {path: doc for doc in index['docs'] for path in doc['paths']}
    result = []
    for path in files:
        doc = entries.get(path)
        require(doc and doc['status'] in inputs_index.COMPLETE_STATUSES and doc['pages'],
                f'Cannot index {path}. Supply a readable copy.')
        result.append(dict(path=path, **{k: doc[k] for k in ('id', 'sha256', 'pages', 'status')}))
    return result


def check_review(docs, rows):
    by_id = {doc['id']: doc for doc in docs}
    require(len({row['id'] for row in rows}) == len(rows), 'Duplicate document finding ID')
    for row in rows:
        doc = by_id.get(row['doc'])
        require(doc and row['page'] <= doc['pages'], f"Invalid document or page for {row['id']}")
    missing = set(by_id) - {row['doc'] for row in rows}
    require(not missing, 'Missing review for ' + ', '.join(sorted(missing)))


def trace(docs, rows, features):
    findings = {row['id']: row for row in rows}
    names = {doc['id']: Path(doc['path']).name for doc in docs}
    covered = set()
    lines = []
    for feature in features:
        for key, decision in feature.get('document_decisions', {}).items():
            require(key in findings, f'Unknown document finding {key}')
            row = findings[key]
            covered.add(key)
            lines.append(f"- [{key}] {names[row['doc']]} ({row['doc']}), p. {row['page']} "
                         f"— {row['finding']} → {feature['id']} — {decision}")
    missing = set(findings) - covered
    require(not missing, 'Missing planning decisions for ' + ', '.join(sorted(missing)))
    return '\n'.join(lines)
