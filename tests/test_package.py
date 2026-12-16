from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zipfile
from tools.package import package, SBOM, SKILLS


class Release(unittest.TestCase):
    def test_release(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            archive = package(dest)
            digest = sha256(archive.read_bytes()).hexdigest()
            self.assertEqual(digest, sha256(package(dest).read_bytes()).hexdigest())
            self.assertEqual(digest, archive.with_suffix('.zip.sha256').read_text().split()[0])
            with zipfile.ZipFile(archive) as z:
                self.assertIsNone(z.testzip())
                z.extractall(dest)
            root = dest / archive.stem
            self.assertTrue((root / 'INSTALL.md').is_file())
            for line in (root / 'SHA256SUMS').read_text().splitlines():
                expected, name = line.split('  ', 1)
                self.assertEqual(expected, sha256((root / name).read_bytes()).hexdigest())
            self.assertEqual({p.name for p in (root / 'skills').iterdir()}, set(SKILLS))
            self.assertFalse(any(p.name in ('tests', '.git', 'output', '__pycache__') for p in root.rglob('*')))
            doc = json.loads((root / SBOM).read_text())
            self.assertEqual(doc['relationships'][0]['relatedSpdxElement'], 'SPDXRef-FPOC')
            subprocess.run([sys.executable, 'install.py', 'codex', '--destination', dest / 'installed'],
                           cwd=root, check=True, capture_output=True)
