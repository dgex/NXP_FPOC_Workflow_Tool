"""Run the single FPOC phase sequence from an FAE workspace."""
import argparse
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path

import inputs_sdk
import journal
from validate_artifact import REF, coverage, read, require, validate

HERE = Path(__file__).resolve().parent
PIN = HERE.parents[1] / 'fpoc-pin-clock-config' / 'scripts'
CONFIG = Path('fpoc_config.json')
OUT = Path('output')
PHASES = journal.PHASES


def run(script, *args):
    subprocess.run([sys.executable, HERE / script, *args], check=True)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def digest(path):
    require(path.is_file() and path.stat().st_size, f'Missing or empty file: {path}')
    return journal.sha256_file(path)


def verify_files(files):
    for name, expected in files.items():
        require(digest(Path(name)) == expected, f'Changed since review: {name}')


def build(project, cfg, root, clean=False):
    run('fpoc.py', 'build', project, 'debug', '--fpoc-config', CONFIG, *(['--clean-first'] if clean else []))
    folder = project / 'debug'
    cache = (folder / 'CMakeCache.txt').read_text(encoding='utf-8')
    values = dict(re.findall(r'^(board|core_id|SdkRootDirPath):[^=]*=(.*)$', cache, re.M))
    target = cfg['target']
    require(values.get('board') == target['board'], 'Built for a different board')
    require(values.get('core_id', 'single') == target['core'], 'Built for a different core')
    require(Path(values.get('SdkRootDirPath', '')).resolve() == root, 'Wrong SDK in build')
    return folder / 'compile_commands.json'


def board_files(commands):
    files = {}
    for row in read(commands):
        path = (Path(row['directory']) / row['file']).resolve()
        if path.name in ('pin_mux.c', 'clock_config.c'):
            require(path.name not in files or files[path.name] == path,
                    f'Ambiguous board configuration: {path.name}')
            files[path.name] = path
    require(len(files) == 2, 'Compile the selected pin_mux.c and clock_config.c')
    return files


def check_board(commands, manifest):
    files = board_files(commands)
    pins = read(OUT / 'pin_info.json')
    require(isinstance(pins, list), 'Expected pin_info array')
    actual = set()
    for row in pins:
        require(isinstance(row, dict) and isinstance(row.get('ip'), str) and row['ip'].strip()
                and isinstance(row.get('pins'), list) and row['pins'], 'Invalid pin_info entry')
        actual.update((pin, row['ip']) for pin in row['pins'])
    planned = {(p['to_pin'], p['peripheral']) for p in manifest['board_map']['pin_map']}
    require(actual == planned, 'Pin or peripheral differs from approved plan')
    args = ['--manifest', OUT / 'fpoc_manifest.json']
    run(PIN / 'pin_check.py', '--pin-info', OUT / 'pin_info.json',
        '--pin-mux', files['pin_mux.c'], *args)
    run(PIN / 'clock_check.py', '--config-dir', files['clock_config.c'].parent, *args)
    return [p for f in files.values() for p in (f, f.with_suffix('.h'))]


