import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from product_lock import OWN_WORKFLOW, SCHEMA, LockError, load_lock
from repair_loop import FormalGate, RepairError


class CrossRepoTest(unittest.TestCase):
    def write_lock(self, tmp, workflow, version):
        path = Path(tmp) / "lock.json"
        path.write_text(json.dumps({"schema": SCHEMA, "workflow": workflow, "rules_version": version}),
                        encoding="utf-8")
        return path

    def test_this_repo_checks_style_locks(self):
        self.assertEqual(OWN_WORKFLOW, "style")

    def test_video_locks_point_to_utavideo(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = self.write_lock(tmp, "video", "1.43")
            with self.assertRaisesRegex(LockError, "geoorood-beep/utavideo"):
                load_lock(lock, workflow="video")
            with self.assertRaisesRegex(RepairError, "geoorood-beep/utavideo"):
                FormalGate(lock, Path(tmp) / "task.json")


if __name__ == "__main__":
    unittest.main()
