from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_set
import scene_geometry as geometry


class ProjectedTest(unittest.TestCase):
    def test_rejects_missing_route_and_shifted_generated_shape(self):
        with self.assertRaisesRegex(geometry.GeometryError, "verified controlled render"):
            geometry.validate_image_route({"mode": geometry.PROJECTED}, geometry.PROBE)
        geometry.validate_image_route({"mode": geometry.PROJECTED}, geometry.PROJECTED)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            png = root / "output.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + (40).to_bytes(4, "big") * 2)
            def ref(path):
                return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            def doc(name, value):
                path = root / name
                path.write_text(json.dumps(value))
                return ref(path)
            def mask(name, left):
                path = root / name
                path.write_bytes(b"P5\n40 40\n255\n" +
                    bytes(255 if left <= x < left + 20 and 10 <= y < 30 else 0
                          for y in range(40) for x in range(40)))
                return ref(path)
            original = mask("original.pgm", 10)
            projection = doc("projection.json", {"masks": {"product": original}})
            guide = doc("guide.json", {})
            plan = {"mode": geometry.PROJECTED, "frame": [40, 40], "guide": guide,
                    "projection": projection, "targets": {"product": [10, 10, 30, 30]}}
            data = {"_directory": tmp, "workflow": "style", "producer": "producer",
                    "units": {"S1": {"scene_geometry": {"plan": {"sha256": "plan"}}}}}
            def install(found, reviewer="reviewer"):
                review = doc("review.json", {"schema": "uta-projected-image-review/v1",
                    "plan_sha256": "plan", "artifact": ref(png), "reviewer": reviewer,
                    "masks": {"product": found}})
                data["units"]["S1"]["scene_geometry"]["result"] = doc("result.json", {
                    "schema": geometry.RESULT_SCHEMA, "plan_sha256": "plan",
                    "artifact": ref(png), "review": review})
            with patch.object(geometry, "validate_plan", return_value=plan):
                install(mask("matched.pgm", 10))
                self.assertEqual(geometry.validate_result(data, "S1", png)["width_error_pct"], 0)
                install(mask("shifted.pgm", 15))
                with self.assertRaisesRegex(geometry.GeometryError, "overlap"):
                    geometry.validate_result(data, "S1", png)
                install(original, "producer")
                with self.assertRaisesRegex(geometry.GeometryError, "independent"):
                    geometry.validate_result(data, "S1", png)

    def test_current_style_links_rendered_plate_and_rechecks_delivery_pixels(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("product plate needs true RGBA pixels")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()

            def save_json(path, value):
                path.write_text(json.dumps(value), encoding="utf-8")
                return geometry._reference(path)

            frame = (24, 16)
            alpha = Image.new("L", frame)
            alpha.paste(255, (4, 4, 20, 12))
            mask = root / "product.pgm"
            alpha.save(mask)
            product = Image.new("RGBA", frame, (80, 110, 130, 0))
            product.putalpha(alpha)
            background = root / "background.png"
            Image.new("RGB", frame, (100, 90, 70)).save(background)
            scene = root / "locked.blend"
            scene.write_bytes(b"Blender fixture")
            projection = {"masks": {"product": geometry._reference(mask)}, "camera_pose": {"height": 100},
                          "scene_points": {}}
            plan = {"mode": geometry.PROJECTED, "frame": list(frame), "projection": save_json(root / "projection.json", projection),
                    "scene": geometry._reference(scene), "camera_name": "camera", "product_objects": ["product"],
                    "dimensions_mm": [200, 150, 100], "sku": "SAMPLE", "configuration": "retail", "baseline_version": "v1",
                    "parts": {}, "sources": [], "spatial": {"points": []}}
            lock = root / "lock.json"
            data = {"workflow": "style", "rules_version": "3.72", "assets": {}, "_directory": str(root),
                    "units": {"S1": {"route": "reference", "scene_geometry": {"plan": save_json(root / "plan.json", plan)}}}}
            save_json(lock, data)

            def render(options, active, phase):
                self.assertEqual(active, plan)
                self.assertEqual(phase, "plate")
                options.out.mkdir()
                product.save(options.out / "native.png")
                record = {**projection, "schema": geometry.RENDER_SCHEMA, "phase": phase,
                          "scene_sha256": plan["scene"]["sha256"], "camera": plan["camera_name"], "frame": plan["frame"],
                          "product_objects": plan["product_objects"], "parts": {}, "product_dimensions_mm": plan["dimensions_mm"],
                          "sources": [], "artifact": {**geometry._reference(options.out / "native.png"), "path": "native.png"}}
                path = options.out / "worker.json"
                save_json(path, record)
                return record, path

            plate_dir = root / "plate-output"
            args = ["--lock", str(lock), "--unit", "S1"]
            with patch.object(geometry, "validate_plan", return_value=plan), \
                 patch.object(geometry, "_run_worker", side_effect=render), \
                 patch.object(check_set, "lock_for_execution", return_value=data), redirect_stdout(io.StringIO()):
                command = ["product-plate", *args, "--out", str(plate_dir)]
                with patch("sys.stderr", new_callable=io.StringIO) as error, self.assertRaises(SystemExit):
                    check_set.main(command)
                self.assertIn("original --task", error.getvalue())
                self.assertEqual(check_set.main([*command, "--task", str(root / "task.md")]), 0)
                output = root / "placed"
                compose = ["compose-projection", *args, "--out", str(output), "--background", str(background)]
                with patch("sys.stderr", new_callable=io.StringIO) as error, self.assertRaises(SystemExit):
                    geometry.main([*compose, "--layer", str(plate_dir / "product.png")])
                self.assertIn("requires a verified product plate", error.getvalue())
                self.assertEqual(geometry.main([*compose, "--plate", str(plate_dir / "plate.json")]), 0)

            placement = output / "placement.json"
            receipt = json.loads(placement.read_text())
            self.assertEqual(receipt["plate"], geometry._reference(plate_dir / "plate.json"))
            self.assertEqual(receipt["layer"], geometry._reference(plate_dir / "product.png"))
            result = {"plan_sha256": receipt["plan_sha256"], "composite": geometry._reference(placement)}
            placed = output / "placed.png"
            geometry._verify_projected_composite(data, "S1", plan, result, root, placed, background)
            with self.assertRaisesRegex(geometry.GeometryError, "background differs from the image-generator receipt"):
                geometry._verify_projected_composite(data, "S1", plan, result, root, placed, placed)
            (plate_dir / "product.png").write_bytes(b"tampered")
            with self.assertRaisesRegex(geometry.GeometryError, "verified product plate RGBA"):
                geometry._verify_projected_composite(data, "S1", plan, result, root, placed, background)
