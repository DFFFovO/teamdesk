import os
import tempfile
import unittest
from pathlib import Path

from artifacts import compare, snapshot, verify_run


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="TeamDesk 产物 ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.report = self.root / "报告.txt"

    def test_preexisting_file_and_touched_mtime_need_local_verification(self):
        self.report.write_bytes(b"previous")
        before = snapshot(self.root, [self.report.name])
        os.utime(self.report, ns=(0, 42_000_000_000))
        after = snapshot(self.root, [self.report.name])
        self.assertEqual(compare(before, after), {self.report.name: "unchanged"})
        self.assertTrue(verify_run(before, after, after))
        self.assertEqual(verify_run(before, after, after, verified_unchanged=[self.report.name]), [])

    def test_modified_bytes_and_tamper_after_run(self):
        self.report.write_bytes(b"old")
        before = snapshot(self.root, [self.report.name])
        self.report.write_bytes(b"new")
        after = snapshot(self.root, [self.report.name])
        self.assertEqual(compare(before, after), {self.report.name: "modified"})
        self.assertEqual(verify_run(before, after, after), [])
        self.report.write_bytes(b"newer")
        self.assertTrue(verify_run(before, after, snapshot(self.root, [self.report.name])))

    def test_created_deleted_invalid_and_path_escape(self):
        names = [self.report.name, "result.json", "../outside.txt"]
        before = snapshot(self.root, names)
        self.report.write_bytes(b"present")
        (self.root / "result.json").write_bytes(b'{"incomplete":')
        after = snapshot(self.root, names)
        self.assertEqual(compare(before, after),
                         {self.report.name: "created", "result.json": "invalid", "../outside.txt": "invalid"})
        self.assertEqual(len(verify_run(before, after, after)), 2)
        self.report.unlink()
        self.assertEqual(compare(after, snapshot(self.root, names))[self.report.name], "deleted")

    def test_empty_file_is_invalid(self):
        self.report.touch()
        self.assertEqual(snapshot(self.root, [self.report.name])[self.report.name]["kind"], "invalid")
