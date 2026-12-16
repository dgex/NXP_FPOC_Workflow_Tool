"""Find local tools and run an installed FPOC script in its private environment."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
BIN = Path('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def discover(root=ROOT):
    home = Path.home()
    roots = [home / '.mcuxpressotools', home / 'mcuxpresso', home / 'nxp']
    if os.name == 'nt':
        roots.extend([Path('C:/NXP'), Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Arm'])
    else:
        roots.append(Path('/opt'))
    tools = {}
    for name, pattern in [('arm-none-eabi-gcc', '*arm*'), ('cmake', '*cmake*'), ('ninja', '*ninja*')]:
        exe = name + ('.exe' if os.name == 'nt' else '')
        found = shutil.which(name, path=str((root / '.fpoc' / 'env' / BIN).parent)) or shutil.which(name)
        if name == 'arm-none-eabi-gcc' and os.getenv('ARMGCC_DIR'):
            explicit = Path(os.environ['ARMGCC_DIR']) / 'bin' / exe
            if explicit.is_file():
                found = str(explicit)
        if not found:
            matches = {p for base in roots for layout in (pattern, pattern + '/*', 'tools/' + pattern)
                       for folder in base.glob(layout) for p in (folder / 'bin' / exe, folder / exe)
                       if p.is_file() and os.access(p, os.X_OK)}
            if len(matches) == 1:
                found = str(matches.pop())
        if found:
            tools[name] = Path(found).absolute()
    return tools


def sdks():
    home = Path.home()
    candidates = [Path(os.environ[key]).expanduser() for key in
                  ('SdkRootDirPath', 'MCUX_SDK_ROOT', 'FPOC_SDK') if os.getenv(key)]
    for base in (home, home / 'Downloads', home / 'SDKs', home / 'mcuxpresso',
                 home / 'mcuxpresso' / 'SDKs', home / '.mcuxpressotools' / 'repos'):
        candidates.extend(base.glob('*[sS][dD][kK]*'))
        if base.name in ('SDKs', 'repos'):
            candidates.extend(base.glob('*'))
    return sorted({p.resolve() for folder in candidates for p in (folder, folder / 'mcuxsdk')
                   if (p / 'examples/_boards').is_dir() and (p / 'devices').is_dir()})


def report(root=ROOT):
    tools = discover(root)
    for name in ('arm-none-eabi-gcc', 'cmake', 'ninja'):
        print(name, tools.get(name, 'missing or ambiguous'))
    print('SDK candidates', [str(p) for p in sdks()] or 'select at project start')


if __name__ == '__main__':
    if sys.argv[1:] == ['--discover']:
        report()
        sys.exit()
    if len(sys.argv) < 2:
        sys.exit('Usage: runtime.py fpoc/scripts/fpoc.py COMMAND ...')
    script = (ROOT / sys.argv[1]).resolve()
    if not script.is_relative_to(ROOT) or script.suffix != '.py':
        sys.exit('Expected an installed skill script')
    python = ROOT / '.fpoc' / 'env' / BIN
    if not python.is_file():
        sys.exit('Run install.py HOST --setup to prepare the FPOC environment')
    tools = discover()
    env = os.environ.copy()
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    env['VIRTUAL_ENV'] = str(python.parent.parent)
    env['PATH'] = os.pathsep.join([str(python.parent), *(str(p.parent) for p in tools.values()),
                                   env.get('PATH', '')])
    if 'arm-none-eabi-gcc' in tools:
        env['ARMGCC_DIR'] = str(tools['arm-none-eabi-gcc'].parent.parent)
    sys.exit(subprocess.call([python, script, *sys.argv[2:]], env=env))
