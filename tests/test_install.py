import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import install


class Installation(unittest.TestCase):
    def test_all_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            for host in install.HOSTS:
                dest = Path(tmp) / (host + ' skills')
                cmd = [sys.executable, str(install.SOURCE.parent / 'install.py'), host, '--destination', str(dest)]
                subprocess.run(cmd, check=True, capture_output=True)
                subprocess.run(cmd + ['--check'], check=True, capture_output=True)
                self.assertFalse(install.install(dest))
                subprocess.run([sys.executable, dest / 'fpoc/scripts/fpoc.py', 'workflow', '--help'],
                               check=True, capture_output=True)

    def test_nxp_host_defaults(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            for host, directory in [('vero', '.vero'), ('copilot', '.copilot')]:
                result = subprocess.run(
                    [sys.executable, install.SOURCE.parent / 'install.py', host, '--plan'],
                    env=dict(os.environ, HOME=tmp, USERPROFILE=tmp), check=True,
                    capture_output=True, text=True)
                self.assertIn(str(Path(tmp) / directory / 'skills'), result.stdout)
                self.assertFalse((Path(tmp) / directory).exists())

    def test_conflict_before_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / 'fpoc-pin-clock-config').mkdir()
            with self.assertRaises(ValueError):
                install.install(dest)
            self.assertFalse((dest / 'fpoc').exists())

    def test_plan_and_host_selection(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'skills'
            with patch.dict(os.environ, {'CODEX_THREAD_ID': 'test'}, clear=True):
                self.assertEqual(install.detect_host(), 'codex')
                os.environ['CLAUDECODE'] = '1'
                with self.assertRaises(ValueError):
                    install.detect_host()
            result = subprocess.run([sys.executable, install.SOURCE.parent / 'install.py',
                                     'claude', '--destination', dest, '--plan'],
                                    capture_output=True, check=True, text=True)
            self.assertIn('fpoc-runtime-debug', result.stdout)
            self.assertFalse(dest.exists())

    def test_managed_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'skills'
            upstream = dest / 'pin-clock-config/SKILL.md'
            upstream.parent.mkdir(parents=True)
            upstream.write_text('Board Migrator')
            desired, pending = install.inspect(dest, managed=True)
            install.apply(dest, desired, pending, managed=True)
            self.assertEqual(install.inspect(dest, managed=True)[1], [])
            helper = dest / 'fpoc/scripts/runtime.py'
            helper.unlink()
            desired, pending = install.inspect(dest, managed=True)
            self.assertEqual(pending, ['fpoc'])
            install.apply(dest, desired, pending, managed=True)
            self.assertTrue(helper.exists())
            extra = dest / 'fpoc/custom.txt'
            extra.write_text('keep')
            for removing in (True, False):
                with self.assertRaises(ValueError):
                    install.inspect(dest, managed=True, removing=removing)
            self.assertEqual(extra.read_text(), 'keep')
            extra.unlink()
            desired, pending = install.inspect(dest, managed=True, removing=True)
            install.apply(dest, desired, pending, managed=True, removing=True)
            self.assertEqual(list(dest.iterdir()), [upstream.parent])
            self.assertEqual(upstream.read_text(), 'Board Migrator')

    def test_sdk_candidates(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            west = Path(tmp)
            sdk = west / 'mcuxsdk'
            (sdk / 'examples/_boards').mkdir(parents=True)
            runtime = install.discovery()
            with patch.dict(os.environ, {'FPOC_SDK': tmp}), patch.object(Path, 'home', return_value=west):
                self.assertNotIn(sdk.resolve(), runtime.sdks())
                (sdk / 'devices').mkdir()
                self.assertEqual(runtime.sdks().count(sdk.resolve()), 1)
