"""Uploading many files must not read every list and file of the hub again for each one."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_pilot import team_hub


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class UploadTallyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='skill pilot upload tally ')
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name) / 'hub data'
        self.store = team_hub.HubStore(self.data)
        self.members = [self.store.add_member(f'member {i}')['id'] for i in range(3)]

    def upload(self, member, raw):
        with self.store.locked():
            stream, temporary = self.store.upload_slot(member, incoming_bytes=len(raw))
            with stream:
                stream.write(raw)
            try:
                return self.store._put_blob(member, sha(raw), temporary)
            finally:
                temporary.unlink(missing_ok=True)
                self.store.release_upload(member, len(raw))

    def publish(self, member, identity, *contents):
        files = {f'{i}.html' if i else 'index.html': {'sha256': sha(raw), 'size': len(raw)} for i, raw in enumerate(contents)}
        with self.store.locked():
            return self.store._put_deliverable(member, identity, {'title': identity, 'entry': 'index.html', 'files': files})

    def assert_tally_is_right(self):
        """The kept numbers equal what a hub that has just started works out from disk."""
        with self.store.locked():
            fresh = team_hub.HubStore(self.data)
            self.assertEqual([self.store._orphan_blob_bytes(m) for m in self.members],
                             [fresh._orphan_blob_bytes(m) for m in self.members])
            return self.store._total_orphan_blob_bytes()

    def test_lists_are_read_once_for_a_whole_upload(self):
        for member in self.members:
            self.upload(member, b'first ' + member.encode())
            self.publish(member, 'demo', b'first ' + member.encode())
        real, reads = team_hub.HubStore._used_blobs, []
        with patch.object(team_hub.HubStore, '_used_blobs', lambda store, member: reads.append(member) or real(store, member)):
            for number in range(40):
                self.upload(self.members[0], b'part %d' % number)
        self.assertLessEqual(len(reads), len(self.members))
        self.assertEqual(self.assert_tally_is_right(), sum(len(b'part %d' % n) for n in range(40)))

    def test_the_tally_follows_every_change(self):
        author, other, leaving = self.members
        self.upload(author, b'page one')
        self.upload(author, b'page two')
        self.assertEqual(self.assert_tally_is_right(), 16)
        self.upload(author, b'page one')  # Sending the same file again adds nothing.
        self.assertEqual(self.assert_tally_is_right(), 16)
        self.publish(author, 'demo', b'page one', b'page two')
        self.assertEqual(self.assert_tally_is_right(), 0)
        self.upload(author, b'page three')
        self.upload(author, b'page one')  # Already listed, so still not counted.
        self.assertEqual(self.assert_tally_is_right(), 10)
        with self.store.locked():
            self.store._remove_deliverable(author, 'demo')
        self.assertEqual(self.assert_tally_is_right(), 0)
        self.upload(leaving, b'left behind')
        self.upload(other, b'attachment')
        with self.store.locked():
            self.store._put_doc(other, 'notes', {'title': 'n', 'category': '', 'summary': '', 'content': 'text',
                                                 'files': {'a.txt': {'sha256': sha(b'attachment'), 'size': 10}}})
        self.assertEqual(self.assert_tally_is_right(), 11)
        # The command line removes members from a separate process.
        team_hub.HubStore(self.data).remove_member(leaving)
        self.members.remove(leaving)
        self.assertEqual(self.assert_tally_is_right(), 0)

    def test_files_changed_by_another_process_are_noticed(self):
        author = self.members[0]
        self.upload(author, b'one')
        blobs = self.store._blob_dir(author)
        before = blobs.stat().st_mtime_ns
        (blobs / sha(b'restored')).write_bytes(b'restored')
        os.utime(blobs, ns=(before + 1_000_000_000, before + 1_000_000_000))
        self.assertEqual(self.assert_tally_is_right(), 11)

    def test_limits_still_apply_during_an_upload(self):
        with patch.object(team_hub, 'MAX_ORPHAN_BLOBS_BYTES', 100):
            for number in range(5):
                self.upload(self.members[0], b'%020d' % number)
            with self.assertRaises(team_hub.HubError) as refused:
                self.upload(self.members[0], b'%020d' % 9)
            self.assertEqual(refused.exception.status, 507)


if __name__ == '__main__':
    unittest.main()
