import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from design_layout import LayoutError, actor_landmarks, solve_layout


def subject(name, kind, xy, box):
    return {"id": name, "kind": kind, "position_mm": xy, "dimensions_mm": box}


class LayoutTest(unittest.TestCase):
    def spec(self, camera, subjects=None):
        return {"dimensions_mm": [320, 210, 115], "frame": [1600, 900], "camera": camera,
                "subjects": [] if subjects is None else subjects}

    def assert_in_margin(self, layout):
        width, height = layout["frame"]
        margin = layout["camera"]["margin"]
        for row in layout["objects"].values():
            left, top, right, bottom = row["bounds_px"]
            self.assertGreaterEqual(left, math.floor(width * margin))
            self.assertGreaterEqual(top, math.floor(height * margin))
            self.assertLessEqual(right, math.ceil(width * (1 - margin)))
            self.assertLessEqual(bottom, math.ceil(height * (1 - margin)))
            self.assertLess(left, right)
            self.assertLess(top, bottom)

    def test_fits_three_camera_angles_using_a_wide_range_of_actor_sizes(self):
        subjects = [
            subject("child", "human", [-850, 75], [290, 210, 870]),
            subject("tall-adult", "human", [750, 220], [620, 390, 2060]),
            subject("tiny-cat", "pet", [-430, -240], [130, 180, 170]),
            subject("big-dog", "pet", [610, -400], [440, 850, 985]),
        ]
        angles = [(0, 5, "perspective"), (37, 34, "perspective"), (0, 90, "orthographic")]
        results = []
        for azimuth, elevation, mode in angles:
            with self.subTest(azimuth=azimuth, elevation=elevation, projection=mode):
                spec = self.spec({"azimuth_deg": azimuth, "elevation_deg": elevation,
                                  "projection": mode, "margin": 0.12}, subjects)
                layout = solve_layout(spec)
                self.assert_in_margin(layout)
                camera = layout["camera"]
                self.assertGreater(camera["location_mm"][2], 0)
                self.assertGreater(camera["far_clip_mm"], camera["near_clip_mm"])
                self.assertEqual(layout["objects"]["product"]["dimensions_mm"],
                                 {"width": 320, "depth": 210, "height": 115})
                self.assertEqual(layout["objects"]["tall-adult"]["position_mm"], [750, 220, 0])
                self.assertEqual(layout["objects"]["tiny-cat"]["dimensions_mm"]["height"], 170)
                self.assertEqual(layout["objects"]["big-dog"]["dimensions_mm"]["height"], 985)
                results.append(layout["objects"]["product"]["bounds_px"])
        self.assertEqual(len({tuple(row) for row in results}), len(angles))

    def test_level_orthographic_preserves_relative_height_at_different_distances(self):
        spec = self.spec({"projection": "orthographic", "elevation_deg": 0, "height_mm": 210}, [
            subject("adult", "human", [520, 955], [470, 250, 1840]),
            subject("dog", "pet", [-510, -505], [370, 600, 575]),
        ])
        layout = solve_layout(spec)
        product = layout["objects"]["product"]["bounds_px"]
        adult = layout["objects"]["adult"]["bounds_px"]
        dog = layout["objects"]["dog"]["bounds_px"]
        self.assertEqual(layout["camera"]["location_mm"][2], 210)
        self.assertEqual(product[3], dog[3])
        self.assertEqual(product[3], adult[3])
        pixels_per_mm = layout["frame"][0] / layout["camera"]["horizontal_span_mm"]
        for bounds, height in ((product, 115), (adult, 1840), (dog, 575)):
            self.assertAlmostEqual(bounds[3] - bounds[1], height * pixels_per_mm, delta=2)

    def test_perspective_makes_the_nearer_equal_size_subject_larger(self):
        layout = solve_layout(self.spec({"elevation_deg": 0, "height_mm": 260}, [
            subject("near", "pet", [-550, -700], [280, 300, 380]),
            subject("far", "pet", [560, 900], [280, 300, 380]),
        ]))
        near = layout["objects"]["near"]["bounds_px"]
        far = layout["objects"]["far"]["bounds_px"]
        self.assertGreater(near[3] - near[1], far[3] - far[1])
        self.assertGreater(near[2] - near[0], far[2] - far[0])

    def test_camera_matrix_is_orthonormal_and_aimed_at_target(self):
        camera = solve_layout(self.spec({"azimuth_deg": 70, "elevation_deg": 55}))["camera"]
        matrix = camera["matrix_world"]
        right, up, backward, translation = list(zip(*matrix))[:4]
        self.assertEqual(matrix[3], [0, 0, 0, 1])
        self.assertEqual(list(translation[:3]), camera["location_mm"])
        for axis in (right, up, backward):
            self.assertAlmostEqual(sum(v * v for v in axis), 1)
        for a, b in ((right, up), (right, backward), (up, backward)):
            self.assertAlmostEqual(sum(x * y for x, y in zip(a, b)), 0)
        delta = [a - b for a, b in zip(camera["location_mm"], camera["target_mm"])]
        distance = math.sqrt(sum(x * x for x in delta))
        for step, axis in zip(delta, backward):
            self.assertAlmostEqual(step / distance, axis)

    def test_blocks_overlapping_ground_positions_and_impossible_camera_height(self):
        spec = self.spec({}, [subject("dog", "pet", [0, 0], [140, 180, 230])])
        with self.assertRaisesRegex(LayoutError, "ground supports overlap"):
            solve_layout(spec)
        spec = self.spec({"elevation_deg": 42, "height_mm": 175, "target_mm": [0, 0, 60]}, [
            subject("tall", "human", [500, 250], [490, 390, 2050]),
        ])
        with self.assertRaisesRegex(LayoutError, "pinned camera height cannot fit"):
            solve_layout(spec)
        spec = self.spec({}, [subject("dog", "pet", [0, 0, 100], [140, 180, 230])])
        with self.assertRaisesRegex(LayoutError, "needs 2 coordinates"):
            solve_layout(spec)

    def test_accepts_explicit_smaller_support_and_named_catalog_dimensions(self):
        dog = subject("dog", "pet", [275, 0], [520, 540, 430])
        dog.update(heading_deg=34, support_dimensions_mm=[140, 100])
        spec = self.spec({"elevation_deg": 30}, [dog])
        spec["dimensions_mm"] = {"width": 320, "depth": 210, "height": 115}
        layout = solve_layout(spec)
        self.assertEqual(layout["objects"]["dog"]["heading_deg"], 34)
        self.assertEqual(layout["objects"]["dog"]["support_dimensions_mm"], [140, 100])
        self.assert_in_margin(layout)


    def test_seated_and_cropped_actors_keep_authored_pose_and_visible_anchors(self):
        owner = subject("owner", "human", [800, 1050], [410, 595, 1100])
        owner["pose"] = "seated"
        dog = subject("dog", "pet", [-410, -100], [280, 660, 800])
        dog["top_visible"] = False
        layout = solve_layout(self.spec({"elevation_deg": 10}, [owner, dog]))
        owner_pose = layout["objects"]["owner"]
        landmarks = actor_landmarks(owner_pose)
        self.assertEqual(owner_pose["pose"], "seated")
        self.assertEqual(landmarks["base"][2], 0)
        self.assertGreater(landmarks["top"][1], landmarks["joint"][1])
        self.assertFalse(layout["objects"]["dog"]["top_visible"])
        with self.assertRaisesRegex(LayoutError, "cropped actor"):
            solve_layout(self.spec({"elevation_deg": 75}, [dog]))


if __name__ == "__main__":
    unittest.main()
