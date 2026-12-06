from copy import deepcopy
import unittest

from spatial_review import SpatialError, check_observation, check_projection, definition


class SpatialReviewTest(unittest.TestCase):
    def setUp(self):
        coordinates = {
            "base": ("product", [0, 0, 0], [52, 73]),
            "lid": ("product", [0, 0, 170], [52, 49]),
            "side": ("product", [300, 0, 170], [75, 47]),
            "floor": ("ground", [0, 0, 0], [52, 73]),
            "seam": ("ground", [300, 0, 0], [75, 72]),
            "back": ("ground", [0, 700, 0], [55, 54]),
            "shoe": ("human", [-400, 0, 0], [30, 79]),
            "knee": ("human", [-400, 0, 500], [27, 42]),
            "shoe_floor": ("ground", [-400, 0, 0], [30, 79]),
            "paw": ("pet", [400, 100, 0], [83, 78]),
            "shoulder": ("pet", [400, 100, 360], [85, 51]),
            "paw_floor": ("ground", [400, 100, 0], [83, 78]),
        }
        spec = {
            "points": {name: {"object": name, "kind": kind, "visible": True}
                       for name, (kind, _, _) in coordinates.items()},
            "spans": {"product_height": {"ends": ["base", "lid"], "mm": 170},
                      "floor_tile": {"ends": ["floor", "seam"], "mm": 300},
                      "knee_height": {"ends": ["shoe", "knee"], "mm": 500},
                      "pet_shoulder": {"ends": ["paw", "shoulder"], "mm": 360}},
            "contacts": [["base", "floor"], ["shoe", "shoe_floor"], ["paw", "paw_floor"]],
            "details": {"water_window": {"part": "window", "asset_id": "window", "visible": True, "text": "MAX / MIN"}},
        }
        self.data = {"units": {"shot": {"scene_actors": ["human", "pet"],
                                        "references": ["window"], "checks": {"water_window": {
                                            "required_visible": True, "assets": ["window"]}},
                                        "composition": {"spatial": spec}}},
                     "assets": {"window": {"role": "detail"}}}
        self.world = {name: {"object": name, "world_mm": world, "pixel": xy}
                      for name, (_, world, xy) in coordinates.items()}
        self.frame = (120, 100)
        self.bounds = {"product": [48, 45, 79, 76], "window": [57, 55, 63, 70]}
        self.obs = {"points": {name: deepcopy(record["pixel"]) for name, record in self.world.items()},
                    "details": {"water_window": {"text": "MAX / MIN", "crop": [58, 56, 62, 67]}}}
        self.spec = definition(self.data, "shot", required=True)

    def test_conforming_scene_reports_physical_and_projected_scale(self):
        points = check_projection(self.spec, self.world, self.frame, self.bounds)
        metrics = check_observation(self.spec, points, self.obs, self.frame, self.bounds)
        self.assertEqual(metrics["spans"]["pet_shoulder"]["physical_mm"], 360)
        self.assertEqual(metrics["spans"]["knee_height"]["deviation_pct"], 0)

    def test_declared_pet_size_and_forced_detail_are_enforced(self):
        self.world["shoulder"]["world_mm"][2] = 1200
        with self.assertRaisesRegex(SpatialError, "pet_shoulder.*physical size"):
            check_projection(self.spec, self.world, self.frame, self.bounds)
        self.spec["details"].clear()
        with self.assertRaisesRegex(SpatialError, "required product detail"):
            definition(self.data, "shot", required=True)

    def test_unaltered_product_mask_still_rejects_actor_or_perspective_drift(self):
        for point in ("knee", "shoulder", "seam"):
            with self.subTest(point=point):
                observed = deepcopy(self.obs)
                observed["points"][point][1] -= 8
                with self.assertRaisesRegex(SpatialError, rf"{point}: spatial point moved"):
                    check_observation(self.spec, self.world, observed, self.frame, self.bounds)

    def test_wrong_contact_or_lettering_blocks_final_image(self):
        self.world["paw_floor"]["world_mm"][0] += 3
        with self.assertRaisesRegex(SpatialError, "paw: Blender contact"):
            check_projection(self.spec, self.world, self.frame, self.bounds)
        self.obs["details"]["water_window"]["text"] = "MIN / MAX"
        with self.assertRaisesRegex(SpatialError, "water_window: text differs"):
            check_observation(self.spec, self.world, self.obs, self.frame, self.bounds)
