import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/fpoc/scripts'
sys.path.insert(0, str(SCRIPTS))
import planning_docs
import workflow as w
from validate_artifact import REF, read, validate


class DocumentPlanning(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(workspace.name)
        self.cfg = read(REF / 'fpoc_config.example.json')
        self.cfg['inputs']['evk_sdk'] = 'SDK'
        Path('SDK/examples').mkdir(parents=True)
        Path('SDK/devices').mkdir()
        Path('docs').mkdir()
        self.spec = Path('docs/customer.md')
        self.spec.write_text('Show a startup greeting on the board debug console.')
        self.cfg['inputs']['planning_docs'] = ['docs']

    def inventory(self):
        return planning_docs.inventory(self.cfg, w.OUT, w.run)

    def test_requires_choice_before_phase_zero(self):
        del self.cfg['inputs']['planning_docs']
        with self.assertRaisesRegex(ValueError, 'Ask about planning documents'):
            w.phase_check('0', self.cfg, Path('console'), Path('SDK'), 'approved')
        self.cfg['inputs']['planning_docs'] = []
        self.assertEqual(self.inventory(), [])

    def test_missing_or_unsupported_sources_block(self):
        for path in ['missing.pdf', 'docs/unsupported.docx']:
            with self.subTest(path=path):
                if path.endswith('docx'):
                    Path(path).write_text('unsupported')
                self.cfg['inputs']['planning_docs'] = [path]
                with self.assertRaises(ValueError):
                    self.inventory()

    def test_inventory_and_page_coverage(self):
        Path('docs/bom.csv').write_text('reference,value\nR1,1k')
        self.cfg['inputs']['target_bom'] = 'docs/bom.csv'
        self.cfg['inputs']['requirements'] = str(self.spec)
        self.cfg['additional_hardware'] = [dict(name='sensor', docs='sensor.txt')]
        Path('sensor.txt').write_text('This sensor operates with a 3.3 V supply.')
        docs = self.inventory()
        self.assertEqual(len(docs), 2)
        rows = [dict(id=f'D{i}', doc=doc['id'], page=1, finding='Constraint')
                for i, doc in enumerate(docs, 1)]
        planning_docs.check_review(docs, validate(rows, 'document_review'))
        with self.assertRaisesRegex(ValueError, 'Missing review'):
            planning_docs.check_review(docs, rows[:1])
        with self.assertRaisesRegex(ValueError, 'Invalid document'):
            planning_docs.check_review(docs, [dict(rows[0], page=2), rows[1]])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            planning_docs.check_review(docs, rows + rows)
        with self.assertRaises(ValueError):
            validate([dict(rows[0], page=0)], 'document_review')

    def test_feasibility_and_decision_links(self):
        docs = self.inventory()
        finding = dict(id='D1', doc=docs[0]['id'], page=1, finding='Greet on startup')
        w.save(w.REVIEW, [finding])
        report = w.OUT / 'feasibility.md'
        report.write_text('Verdict: FEASIBLE')
        with self.assertRaisesRegex(ValueError, 'D1'):
            w.phase_check('2', self.cfg, None, None, None, docs)
        report.write_text('[D1] Board has a debug UART.\nVerdict: FEASIBLE')
        w.phase_check('2', self.cfg, None, None, None, docs)
        with self.assertRaisesRegex(ValueError, 'Unknown document finding'):
            planning_docs.trace(docs, [finding], [dict(id='uart', document_decisions={'D2':'Use UART'})])

    def test_document_changes_invalidate_approval_until_reopened(self):
        w.save(w.CONFIG, self.cfg)
        docs = self.inventory()
        w.save(w.DOCUMENTS, docs)
        journal = w.journal.Journal(w.OUT)
        journal.append('run.init', payload={'project': 'output/console'})
        journal.append('phase.end', '0', dict(files={str(w.DOCUMENTS): w.digest(w.DOCUMENTS)},
                                              sdk=w.journal.sdk_fingerprint(Path('SDK').resolve())))

        def workflow(*args):
            return subprocess.run([sys.executable, SCRIPTS / 'fpoc.py', 'workflow', *args],
                                  capture_output=True, text=True)

        self.assertEqual(workflow('status').returncode, 0)
        extra = Path('docs/new.txt')
        extra.write_text('Additional timing requirement')
        self.assertIn('document list changed', workflow('status').stderr)
        extra.unlink()
        self.spec.write_text('Changed requirements')
        self.assertIn('Changed since review', workflow('status').stderr)
        self.assertEqual(workflow('reopen', '0').returncode, 0)
