"""Opt-in integration tests. Synthetic approvals exist only inside disposable test folders."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/fpoc/scripts'
SDK = os.environ.get('FPOC_TEST_SDK')


@unittest.skipUnless(SDK, 'Set FPOC_TEST_SDK to run Arm firmware builds')
class SDKBuild(unittest.TestCase):
    def test_frdm(self):
        self.exercise('frdmmcxn947', 'cm33_core0', 'BOARD_BootClockPLL150M', 'System_clock', 150000000,
                      {'LP_FLEXCOMM4': ['PIO1_8', 'PIO1_9'], 'SWD': ['PIO0_2']})

    def test_evkb(self):
        self.exercise('evkbmimxrt1170', 'cm7', 'BOARD_BootClockRUN', 'M7_CLK_ROOT.outFreq', 996000000,
                      {'LPUART1': ['GPIO_AD_25', 'GPIO_AD_24'], 'ARM': ['GPIO_LPSR_11'],
                       'GPIO12': ['GPIO_LPSR_10']})

    def exercise(self, board, core, boot, clock, hz, mux):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = Path(tmp.name)
        out = cwd / 'output'

        def invoke(*args, script='fpoc.py', fail=False):
            result = subprocess.run([sys.executable, SCRIPTS / script, *args], cwd=cwd, timeout=180,
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode != 0, fail, result.stdout[-2500:])
            return result.stdout

        def save(name, **data):
            (out / (name + '.json')).write_text(json.dumps(data))

        def phase(number, *options):
            return invoke('workflow', 'advance', str(number), *options)

        with_docs = board == 'frdmmcxn947'
        spec = cwd / 'customer requirements.md'
        if with_docs:
            spec.write_text('Print the greeting on the debug UART after reset.')
        invoke('config', 'draft', '--board', board, '--core', core, '--sdk', str(Path(SDK).resolve()),
               '--demo-name', 'console', '--feature', 'uart', 'Print greeting', 'Observe hello world.',
               *(['--document', spec.name] if with_docs else ['--no-documents']))
        invoke('config', 'write')
        invoke('workflow', 'start', '--accept-notice')
        phase(0, '--approval', 'approved')
        if with_docs:
            doc = json.loads((out / 'analysis/planning_documents.json').read_text())[0]
            review = out / 'analysis/document_review.json'
            review.write_text(json.dumps([dict(id='D1', doc=doc['id'], page=1,
                                               finding='Use debug UART after reset')]))
        evidence = 'SDK demo_apps/hello_world/pin_mux.c'
        save('analysis/hardware_inventory', items=[dict(board='target', kind='debug', name='UART',
             present=True, reliability='structured', evidence=evidence)])
        pins = [dict(net=pin, to_pin=pin, peripheral=ip, evidence=evidence)
                for ip, names in mux.items() for pin in names]
        save('analysis/net_pin_map', connections=[dict(pin=p['to_pin'], net=p['net'],
             reliability='structured', evidence=evidence) for p in pins])
        phase(1)
        (out / 'feasibility.md').write_text(('[D1] Board exposes debug UART.\n' if with_docs else '')
                                           + 'Software fixture only\nVerdict: FEASIBLE')
        phase(2)
        plan = dict(baseline='examples/demo_apps/hello_world', features=[dict(id='uart',
                    component='debug_console', implementation='hello_world.c', test='Read UART')])
        if with_docs:
            save('application_plan', **plan)
            self.assertIn('Missing planning decisions', invoke('workflow', 'advance', '3', fail=True))
            plan['features'][0]['document_decisions'] = {'D1': 'Use hello_world on the debug console at boot.'}
        save('application_plan', **plan)
        phase(3)
        save('fpoc_manifest', target=dict(board=board, core=core), application=plan,
             board_map=dict(pin_map=pins, clock_map=[dict(config=boot, target=dict(id=clock, hz=hz, core=True))]),
             capability_gaps=[], assumptions=['Software fixture'])
        (out / 'fpoc_plan.md').write_text('Build the SDK greeting')
        if with_docs:
            self.assertIn('document_decisions.md', invoke('workflow', 'advance', '4', '--approval', 'approved', fail=True))
            trace = (out / 'document_decisions.md').read_text(encoding='utf-8')
            self.assertIn(spec.name, trace)
            (out / 'fpoc_plan.md').write_text('Build the SDK greeting\n' + trace, encoding='utf-8')
        phase(4, '--approval', 'approved')
        invoke(script='scaffold_console.py')
        phase(5)
        if board == 'evkbmimxrt1170':
            cache = (out / 'console/debug/CMakeCache.txt').read_text()
            self.assertRegex(cache, r'CMAKE_BUILD_TYPE:[^=]+=flexspi_nor_debug')
        (out / 'pin_info.json').write_text(json.dumps([dict(ip=k, pins=v) for k,v in mux.items()]))
        phase(6)
        (out / 'implementation_log.md').write_text('Build only')
        log = phase(7)
        for check in ['BUILD_RESULT=pass', 'CLOCK_ERRORS=0', 'PIN_ERRORS=0', 'REG_NOT_BUILT=0']:
            self.assertIn(check, log)
        save('validation', results=[dict(id='uart', implementation='hello_world.c', status='pending',
                                         evidence='No hardware in integration tests')])
        phase(7.5, '--approval', 'pending-acknowledged')
        for report in ['console/README.md', 'demonstration.md']:
            (out / report).write_text('Test fixture only')
        phase(8)
        phase(9)
        state = json.loads(invoke('workflow', 'status'))
        self.assertEqual((state['next_phase'], state['validation']), ('complete', 'pending'))
        (out / 'console/hello_world.c').write_text('changed')
        self.assertIn('Project changed', invoke('workflow', 'status', fail=True))
        self.assertEqual(json.loads(invoke('workflow', 'reopen', '7'))['next_phase'], '7')
