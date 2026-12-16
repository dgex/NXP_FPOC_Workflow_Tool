"""Install the seven sibling FPOC skills without replacing existing user files."""
import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

HOSTS = {'codex': '.agents', 'claude': '.claude', 'copilot': '.copilot'}
SKILLS = ('application-planner', 'cortex-m-debug', 'fpoc', 'fpoc-installer',
          'mcu-feasibility-assessor', 'mcu-runtime-debug', 'pin-clock-config')
SOURCE = Path(__file__).resolve().parent / 'skills'


def inventory(root):
    return {p.relative_to(root): p for p in root.rglob('*')
            if '__pycache__' not in p.parts and p.suffix != '.pyc' and p.is_file()}


def install(destination, check=False):
    pending = []
    for name in SKILLS:
        src, dest = SOURCE / name, destination / name
        if (src / 'SKILL.md').read_text(encoding='utf-8').splitlines()[:2] != ['---', 'name: ' + name]:
            raise ValueError(f'Invalid skill metadata in {src}')
        if dest.is_symlink():
            raise ValueError(f'Review existing link {dest}')
        if not dest.exists():
            pending.append(name)
            continue
        files = inventory(src)
        if files.keys() != inventory(dest).keys() or any(
                path.read_bytes() != (dest / rel).read_bytes() for rel, path in files.items()):
            raise ValueError(f'Existing skill differs. Back it up before replacing {dest}')
    if check or not pending:
        return pending
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as tmp:
        for name in pending:
            shutil.copytree(SOURCE / name, Path(tmp) / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in pending:
            (Path(tmp) / name).rename(destination / name)
    return pending


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', choices=HOSTS)
    parser.add_argument('--destination', type=Path, help='Override the host skills directory')
    parser.add_argument('--check', action='store_true', help='Verify installation without writing')
    args = parser.parse_args()
    folder = args.destination or Path.home() / HOSTS[args.host] / 'skills'
    try:
        changes = install(folder.expanduser(), args.check)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.check and changes:
        raise SystemExit('Missing skills: ' + ', '.join(changes))
    print(f'{args.host}: {len(SKILLS)} skills ready in {folder}, {len(changes)} installed')
