import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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
