"""Exercise the formal review and delivery entry point with two real A+ images."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_set
import product_lock
import review_form
import scene_geometry


class FormalStillDeliveryTest(unittest.TestCase):
    def setUp(self):
        catalog = patch("style_product.resolve_product_source", return_value=(None, "verified-absence"))
        catalog.start()
        self.addCleanup(catalog.stop)
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("fixture uses Pillow to produce real images")
        self.Image = Image
        workdir = tempfile.TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        self.root = Path(workdir.name)
        self.folder = self.root / "outputs" / "sample"
        self.folder.mkdir(parents=True)
        self.task_path = self.root / "task.md"
        self.lock_path = self.root / "lock.json"
        self.form_path = self.root / "review.html"
        self.delivery = self.root / "release"
        self.task_path.write_text(
            f"UTA-TASK v2\nproduct: sample\nproduct_lock: formal\n"
            f"rules_version: {product_lock.RULES_VERSION['style']}\ncards: 1\n\n"
            "=== cards/sample/P1_hero.md ===\n---\ncard_version: 2\n"
            "product: sample\nslot: P1\nmodule: scene\nshot_size: wide\n"
            "product_view: front\ncamera: eye_level\nproduct_state: assembled\n---\n",
            encoding="utf-8",
        )
        self.geometry = self.save_image(self.root / "geometry.png", (64, 64))
        self.desktop = self.save_image(self.folder / "P1_hero_desktop_1464x600_v01.png", (1464, 600))
        self.mobile = self.save_image(self.folder / "P1_hero_mobile_600x450_v01.png", (600, 450))
        self.candidate = self.save_image(self.root / "candidate.png", (256, 256))

    def save_image(self, path, size):
        self.Image.new("RGB", size, (35, 54, 95)).save(path)
        return path

    @staticmethod
    def file_ref(path):
        return {"path": str(path), "sha256": product_lock.digest(path)}

    def write_lock(self, rules_version=None, composition=True):
        product = {"sku": "SAMPLE-01", "configuration": "retail", "baseline_version": "b1"}
        view = {"view": "front", "camera": "eye_level", "state": "assembled"}
        lock = {
            "schema": product_lock.SCHEMA, "workflow": "style",
            "rules_version": rules_version or product_lock.RULES_VERSION["style"],
            **product, "product_key": "sample", "baseline_approved_by": "approver", "producer": "maker",
            "assets": {"geometry": {**product, **view, **self.file_ref(self.geometry),
                                    "id": "geometry", "version": "v1", "role": "geometry"}},
            "required_checks": {"shape": {"role": "geometry", "required_visible": False}},
            "units": {"P1": {
                **view, "route": "reference", "references": ["geometry"],
                "checks": {"shape": {"required_visible": False, "assets": ["geometry"]}},
                "submission": {"backend": "verified_runner", "id": "test-run", "verified_by": "worker",
                               "evidence": self.file_ref(self.geometry), "inputs": [self.file_ref(self.geometry)],
                               "output": self.file_ref(self.candidate)},
                "exports": [{"artifact": self.file_ref(path), "candidate": self.file_ref(self.candidate),
                             "reviewer": "reviewer", "verdict": "pass",
                             "checks": {"shape": {"result": "pass", "evidence": self.file_ref(path)}}}
                            for path in (self.desktop, self.mobile)],
            }},
        }
        if composition:
            lock["units"]["P1"]["composition"] = {
                "dimensions_mm": [300, 200, 100], "dimensions_ref": "geometry",
                "support": "studio table", "anchors": [], "frame": [256, 256], "crop": [0, 0, 256, 256],
                "camera": {"projection": "perspective", "world_position_mm": [0, -600, 300],
                           "world_forward": [0, 1, 0], "horizontal_fov_degrees": 50, "lens_shift": [0, 0]},
                "parts": {}, "no_parts_reason": "single-piece fixture with no separate components",
            }
        self.lock_path.write_text(json.dumps(lock), encoding="utf-8")

    def build(self, lock=True):
        return review_form.build(str(self.task_path), out_path=str(self.form_path), root=self.root, mode="link",
                                 product_lock=str(self.lock_path) if lock else None, delivery_dir=self.delivery)

    def test_approved_a_plus_files_are_delivered_together(self):
        self.write_lock()
        result, _ = self.build()
        self.assertTrue(Path(result).is_file())
        manifest = json.loads((self.delivery / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["sku"], "SAMPLE-01")
        self.assertEqual([row["size"] for row in manifest["files"]], [[1464, 600], [600, 450]])
        for row in manifest["files"]:
            self.assertEqual(product_lock.digest(self.delivery / row["path"]), row["sha256"])

    def test_changed_output_is_blocked(self):
        self.write_lock()
        self.save_image(self.mobile, (600, 451))
        with self.assertRaisesRegex(check_set.TaskError, "changed file"):
            self.build()
        self.assertFalse(self.delivery.exists())

    def test_approved_but_wrong_dimensions_are_blocked(self):
        self.save_image(self.desktop, (1464, 601))
        self.write_lock()
        with self.assertRaisesRegex(check_set.TaskError, "1464×601，要求 1464×600"):
            self.build()
        self.assertFalse(self.delivery.exists())

    def test_formal_task_cannot_deliver_without_lock(self):
        with self.assertRaisesRegex(check_set.TaskError, "必须提供 --product-lock"):
            self.build(lock=False)
        self.assertFalse(self.delivery.exists())

    def test_current_formal_reference_requires_composition_for_studio(self):
        self.write_lock(composition=False)
        with self.assertRaisesRegex(check_set.TaskError, "composition"):
            self.build()
        self.assertFalse(self.delivery.exists())
        args = ["render", "--task", str(self.task_path), "--lock", str(self.lock_path),
                "--unit", "P1", "--out", str(self.root / "render"), "--verified-by", "worker"]
        error = io.StringIO()
        with patch("scene_geometry._run_worker") as blender:
            with contextlib.redirect_stderr(error), self.assertRaises(SystemExit):
                scene_geometry.main(args)
            blender.assert_not_called()
        self.assertIn("composition", error.getvalue())

    def test_pinned_367_scene_still_requires_controlled_receipt_for_exact_candidate(self):
        self.write_lock(rules_version="3.67", composition=False)
        task = self.task_path.read_text(encoding="utf-8")
        task = task.replace(f"rules_version: {product_lock.RULES_VERSION['style']}", "rules_version: 3.67")
        task = task.replace("product_state: assembled", "product_state: assembled\nhuman_action: fills the bowl")
        self.task_path.write_text(task, encoding="utf-8")
        render_args = ["render", "--lock", str(self.lock_path), "--unit", "P1", "--out", str(self.root / "render"),
                       "--verified-by", "worker"]
        with patch("scene_geometry._run_worker") as blender:
            for args, expected in ((render_args, "original --task"),
                                   (render_args + ["--task", str(self.task_path)], "scene geometry plan")):
                error = io.StringIO()
                with contextlib.redirect_stderr(error), self.assertRaises(SystemExit):
                    scene_geometry.main(args)
                self.assertIn(expected, error.getvalue())
            blender.assert_not_called()
        with self.assertRaisesRegex(check_set.TaskError, "scene geometry plan"):
            self.build()
        self.assertFalse(self.delivery.exists())

        data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        submission = data["units"]["P1"]["submission"]
        submission["backend"] = "verified_ui"
        self.lock_path.write_text(json.dumps(data), encoding="utf-8")
        with patch("scene_geometry.validate_plan", return_value={"mode": "controlled_render"}):
            with self.assertRaisesRegex(check_set.TaskError, "verified_runner receipt"):
                self.build()
            submission["backend"] = "verified_runner"
            self.lock_path.write_text(json.dumps(data), encoding="utf-8")
            with patch("scene_geometry.validate_result") as verify:
                self.build()
                self.assertEqual(verify.call_args.args[1:], ("P1", self.candidate.resolve()))
                self.assertEqual(verify.call_args.kwargs, {"required": True})


if __name__ == "__main__":
    unittest.main()
