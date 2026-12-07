"""Exercise the formal review and delivery entry point with two real A+ images."""
import contextlib
import io
import json
import re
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

    def set_task_version(self, version):
        task = self.task_path.read_text(encoding="utf-8")
        self.task_path.write_text(re.sub(r"^rules_version: [^\n]+", f"rules_version: {version}", task, flags=re.M),
                                  encoding="utf-8")

    def write_lock(self, rules_version="3.71", composition=True):
        self.set_task_version(rules_version)
        product = {"sku": "SAMPLE-01", "configuration": "retail", "baseline_version": "b1"}
        view = {"view": "front", "camera": "eye_level", "state": "assembled"}
        lock = {
            "schema": product_lock.SCHEMA, "workflow": "style",
            "rules_version": rules_version,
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

    def test_legacy_formal_reference_requires_composition_for_studio(self):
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

    def test_execution_receives_human_and_pet_from_the_original_card(self):
        self.write_lock("3.71")
        task = self.task_path.read_text(encoding="utf-8")
        task = task.replace("product_state: assembled", "product_state: assembled\nperson_id: HP02\npet_id: DP01")
        self.task_path.write_text(task, encoding="utf-8")
        with patch("check_set.style_scene_plan", return_value=None) as validate:
            lock = check_set.lock_for_execution(self.lock_path, self.task_path, "P1")
        self.assertEqual(lock["_style_scene_actors"], {"P1": ["human", "pet"]})
        self.assertEqual(lock["_style_scene_units"], {"P1"})
        self.assertEqual(validate.call_args.args, (lock, "P1"))

    def test_legacy_studio_keeps_approved_layer_but_new_studio_cannot_use_it(self):
        self.write_lock()
        data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        data["assets"]["layer"] = {**data["assets"]["geometry"], **self.file_ref(self.candidate), "id": "layer",
                                   "role": "product_layer", "commercial_origin": {"method": "render",
                                                                                  "evidence": self.file_ref(self.geometry)}}
        data["units"]["P1"].update(route="product_composite", source="layer")
        self.lock_path.write_text(json.dumps(data), encoding="utf-8")
        check_set.lock_for_execution(self.lock_path, self.task_path, "P1")

        current = product_lock.RULES_VERSION["style"]
        self.set_task_version(current)
        data["rules_version"] = current
        self.lock_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(product_lock.LockError, "current generated product images require a whole-scene redraw"):
            check_set.lock_for_execution(self.lock_path, self.task_path, "P1")
        data["units"]["P1"].update(route="reference", scene_context="studio")
        del data["units"]["P1"]["source"]
        self.lock_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(product_lock.LockError, "same-shot 360° model guide"):
            check_set.lock_for_execution(self.lock_path, self.task_path, "P1")
        data["units"]["P1"].update(route="product_composite", source="layer")

        task = self.task_path.read_text(encoding="utf-8")
        self.task_path.write_text(task.replace("product_state: assembled", "product_state: assembled\npet: golden retriever"),
                                  encoding="utf-8")
        for rules_version in ("3.71", "3.70"):
            with self.subTest(rules_version=rules_version):
                self.set_task_version(rules_version)
                data["rules_version"] = rules_version
                self.lock_path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(product_lock.LockError, "须用逐镜投影合成或同机位实拍"):
                    check_set.lock_for_execution(self.lock_path, self.task_path, "P1")
                data["units"]["P1"]["route"] = "reference"
                data["units"]["P1"].pop("source")
                self.lock_path.write_text(json.dumps(data), encoding="utf-8")
                with patch("scene_geometry.validate_plan", return_value={"mode": "controlled_render"}):
                    with self.assertRaisesRegex(product_lock.LockError, "verified controlled render"):
                        check_set.lock_for_execution(self.lock_path, self.task_path, "P1")
                data["units"]["P1"].update(route="product_composite", source="layer")

    def test_pinned_367_scene_still_requires_controlled_receipt_for_exact_candidate(self):
        self.write_lock(rules_version="3.67", composition=False)
        task = self.task_path.read_text(encoding="utf-8")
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

    def test_projected_image25_original_manifest_can_ship_only_after_geometry_review(self):
        self.write_lock(rules_version="3.69")
        data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        row = data["units"]["P1"]
        receipt = {"backend": "image25", "id": "image25-request", "inputs": [self.file_ref(self.geometry)],
                   "output": self.file_ref(self.candidate)}
        row["submission"] = receipt
        manifest = self.root / "image25-manifest.json"
        manifest.write_text(json.dumps({"status": "PENDING_GEOMETRY_REVIEW", "product_lock_unit": "P1",
                                        "product_lock_submission": receipt}), encoding="utf-8")
        original = manifest.read_bytes()
        row["submission_record"] = self.file_ref(manifest)
        self.lock_path.write_text(json.dumps(data), encoding="utf-8")

        with patch("scene_geometry.validate_plan", return_value=None):
            with self.assertRaisesRegex(check_set.TaskError, "does not match its image25 run manifest"):
                self.build()
        plan = {"mode": "projected_codex", "frame": [256, 256], "dimensions_mm": [300, 200, 100],
                "targets": {"product": [30, 30, 160, 160]}}
        with patch("scene_geometry.validate_plan", return_value=plan):
            with patch("scene_geometry.validate_result", side_effect=scene_geometry.GeometryError("geometry review missing")):
                with self.assertRaisesRegex(check_set.TaskError, "geometry review missing"):
                    self.build()
            self.assertFalse(self.delivery.exists())
            with patch("scene_geometry.validate_result") as verify:
                self.build()
                self.assertEqual(verify.call_args.args[1:], ("P1", self.candidate.resolve()))
                self.assertEqual(verify.call_args.kwargs, {"required": True})
        self.assertTrue(self.delivery.exists())
        self.assertEqual(manifest.read_bytes(), original)

    def test_spatial_image25_ships_only_checked_composition_or_proportional_exports(self):
        from locked_composite import composite

        def write_record(name, value):
            path = self.root / name
            path.write_text(json.dumps(value), encoding="utf-8")
            return self.file_ref(path)

        frame = (256, 256)
        bounds = [78, 76, 178, 116]
        alpha = self.Image.new("L", frame)
        alpha.paste(255, bounds)
        mask = self.root / "product.pgm"
        alpha.save(mask)
        layer = self.root / "product.png"
        rgba = self.Image.new("RGBA", frame, (135, 115, 95, 0))
        rgba.putalpha(alpha)
        rgba.save(layer)
        placed = self.root / "placed.png"
        composite(self.candidate, layer, None, alpha.tobytes(), frame).save(placed)
        projection = write_record("projection.json", {"masks": {"product": self.file_ref(mask)}})
        plan_ref = write_record("plan.json", {"test": "locked Blender projection input"})
        points = {"product": [100, 100], "human": [170, 140]}
        spatial = {"points": {name: {"visible": True} for name in points}, "spans": {}, "contacts": [], "details": {}}
        plan = {"mode": "projected_codex", "frame": list(frame), "dimensions_mm": [300, 200, 100],
                "targets": {"product": bounds}, "guide": self.file_ref(self.geometry), "projection": projection,
                "spatial": spatial, "scene_points": {name: {"pixel": pixel} for name, pixel in points.items()},
                "sources": [self.file_ref(self.geometry)]}

        self.write_lock("3.71")
        data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        row = data["units"]["P1"]
        row["composition"]["spatial"] = spatial
        receipt = {"backend": "image25", "id": "image25-request", "inputs": [self.file_ref(self.geometry)],
                   "output": self.file_ref(self.candidate)}
        row["submission"] = receipt
        row["submission_record"] = write_record("image25-manifest.json", {"status": "PENDING_GEOMETRY_REVIEW",
                                                                          "product_lock_unit": "P1",
                                                                          "product_lock_submission": receipt})
        original = Path(row["submission_record"]["path"]).read_bytes()
        review = write_record("review.json", {"schema": "uta-projected-image-review/v1", "plan_sha256": plan_ref["sha256"],
                                             "artifact": self.file_ref(placed), "reviewer": "reviewer",
                                             "masks": {"product": self.file_ref(mask)},
                                             "observations": {"points": points, "details": {}}})

        def save_result(background):
            placement = write_record("placement.json", {"schema": "uta-projected-composite/v1", "plan_sha256": plan_ref["sha256"],
                          "background": self.file_ref(background), "layer": self.file_ref(layer), "artifact": self.file_ref(placed)})
            row["scene_geometry"] = {"plan": plan_ref, "result": write_record("result.json", {"schema": scene_geometry.RESULT_SCHEMA,
                                     "plan_sha256": plan_ref["sha256"], "artifact": self.file_ref(placed),
                                     "review": review, "composite": placement})}

        def save_variant(record, path, crop, size, *, redraw=False):
            with self.Image.open(placed) as master:
                image = master.crop(crop).resize(size, self.Image.Resampling.LANCZOS)
            if redraw:
                image.putpixel((0, 0), (0, 0, 0, 255))
            image.save(path)
            row["exports"][record].update(artifact=self.file_ref(path), candidate=self.file_ref(placed),
                                          export_transform={"crop": crop},
                                          checks={"shape": {"result": "pass", "evidence": self.file_ref(path)}})

        def save_lock():
            self.lock_path.write_text(json.dumps(data), encoding="utf-8")

        desktop_crop = [0, 60, 244, 160]
        save_variant(0, self.desktop, desktop_crop, (1464, 600))
        save_variant(1, self.mobile, [0, 0, 256, 192], (600, 450))
        with patch("scene_geometry.validate_plan", return_value=plan):
            alternate_background = self.root / "alternate.png"
            self.Image.new("RGB", frame, (35, 55, 95)).save(alternate_background)
            save_result(alternate_background)
            save_lock()
            with self.assertRaisesRegex(check_set.TaskError, "background differs from the image-generator receipt"):
                self.build()

            save_result(self.candidate)
            save_variant(0, self.desktop, [0, 35, 244, 135], (1464, 600))
            save_lock()
            with self.assertRaisesRegex(check_set.TaskError, "crop cuts the reviewed human point"):
                self.build()

            save_variant(0, self.desktop, desktop_crop, (1464, 600), redraw=True)
            save_lock()
            with self.assertRaisesRegex(check_set.TaskError, "export pixels differ"):
                self.build()

            save_variant(0, self.desktop, desktop_crop, (1464, 600))
            save_lock()
            self.build()
        self.assertTrue(self.delivery.exists())
        self.assertEqual(Path(row["submission_record"]["path"]).read_bytes(), original)
        published = json.loads((self.delivery / "manifest.json").read_text(encoding="utf-8"))["files"]
        self.assertEqual(published[0]["native_size"], [256, 256])
        self.assertEqual(published[0]["crop"], desktop_crop)
        self.assertTrue(published[0]["resampled"])

    def test_whole_scene_redraw_packages_only_reviewed_raw_native_bytes(self):
        """Whole-scene redraw delivery from 3.72; 3.73+ add the workflow intake gate checked below."""
        from types import SimpleNamespace

        def write(name, record):
            path = self.root / name
            path.write_text(json.dumps(record), encoding="utf-8")
            return self.file_ref(path)

        self.write_lock("3.72")
        data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        row = data["units"]["P1"]
        data["assets"] = {"draft": {**self.file_ref(self.geometry), "id": "draft", "role": "scene", "version": "v1"}}
        row.update(scene_context="studio", references=["draft"],
                   checks={"shape": {"required_visible": False, "assets": ["draft"]}})
        bounds = [78, 76, 178, 116]
        mask_path = self.root / "shape.pgm"
        mask = self.Image.new("L", (256, 256))
        mask.paste(255, bounds)
        mask.save(mask_path)
        spatial = {"points": {}, "spans": {}, "contacts": [], "details": {}}
        plan = {
            "mode": "projected_codex", "finish": "whole_scene_redraw", "frame": [256, 256],
            "dimensions_mm": [300, 200, 100], "targets": {"product": bounds},
            "guide": {"id": "draft", **self.file_ref(self.geometry)},
            "projection": write("projection.json", {"masks": {"product": self.file_ref(mask_path)}}),
            "spatial": spatial, "scene_points": {},
        }
        plan_ref = write("plan.json", plan)
        row["composition"].update(dimensions_ref="draft", spatial=spatial, anchors=[
            {"name": "table", "source": "measured", "position_mm": [0, 0, 0], "dimensions_mm": [500, 400, 300]},
        ])
        receipt = {
            "backend": "image25", "id": "full-redraw", "inputs": [self.file_ref(self.geometry)],
            "output": self.file_ref(self.candidate),
            "scene_geometry": {"finish": "whole_scene_redraw", "plan_sha256": plan_ref["sha256"]},
        }
        row["submission"] = receipt
        row["submission_record"] = write("generated.json", {
            "status": "PENDING_GEOMETRY_REVIEW", "output_role": "WHOLE_SCENE_REDRAW",
            "product_lock_unit": "P1", "product_lock_submission": receipt,
        })
        reviewer = write("review.json", {
            "schema": "uta-projected-image-review/v1", "plan_sha256": plan_ref["sha256"],
            "artifact": self.file_ref(self.candidate), "reviewer": "geometry reviewer",
            "masks": {"product": self.file_ref(mask_path)}, "observations": {"points": {}, "details": {}},
        })
        result = {"schema": scene_geometry.RESULT_SCHEMA, "plan_sha256": plan_ref["sha256"],
                  "artifact": self.file_ref(self.candidate), "review": reviewer}
        approval = {
            "artifact": self.file_ref(self.candidate), "candidate": self.file_ref(self.candidate),
            "reviewer": "reviewer", "verdict": "pass",
            "checks": {"shape": {"result": "pass", "evidence": self.file_ref(self.candidate)}},
        }
        row["exports"] = [approval]

        def save():
            row["scene_geometry"] = {"plan": plan_ref, "result": write("result.json", result)}
            self.lock_path.write_text(json.dumps(data), encoding="utf-8")

        library = SimpleNamespace(reference_hashes=set(), dimensions_mm={"assembled": [300, 200, 100]})
        with patch("style_product.verify_lock", return_value=(library, "catalog")), \
                patch("product_library.read_model_360", return_value={}), \
                patch("scene_geometry.validate_plan", return_value=plan):
            result["composite"] = write("placement.json", {})
            save()
            with self.assertRaisesRegex(check_set.TaskError, "without product layers"):
                self.build()
            result.pop("composite")
            other = self.root / "modified.png"
            self.Image.new("RGB", (256, 256), (35, 54, 96)).save(other)
            approval["artifact"] = self.file_ref(other)
            save()
            with self.assertRaisesRegex(check_set.TaskError, "reviewed raw full-scene redraw"):
                self.build()
            approval["artifact"] = self.file_ref(self.candidate)
            current = product_lock.RULES_VERSION["style"]
            self.set_task_version(current)
            data["rules_version"] = current
            save()
            with self.assertRaisesRegex(check_set.TaskError, "workflow intake blocked"):
                self.build()
            self.assertFalse(self.delivery.exists())
            self.set_task_version("3.72")
            data["rules_version"] = "3.72"
            save()
            self.build()
        self.assertEqual((self.delivery / "P1-redraw.png").read_bytes(), self.candidate.read_bytes())
        produced = json.loads((self.delivery / "manifest.json").read_text(encoding="utf-8"))["files"]
        self.assertEqual(produced[0]["size"], [256, 256])
        self.assertEqual(produced[0]["finish"], "whole_scene_redraw")

        task = self.task_path.read_text(encoding="utf-8").replace("P1", "M1")
        self.task_path.write_text(task, encoding="utf-8")
        data["units"] = {"M1": row}
        save()
        with patch("style_product.verify_lock", return_value=(library, "catalog")), \
                patch("product_library.read_model_360", return_value={}), \
                patch("scene_geometry.validate_plan", return_value=plan) as validate:
            lock = check_set.lock_for_execution(self.lock_path, self.task_path, "M1")
            self.assertEqual(lock["_style_scene_plans"], {"M1": plan})
            self.assertTrue(validate.call_args.kwargs["required"])


if __name__ == "__main__":
    unittest.main()
