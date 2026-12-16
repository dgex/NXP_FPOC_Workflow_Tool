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

    def test_conflict_before_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / 'pin-clock-config').mkdir()
            with self.assertRaises(ValueError):
                install.install(dest)
            self.assertFalse((dest / 'fpoc').exists())
