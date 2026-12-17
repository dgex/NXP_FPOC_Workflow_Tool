import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/fpoc/scripts'
sys.path.insert(0, str(SCRIPTS))
import journal
import workflow as w
from validate_artifact import read, validate, coverage, REF


class FpocTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temp.name)
        self.cfg = read(REF / 'fpoc_config.example.json')
        self.cfg['inputs']['evk_sdk'] = 'SDK'
        for folder in ('SDK/examples', 'SDK/devices', 'output/console', 'output/debug'):
            Path(folder).mkdir(parents=True)
        w.save(w.CONFIG, self.cfg)
        self.project = Path('output/console')
        (self.project / 'main.c').write_text('int main(void) { return 0; }')
        self.row = dict(id='greeting', implementation='main.c', status='pending',
                        evidence='Board unavailable')
        self.features = self.cfg['features']

    def cli(self, *args):
        return subprocess.run([sys.executable, SCRIPTS / 'fpoc.py', *args],
                              capture_output=True, text=True)

    def phase(self, phase, answer=None):
        return w.phase_check(phase, self.cfg, self.project, Path('SDK').resolve(), answer)

    def test_single_execution_path(self):
        validate(self.cfg, 'fpoc_config')
        for mode in ('quick', 'full'):
            self.cfg['project']['mode'] = mode
            with self.assertRaises(ValueError):
                validate(self.cfg, 'fpoc_config')

    def test_no_source_fields(self):
        for key in ('source_project', 'source_docs', 'source_config'):
            self.cfg['inputs'][key] = 'other'
            with self.assertRaises(ValueError):
                validate(self.cfg, 'fpoc_config')
            del self.cfg['inputs'][key]

    def test_draft_and_write_protect_existing_config(self):
        args = ('config', 'draft', '--board', 'frdmmcxn947', '--core', 'cm33_core0',
                '--sdk', 'SDK', '--demo-name', 'test', '--feature', 'one', 'Blink', '1 Hz')
        self.assertEqual(self.cli(*args).returncode, 0)
        self.assertNotEqual(self.cli(*args).returncode, 0)
        self.assertNotEqual(self.cli('config', 'write').returncode, 0)
        self.assertEqual(self.cfg, read(w.CONFIG))

    def test_missing_sdk(self):
        self.cfg['inputs']['evk_sdk'] = 'absent'
        w.save(w.CONFIG, self.cfg)
        self.assertNotEqual(self.cli('workflow', 'start', '--accept-notice').returncode, 0)

    def test_unsafe_project(self):
        self.cfg['project']['demo_name'] = '../SDK'
        with self.assertRaises(ValueError):
            validate(self.cfg, 'fpoc_config')

    def test_duplicate_and_missing_features(self):
        for rows in (self.features * 2, [], [{'id': 'other'}]):
            with self.assertRaises(ValueError):
                coverage(rows, self.features)

    def test_notice_order_and_integrity(self):
        self.assertNotEqual(self.cli('workflow', 'start').returncode, 0)
        self.assertEqual(self.cli('workflow', 'start', '--accept-notice').returncode, 0)
        self.assertNotEqual(self.cli('workflow', 'advance', '1').returncode, 0)
        self.assertNotEqual(self.cli('workflow', 'advance', '0').returncode, 0)
        log = Path(journal.Journal(w.OUT).path)
        log.write_text(log.read_text().replace('run.init', 'changed'))
        self.assertNotEqual(self.cli('workflow', 'status').returncode, 0)

    def test_infeasible(self):
        Path('output/feasibility.md').write_text('Verdict: INFEASIBLE')
        with self.assertRaises(ValueError):
            self.phase('2')

    def test_pending_cannot_be_verified(self):
        w.save(w.OUT / 'validation.json', dict(results=[self.row]))
        with self.assertRaises(ValueError):
            self.phase('7.5', 'approved')
        result = self.phase('7.5', 'pending-acknowledged')
        self.assertEqual(result['validation'], 'pending')

    def test_verified_requires_evidence(self):
        self.row.update(status='verified', evidence='debug/trace.log')
        w.save(w.OUT / 'validation.json', dict(results=[self.row]))
        with self.assertRaises(ValueError):
            self.phase('7.5', 'approved')
        path = Path('output/debug/trace.log')
        path.write_text('Hello World')
        result = self.phase('7.5', 'approved')
        self.assertEqual(result['validation'], 'verified')
        path.write_text('changed')
        with self.assertRaises(ValueError):
            w.verify_files(result['files'])

    def test_failed_hardware_blocks_completion(self):
        self.row.update(status='failed', evidence='debug/trace.log')
        Path('output/debug/trace.log').write_text('Error')
        w.save(w.OUT / 'validation.json', dict(results=[self.row]))
        with self.assertRaises(ValueError):
            self.phase('7.5', 'approved')

    def test_reopen_invalidates_acceptance(self):
        j = journal.Journal(w.OUT)
        for phase in journal.PHASES:
            j.append('phase.end', phase, dict(validation='verified'))
        self.assertIn('end_to_end', journal.milestones_of(j.read()[0]))
        j.append('reopen', '7')
        self.assertEqual(read(j.state_path)['next_phase'], '7')
        self.assertEqual(read(j.state_path)['validation'], 'pending')
        self.assertFalse(journal.milestones_of(j.read()[0]))

    def test_bringup_capture(self):
        manifest = dict(target=self.cfg['target'], application=dict(baseline='example', features=[
            dict(id='greeting', component='uart', implementation='main.c', test='Observe')]),
            board_map=dict(pin_map=[dict(net='TX', to_pin='P0', peripheral='UART', evidence='fixture')],
                           clock_map=[dict(config='Boot', target=dict(id='Core', hz=150000000))]),
            assumptions=[], capability_gaps=[], register_checks=[
                dict(kind='pin', id='P0', register='MUX', mask=112, expected=32, source='fixture'),
                dict(kind='clock', id='Core', register='SEL', mask=3, expected=1, source='fixture')])
        w.save(w.OUT / 'fpoc_manifest.json', manifest)
        image = self.project / 'debug/demo.elf'
        image.parent.mkdir()
        image.write_bytes(b'fixture')
        data = dict(status='captured', target=self.cfg['target'], probe='test', breakpoint='main:42',
                    sha256=w.digest(image), readings=dict(MUX=160, SEL=1))
        capture = w.OUT / 'debug/bringup.json'
        w.save(capture, data)
        result = self.phase('6.5', 'approved')
        self.assertEqual(result['bringup'], 'verified')
        self.assertIn(str(capture), result['files'])
        for change in [dict(readings=dict(MUX=160)), dict(readings=dict(MUX=0, SEL=1)),
                       dict(readings=dict(MUX=160, SEL=2)), dict(target={}), dict(sha256='wrong')]:
            w.save(capture, {**data, **change})
            with self.assertRaises(ValueError):
                self.phase('6.5', 'approved')
        manifest['register_checks'].pop()
        with self.assertRaises(ValueError):
            w.register_plan(manifest)

    def test_pending_bringup(self):
        data = dict(status='pending', reason='No probe')
        self.assertEqual(w.check_bringup(data, {}, self.project, 'pending-acknowledged'), 'pending')
        with self.assertRaises(ValueError):
            w.check_bringup(data, {}, self.project, 'approved')
        with self.assertRaises(ValueError):
            w.check_bringup(dict(data, readings={}), {}, self.project, 'pending-acknowledged')

    def test_wrong_core_build(self):
        debug = self.project / 'debug'
        debug.mkdir()
        (debug / 'CMakeCache.txt').write_text('board:STRING=frdmmcxn947\ncore_id:STRING=cm33_core1\n')
        with patch.object(w, 'run'), self.assertRaisesRegex(ValueError, 'different core'):
            w.build(self.project, self.cfg, Path('SDK').resolve())

    def test_pin_conflict(self):
        w.save(w.OUT / 'pin_info.json', [dict(ip='UART1', pins=['PIO1_0'])])
        manifest = dict(board_map=dict(pin_map=[dict(to_pin='PIO1_0', peripheral='UART2')]))
        with patch.object(w, 'board_files'), self.assertRaisesRegex(ValueError, 'peripheral'):
            w.check_board('unused', manifest)

    def test_schema_documents(self):
        from jsonschema import Draft7Validator
        for path in ROOT.glob('skills/*/references/*.schema.json'):
            Draft7Validator.check_schema(read(path))

    def test_scan_project_and_reject_stub(self):
        def scan():
            return subprocess.run([sys.executable, SCRIPTS / 'stub_scan.py', '--project', self.project],
                                  text=True, capture_output=True)
        source = self.project / 'main.c'
        source.write_text('int increment(int value) { return value + 1; }')
        self.assertEqual(scan().returncode, 0)
        source.write_text('void empty(void) {}')
        self.assertIn('RESULT=fail', scan().stdout)

    def test_warning_gate(self):
        folder = self.project / 'debug'
        folder.mkdir()
        log = folder / 'build.log'
        for message, outcome in [('', 'pass'), ('../main.c:1: warning: example [-Wextra]', 'fail')]:
            log.write_text(message)
            result = subprocess.run([sys.executable, SCRIPTS / 'warning_gate.py', '--project', self.project],
                                    capture_output=True, text=True)
            self.assertIn('RESULT=' + outcome, result.stdout, result.stderr)
