from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/fpoc-runtime-debug/scripts'))
import console_pilot
import rt1170_pilot


class ConsolePilot(unittest.TestCase):
    def test_boot_and_echo(self):
        port = Mock()
        port.read.side_effect = [b'FPOC ', b'board', b'1234']
        with patch.object(console_pilot.secrets, 'token_hex', return_value='1234'):
            self.assertEqual(console_pilot.exchange(port, b'FPOC board'), 'FPOC board1234')
        port.write.assert_called_once_with(b'1234')

    def test_wrong_greeting(self):
        port = Mock()
        with self.assertRaises(ValueError):
            console_pilot.exchange(port, b'FPOC board', timeout=0)
        port.write.assert_not_called()

    def test_reject_unbootable_image(self):
        with self.assertRaises(ValueError):
            rt1170_pilot.check_image(bytes(16384))
