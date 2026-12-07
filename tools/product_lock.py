"""Shared UTA product lock for formal still and video deliverables."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA = "uta-product-lock/v1"
RULES_VERSION = {"style": "3.77", "video": "1.45"}
OWN_WORKFLOW = "style"
OWNER_REPO = {"style": "geoorood-beep/amazon-visual-design", "video": "geoorood-beep/utavideo"}
STYLE_SPATIAL_VERSIONS = (RULES_VERSION["style"], "3.76", "3.75", "3.74", "3.73", "3.72", "3.71", "3.70")
STYLE_PROJECTED_VERSIONS = (*STYLE_SPATIAL_VERSIONS, "3.69")
STYLE_GEOMETRY_VERSIONS = (*STYLE_PROJECTED_VERSIONS, "3.68", "3.67")
STYLE_RULE_VERSIONS = (*STYLE_GEOMETRY_VERSIONS, "3.66")
PRODUCT_ROLES = {"geometry", "detail", "state", "product_layer", "capture"}
ALL_ROLES = PRODUCT_ROLES | {"style", "scene"}
REFERENCE_ROLES = {"geometry", "detail", "state", "capture"}
ROUTES = {"reference", "product_composite", "real_capture", "no_product", "derived"}
BACKENDS = {"image25", "verified_ui", "direct_asset", "verified_runner"}
SHA256 = re.compile(r"[0-9a-f]{64}")


class LockError(ValueError):
    """A formal deliverable cannot proceed with this lock."""


def _dict(value, name):
    if not isinstance(value, dict):
        raise LockError(f"{name}: expected an object")
    return value


def _list(value, name, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise LockError(f"{name}: expected {'a nonempty' if nonempty else 'a'} list")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise LockError(f"{name}: missing text")
    return value


def _keys(value, name, available, nonempty=False):
    keys = [_text(key, name) for key in _list(value, name, nonempty)]
    if len(keys) != len(set(keys)) or not set(keys) <= set(available):
        raise LockError(f"{name}: repeated or unknown key")
    return keys


def digest(path):
    with Path(path).open("rb") as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def _path(data, path):
    return (data["_directory"] / _text(path, "file.path")).resolve()


def check_file(data, ref):
    """Resolve a local artifact and verify its content fingerprint."""
    ref = _dict(ref, "file")
    path = _path(data, ref.get("path"))
    expected = ref.get("sha256")
    if not isinstance(expected, str) or not SHA256.fullmatch(expected):
        raise LockError(f"{path.name}: invalid SHA-256")
    if not path.is_file() or not path.stat().st_size or digest(path) != expected:
        raise LockError(f"{path.name}: missing, empty or changed file")
    return path


def _commercial_capture_source(data, name, row):
    source = data["assets"][row["source"]]
    approval = _dict(row.get("commercial_capture_approval"), f"{name}.commercial_capture_approval")
    if approval.get("source_sha256") != source["sha256"]:
        raise LockError(f"{name}: commercial capture approval does not match the source file")
    approved_by = _text(approval.get("approved_by"), f"{name}.commercial_capture_approval.approved_by")
    if approved_by.strip().casefold() == data["producer"].strip().casefold():
        raise LockError(f"{name}: commercial capture requires separate user approval")
    _check_origin_evidence(data, name, source, approval.get("evidence"))
    return source


def _check_origin_evidence(data, name, asset, evidence):
    check_file(data, evidence)
    if evidence["sha256"] == asset["sha256"]:
        raise LockError(f"{name}: origin evidence must be separate from the asset file")


def check_commercial_output(data, ref, *, unit=None):
    """Prevent evidence bytes from passing as a commercial artifact."""
    path = check_file(data, ref)
    sha256 = ref["sha256"]
    if sha256 in data.get("_catalog_reference_hashes", ()):
        raise LockError(f"{unit or path.name}: product catalog reference cannot be a commercial output")
    matches = {asset["role"] for asset in data["assets"].values()
               if asset["role"] in REFERENCE_ROLES and asset["sha256"] == sha256}
    if matches:
        row = data["units"].get(unit, {})
        if (matches != {"capture"} or row.get("route") != "real_capture" or
                _commercial_capture_source(data, unit, row)["sha256"] != sha256):
            raise LockError(f"{unit or path.name}: product reference cannot be a commercial output")
    return path


def _matched_asset(unit, asset):
    state = unit.get("structure_state", unit["state"]) if asset["role"] == "geometry" else unit["state"]
    return unit["view"] == asset.get("view") and unit["camera"] == asset.get("camera") and state == asset.get("state")


def _style_redraw_enabled(data):
    if data["workflow"] != "style":
        return False
    from scene_geometry import whole_redraw_enabled

    return whole_redraw_enabled(data)


def whole_scene_reference(data, unit):
    """Identify current generated product images, including white studio and main images."""
    return unit.get("route") == "reference" and _style_redraw_enabled(data)


def _scene_guide_id(data, unit, inventory, references):
    if unit.get("scene_geometry") is None:
        raise LockError("prepare the same-shot 360° model guide before generating this product image")
    reference = _dict(unit.get("scene_geometry"), "scene geometry").get("plan")
    path = check_file(data, reference)
    plan = _dict(json.loads(path.read_text(encoding="utf-8")), "scene plan")
    guide = _dict(plan.get("guide"), "same-camera scene guide")
    key = _text(guide.get("id"), "same-camera guide ID")
    if key not in references or inventory[key]["role"] != "scene":
        raise LockError("attach the exact same-camera model guide in the references")
    return key


def _validate_assets(data):
    for key, asset in data["assets"].items():
        asset = _dict(asset, f"asset {key}")
        for field in ("id", "version", "role"):
            _text(asset.get(field), f"{key}.{field}")
        role = asset["role"]
        if role not in ALL_ROLES:
            raise LockError(f"{key}: unknown asset role")
        if role in PRODUCT_ROLES:
            for field in ("sku", "configuration", "baseline_version"):
                if asset.get(field) != data[field]:
                    raise LockError(f"{key}: different {field}")
        if role in {"geometry", "product_layer", "capture"}:
            for field in ("view", "camera", "state"):
                _text(asset.get(field), f"{key}.{field}")
        elif role == "state":
            _text(asset.get("state"), f"{key}.state")
        check_file(data, asset)
        if role == "product_layer":
            origin = _dict(asset.get("commercial_origin"), f"{key}.commercial_origin")
            if origin.get("method") not in ("render", "generation"):
                raise LockError(f"{key}: commercial product layer requires a render or generation record")
            _check_origin_evidence(data, key, asset, origin.get("evidence"))


def _validate_unit(data, name, unit):
    unit = _dict(unit, name)
    route = _text(unit.get("route"), f"{name}.route")
    if route not in ROUTES:
        raise LockError(f"{name}: unknown route")
    if route == "product_composite" and _style_redraw_enabled(data):
        raise LockError(f"{name}: current generated product images require a whole-scene redraw")
    inventory = data["assets"]
    checks = _dict(unit.get("checks"), f"{name}.checks")
    refs = _keys(unit.get("references", []), f"{name}.references", inventory)
    assets = [inventory[key] for key in refs]
    if route == "derived":
        parents = _keys(unit.get("sources"), f"{name}.sources", data["units"], True)
        if refs or checks or any(_dict(data["units"][p], p).get("route") == "derived" for p in parents):
            raise LockError(f"{name}: derived units require source units and their own export review")
        return
    if route == "no_product":
        if checks or any(asset["role"] in PRODUCT_ROLES for asset in assets):
            raise LockError(f"{name}: product-free unit has product references or checks")
        return
    for field in ("view", "camera", "state"):
        _text(unit.get(field), f"{name}.{field}")
    if "structure_state" in unit:
        _text(unit["structure_state"], f"{name}.structure_state")
    if not checks:
        raise LockError(f"{name}: no product checks")
    redraw = whole_scene_reference(data, unit)
    guide_id = _scene_guide_id(data, unit, inventory, refs) if redraw else None
    if not redraw and not any(a["role"] == "geometry" and _matched_asset(unit, a) for a in assets):
        raise LockError(f"{name}: no same-view, camera and state geometry attached")
    for asset in assets:
        if asset["role"] == "state" and asset["state"] != unit["state"]:
            raise LockError(f"{name}: state evidence for a different state attached")
    if unit.get("structure_state", unit["state"]) != unit["state"] and not any(a["role"] == "state" for a in assets):
        raise LockError(f"{name}: differing appearance needs evidence for the recorded product state")
    if data["workflow"] == "style" and route == "reference" and (
            "source" in unit or any(asset["role"] == "product_layer" for asset in assets)):
        raise LockError(f"{name}: full-scene reference generation cannot carry a separate product layer or source")
    if route in {"product_composite", "real_capture"}:
        role = "product_layer" if route == "product_composite" else "capture"
        source = inventory.get(_text(unit.get("source"), f"{name}.source"), {})
        if source.get("role") != role or not _matched_asset(unit, source):
            raise LockError(f"{name}: route needs a matching approved {role}")
        if route == "real_capture":
            _commercial_capture_source(data, name, unit)
    for key, policy in data["required_checks"].items():
        if any(unit[field] != value for field, value in policy.get("when", {}).items()):
            continue
        planned = _dict(checks.get(key), f"{name}.{key} required by approved baseline")
        if policy["required_visible"] and planned.get("required_visible") is not True:
            raise LockError(f"{name}.{key}: approved baseline requires a visible check")
        if not any(inventory[ref]["role"] == policy["role"] or (policy["role"] == "geometry" and ref == guide_id)
                   for ref in _keys(planned.get("assets"), f"{name}.{key}.assets", refs, True)):
            raise LockError(f"{name}.{key}: missing baseline evidence role {policy['role']}")
    for key, spec in checks.items():
        spec = _dict(spec, f"{name}.{key}")
        if not isinstance(spec.get("required_visible"), bool):
            raise LockError(f"{name}.{key}: visibility must be explicit")
        evidence = _keys(spec.get("assets"), f"{name}.{key}.assets", refs, True)
        for ref in evidence:
            if inventory[ref]["role"] not in PRODUCT_ROLES and ref != guide_id:
                raise LockError(f"{name}.{key}: style or scene cannot prove a product detail")
        if data["workflow"] == "video" and spec["required_visible"] and route == "reference":
            raise LockError(f"{name}.{key}: required details need real capture or a product composite")


def load_lock(path, *, workflow, rules_version=None, sku=None, product_key=None):
    """Load the pinned plan and check its local baseline files."""
    path = Path(path).resolve()
    data = _dict(json.loads(path.read_text(encoding="utf-8")), "product lock")
    if data.get("schema") != SCHEMA or workflow not in RULES_VERSION or data.get("workflow") != workflow:
        raise LockError("unsupported lock schema or workflow")
    if workflow != OWN_WORKFLOW:
        raise LockError(f"{workflow} product locks are checked with {OWNER_REPO[workflow]} "
                        "at the task's pinned commit")
    versions = STYLE_RULE_VERSIONS if workflow == "style" else (RULES_VERSION[workflow],)
    if rules_version is not None:
        versions = (rules_version,) if rules_version in versions else ()
    if data.get("rules_version") not in versions:
        raise LockError("product lock has a different rules version")
    for key in ("sku", "configuration", "baseline_version", "baseline_approved_by", "producer"):
        _text(data.get(key), key)
    if sku is not None and data["sku"] != sku:
        raise LockError("task SKU and product baseline SKU differ")
    if workflow == "style":
        key = _text(data.get("product_key"), "Style product_key")
        if product_key is not None and key != product_key:
            raise LockError("task product key and product baseline key differ")
    data["_directory"] = path.parent
    _dict(data.get("assets"), "assets")
    policies = _dict(data.get("required_checks"), "required_checks")
    if not policies:
        raise LockError("approved baseline must declare checks")
    for key, policy in policies.items():
        policy = _dict(policy, f"baseline check {key}")
        when = _dict(policy.get("when", {}), f"baseline check {key}.when")
        if (not set(when) <= {"view", "camera", "state"} or
                policy.get("role") not in PRODUCT_ROLES or
                not isinstance(policy.get("required_visible"), bool)):
            raise LockError(f"baseline check {key}: invalid rule")
        for value in when.values():
            _text(value, f"baseline check {key}.when")
    units = _dict(data.get("units"), "units")
    if not units:
        raise LockError("missing units")
    _validate_assets(data)
    for key, unit in units.items():
        _validate_unit(data, key, unit)
    if workflow == "style":
        from style_product import verify_lock

        try:
            data["_style_library"], data["_style_catalog_commit"] = verify_lock(data)
        except ValueError as exc:
            raise LockError(str(exc)) from exc
    library = data.get("_style_library") if workflow == "style" else None
    data["_catalog_reference_hashes"] = library.reference_hashes if library is not None else set()
    if library is not None:
        data["_catalog_dimensions_mm"] = library.dimensions_mm
    if any(whole_scene_reference(data, unit) for unit in units.values()):
        from product_library import read_model_360

        if library is None:
            raise LockError(f"{data['sku']}: whole scene redraw requires its approved Product 360° model")
        try:
            data["_catalog_model_360"] = read_model_360(library)
        except ValueError as exc:
            raise LockError(str(exc)) from exc
    for name, unit in units.items():
        if unit["route"] in {"real_capture", "product_composite"}:
            check_commercial_output(data, data["assets"][unit["source"]], unit=name)
    if workflow == "style":
        from series_stills import validate_still_series

        validate_still_series(data)
    return data


def _unit(data, name):
    if name not in data["units"]:
        raise LockError(f"{name}: missing product lock unit")
    return data["units"][name]


def style_scene_plan(data, name):
    """Check the plan for a current formal generated scene, when required."""
    if data["workflow"] != "style" or data["rules_version"] not in STYLE_GEOMETRY_VERSIONS:
        return None
    unit = _unit(data, name)
    if unit["route"] != "reference":
        return None
    from scene_geometry import GeometryError, requires_scene_geometry, validate_image_route, validate_plan

    required = (whole_scene_reference(data, unit) or name in data.get("_style_scene_units", ()) or
                requires_scene_geometry(unit, data["assets"]))
    try:
        plan = validate_plan(data, name, required=required)
        if plan is not None:
            mode = "controlled_render"
            if (data["rules_version"] in STYLE_SPATIAL_VERSIONS and required
                    or data["rules_version"] in STYLE_PROJECTED_VERSIONS and plan["mode"] == "projected_codex"):
                mode = "projected_codex"
            validate_image_route(plan, mode)
    except GeometryError as exc:
        raise LockError(str(exc)) from exc
    if data["rules_version"] in (*STYLE_PROJECTED_VERSIONS, "3.68"):
        from composition_preflight import CompositionError, validate_composition

        try:
            validate_composition(data, name, plan)
        except CompositionError as exc:
            raise LockError(str(exc)) from exc
    return plan


def _check_scene_result(data, unit, artifact, **options):
    from scene_geometry import GeometryError, validate_result

    try:
        return validate_result(data, unit, artifact, required=True, **options)
    except GeometryError as exc:
        raise LockError(str(exc)) from exc


def check_inputs(data, unit, paths, *, extra_inputs=()):
    """Compare the ordered actual input filenames and bytes to the approved plan."""
    approved = [data["assets"][key] for key in _unit(data, unit).get("references", [])]
    approved += [{"path": str(Path(p).resolve()), "sha256": digest(p)} for p in extra_inputs]
    actual = [Path(p).resolve() for p in paths]
    if len(actual) != len(approved):
        raise LockError(f"{unit}: input count differs from the approved plan")
    rows = []
    for path, item in zip(actual, approved):
        if path != check_file(data, item):
            raise LockError(f"{unit}: input {path.name} differs from the approved file or order")
        rows.append({"path": str(path), "sha256": item["sha256"]})
    return rows


def check_submission(data, unit, receipt, *, extra_inputs=(), allow_pending_projection_review=False):
    output, _, _ = _check_submission(data, unit, receipt, extra_inputs=extra_inputs,
                                     allow_pending_projection_review=allow_pending_projection_review)
    return output


def _check_submission(data, unit, receipt, *, extra_inputs=(), allow_pending_projection_review=False):
    receipt = _dict(receipt, f"{unit}.submission")
    backend = receipt.get("backend")
    if backend not in BACKENDS:
        raise LockError(f"{unit}: unknown submission backend")
    row = _unit(data, unit)
    scene_plan = style_scene_plan(data, unit)
    if scene_plan is not None:
        allowed = {"image25", "verified_ui"} if scene_plan["mode"] == "projected_codex" else {"verified_runner"}
        if backend not in allowed:
            raise LockError(f"{unit}: controlled scene needs a verified_runner receipt" if scene_plan["mode"] != "projected_codex" else f"{unit}: projected scene needs an image generator receipt")
    _text(receipt.get("id"), f"{unit}.submission.id")
    if backend in {"verified_ui", "verified_runner"}:
        _text(receipt.get("verified_by"), f"{unit}.submission.verified_by")
        check_file(data, receipt.get("evidence"))
    listed = _list(receipt.get("inputs"), f"{unit}.submission.inputs")
    check_inputs(data, unit, [check_file(data, item) for item in listed], extra_inputs=extra_inputs)
    output = check_commercial_output(data, receipt.get("output"), unit=unit)
    placed_review = None
    redraw = scene_plan is not None and scene_plan.get("finish") == "whole_scene_redraw"
    if redraw:
        identity = {"finish": "whole_scene_redraw", "plan_sha256": row["scene_geometry"]["plan"]["sha256"]}
        if receipt.get("scene_geometry") != identity:
            raise LockError(f"{unit}: generation receipt must bind this whole-scene redraw plan")
        if receipt["output"]["sha256"] in {item["sha256"] for item in listed}:
            raise LockError(f"{unit}: a redraw must be an original full scene, not one of its input images")
        if not allow_pending_projection_review:
            _check_scene_result(data, unit, output)
    elif scene_plan is not None and not (allow_pending_projection_review and scene_plan["mode"] == "projected_codex"):
        if scene_plan["mode"] == "projected_codex" and scene_plan.get("spatial"):
            placed_review = _check_scene_result(data, unit, None, generated_background=output)
            output = check_commercial_output(data, _file_ref(placed_review["artifact"]), unit=unit)
        else:
            _check_scene_result(data, unit, output)
    if backend == "direct_asset":
        if row["route"] != "real_capture" or output != check_file(data, data["assets"][row["source"]]):
            raise LockError(f"{unit}: direct asset must be the registered real capture")
    return output, scene_plan, placed_review


def _check_production(data, unit, record, artifact):
    row = data["units"][unit]
    route = row["route"]
    if route not in {"real_capture", "product_composite"}:
        return
    source = check_file(data, data["assets"][row["source"]])
    if route == "real_capture" and artifact == source:
        return
    proof = _dict(record.get("production"), f"{unit}.production")
    if proof.get("method") != route or check_file(data, proof.get("source")) != source:
        raise LockError(f"{unit}: production method or locked product source differs from plan")
    if check_file(data, proof.get("artifact")) != artifact:
        raise LockError(f"{unit}: production proof is for a different output")
    evidence = check_file(data, proof.get("evidence"))
    if data["workflow"] == "style" and route == "product_composite":
        _verify_still_composite(data, unit, evidence, artifact, proof)


def check_approval(data, unit, record, expected_path=None):
    """Check independent review and original-size evidence for the exact artifact."""
    row = _unit(data, unit)
    record = _dict(record, f"{unit}.approval")
    reviewer = _text(record.get("reviewer"), f"{unit}.reviewer")
    if reviewer.strip().casefold() == data["producer"].strip().casefold() or record.get("verdict") != "pass":
        raise LockError(f"{unit}: independent passing review required")
    artifact = check_commercial_output(data, record.get("artifact"), unit=unit)
    if expected_path is not None and artifact != Path(expected_path).resolve():
        raise LockError(f"{unit}: review is for a different output")
    checks = _dict(record.get("checks"), f"{unit}.approval.checks")
    if set(checks) != set(row["checks"]):
        raise LockError(f"{unit}: incomplete or unexpected checks")
    _check_production(data, unit, record, artifact)
    for key, spec in row["checks"].items():
        check = _dict(checks[key], f"{unit}.{key}")
        result = check.get("result")
        if result == "not_visible" and not spec["required_visible"]:
            _text(check.get("reason"), f"{unit}.{key}.reason")
        elif result != "pass":
            raise LockError(f"{unit}.{key}: failed, unreadable or unverified")
        if data["workflow"] == "style" and row["route"] == "reference" and spec["required_visible"]:
            check_commercial_output(data, check.get("evidence"), unit=unit)
        else:
            check_file(data, check.get("evidence"))
    return artifact


def _check_projected_export(data, unit, record, candidate, review):
    if record["artifact"]["sha256"] == record["candidate"]["sha256"]:
        return
    transform = _dict(record.get("export_transform"), f"{unit}.export_transform")
    crop = transform.get("crop")
    source = _image(candidate).convert("RGBA")
    if (set(transform) != {"crop"} or not isinstance(crop, list) or len(crop) != 4
            or any(type(n) is not int for n in crop)):
        raise LockError(f"{unit}: export needs four integer crop coordinates from the reviewed placement")
    left, top, right, bottom = crop
    if not (0 <= left < right <= source.width and 0 <= top < bottom <= source.height):
        raise LockError(f"{unit}: export crop leaves the reviewed image")
    for name, bounds in review["reviewed_bounds"].items():
        if bounds and not (left <= bounds[0] < bounds[2] <= right and top <= bounds[1] < bounds[3] <= bottom):
            raise LockError(f"{unit}: export crop cuts the reviewed {name}")
    for name, point in review["reviewed_points"].items():
        if point and not (left <= point[0] < right and top <= point[1] < bottom):
            raise LockError(f"{unit}: export crop cuts the reviewed {name} point")
    path = check_file(data, record["artifact"])
    artifact = _image(path).convert("RGBA")
    if path.suffix.lower() != ".png" or artifact.width * (bottom - top) != artifact.height * (right - left):
        raise LockError(f"{unit}: projected export must be a PNG preserving the reviewed crop aspect ratio")
    for name, spec in data["units"][unit]["composition"]["parts"].items():
        if spec["visibility"] != "readable":
            continue
        x0, y0, x1, y1 = review["reviewed_bounds"][name]
        min_width, min_height = spec["min_size_px"]
        if ((x1 - x0) * artifact.width < min_width * (right - left)
                or (y1 - y0) * artifact.height < min_height * (bottom - top)):
            raise LockError(f"{unit}/{name}: export scaling makes this detail smaller than its readability minimum")
    from PIL import Image

    expected = source.crop(tuple(crop)).resize(artifact.size, Image.Resampling.LANCZOS)
    if artifact.tobytes() != expected.tobytes():
        raise LockError(f"{unit}: export pixels differ from the proportional crop of the reviewed placement")


def check_exports(data, mapping):
    """Verify every delivered still, including all variants and derived panels."""
    from series_stills import validate_still_series

    if set(mapping) != set(data["units"]):
        raise LockError("formal export does not cover exactly the declared units")
    validate_still_series(data)
    exported = {}
    for unit, paths in mapping.items():
        row = _unit(data, unit)
        approvals = _list(row.get("exports"), f"{unit}.exports", True)
        expected = {Path(p).resolve() for p in paths}
        if not expected or len(expected) != len(approvals):
            raise LockError(f"{unit}: missing or mismatched export variants")
        actual = {check_approval(data, unit, record) for record in approvals}
        if actual != expected:
            raise LockError(f"{unit}: export file differs from the reviewed file")
        if row["route"] != "derived":
            receipt = row.get("submission")
            candidate, scene_plan, placed_review = _check_submission(data, unit, receipt)
            redraw = scene_plan is not None and scene_plan.get("finish") == "whole_scene_redraw"
            if receipt["backend"] == "image25":
                log = check_file(data, row.get("submission_record"))
                recorded = _dict(json.loads(log.read_text(encoding="utf-8")), "image25 run manifest")
                expected_status = "CANDIDATE_SAVED"
                if scene_plan is not None and scene_plan["mode"] == "projected_codex":
                    expected_status = "PENDING_GEOMETRY_REVIEW"
                if (recorded.get("status") != expected_status or recorded.get("product_lock_unit") != unit
                        or recorded.get("product_lock_submission") != receipt):
                    raise LockError(f"{unit}: submission does not match its image25 run manifest")
                if redraw and recorded.get("output_role") != "WHOLE_SCENE_REDRAW":
                    raise LockError(f"{unit}: image25 manifest does not record a whole-scene redraw")
            for record in approvals:
                if check_file(data, record.get("candidate")) != candidate:
                    raise LockError(f"{unit}: export is not linked to the recorded candidate")
                if placed_review is not None:
                    _check_projected_export(data, unit, record, candidate, placed_review)
                if redraw and (record["artifact"]["sha256"] != receipt["output"]["sha256"]
                               or "export_transform" in record or "production" in record):
                    raise LockError(f"{unit}: delivery must be the reviewed raw full-scene redraw")
        exported[unit] = actual
    for unit, row in data["units"].items():
        if row["route"] != "derived":
            continue
        sources = set().union(*(exported[parent] for parent in row["sources"]))
        for record in row["exports"]:
            parents = _list(record.get("parents"), f"{unit}.parents", True)
            actual = {check_file(data, parent) for parent in parents}
            if not actual <= sources or any(not (actual & exported[parent]) for parent in row["sources"]):
                raise LockError(f"{unit}: derived export must use reviewed source panels")
    return exported


def _image(path):
    try:
        from PIL import Image
    except ImportError as exc:
        raise LockError("Pillow is required for verified still composition") from exc
    with Image.open(path) as source:
        return source.copy()


def _composite(background, layer, foreground=None):
    base = _image(background).convert("RGBA")
    for path in [layer] + ([foreground] if foreground else []):
        overlay = _image(path)
        if (overlay.mode != "RGBA" or overlay.size != base.size or
                overlay.getchannel("A").getextrema() != (0, 255)):
            raise LockError("every layer must have the same canvas size and real RGBA transparency")
        base.alpha_composite(overlay)
    return base


def _file_ref(path):
    return {"path": str(path), "sha256": digest(path)}


def compose_still(data, unit, output, evidence, foreground=None):
    """Composite the approved product pixels over the recorded scene, without warping."""
    row = _unit(data, unit)
    if data["workflow"] != "style" or row["route"] != "product_composite":
        raise LockError(f"{unit}: expected a Style product_composite route")
    output, evidence = Path(output).resolve(), Path(evidence).resolve()
    if output.exists() or evidence.exists() or output.suffix.lower() != ".png" or output == evidence:
        raise LockError("composition requires new PNG and receipt output paths")
    bg = check_submission(data, unit, row.get("submission"))
    layer = check_file(data, data["assets"][row["source"]])
    foreground = Path(foreground).resolve() if foreground else None
    if foreground:
        check_commercial_output(data, _file_ref(foreground), unit=unit)
    result = _composite(bg, layer, foreground)
    with output.open("xb") as stream:
        result.save(stream, "PNG")
    receipt = {"schema": "uta-still-composite/v1", "unit": unit, "background": _file_ref(bg),
               "layer": _file_ref(layer), "master": _file_ref(output)}
    if foreground:
        receipt["foreground"] = _file_ref(foreground)
    with evidence.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, ensure_ascii=False)
    return output


def _verify_still_composite(data, unit, evidence, artifact, proof):
    row = _unit(data, unit)
    receipt = _dict(json.loads(evidence.read_text(encoding="utf-8")), "composition receipt")
    if receipt.get("schema") != "uta-still-composite/v1" or receipt.get("unit") != unit:
        raise LockError(f"{unit}: wrong composition receipt")
    master = check_commercial_output(data, receipt.get("master"), unit=unit)
    bg = check_file(data, receipt.get("background"))
    layer = check_commercial_output(data, receipt.get("layer"), unit=unit)
    if (bg != check_submission(data, unit, row.get("submission")) or
            layer != check_file(data, data["assets"][row["source"]])):
        raise LockError(f"{unit}: composition used different inputs")
    foreground = check_commercial_output(data, receipt["foreground"], unit=unit) if "foreground" in receipt else None
    result = _composite(bg, layer, foreground)
    actual = _image(master).convert("RGBA")
    if actual.size != result.size or actual.tobytes() != result.tobytes():
        raise LockError(f"{unit}: approved master does not contain the recorded product composition")
    if artifact != master and check_file(data, proof.get("master")) != master:
        raise LockError(f"{unit}: export record must link to the verified composite master")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    compose = commands.add_parser("compose-still", help="build a same-camera still composition")
    compose.add_argument("lock")
    compose.add_argument("unit")
    compose.add_argument("--output", required=True)
    compose.add_argument("--evidence", required=True)
    compose.add_argument("--foreground")
    args = parser.parse_args(argv)
    try:
        data = load_lock(args.lock, workflow="style")
        compose_still(data, args.unit, args.output, args.evidence, args.foreground)
    except (ValueError, OSError) as exc:
        print(f"Product lock blocked: {exc}", file=sys.stderr)
        return 1
    print("Composition saved. Independent review is still required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
