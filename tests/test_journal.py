import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/fpoc/scripts'))
import journal


class ProjectHashTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / 'project'
        self.project.mkdir()

    def test_nested_sources_change_phase_7_hash(self):
        source = self.project / 'src' / 'main.c'
        source.parent.mkdir()
        source.write_text('int a;')
        before = journal.tree_hash(self.project, skip_links=True)
        source.write_text('int b;')
        self.assertNotEqual(before, journal.tree_hash(self.project, skip_links=True))

    def test_windows_attributes(self):
        with patch.object(os.path, 'islink', return_value=False), patch.object(os, 'lstat') as info:
            info.return_value.st_file_attributes = 0x10  # directory
            self.assertFalse(journal.is_link(self.project))
            info.return_value.st_file_attributes = 0x410  # directory and reparse point
            self.assertTrue(journal.is_link(self.project))

    def test_linked_sdk_excluded_from_phase_7_hash(self):
        sdk = self.project.parent / 'sdk'
        sdk.mkdir()
        (sdk / 'driver.c').write_text('int driver;')
        before = journal.tree_hash(self.project, skip_links=True)
        # Avoid the __repo__ name shortcut so this exercises junction detection.
        link = self.project / 'linked_sdk'
        if os.name == 'nt':
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', link, sdk], check=True)
        else:
            link.symlink_to(sdk, target_is_directory=True)
        self.assertTrue(journal.is_link(link))
        self.assertEqual(before, journal.tree_hash(self.project, skip_links=True))
