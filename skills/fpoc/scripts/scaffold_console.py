"""Create a freestanding SDK hello_world baseline for a reviewed console plan."""
import os
import shutil
from pathlib import Path

from inputs_sdk import find_sdk_root
from validate_artifact import read, require, validate
from workflow import CONFIG, OUT, save, execute
from argparse import Namespace


def main():
    execute(Namespace(action='status'))
    require(read(OUT / '.fpoc/run_state.json')['next_phase'] == '5', 'Approve the plan first')
    config = validate(read(CONFIG), 'fpoc_config')
    target = config['target']
    baseline = read(OUT / 'application_plan.json')['baseline']
    require(baseline == 'examples/demo_apps/hello_world', 'Use the selected SDK baseline')
    sdk = Path(find_sdk_root(config['inputs']['evk_sdk'])[0]).resolve()
    source = sdk / baseline
    project = OUT / config['project']['demo_name']
    cmake = (source / 'CMakeLists.txt').read_text(encoding='utf-8')
    require('examples/demo_apps/hello_world/hello_world.c' in cmake,
            'Unsupported SDK layout. Import the example with MCUXpresso.')
    cmake = cmake.replace('BASE_PATH ${SdkRootDirPath}\n    SOURCES examples/demo_apps/hello_world/hello_world.c',
                          'SOURCES hello_world.c')
    require('SOURCES hello_world.c' in cmake, 'Unexpected example source layout')
    project.mkdir()
    for name in ['hello_world.c', 'Kconfig', 'example.yml']:
        shutil.copyfile(source / name, project / name)
    (project / 'prj.conf').touch()
    (project / 'CMakeLists.txt').write_text(cmake, encoding='utf-8')
    env = dict(SdkRootDirPath=sdk.as_posix())
    gcc = os.environ.get('ARMGCC_DIR') or config.get('env', {}).get('ARMGCC_DIR')
    if gcc:
        env['ARMGCC_DIR'] = gcc
    cache = dict(**env, board=target['board'], board_root='examples/_boards',
                 CMAKE_BUILD_TYPE='debug', CMAKE_EXPORT_COMPILE_COMMANDS='ON', toolchain='armgcc')
    # The default debug layout for the RT1170 runs in RAM. Use the board's XIP target.
    if (target['board'], target['core']) == ('evkbmimxrt1170', 'cm7'):
        cache['CMAKE_BUILD_TYPE'] = 'flexspi_nor_debug'
    if target['core'] != 'single':
        cache['core_id'] = target['core']
    save(project / 'mcux_include.json', dict(version=4, configurePresets=[
        dict(name='debug-env', hidden=True, environment=env)]))
    save(project / 'CMakePresets.json', dict(version=4, include=['mcux_include.json'],
         configurePresets=[dict(name='debug', inherits='debug-env', generator='Ninja',
                                binaryDir='${sourceDir}/debug', cacheVariables=cache)],
         buildPresets=[dict(name='debug', configurePreset='debug')]))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc))
