import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from repair_loop import RepairError, read_object, repair, reviewed_file, write_json
from product_lock import digest


ADAPTER = """
import hashlib
import json
from pathlib import Path
import sys

request = json.loads(Path(sys.argv[1]).read_text())
response = {"schema": request["schema"]}
if request["phase"] == "series":
    response["board_joins"] = ["independent comparison"]
elif request["unit"] == "cancel":
    sys.exit(9)
elif request["unit"] == "tamper":
    Path(request["task"]).write_text("changed")
    sys.exit(9)
else:
    artifact = Path.cwd() / "candidate.png"
    artifact.write_text(str(42 if request["attempt"] == 1 else 10))
    response["artifact"] = {"path": str(artifact),
                            "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest()}
Path(request["response"]).write_text(json.dumps(response))
"""


class FixtureGate:
    """An in-process image check with the real file, audit and subprocess boundary."""
    workflow = "video"

    def __init__(self, lock, task):
        self.task = task
        self.raw = read_object(lock)
        self.doc = read_object(task)
        self.units = self.raw["units"]

    def prepare(self, lock, unit, folder):
        if unit == "preflight":
            raise RepairError("missing exact projection")
        return {}

    def validate_slot(self, lock, doc, unit):
        artifact = Path(read_object(lock)["units"][unit]["artifact"])
        width = int(artifact.read_text())
        if width != 10:
            raise RepairError(f"width {width} differs from 10")

    def apply(self, raw, doc, unit, response, folder, preflight):
        artifact = reviewed_file(response["artifact"], folder)
        raw["units"][unit]["artifact"] = str(artifact)

    def validate_series(self, lock, doc):
        for unit in self.units:
            self.validate_slot(lock, doc, unit)
        if doc["detail_lock"].get("board_joins") != ["independent comparison"]:
            raise RepairError("missing cross-shot evidence")


class RepairTest(unittest.TestCase):
    def setup_run(self, path, units, attempts=3):
        original_lock = path / "lock.json"
        task = path / "board.json"
        script = path / "adapter.py"
        script.write_text(ADAPTER, encoding="utf-8")
        declared = {}
        for name in units:
            image = path / (name + ".png")
            image.write_text("10" if name == "kept" else "99")
            declared[name] = {"route": "reference", "artifact": str(image)}
        write_json(original_lock, {"units": declared})
        write_json(task, {"detail_lock": {}})
        snapshot = [source.read_bytes() for source in (original_lock, task)]
        out = path / "repair"
        report = repair(FixtureGate(original_lock, task), original_lock, out,
                        [sys.executable, str(script)], attempts)
        self.assertEqual(read_object(out / "report.json"), report)
        self.assertEqual([source.read_bytes() for source in (original_lock, task)], snapshot)
        return report, declared, out

    def test_retries_only_failed_slot_then_verifies_the_series(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, declared, out = self.setup_run(Path(tmp), ("kept", "repair"))
            self.assertEqual(report["status"], "PASSED")
            self.assertEqual(report["units"]["kept"], {"status": "KEPT", "attempts": []})
            attempts = report["units"]["repair"]["attempts"]
            self.assertEqual([item["status"] for item in attempts], ["REJECTED", "PASSED"])
            second_request = read_object(Path(attempts[1]["request"]))
            self.assertIn("width 42", second_request["failure"])
            self.assertTrue(Path(second_request["previous_response"]).is_file())
            lock = read_object(Path(report["candidate_lock"]))
            self.assertEqual(lock["units"]["kept"], declared["kept"])
            self.assertEqual(Path(lock["units"]["repair"]["artifact"]).read_text(), "10")
            self.assertEqual(read_object(out / "series" / "request.json")["phase"], "series")
            self.assertEqual(read_object(Path(report["task"]))["detail_lock"]["board_joins"],
                             ["independent comparison"])

    def test_blocked_preflight_or_unknown_backend_failure_does_not_resubmit(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, _, out = self.setup_run(Path(tmp), ("preflight", "cancel"))
            self.assertEqual(report["status"], "UNIT_CHECK_FAILED")
            self.assertEqual(report["units"]["preflight"]["attempts"], [])
            self.assertIn("missing exact projection", report["units"]["preflight"]["preflight_failure"])
            self.assertEqual([a["status"] for a in report["units"]["cancel"]["attempts"]], ["ADAPTER_FAILED"])
            self.assertFalse((out / "series").exists())

    def test_detects_changed_locked_input_even_on_backend_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, _, _ = self.setup_run(Path(tmp), ("tamper", "repair"))
            self.assertEqual(report["status"], "INPUT_CHANGED")
            self.assertNotIn("repair", report["units"])

    def test_attempt_cap_keeps_the_original_instead_of_installing_a_rejected_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, declared, _ = self.setup_run(Path(tmp), ("repair",), attempts=1)
            self.assertEqual(report["status"], "UNIT_CHECK_FAILED")
            self.assertEqual(read_object(Path(report["candidate_lock"]))["units"], declared)

    def test_rejects_artifact_outside_the_attempt_or_with_wrong_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "attempt"
            output.mkdir()
            old = root / "kept.png"
            old.write_bytes(b"existing reviewed frame")
            with self.assertRaisesRegex(RepairError, "must be inside"):
                reviewed_file({"path": str(old), "sha256": digest(old)}, output)
            candidate = output / "fresh.png"
            candidate.write_bytes(b"new frame")
            with self.assertRaisesRegex(RepairError, "missing or changed"):
                reviewed_file({"path": str(candidate), "sha256": digest(old)}, output)


if __name__ == "__main__":
    unittest.main()
