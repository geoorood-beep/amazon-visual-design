"""Regression checks for source selection and reviewed output identity."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from product_lock import (LockError, RULES_VERSION, SCHEMA, check_exports, check_inputs,
                          check_submission, compose_still, digest, load_lock)


class ProductLockTest(unittest.TestCase):
    def setUp(self):
        catalog = patch("style_product.resolve_product_source", return_value=(None, "verified-absence"))
        catalog.start()
        self.addCleanup(catalog.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "lock.json"
        self.asset_fields = {"sku": "sample", "configuration": "retail",
                             "baseline_version": "b1", "version": "v1"}
        self.view = {"view": "front", "camera": "eye_level", "state": "assembled"}
        camera = self.make_file("geometry.png", "geometry")
        label = self.make_file("detail.png", "label reference")
        self.plan = {
            "schema": SCHEMA, "workflow": "style", "rules_version": RULES_VERSION["style"],
            "sku": "sample", "product_key": "sample", "configuration": "retail", "baseline_version": "b1",
            "baseline_approved_by": "approver", "producer": "maker",
            "assets": {
                "geometry": {**camera, **self.asset_fields, **self.view, "id": "g", "role": "geometry"},
                "label": {**label, **self.asset_fields, "id": "d", "role": "detail"},
            },
            "required_checks": {"window_markings": {"role": "detail", "required_visible": True}},
            "units": {"S1": {**self.view, "route": "reference", "references": ["geometry", "label"],
                             "checks": {"window_markings": {"required_visible": True, "assets": ["label"]}}}},
        }

    def ref(self, path):
        return {"path": str(path), "sha256": digest(path)}

    def make_file(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return self.ref(path)

    def make_image(self, name, color, position=None):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("verified still composition uses Pillow")
        image = Image.new("RGBA", (8, 8), color if position is None else (0, 0, 0, 0))
        if position is not None:
            image.putpixel(position, color)
        path = self.root / name
        image.save(path)
        return self.ref(path)

    def load(self):
        self.path.write_text(json.dumps(self.plan), encoding="utf-8")
        return load_lock(self.path, workflow="style", sku="sample")

    def use_composite(self):
        unit = self.plan["units"]["S1"]
        product = self.make_image("layer.png", (20, 44, 230, 255), (4, 5))
        self.plan["assets"]["layer"] = {**product, **self.asset_fields, **self.view,
                                        "id": "layer", "role": "product_layer",
                                        "commercial_origin": {"method": "render", "evidence":
                                                              self.make_file("render.json", "render record")}}
        unit.update(route="product_composite", source="layer")
        return unit, product

    def test_required_detail_in_full_scene_needs_independent_generated_evidence(self):
        unit = self.plan["units"]["S1"]
        generated = self.make_file("scene.png", "regenerated full scene with visible window markings")
        detail = self.make_file("visible.png", "crop of the regenerated window")
        unit["submission"] = {"backend": "verified_ui", "id": "example", "verified_by": "reviewer",
                              "evidence": self.make_file("upload.json", "test proof"),
                              "inputs": [self.plan["assets"][key] for key in unit["references"]],
                              "output": generated}
        observation = {"result": "pass", "evidence": detail}
        review = {"reviewer": "reviewer", "verdict": "pass", "artifact": generated, "candidate": generated,
                  "checks": {"window_markings": observation}}
        unit["exports"] = [review]
        path = Path(generated["path"]).resolve()
        deliveries = {"S1": [path]}
        self.assertEqual(check_exports(self.load(), deliveries), {"S1": {path}})

        observation["result"] = "not_visible"
        with self.assertRaisesRegex(LockError, "failed, unreadable or unverified"):
            check_exports(self.load(), deliveries)
        observation["result"] = "pass"
        observation["evidence"] = self.plan["assets"]["label"]
        with self.assertRaisesRegex(LockError, "product reference cannot be a commercial output"):
            check_exports(self.load(), deliveries)
        observation["evidence"] = detail
        review["reviewer"] = self.plan["producer"]
        with self.assertRaisesRegex(LockError, "independent passing review required"):
            check_exports(self.load(), deliveries)

    def test_full_scene_route_rejects_separate_compositing_assets(self):
        unit, _ = self.use_composite()
        unit["route"] = "reference"
        with self.assertRaisesRegex(LockError, "cannot carry a separate product layer or source"):
            self.load()
        del unit["source"]
        unit["references"].append("layer")
        with self.assertRaisesRegex(LockError, "cannot carry a separate product layer or source"):
            self.load()

    def test_missing_baseline_check_and_wrong_input_are_blocked(self):
        unit, _ = self.use_composite()
        data = self.load()
        with self.assertRaisesRegex(LockError, "input count"):
            check_inputs(data, "S1", [self.plan["assets"]["geometry"]["path"]])
        with self.assertRaisesRegex(LockError, "approved file or order"):
            check_inputs(data, "S1", [self.plan["assets"][k]["path"] for k in ("label", "geometry")])
        unit["checks"] = {}
        with self.assertRaisesRegex(LockError, "no product checks"):
            self.load()

    def test_wrong_sku_attachment_is_rejected(self):
        self.use_composite()
        self.plan["assets"]["geometry"]["sku"] = "other-model"
        with self.assertRaisesRegex(LockError, "different sku"):
            self.load()

    def test_commercial_layer_requires_separate_render_evidence(self):
        _, layer = self.use_composite()
        origin = self.plan["assets"]["layer"].pop("commercial_origin")
        with self.assertRaisesRegex(LockError, "commercial_origin"):
            self.load()
        self.plan["assets"]["layer"]["commercial_origin"] = {**origin, "evidence": layer}
        with self.assertRaisesRegex(LockError, "separate from the asset file"):
            self.load()

    def test_commercial_capture_needs_user_approval_for_that_source(self):
        unit = self.plan["units"]["S1"]
        source = self.make_file("camera.bmp", "actual capture")
        self.plan["assets"]["phone"] = {**source, **self.asset_fields, **self.view,
                                        "id": "phone", "role": "capture"}
        unit.update(route="real_capture", source="phone")
        with self.assertRaisesRegex(LockError, "commercial_capture_approval"):
            self.load()
        approval = {"source_sha256": source["sha256"], "approved_by": "Maker ",
                    "evidence": self.make_file("approval.txt", "user approval for use in S1")}
        unit["commercial_capture_approval"] = approval
        with self.assertRaisesRegex(LockError, "separate user approval"):
            self.load()
        approval["approved_by"] = "user"
        unit["submission"] = {"backend": "direct_asset", "id": "capture",
                              "inputs": [self.plan["assets"][key] for key in unit["references"]], "output": source}
        unit["exports"] = [{"artifact": source, "reviewer": "reviewer", "verdict": "pass", "candidate": source,
                            "checks": {"window_markings": {"result": "pass", "evidence": source}}}]
        path = Path(source["path"]).resolve()
        self.assertEqual(check_exports(self.load(), {"S1": [path]}), {"S1": {path}})
        approval["source_sha256"] = "0" * 64
        with self.assertRaisesRegex(LockError, "does not match the source file"):
            self.load()

    def test_reference_copy_is_blocked_at_submission_and_derived_export(self):
        unit = self.plan["units"]["S1"]
        self.plan["required_checks"]["window_markings"]["required_visible"] = False
        unit["checks"]["window_markings"]["required_visible"] = False
        copied_ref = self.make_file("renamed.png", "label reference")
        unit["submission"] = {"backend": "verified_ui", "id": "example", "verified_by": "reviewer",
                              "evidence": self.make_file("upload.json", "test proof"),
                              "inputs": [self.plan["assets"][key] for key in unit["references"]],
                              "output": copied_ref}
        data = self.load()
        with self.assertRaisesRegex(LockError, "product reference cannot be a commercial output"):
            check_submission(data, "S1", unit["submission"])
        generated = self.make_file("scene.png", "commercial scene")
        unit["submission"]["output"] = generated
        approved = {"reviewer": "reviewer", "verdict": "pass"}
        unit["exports"] = [{**approved, "artifact": generated, "candidate": generated,
                            "checks": {"window_markings": {"result": "pass", "evidence": generated}}}]
        self.plan["units"]["A+"] = {"route": "derived", "sources": ["S1"], "checks": {},
                                    "exports": [{**approved, "artifact": copied_ref, "checks": {},
                                                 "parents": [generated]}]}
        with self.assertRaisesRegex(LockError, "A\\+: product reference cannot be a commercial output"):
            check_exports(self.load(), {"S1": [generated["path"]], "A+": [copied_ref["path"]]})

    def test_correct_composition_passes_and_replaced_delivery_does_not(self):
        unit, product = self.use_composite()
        bg = self.make_image("background.png", (240, 240, 240, 255))
        unit["submission"] = {"backend": "verified_ui", "id": "example", "verified_by": "reviewer",
                              "evidence": self.make_file("upload.json", "test proof"),
                              "inputs": [self.plan["assets"][k] for k in unit["references"]], "output": bg}
        output = self.root / "master.png"
        evidence = self.root / "composition.json"
        compose_still(self.load(), "S1", output, evidence)
        output_ref = self.ref(output)
        unit["exports"] = [{
            "artifact": output_ref, "reviewer": "reviewer", "verdict": "pass", "candidate": bg,
            "checks": {"window_markings": {"result": "pass", "evidence": output_ref}},
            "production": {"method": "product_composite", "source": product,
                           "artifact": output_ref, "evidence": self.ref(evidence)},
        }]
        self.assertEqual(check_exports(self.load(), {"S1": [output]}), {"S1": {output.resolve()}})
        output.write_bytes(b"replacement")
        with self.assertRaisesRegex(LockError, "changed file"):
            check_exports(self.load(), {"S1": [output]})


if __name__ == "__main__":
    unittest.main()
