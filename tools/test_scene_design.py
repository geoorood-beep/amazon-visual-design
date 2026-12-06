from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from scene_geometry import DESIGN_SCHEMA, GeometryError, _check_design, _reference, _write_json


class DesignReceiptTest(unittest.TestCase):
    def test_exact_draft_camera_and_participant_spans_follow_the_shot(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)

            def file(name):
                target = base / name
                target.write_bytes(name.encode())
                return _reference(target)

            camera = {"projection": "perspective"}
            spatial = {"points": {}, "spans": {"pet_shoulder": {"mm": 430}}, "contacts": []}
            identity = {"sku": "SKU", "configuration": "a", "baseline_version": "v1"}
            data = {**identity, "units": {"S01": {"scene_actors": ["pet"],
                    "composition": {"camera": camera, "anchors": []}}}}
            plan = {"scene": file("designed.blend"), "guide": {"id": "draft", **file("draft.png")},
                    "frame": [160, 120], "camera_name": "Camera", "parts": {},
                    "product_objects": ["body"], "spatial": {**spatial, "details": {}}}
            blocking = _write_json(base / "blocking.json", {**{key: plan[key] for key in
                ("camera_name", "frame", "parts", "product_objects")},
                "camera": camera, "spatial": spatial, "actors": ["pet"], "anchors": []})
            receipt = {"schema": DESIGN_SCHEMA, "unit": "S01", **identity,
                "brief": file("brief.json"), "source_scene": file("source.blend"),
                "scene": plan["scene"], "guide": plan["guide"], "blocking": blocking}
            plan["design"] = _write_json(base / "design.json", receipt)
            _check_design(data, "S01", plan, directory)

            shifted = deepcopy(plan)
            shifted["spatial"]["spans"]["pet_shoulder"]["mm"] = 1200
            with self.assertRaisesRegex(GeometryError, "physical spans"):
                _check_design(data, "S01", shifted, directory)

            other = {**plan, "guide": {"id": "draft", **file("other.png")}}
            with self.assertRaisesRegex(GeometryError, "designed assembly, camera and draft"):
                _check_design(data, "S01", other, directory)

            (base / "brief.json").write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(GeometryError, "original space and camera brief: file missing, empty or changed"):
                _check_design(data, "S01", plan, directory)
