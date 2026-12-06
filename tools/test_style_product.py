"""Exercise the shared PW002-S input through Style's normal entry points."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_card
import check_set
import product_library
import style_product
from product_lock import LockError, check_commercial_output, digest, load_lock

ROOT = Path(__file__).resolve().parents[1]


class StyleProductTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.repo = self.root / "product"
        self.sku = self.repo / "PW002-S"
        self.sku.mkdir(parents=True)
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://github.com/geoorood-beep/product.git")
        rows = check_set.load_views(ROOT / "products" / "pw002_s" / "ref_views.csv")
        self.assets = {}
        for row in rows:
            key = row["path"].split("/")[-1]
            role = "geometry" if key.startswith("V") else "detail"
            asset = self.fixture_asset(key, role, state=row["state"], view=row["view"], camera=row["cameras"][0])
            self.assets[key] = asset
        self.assets["V06"].update(view="top", camera="top_down_180")
        self.assets["V08"]["camera"] = "low_wide"
        self.assets["retired"] = self.fixture_asset("retired", "provenance")
        retired_window = self.fixture_asset("old-window", "geometry", state="assembled", view="front", camera="eye_level")
        self.assets["old-window"] = retired_window
        self.assets["VD4-motion"] = self.fixture_asset("VD4-motion", "capture", state="motion", file_origin="video_frame")
        self.index = self.sku / "asset-index.json"
        geometry = [a["id"] for a in self.assets.values() if a["role"] == "geometry"]
        detail = [a["id"] for a in self.assets.values() if a["role"] == "detail"]
        self.index.write_text(json.dumps({"schema": "uta-product-assets/v1", "sku": "PW002-S",
                                          "status": "approved", "configuration": "10 L test",
                                          "package_version": "example-v1", "assets": list(self.assets.values()),
                                          "retired": [{"id": "superseded-window", "sha256": retired_window["sha256"]}],
                                          "routing": {"geometry": geometry, "pump_assembly": detail,
                                                      "function_evidence": ["VD4-motion"], "provenance_only": ["retired"]}}))
        for sku, status in (("FOUNTAIN-TEST", "approved"), ("FOUNTAIN-DRAFT", "draft")):
            directory = self.repo / sku
            directory.mkdir()
            path = directory / "front.png"
            path.write_bytes(f"approved front for {sku}".encode())
            index = {"schema": "uta-product-assets/v1", "sku": sku, "status": status, "configuration": "steel",
                     "package_version": "generic-v1", "routing": {"geometry": ["front"]}, "assets": [
                         {"id": "front", "role": "geometry", "view": "front", "camera": "eye_level",
                          "state": "assembled", "path": path.name, "sha256": digest(path)}]}
            (directory / "asset-index.json").write_text(json.dumps(index))
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "test product bundle")
        env = patch.dict(os.environ, {"UTA_PRODUCT_LIBRARY": str(self.repo)})
        env.start()
        self.addCleanup(env.stop)
        head = subprocess.check_output(["git", "-C", str(self.repo), "rev-parse", "HEAD"], text=True).strip()
        self.git("update-ref", "refs/remotes/origin/main", head)
        remote = patch("product_library._remote_main", return_value=head)
        remote.start()
        self.addCleanup(remote.stop)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def fixture_asset(self, key, role, **fields):
        path = self.sku / f"{key}.png"
        path.write_bytes(f"test asset {key}".encode())
        return {"id": key, "role": role, "path": path.name, "sha256": digest(path), **fields}

    def visual_release(self, baseline_version="generic-v1"):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("visual release fixture uses real PNGs")
        sku = "FOUNTAIN-TEST"
        index_path = self.repo / sku / "asset-index.json"
        index = json.loads(index_path.read_text())
        dimensions = [310, 250, 145]
        index["dimensions_mm"] = {"assembled": dimensions}
        index_path.write_text(json.dumps(index))
        release_id = "sample-pilot"
        release = self.repo / "visual-releases" / release_id
        release.mkdir(parents=True)
        review = release / "review.md"
        review.write_text("Synthetic test approval for scene workflow reference.")
        shots = []
        for number, shot_id in enumerate(("low", "oblique", "overhead"), 1):
            shot = {"id": shot_id}
            for kind, channel in (("image", 35), ("projection", 70)):
                path = release / f"{shot_id}-{kind}.png"
                size = (25 + number, 20)
                Image.new("RGB", size, (channel, 30, 10)).save(path)
                shot[kind] = {"path": path.name, "sha256": digest(path), "size_px": list(size)}
            shots.append(shot)
        manifest = {"schema": "uta-visual-release/v1", "release_id": release_id, "status": "pilot_approved",
                    "usage": "scene_workflow_reference", "review": {"path": review.name, "sha256": digest(review)},
                    "products": {sku: {"configuration": "steel", "baseline_version": baseline_version,
                                      "index_sha256": digest(index_path), "assembled_mm": dimensions, "shots": shots}}}
        (release / "manifest.json").write_text(json.dumps(manifest))
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "synthetic visual pilot")
        commit = subprocess.check_output(["git", "-C", str(self.repo), "rev-parse", "HEAD"], text=True).strip()
        return release, commit

    def test_style_visual_release_matches_shared_lookup_and_blocks_changed_bytes(self):
        release, commit = self.visual_release()
        sample = ["--sku", "FOUNTAIN-TEST", "--configuration", "steel", "--baseline-version", "generic-v1"]
        with patch("product_library._remote_main", return_value=commit):
            style, direct = io.StringIO(), io.StringIO()
            with redirect_stdout(style):
                self.assertEqual(check_set.main(["visual-release", release.name, *sample]), 0)
            with redirect_stdout(direct):
                self.assertEqual(product_library.main(["--visual-release", release.name, *sample]), 0)
            result = json.loads(style.getvalue())
            self.assertEqual(result, json.loads(direct.getvalue()))
            self.assertEqual(result["role"], "scene")
            self.assertEqual(result["catalog_commit"], commit)
            self.assertEqual([shot["id"] for shot in result["shots"]], ["low", "oblique", "overhead"])
            self.assertEqual(Path(result["shots"][0]["image"]["path"]), (release / "low-image.png").resolve())
            (release / "low-image.png").write_bytes(b"changed checkout")
            error = io.StringIO()
            with redirect_stderr(error):
                self.assertEqual(check_set.main(["visual-release", release.name, *sample]), 1)
            self.assertIn("differs from the committed bytes", error.getvalue())

    def test_style_visual_release_blocks_a_committed_product_baseline_mismatch(self):
        release, commit = self.visual_release(baseline_version="wrong-version")
        error = io.StringIO()
        with patch("product_library._remote_main", return_value=commit), redirect_stderr(error):
            self.assertEqual(check_set.main(["visual-release", release.name, "--sku", "FOUNTAIN-TEST"]), 1)
        self.assertIn("visual release differs from the approved product baseline", error.getvalue())

    def task(self, ref="product-library:PW002-S/V01", *, product="pw002_s", sku=None):
        sample = (ROOT / "tools" / "fixtures" / "round10l_v2_task.md").read_text()
        main = sample.split("\n=== cards/round10l/S1", 1)[0]
        main = main.replace("round10l", product).replace(f"products/{product}/ref/front_high.png", ref)
        main = main.replace("scope: full", "scope: patch").replace("cards: 23", "cards: 1")
        if sku:
            main = main.replace("scope: patch", f"scope: patch\nsku: {sku}")
        path = self.root / "task.md"
        path.write_text(main)
        return path

    def test_generic_registered_sku_selects_library_and_never_local_override(self):
        output = io.StringIO()
        task = self.task("none", product="round10l", sku="FOUNTAIN-TEST")
        compiled = self.root / "compiled.md"
        self.assertEqual(check_set.run(task, emit=compiled, root=ROOT, out=output), 0, output.getvalue())
        _, [(_, body)], errors = check_card.parse_task(compiled.read_text())
        self.assertFalse(errors)
        card = self.root / "M1_white.md"
        card.write_text(body)
        errors, _, context = check_card.validate(card, {})
        self.assertFalse(errors, errors)
        self.assertEqual(Path(context["attach"][0][1]), (self.repo / "FOUNTAIN-TEST" / "front.png").resolve())
        card.write_text(body.replace("product-library:FOUNTAIN-TEST/front", "products/round10l/ref/front_high.png"))
        errors, _, _ = check_card.validate(card, check_card.load_index())
        self.assertIn("Use product-library:<exact SKU>/<asset ID>", " ".join(errors))
        old_views = ROOT / "products" / "round10l" / "ref_views.csv"
        self.assertEqual(check_set.run(task, root=ROOT, views_path=old_views, out=output), 2)
        self.assertIn("cannot override the shared product library", output.getvalue())

    def test_generic_fallback_requires_verified_absence(self):
        output = io.StringIO()
        local_ref = "products/round10l/ref/front_high.png"
        absent = self.task(local_ref, product="round10l", sku="FOUNTAIN-ABSENT")
        self.assertEqual(check_set.run(absent, root=ROOT, out=output), 0, output.getvalue())
        self.assertIn("FOUNTAIN-ABSENT design_manuscript", output.getvalue())
        with patch.dict(os.environ, {"UTA_PRODUCT_LIBRARY": ""}), patch("product_library.Path.home", return_value=self.root):
            self.assertEqual(check_set.run(absent, root=ROOT, out=output), 2)
            self.assertIn("UTA_PRODUCT_LIBRARY", output.getvalue())
        draft = self.task(local_ref, product="round10l", sku="FOUNTAIN-DRAFT")
        self.assertEqual(check_set.run(draft, root=ROOT, out=output), 2)
        self.assertIn("not the approved SKU bundle", output.getvalue())

    def test_generic_formal_lock_requires_catalog_pin(self):
        library = style_product.load_product_library("FOUNTAIN-TEST")
        identity = {"sku": library.sku, "configuration": library.configuration, "baseline_version": library.version}
        view = {"view": "front", "camera": "eye_level", "state": "assembled"}
        plan = {"schema": "uta-product-lock/v1", "workflow": "style", "rules_version": check_set.PRODUCT_LOCK_VERSION,
                **identity, "product_key": "round10l", "producer": "tester", "baseline_approved_by": "reviewer",
                "assets": {"shape": {**library.resolve("front"), **identity, "version": library.version}},
                "required_checks": {"shape": {"role": "geometry", "required_visible": False}},
                "units": {"S1": {**view, "route": "reference", "references": ["shape"],
                                 "checks": {"shape": {"required_visible": False, "assets": ["shape"]}}}}}
        path = self.root / "generic-lock.json"
        path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(LockError, "differs from approved product library version or revision"):
            load_lock(path, workflow="style")
        plan["library"] = library.pin
        path.write_text(json.dumps(plan))
        self.assertEqual(load_lock(path, workflow="style")["_style_library"].pin, library.pin)

    def test_selected_file_reaches_the_card_and_old_path_is_rejected(self):
        compiled = self.root / "compiled.md"
        output = io.StringIO()
        self.assertEqual(check_set.run(self.task(), emit=compiled, root=ROOT, out=output), 0, output.getvalue())
        _, [(name, body)], errors = check_card.parse_task(compiled.read_text())
        self.assertFalse(errors)
        path = self.root / Path(name).name
        path.write_text(body)
        errors, _, context = check_card.validate(path, {})
        self.assertFalse(errors, errors)
        self.assertEqual(context["attach"][0][1], str((self.sku / "V01.png").resolve()))
        (self.sku / "V01.png").write_bytes(b"tampered")
        errors, _, _ = check_card.validate(path, {})
        self.assertIn("changed file", " ".join(errors))
        (self.sku / "V01.png").write_bytes(b"test asset V01")
        self.assertEqual(check_set.run(self.task("products/pw002_s/ref/baseline_front.png"), root=ROOT, out=output), 1)
        self.assertIn("use an active PW002-S library asset", output.getvalue())

    def test_library_is_required_and_provenance_is_unselectable(self):
        with self.assertRaisesRegex(LockError, "provenance-only"):
            style_product.resolve_reference("product-library:PW002-S/retired")
        with self.assertRaisesRegex(LockError, "retired product asset cannot be used"):
            style_product.resolve_reference("product-library:PW002-S/old-window")
        with patch.dict(os.environ, {"UTA_PRODUCT_LIBRARY": ""}), patch("product_library.Path.home", return_value=self.root):
            output = io.StringIO()
            self.assertEqual(check_set.run(self.task(), root=ROOT, out=output), 2)
            self.assertIn("UTA_PRODUCT_LIBRARY", output.getvalue())

    def test_retired_eye_level_angle_does_not_receive_another_view(self):
        library = style_product.load_product_library("PW002-S")
        views, _ = check_set.load_product_views(ROOT, "pw002_s")
        card = check_set.Card("cards/pw002_s/S1_test.md", [
            "card_version: 2", "product: pw002_s", "slot: S1", "product_view: side_three_quarter",
            "camera: eye_level", "refs:", "  product: product-library:PW002-S/V09 | geometry only",
        ])
        errors = check_set.check_card_v2(card, views, {"product_library": library})
        self.assertIn("PW002-S: V07 已停用，侧 45° 平视缺批准的同机位参考", errors)

    def test_formal_lock_requires_the_exact_shared_file_and_angle(self):
        library = style_product.load_product_library("PW002-S")
        index_asset = library.resolve("V01")
        common = {"sku": "PW002-S", "configuration": library.configuration, "baseline_version": library.version}
        view = {"view": "front", "camera": "eye_level", "state": "assembled"}
        layer_path = self.root / "layer.png"
        layer_path.write_bytes(b"test derivative")
        receipt = self.root / "render.json"
        receipt.write_text("test render record")
        plan = {"schema": "uta-product-lock/v1", "workflow": "style", "rules_version": check_set.PRODUCT_LOCK_VERSION,
                **common, "product_key": "pw002_s", "producer": "tester", "baseline_approved_by": "reviewer",
                "library": library.pin, "assets": {
                    "ref": {**index_asset, **common, "version": library.version},
                    "layer": {**view, **common, "id": "local-layer", "role": "product_layer", "version": "local",
                              "path": str(layer_path), "sha256": digest(layer_path), "source_assets": ["V01"],
                              "commercial_origin": {"method": "render", "evidence":
                                                    {"path": str(receipt), "sha256": digest(receipt)}}},
                }, "required_checks": {"structure": {"role": "geometry", "required_visible": True}},
                "units": {"M1": {**view, "route": "product_composite", "references": ["ref"], "source": "layer",
                                 "checks": {"structure": {"required_visible": True, "assets": ["ref"]}}}}}
        plan_path = self.root / "lock.json"

        def load():
            plan_path.write_text(json.dumps(plan))
            return load_lock(plan_path, workflow="style", product_key="pw002_s")

        data = load()
        self.assertEqual(data["library"], library.pin)
        for key in ("V02", "retired", "old-window"):
            row = self.assets[key]
            with self.assertRaisesRegex(LockError, "product catalog reference cannot be a commercial output"):
                check_commercial_output(data, {"path": str(self.sku / row["path"]), "sha256": row["sha256"]},
                                        unit="M1")
        copied = self.root / "copy.png"
        copied.write_bytes(Path(index_asset["path"]).read_bytes())
        plan["assets"]["ref"]["path"] = str(copied)
        with self.assertRaisesRegex(LockError, "differs from the approved original"):
            load()
        plan["assets"]["ref"]["path"] = index_asset["path"]
        plan["assets"]["layer"]["source_assets"] = ["V02"]
        with self.assertRaisesRegex(LockError, "lacks a registered source"):
            load()

        evidence = library.resolve("VD4-motion")
        plan["assets"]["layer"].update(state="timer", source_assets=["V01"])
        plan["assets"]["operation"] = {**evidence, **common, "role": "state", "state": "timer", "version": library.version}
        plan["units"]["M1"].update(state="timer", structure_state="assembled", references=["ref", "operation"])
        with self.assertRaisesRegex(LockError, "state differs from the approved evidence"):
            load()
        for row in (plan["assets"]["operation"], plan["assets"]["layer"], plan["units"]["M1"]):
            row["state"] = "motion"
        self.assertEqual(load()["units"]["M1"]["state"], "motion")


if __name__ == "__main__":
    unittest.main()
