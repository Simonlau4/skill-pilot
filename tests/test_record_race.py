"""An error record survives another program creating the log folder at the same moment."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import set_up_home
from skill_pilot import diagnostics, store
from skill_pilot.platform_support import plain_path


class RecordRaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='skill pilot race ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        set_up_home(self, self.root / 'home folder')
        self.home.mkdir()

    def resolve_with_prefix(self):
        """What Windows returns when another program creates logs/ while the path is being resolved."""
        real = Path.resolve

        def resolve(path, *args, **kwargs):
            result = real(path, *args, **kwargs)
            return Path('\\\\?\\' + str(result)) if path.name == 'errors.jsonl' else result
        return patch.object(Path, 'resolve', resolve)

    def test_a_record_is_kept_when_another_program_creates_the_log_folder(self):
        with self.resolve_with_prefix():
            row = diagnostics.record(self.home, 'backend', '并发读取', OSError('failure'))
        self.assertTrue(row.get('error_id'), '错误记录被静默丢掉了')
        self.assertEqual([r['error_id'] for r in diagnostics.recent(self.home)], [row['error_id']])

    def test_the_prefix_does_not_open_a_way_out_of_the_home_folder(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (self.home / 'logs').symlink_to(outside, target_is_directory=True)
        with self.resolve_with_prefix(), self.assertRaises(ValueError):
            store.guard(self.home / 'logs/errors.jsonl', self.home)

    def test_plain_path_handles_drives_and_network_shares(self):
        self.assertEqual(str(plain_path('\\\\?\\C:\\team\\a')), 'C:\\team\\a')
        self.assertEqual(str(plain_path('\\\\?\\UNC\\nas\\team\\a')), str(Path('\\\\nas\\team\\a')))
        self.assertEqual(plain_path(self.home), self.home)


if __name__ == '__main__':
    unittest.main()
