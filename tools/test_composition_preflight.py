import copy
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from composition_preflight import CompositionError, validate_composition, validate_rendered_composition


class CompositionTests(unittest.TestCase):
    def setUp(self):
        camera = {
            "projection": "perspective",
            "world_position_mm": [0, -1200, 630],
            "world_forward": [0, 1, 0],
            "horizontal_fov_degrees": 54,
            "lens_shift": [0.02, 0],
        }
        self.composition = {
            "dimensions_mm": [343, 278, 174],
            "dimensions_ref": "assembled",
            "support": "dry porch stone",
            "anchors": [{
                "name": "dog", "source": "production blocking",
                "position_mm": [325, 200, 0], "dimensions_mm": [430, 680, 535],
            }],
            "camera": camera,
            "frame": [1560, 600],
            "crop": [0, 0, 1560, 600],
            "parts": {
                "head": {"dimensions_mm": [75, 63, 34], "reference_ids": ["panel"],
                         "visibility": "readable", "min_size_px": [53, 21]},
            },
        }
        self.data = {
            "workflow": "video", "rules_version": "1.32",
            "_catalog_dimensions_mm": {"assembled": [343, 278, 174]},
            "assets": {"assembled": {"role": "geometry"}, "panel": {"role": "detail"}},
            "required_checks": {"panel": {"role": "detail", "required_visible": True}},
            "units": {"S05": {"route": "reference", "scene_context": "scene",
                              "references": ["assembled", "panel"],
                              "checks": {"panel": {"assets": ["panel"]}}, "composition": self.composition}},
        }
        self.plan = {
            "frame": [1560, 600], "dimensions_mm": [343, 278, 174],
            "targets": {"product": [609, 281, 859, 400], "head": [680, 281, 735, 309]},
        }
        self.evidence = {"camera_pose": copy.deepcopy(camera), "part_dimensions_mm": {"head": [75, 63, 34]}}

    def test_same_assembly_camera_visibility_passes(self):
        validate_rendered_composition(self.data, "S05", self.plan, self.evidence)

    def test_mostly_hidden_pump_fails_before_render(self):
        self.plan["targets"]["head"] = [680, 281, 735, 287]
        with self.assertRaisesRegex(CompositionError, "55 × 6 px"):
            validate_rendered_composition(self.data, "S05", self.plan, self.evidence)

    def test_measured_camera_and_part_scale_cannot_drift(self):
        self.evidence["camera_pose"]["world_position_mm"][2] += 160
        with self.assertRaisesRegex(CompositionError, "world_position_mm differs"):
            validate_rendered_composition(self.data, "S05", self.plan, self.evidence)
        self.evidence["camera_pose"] = self.composition["camera"]
        self.evidence["part_dimensions_mm"]["head"][2] = 39
        with self.assertRaisesRegex(CompositionError, "physical part dimensions"):
            validate_rendered_composition(self.data, "S05", self.plan, self.evidence)

    def test_approved_size_anchor_and_attached_part_reference_required(self):
        self.composition["dimensions_mm"][0] += 20
        with self.assertRaisesRegex(CompositionError, "approved catalog"):
            validate_composition(self.data, "S05")
        self.composition["dimensions_mm"][0] -= 20
        self.composition["anchors"].clear()
        with self.assertRaisesRegex(CompositionError, "scale anchor"):
            validate_composition(self.data, "S05")
        self.data["units"]["S05"]["scene_context"] = "studio"
        self.composition["parts"]["head"]["reference_ids"] = ["unattached"]
        with self.assertRaisesRegex(CompositionError, "attached geometry or detail reference"):
            validate_composition(self.data, "S05")

    def test_required_panel_gets_no_occlusion_waiver(self):
        self.composition["parts"]["head"].update(visibility="occluded", reason="dog crosses")
        with self.assertRaisesRegex(CompositionError, "visible baseline checks"):
            validate_composition(self.data, "S05", self.plan)

    def test_future_version_retains_guard_and_pinned_revision_is_unchanged(self):
        self.data["units"]["S05"].pop("composition")
        self.data["rules_version"] = "1.31"
        validate_composition(self.data, "S05")
        self.data["rules_version"] = "1.33"
        with self.assertRaisesRegex(CompositionError, "composition before generation"):
            validate_composition(self.data, "S05")

    def test_delivery_crop_cannot_cut_product(self):
        self.composition["crop"] = [700, 0, 1560, 600]
        with self.assertRaisesRegex(CompositionError, "silhouette leaves the delivery crop"):
            validate_composition(self.data, "S05", self.plan)


if __name__ == "__main__":
    unittest.main()
