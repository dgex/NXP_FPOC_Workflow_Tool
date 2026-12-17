"""Install FPOC skills. Use --plan before --setup for a managed installation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp

HOSTS = {'vero': '.vero', 'copilot': '.copilot', 'codex': '.agents', 'claude': '.claude'}
SKILLS = ('fpoc-application-planner', 'fpoc-cortex-m-debug', 'fpoc', 'fpoc-installer',
          'fpoc-feasibility-assessor', 'fpoc-runtime-debug', 'fpoc-pin-clock-config')
SOURCE = Path(__file__).resolve().parent / 'skills'
BIN = Path('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def inventory(root):
    files = {}
    for p in root.rglob('*'):
        if p.is_symlink():
            raise ValueError(f'Review link {p}')
        if '__pycache__' not in p.parts and p.suffix != '.pyc' and p.is_file():
            files[p.relative_to(root)] = p
    return files


def hashes(root):
    return {key.as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for key, path in inventory(root).items()}


def detect_host():
    flags = {'codex': ('CODEX_THREAD_ID', 'CODEX_SHELL'),
             'claude': ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT'),
             'copilot': ('COPILOT_AGENT_SESSION_ID', 'GITHUB_COPILOT_CLI')}
    hosts = [host for host, keys in flags.items() if any(os.getenv(k) for k in keys)]
    if len(hosts) != 1:
        raise ValueError('Specify the active host: ' + ', '.join(HOSTS))
    return hosts[0]


def inspect(destination, managed=False, removing=False):
    state = destination / '.fpoc'
    record = state / 'skills.json'
    if destination.is_symlink():
        raise ValueError(f'Review linked skills folder {destination}')
    if state.is_symlink() or record.is_symlink() or (state.exists() and not record.is_file()):
        raise ValueError(f'Review unrecognized installer directory {state}')
    old = json.loads(record.read_text(encoding='utf-8')) if record.exists() else {}
    if not isinstance(old, dict) or any(k not in SKILLS or not isinstance(v, dict) for k, v in old.items()):
        raise ValueError(f'Invalid installer record {record}')
    if removing and not old:
        raise ValueError('No managed installation found')
    desired, pending = {}, []
    for name in SKILLS:
        src, dest = SOURCE / name, destination / name
        if (src / 'SKILL.md').read_text(encoding='utf-8').splitlines()[:2] != ['---', 'name: ' + name]:
            raise ValueError(f'Invalid skill metadata in {src}')
        desired[name] = hashes(src)
        if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
            raise ValueError(f'Review existing path {dest}')
        if not dest.exists():
            if not removing:
                pending.append(name)
            continue
        actual = hashes(dest)
        if managed and name in old:
            if any(old[name].get(k) != v for k, v in actual.items()):
                raise ValueError(f'Preserving local changes. Review {dest}')
        elif removing or actual != desired[name]:
            raise ValueError(f'Existing skill differs or is unmanaged. Review {dest}')
        if removing or actual != desired[name]:
            pending.append(name)
    return desired, pending


def apply(destination, desired, pending, managed=False, removing=False):
    destination.mkdir(parents=True, exist_ok=True)
    state = destination / '.fpoc'
    with TemporaryDirectory(dir=destination) as tmp:
        stage = Path(tmp)
        if not removing:
            for name in pending:
                shutil.copytree(SOURCE / name, stage / name,
                                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            (stage / 'skills.json').write_text(json.dumps(desired, sort_keys=True), encoding='utf-8')
        backup = None
        moved, added = [], []
        try:
            for name in pending:
                dest = destination / name
                if dest.exists():
                    if not managed:
                        raise ValueError(f'Unexpected directory {dest}')
                    if not backup:
                        backup = Path(mkdtemp(prefix='.fpoc-backup-', dir=destination.parent))
                        print('Recovery copy:', backup)
                    dest.rename(backup / name)
                    moved.append(name)
                if not removing:
                    (stage / name).rename(dest)
                    added.append(name)
            if removing:
                if not backup:
                    backup = Path(mkdtemp(prefix='.fpoc-backup-', dir=destination.parent))
                    print('Recovery copy:', backup)
                state.rename(backup / '.fpoc')
            elif managed:
                state.mkdir(exist_ok=True)
                (stage / 'skills.json').replace(state / 'skills.json')
        except BaseException:
            for name in added:
                (destination / name).rename(stage / name)
            for name in moved:
                (backup / name).rename(destination / name)
            raise


def install(destination, check=False):
    desired, pending = inspect(destination)
    if pending and not check:
        apply(destination, desired, pending)
    return pending


def discovery():
    import importlib.util
    spec = importlib.util.spec_from_file_location('fpoc_runtime', SOURCE / 'fpoc/scripts/runtime.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_python(python):
    subprocess.run([python, '-I', '-B', '-c',
                    'import sys, jsonschema, pypdf, openpyxl, serial; '
                    'sys.exit(sys.prefix == sys.base_prefix or sys.version_info < (3,10))'], check=True)


def prepare(state, build_tools=False):
    env = state / 'env'
    python = env / BIN
    if env.is_symlink() or (env.exists() and not (env / 'pyvenv.cfg').is_file()):
        raise ValueError(f'Review existing environment {env}')
    uv = shutil.which('uv')
    if not python.exists():
        create = [uv, 'venv', '--python', sys.executable] if uv else [sys.executable, '-m', 'venv']
        subprocess.run([*create, env], check=True)
    subprocess.run([python, '-I', '-c', 'import sys; sys.exit(sys.prefix == sys.base_prefix)'], check=True)
    pip = [uv, 'pip', 'install', '--python', python] if uv else [python, '-Im', 'pip', 'install']
    extra = []
    if build_tools:
        existing = discovery().discover(state.parent)
        for tool, package in [('cmake', 'cmake>=3.23'), ('ninja', 'ninja')]:
            if tool not in existing and not shutil.which(tool, path=str(python.parent)):
                extra.append(package)
    subprocess.run([*pip, *extra, '-r', SOURCE / 'fpoc/scripts/requirements.txt',
                    '-r', SOURCE / 'fpoc-runtime-debug/scripts/requirements.txt'], check=True)
    verify_python(python)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', nargs='?', choices=HOSTS)
    parser.add_argument('--destination', type=Path, help='Override the host skills directory')
    parser.add_argument('--build-tools', action='store_true', help='Add missing CMake and Ninja during setup')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true', help='Preview setup without writing')
    mode.add_argument('--setup', action='store_true', help='Install, update or repair skills and Python packages')
    mode.add_argument('--check', action='store_true', help='Verify skills and any managed environment')
    mode.add_argument('--uninstall', action='store_true', help='Move managed installation to a recovery folder')
    args = parser.parse_args()
    try:
        if sys.version_info < (3, 10):
            raise ValueError('Use Python 3.10 or newer')
        if args.build_tools and not args.setup:
            raise ValueError('--build-tools requires --setup')
        host = args.host or detect_host()
        folder = (args.destination or Path.home() / HOSTS[host] / 'skills').expanduser().absolute()
        state = folder / '.fpoc'
        print(f'{host} skills directory: {folder}', flush=True)
        if args.check or not (args.plan or args.setup or args.uninstall):
            changes = install(folder, args.check)
            if args.check and changes:
                raise ValueError('Missing skills: ' + ', '.join(changes))
            if args.check and state.exists():
                verify_python(state / 'env' / BIN)
                print('Private Python imports verified')
        else:
            desired, changes = inspect(folder, managed=True, removing=args.uninstall)
            print('Skills to change:', ', '.join(changes) or 'none')
            if args.plan:
                print('Create or reuse', state / 'env', 'for jsonschema, pypdf, openpyxl and pyserial', flush=True)
                sys.dont_write_bytecode = True
                discovery().report(folder)
                return
            if args.setup:
                if not state.exists():
                    # Keep partial setup identifiable for a retry after a download failure.
                    state.mkdir(parents=True)
                    (state / 'skills.json').write_text('{}', encoding='utf-8')
                prepare(state, args.build_tools)
                desired, changes = inspect(folder, managed=True)
            apply(folder, desired, changes, managed=True, removing=args.uninstall)
            if args.uninstall:
                print('FPOC removed from host discovery')
                return
            if install(folder, check=True):
                raise ValueError('Incomplete skill installation')
            subprocess.run([sys.executable, '-B', folder / 'fpoc/scripts/runtime.py',
                            'fpoc/scripts/fpoc.py', 'workflow', '--help'], check=True, stdout=subprocess.DEVNULL)
            print('Private Python and workflow verified')
        print(f'{len(SKILLS)} skills ready, {len(changes)} installed or updated')
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