def matrix(rows, features, project, evidence):
    coverage(rows, features)
    status = 'verified'
    lines = ['# Functional validation', '', '| Requirement | Acceptance | Implementation | Hardware | Evidence |',
             '|---|---|---|---|---|']
    for row in rows:
        source = (project / row['implementation']).resolve()
        require(project.resolve() in source.parents, 'Implementation must belong to the project')
        digest(source)
        if row['status'] == 'pending':
            status = 'pending'
        else:
            proof = (OUT / row['evidence']).resolve()
            require((OUT / 'debug').resolve() in proof.parents, 'Expected evidence under output/debug/')
            evidence.append(proof)
            require(row['status'] != 'failed', 'Failed requirement: ' + row['id'])
        feature = next(f for f in features if f['id'] == row['id'])
        cells = [row['id'], feature['acceptance'], row['implementation'], row['status'], row['evidence']]
        lines.append('| ' + ' | '.join(c.replace('|', '&#124;').replace('\n', ' ') for c in cells) + ' |')
    (OUT / 'validation.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return status


def register_plan(manifest):
    mapping = manifest['board_map']
    required = {('pin', p['to_pin']) for p in mapping['pin_map']}
    required.update(('clock', c['target']['id']) for c in mapping['clock_map'])
    checks = manifest.get('register_checks', [])
    require({(c['kind'], c['id']) for c in checks} == required,
            'Cover each approved pin and clock with register checks')
    for check in checks:
        require(not check['expected'] & ~check['mask'], 'Expected bits outside register mask')
    return checks


def check_bringup(data, manifest, project, answer):
    require(isinstance(data, dict), 'Expected bring-up object')
    if data.get('status') == 'pending':
        require(set(data) == {'status', 'reason'} and isinstance(data['reason'], str)
                and data['reason'].strip(), 'Pending requires a reason and no readings')
        require(answer == 'pending-acknowledged', 'FAE must acknowledge pending bring-up')
        return 'pending'
    require(data.get('status') == 'captured' and answer == 'approved',
            'Require authorized capture and FAE review')
    checks = register_plan(manifest)
    require(data.get('target') == manifest['target'], 'Wrong bring-up target')
    for field in ('probe', 'breakpoint'):
        require(isinstance(data.get(field), str) and data[field].strip(), 'Missing ' + field)
    from fpoc import find_artifact
    image = find_artifact(str(project / 'debug'))
    require(image and data.get('sha256') == digest(Path(image)), 'Wrong bring-up image')
    values = data.get('readings')
    require(isinstance(values, dict) and set(values) == {c['register'] for c in checks},
            'Capture each planned register')
    for check in checks:
        name = check['register']
        value = values[name]
        require(type(value) is int and 0 <= value <= 0xffffffff, 'Invalid reading for ' + name)
        actual = value & check['mask']
        require(actual == check['expected'],
                f"{name} for {check['id']}: got {actual:#x}, expected {check['expected']:#x}")
    return 'verified'


def phase_check(phase, cfg, project, root, answer):
    paths = []
    result = {}

    def artifact(name, folder=OUT):
        file = folder / (name + '.json')
        paths.append(file)
        return validate(read(file), name)

    def report(name):
        path = OUT / name
        paths.append(path)
        text = path.read_text(encoding='utf-8').strip()
        require(text, f'Empty report: {path}')
        return text

    if phase == '0':
        require(answer == 'approved', 'Record FAE approval of the configuration')
        run('fpoc.py', 'env', '--config', CONFIG)
        run('fpoc.py', 'inputs', 'sdk', 'build', '--sdk', root)
        idx = inputs_sdk.load_sdk_index(str(OUT))
        board = idx['boards'].get(cfg['target']['board'])
        require(board, 'Unknown SDK board ID')
        require(cfg['target']['core'] in (board['cores'] or ['single']), 'Unknown board core')
        paths.extend([CONFIG, Path(inputs_sdk.index_path(str(OUT)))])
        result['sdk'] = journal.sdk_fingerprint(root)
        save(OUT / 'analysis/feature_inventory.json', {'features': cfg['features']})
    elif phase == '1':
        analysis = OUT / 'analysis'
        features = artifact('feature_inventory', analysis)
        require(features['features'] == cfg['features'], 'Requirements changed')
        items = artifact('hardware_inventory', analysis)['items']
        for extra in cfg.get('additional_hardware', []):
            require(any(i['name'] == extra['name'] for i in items), 'Missing hardware: ' + extra['name'])
        connections = artifact('net_pin_map', analysis)['connections']
        import inputs_tables
        for fact in items + connections:
            kind = fact['reliability']
            expected = {'document': 'doc', 'pdf_unreliable': 'doc', 'netlist': 'netlist', 'bom': 'bom'}
            if kind in expected:
                require(expected[kind] in inputs_tables.cite_kinds(fact), 'Missing citation for ' + kind)
        run('fpoc.py', 'inputs', 'check-citations', *paths[1:])
        run('fpoc.py', 'inputs', 'unverified')
        if (OUT / 'unverified_facts.md').exists():
            paths.append(OUT / 'unverified_facts.md')
    elif phase == '2':
        text = report('feasibility.md')
        verdict = re.findall(r'^Verdict: (.+)$', text, re.M)
        require(verdict in (['FEASIBLE'], ['FEASIBLE WITH MITIGATIONS']), 'Resolve feasibility first')
    elif phase == '3':
        plan = artifact('application_plan')
        coverage(plan['features'], cfg['features'])
        idx = inputs_sdk.load_sdk_index(str(OUT))
        require(any(ex['path'] == plan['baseline'] and inputs_sdk.supports(idx, ex, cfg['target']['board'])
                    for ex in idx['examples']), 'Select a board-supported example')
        run('guidelines.py', 'resolve', '--config', CONFIG)
        paths.append(OUT / 'effective_guidelines.md')
    elif phase == '4':
        manifest = artifact('fpoc_manifest')
        require(manifest['target'] == cfg['target'] and
                manifest['application'] == read(OUT / 'application_plan.json'), 'Manifest differs from plan')
        if 'Verdict: FEASIBLE WITH MITIGATIONS' in (OUT / 'feasibility.md').read_text(encoding='utf-8'):
            require(manifest['capability_gaps'], 'Include mitigations')
        connections = read(OUT / 'analysis/net_pin_map.json')['connections']
        mapping = manifest['board_map']['pin_map']
        require(len({row['to_pin'] for row in mapping}) == len(mapping), 'Conflicting pin assignments')
        known = {(row['pin'], row['net']) for row in connections}
        require(all((row['to_pin'], row['net']) in known for row in mapping),
                'Pin plan lacks matching board evidence')
        if 'register_checks' in manifest:
            register_plan(manifest)
        report('fpoc_plan.md')
        require(answer == 'approved', 'Record plan approval including mitigations and unverified facts')
    elif phase == '5':
        for name in ('CMakeLists.txt', 'CMakePresets.json', 'mcux_include.json'):
            digest(project / name)
        build(project, cfg, root)
    elif phase in ('6', '7'):
        commands = build(project, cfg, root, clean=phase == '7')
        paths.extend(check_board(commands, read(OUT / 'fpoc_manifest.json')))
        paths.append(OUT / 'pin_info.json')
        if phase == '7':
            for check in ('stub_scan', 'warning_gate', 'check_registration'):
                run(check + '.py', '--project', project)
            if (OUT / 'deviations.md').exists():
                run('deviations.py', 'list')
                paths.append(OUT / 'deviations.md')
            report('implementation_log.md')
            from fpoc import find_artifact
            paths.extend([commands, commands.parent / 'build.log', Path(find_artifact(str(commands.parent)))])
            result['tree'] = journal.tree_hash(project, True)
    elif phase == '6.5':
        capture = OUT / 'debug/bringup.json'
        paths.append(capture)
        result['bringup'] = check_bringup(read(capture), artifact('fpoc_manifest'), project, answer)
    elif phase == '7.5':
        rows = artifact('validation')['results']
        result['validation'] = matrix(rows, cfg['features'], project, paths)
        paths.append(OUT / 'validation.md')
        expected = 'approved' if result['validation'] == 'verified' else 'pending-acknowledged'
        require(answer == expected, 'Record FAE sign-off or explicit acknowledgement of pending hardware tests')
    elif phase == '8':
        report(project.name + '/README.md')
        report('demonstration.md')
    elif phase == '9' and cfg.get('memory', {}).get('enabled'):
        report('lessons.md')
    if answer:
        result['approval'] = answer
    result['files'] = {str(path): digest(path) for path in paths}
    return result


def execute(args):
    cfg = validate(read(CONFIG), 'fpoc_config')
    sdk, _, why = inputs_sdk.find_sdk_root(cfg['inputs']['evk_sdk'])
    require(sdk, why)
    root = Path(sdk).resolve()
    sdk_folder = Path(cfg['inputs']['evk_sdk']).resolve()
    require(sdk_folder not in OUT.resolve().parents, 'Use a workspace outside the SDK')
    project = OUT / cfg['project']['demo_name']
    require(root != OUT.resolve() and root not in OUT.resolve().parents and OUT.resolve() not in root.parents
            and not OUT.is_symlink() and not project.is_symlink(), 'Keep output separate from the SDK')
    j = journal.Journal(OUT)
    guard = journal.Journal(OUT)
    guard.lock_path += ".workflow"
    with guard.locked():
        events, errors, torn = j.read()
        require(not errors and not torn, 'Damaged journal: ' + str(errors))
        if args.action == 'start':
            require(not events, 'Already started. Use status')
            require(args.accept_notice, 'Read references/disclaimer.md and record Continue')
            events.append(j.append('run.init', payload={'evk_sdk': str(root), 'project': str(project),
                                                       'run_id': uuid.uuid4().hex,
                                                       'scrub_terms': cfg.get('memory', {}).get('scrub_terms', []),
                                                       'notice': digest(REF / 'disclaimer.md')}))
        require(events, 'Run workflow start first')
        if args.action == 'advance' and args.phase == '0' and journal.run_paths(events).get('project') != str(project):
            raise ValueError('Use a separate workspace for a different demo name')
        done = journal.completed(events)
        if args.action == 'reopen':
            require(args.phase in done, 'Choose a completed phase to reopen')
            events.append(j.append('reopen', args.phase))
            done = journal.completed(events)
        for key, value in done.items():
            verify_files(value['files'])
            if key == '0':
                require(value['sdk'] == journal.sdk_fingerprint(root), 'SDK changed. Reopen phase 0')
            if key == '7':
                require(value['tree'] == journal.tree_hash(project, True), 'Project changed. Reopen phase 7')
        state = journal.derive_state(events, OUT)
        phase = state['next_phase']
        if args.action == 'advance':
            require(args.phase == phase, 'Expected phase ' + phase)
            result = phase_check(phase, cfg, project, root, args.approval)
            j.append('phase.end', phase, result)
            state = read(j.state_path)
        print(json.dumps(state, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('start').add_argument('--accept-notice', action='store_true')
    commands.add_parser('status')
    for name in ('advance', 'reopen'):
        cmd = commands.add_parser(name)
        cmd.add_argument('phase', choices=PHASES)
        if name == 'advance':
            cmd.add_argument('--approval', choices=['approved', 'pending-acknowledged'])
    try:
        execute(parser.parse_args(argv))
    except (OSError, ValueError, KeyError, TypeError, journal.JournalError, subprocess.CalledProcessError) as exc:
        print('BLOCKED:', exc, file=sys.stderr)
        return 1
    return 0
