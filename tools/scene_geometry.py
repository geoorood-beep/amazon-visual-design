"""Prepare, render and verify a locked still scene without calling an image API."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys

from composition_preflight import (
    CompositionError, composition_fingerprint, composition_required, validate_composition, validate_rendered_composition,
)

from locked_composite import LayerError, composite
from spatial_review import SpatialError, check_observation, check_projection, definition, enabled

PLAN_SCHEMA = "uta-scene-plan/v1"
DESIGN_SCHEMA = "uta-scene-design/v1"
RESULT_SCHEMA = "uta-scene-result/v1"
RENDER_SCHEMA = "uta-blender-scene/v1"
PREFLIGHT_SCHEMA = "uta-static-preflight/v1"
CONTROLLED = "controlled_render"
PROBE = "reference_probe"
PROJECTED = "projected_codex"
WHOLE_SCENE_REDRAW = "whole_scene_redraw"
REDRAW_RULES = {"video": (1, 36), "style": (3, 72)}
TOLERANCE = 0.06
PRODUCT_ROUTES = {"reference"}
RISK_CAMERAS = {"top_down", "overhead", "low_angle", "ultra_low", "ground_level", "wide_angle", "extreme_close"}
FILE_HASH = re.compile(r"[0-9a-f]{64}")
OBJECT_KEY = re.compile(r"[a-zA-Z0-9_.-]{1,64}")
MAX_MASK_PIXELS = 20_000_000


class GeometryError(ValueError):
    """The scene has missing, mismatched or out-of-tolerance geometry evidence."""


def whole_redraw_enabled(data):
    floor = REDRAW_RULES.get(data.get("workflow"))
    fields = str(data.get("rules_version", "")).split(".")
    return floor is not None and len(fields) == 2 and all(field.isdecimal() for field in fields) and tuple(map(int, fields)) >= floor


def _require(condition, message):
    if not condition:
        raise GeometryError(message)


def _object(value, label):
    _require(isinstance(value, dict), f"{label}: expected an object")
    return value


def _text(value, label):
    _require(isinstance(value, str) and bool(value.strip()), f"{label}: missing text")
    return value


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _reference(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": _sha(path)}


def _file(directory, entry, label):
    entry = _object(entry, label)
    declared = entry.get("sha256")
    path = (Path(directory) / _text(entry.get("path"), label)).resolve()
    _require(isinstance(declared, str) and FILE_HASH.fullmatch(declared), f"{label}: invalid SHA-256")
    _require(path.is_file() and path.stat().st_size and _sha(path) == declared,
             f"{label}: file missing, empty or changed")
    return path


def _json(path):
    try:
        return _object(json.loads(Path(path).read_bytes()), str(path))
    except (ValueError, OSError) as exc:
        raise GeometryError(f"{path}: invalid JSON ({exc})") from exc


def _json_reference(directory, entry, label):
    path = _file(directory, entry, label)
    return _json(path), path.parent


def _frame(value):
    _require(isinstance(value, list) and len(value) == 2 and
             all(type(n) is int and n > 0 for n in value) and value[0] * value[1] <= MAX_MASK_PIXELS,
             "invalid scene frame")
    return tuple(value)


def _dimensions(value):
    _require(isinstance(value, list) and len(value) == 3 and
             all(type(n) in (int, float) and math.isfinite(n) and n > 0 for n in value),
             "require positive left-right, front-back and height in mm")
    return value


def _nearly_equal_sizes(expected, observed):
    return all(abs(found / wanted - 1) <= TOLERANCE for wanted, found in zip(expected, observed))


def _name_list(value, description):
    _require(isinstance(value, list) and bool(value) and
             all(isinstance(n, str) and n.strip() for n in value) and len(value) == len(set(value)),
             f"{description}: require distinct object names")
    return value


def requires_scene_geometry(unit, assets):
    """Apply the metric gate to generated product scenes, not approved captures."""
    if unit.get("route") not in PRODUCT_ROUTES:
        return False
    return (unit.get("scene_geometry_required") is True or "scene_geometry" in unit or
            unit.get("scene_context") == "scene" or unit.get("camera") in RISK_CAMERAS or
            any(assets.get(key, {}).get("role") == "scene" for key in unit.get("references", ())))


def _validate_target_map(targets, frame):
    targets = _object(targets, "scene targets")
    _require("product" in targets, "scene targets require a product silhouette")
    for key, bounds in targets.items():
        _require(isinstance(key, str) and OBJECT_KEY.fullmatch(key), "invalid scene target name")
        if bounds is None:
            _require(key != "product", "product silhouette cannot be hidden")
            continue
        _require(isinstance(bounds, list) and len(bounds) == 4 and
                 all(type(n) is int for n in bounds), f"{key}: invalid projected bounds")
        x0, y0, x1, y1 = bounds
        _require(0 <= x0 < x1 <= frame[0] and 0 <= y0 < y1 <= frame[1],
                 f"{key}: projected bounds leave the frame")
    return targets


def _ordered_inputs(data, unit_id):
    unit = data["units"][unit_id]
    return [
        {"id": key, **_reference(_file(data["_directory"], data["assets"][key], f"{unit_id}/{key}"))}
        for key in unit.get("references", ())
    ]


def _spatial(data, unit_id, mode):
    try:
        return definition(data, unit_id, required=mode == PROJECTED and enabled(data))
    except SpatialError as exc:
        raise GeometryError(str(exc)) from exc


def _check_spatial(spec, worker, frame, targets):
    try:
        return check_projection(spec, worker.get("scene_points"), frame, targets)
    except SpatialError as exc:
        raise GeometryError(str(exc)) from exc



def _check_design(data, unit_id, plan, directory):
    design, where = _json_reference(directory, plan.get("design"), "same-camera scene design")
    identity = {"schema": DESIGN_SCHEMA, "unit": unit_id,
                **{key: data.get(key) for key in ("sku", "configuration", "baseline_version")}}
    _require(all(design.get(key) == value for key, value in identity.items()),
             f"{unit_id}: design draft belongs to another SKU or shot")
    _file(where, design.get("brief"), "original space and camera brief")
    _file(where, design.get("source_scene"), "blocking product assembly")
    if plan.get("finish") == WHOLE_SCENE_REDRAW:
        _require(design["source_scene"] == plan["model_360"], f"{unit_id}: draft was not built from the approved 360° model")

    _require(design.get("scene") == plan["scene"] and design.get("guide") == plan["guide"],
             f"{unit_id}: commercial scene must use the designed assembly, camera and draft")
    blocking, _ = _json_reference(where, design.get("blocking"), "authored blocking")
    composition = data["units"][unit_id]["composition"]
    _require(all(blocking.get(key) == plan[key] for key in ("camera_name", "frame", "parts", "product_objects"))
             and all(blocking.get(key) == composition[key] for key in ("camera", "anchors")),
             f"{unit_id}: the composition or camera differs from the authored draft")
    _require(blocking.get("actors") == data["units"][unit_id].get("scene_actors"),
             f"{unit_id}: human/pet casting differs from the scene design")
    _require(blocking.get("spatial") == {key: item for key, item in plan["spatial"].items() if key != "details"},
             f"{unit_id}: the shot's physical spans, placement or contacts differ from the draft")


def validate_plan(data, unit_id, required=False):
    """Verify source scene, target masks and exact product/task identity before creating a still."""
    unit = data["units"][unit_id]
    envelope = unit.get("scene_geometry")
    needed = required or requires_scene_geometry(unit, data.get("assets", {}))
    if envelope is None:
        _require(not needed, f"{unit_id}: a locked scene geometry plan is required before generation")
        return None
    envelope = _object(envelope, f"{unit_id}.scene_geometry")
    plan_ref = envelope.get("plan")
    plan, directory = _json_reference(data["_directory"], plan_ref, "scene plan")
    _require(plan.get("schema") == PLAN_SCHEMA, "unsupported scene plan schema")
    identity = {"sku": data.get("sku"), "configuration": data.get("configuration"),
                "baseline_version": data.get("baseline_version"), "unit": unit_id,
                "view": unit.get("view"), "camera": unit.get("camera")}
    for key, want in identity.items():
        _require(isinstance(want, str) and want and plan.get(key) == want,
                 f"{unit_id}: scene plan {key} differs from the product lock")
    mode = plan.get("mode")
    _require(mode in {CONTROLLED, PROJECTED, PROBE}, "unknown scene geometry mode")
    frame = _frame(plan.get("frame"))
    dimensions = _dimensions(plan.get("dimensions_mm"))
    approved = data.get("_catalog_dimensions_mm")
    if isinstance(approved, dict) and "assembled" in approved:
        _require(dimensions == _dimensions(approved["assembled"]),
                 f"{unit_id}: scene plan dimensions differ from approved catalog")
    _validate_target_map(plan.get("targets"), frame)
    if mode in {CONTROLLED, PROJECTED}:
        scene = _file(directory, plan.get("scene"), "locked Blender scene")
        _require(scene.suffix.lower() == ".blend", "controlled render requires a Blender scene")
        _text(plan.get("camera_name"), "render camera")
        _name_list(plan.get("product_objects"), "visible product object selection")
        parts = _object(plan.get("parts"), "selected component objects")
        _require(set(parts) == set(plan["targets"]) - {"product"}, "component selection differs from scene targets")
        for key, values in parts.items():
            _name_list(values, key)
        spatial = _spatial(data, unit_id, mode)
        _require(plan.get("spatial") == spatial, f"{unit_id}: spatial plan differs from the shot")
        projection, where = _json_reference(directory, plan.get("projection"), "pre-rendered geometry evidence")
        _check_worker(plan, projection, where, "plan")
        _require(_measure_masks(projection, where, frame) == plan["targets"],
                 f"{unit_id}: scene target bounds differ from planned geometry masks")
        if spatial:
            projected_points = _check_spatial(spatial, projection, frame, plan["targets"])
            _require(plan.get("scene_points") == projected_points, f"{unit_id}: spatial points differ from the locked camera projection")

        try:
            validate_rendered_composition(data, unit_id, plan, projection)
        except CompositionError as exc:
            raise GeometryError(str(exc)) from exc
        if mode == PROJECTED and whole_redraw_enabled(data):
            _require(plan.get("finish") == WHOLE_SCENE_REDRAW,
                     f"{unit_id}: formal projected scenes require whole-scene redraw")
            model = plan.get("model_360")
            model_path = _file(directory, model, "360° model used for the drafted camera")
            _require(model_path.suffix.lower() == ".glb" and
                     plan["sources"].count({"id": "model-360", **model}) == 1,
                     f"{unit_id}: bind one 360° model to the scene sources")
            registered = data.get("_catalog_model_360")
            details = (spatial or {}).get("details", {})
            _require(details, f"{unit_id}: whole-scene redraw requires product detail review")
            if registered is not None:
                _require(model == registered.get("render_glb"), f"{unit_id}: 360° source differs from the approved product")
                _require(set(registered.get("required_details", ())) <= set(details),
                         f"{unit_id}: required product details are missing from the review plan")
        expected_inputs = _ordered_inputs(data, unit_id)
        _require(plan.get("inputs") == expected_inputs,
                 f"{unit_id}: scene sources differ from the approved image order or bytes")
        if mode == PROJECTED:
            guide = plan.get("guide")
            _require(guide in expected_inputs and data["assets"][guide["id"]]["role"] == "scene",
                     f"{unit_id}: projected Codex needs its same-shot guide in the actual image inputs")
            _check_png_frame(_file(directory, guide, "same-shot projection guide"), frame)
            if spatial and enabled(data):
                _check_design(data, unit_id, plan, directory)
        sources = plan["sources"]
        _require(sources[:len(expected_inputs)] == expected_inputs, "locked image references are missing from scene sources")
    return plan


def validate_image_route(plan, actual_mode):
    """An ordinary image-reference submission cannot satisfy a formal geometry plan."""
    if plan is not None:
        _require(plan.get("mode") in {CONTROLLED, PROJECTED} and actual_mode == plan.get("mode"),
                 "formal scene geometry needs a verified controlled render; use ordinary reference generation as a preview")


def _mask_bounds(path, frame):
    """Tight bounding box of a binary, top-down P5 mask without extra packages."""
    values = _mask_pixels(path, frame)
    width = frame[0]
    left, top, right, bottom = width, frame[1], 0, 0
    for y, offset in enumerate(range(0, len(values), width)):
        row = values[offset:offset + width]
        first = row.find(b"\xff")
        if first >= 0:
            left = min(left, first)
            top = min(top, y)
            right = max(right, row.rfind(b"\xff") + 1)
            bottom = y + 1
    return None if bottom == 0 else [left, top, right, bottom]


def _mask_pixels(path, frame):
    payload = path.read_bytes()
    header = f"P5\n{frame[0]} {frame[1]}\n255\n".encode()
    _require(payload.startswith(header) and len(payload) == len(header) + frame[0] * frame[1],
             f"{path.name}: invalid shape or raster bytes for P5 mask")
    values = payload[len(header):]
    _require(values.count(0) + values.count(255) == len(values), f"{path.name}: non-binary mask")
    return values


def _measure_masks(record, directory, frame):
    masks = _object(record.get("masks"), "Blender visibility masks")
    return {key: _mask_bounds(_file(directory, entry, key), frame) for key, entry in masks.items()}


def _width(bounds):
    return bounds[2] - bounds[0]


def _height(bounds):
    return bounds[3] - bounds[1]


def _check_worker(plan, record, directory, phase):
    _require(record.get("schema") == RENDER_SCHEMA and record.get("phase") == phase,
             "unexpected Blender geometry evidence phase")
    _require(record.get("scene_sha256") == plan["scene"]["sha256"] and
             record.get("camera") == plan["camera_name"] and record.get("frame") == plan["frame"],
             "Blender scene, camera or frame differs from the plan")
    _require(record.get("product_objects") == plan["product_objects"] and
             record.get("parts", {}) == plan["parts"], "Blender object selection differs from the plan")
    _require(_nearly_equal_sizes(plan["dimensions_mm"], _dimensions(record.get("product_dimensions_mm"))),
             "Blender product assembly dimensions exceed ±6% of the reference dimensions")
    actual = record.get("sources")
    _require(isinstance(actual, list), "missing bound Blender input references")
    declared = []
    for entry in actual:
        path = _file(directory, entry, "Blender scene source")
        declared.append({"id": _text(entry.get("id"), "Blender source asset key"), **_reference(path)})
    _require(declared == plan.get("sources"), "Blender source records differ from the plan")
    if declared:
        _require(record.get("source_binding") == "scene-declaration-matched",
                 "source files must be bound to the saved scene, not merely supplied with the command")
    _require((record.get("artifact") is None) == (phase == "plan"), "unexpected Blender render artifact")


def validate_preflight(data, unit_id, plan, ref, required=False):
    if ref is None:
        _require(not required, f"{unit_id}: static preflight receipt is required before rendering")
        return None
    record, _ = _json_reference(data["_directory"], ref, "static preflight")
    expected = {"schema": PREFLIGHT_SCHEMA, "workflow": data.get("workflow"), "unit": unit_id,
                "sku": plan["sku"], "configuration": plan["configuration"],
                "baseline_version": plan["baseline_version"], "mode": plan["mode"],
                "plan_sha256": data["units"][unit_id]["scene_geometry"]["plan"]["sha256"],
                "inputs": [{"path": row["path"], "sha256": row["sha256"]} for row in plan["inputs"]]}
    fingerprint = composition_fingerprint(data, unit_id)
    if fingerprint is not None:
        expected["composition_sha256"] = fingerprint
    _require(all(record.get(key) == value for key, value in expected.items()),
             f"{unit_id}: static preflight does not match this shot, plan or actual inputs")
    return record


def _check_png_frame(path, frame):
    with path.open("rb") as stream:
        header = stream.read(24)
    _require(header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR")
             and tuple(int.from_bytes(header[i:i + 4], "big") for i in (16, 20)) == tuple(frame),
             f"{path.name}: PNG dimensions differ from the locked frame")


def _artifact_reference(data, artifact):
    if isinstance(artifact, dict):
        return _file(data["_directory"], artifact, "still output")
    _require(isinstance(artifact, (str, Path)), "missing still output")
    path = (Path(data["_directory"]) / artifact).resolve()
    _require(path.is_file() and path.stat().st_size, "still output does not exist")
    return path


def validate_result(data, unit_id, artifact, required=False, generated_background=None):
    """Verify the actual render and independently calculate deviation from visibility masks."""
    plan = validate_plan(data, unit_id, required)
    if plan is None:
        return None
    validate_image_route(plan, plan["mode"])
    envelope = data["units"][unit_id]["scene_geometry"]
    result, directory = _json_reference(data["_directory"], envelope.get("result"), "scene geometry result")
    _require(result.get("schema") == RESULT_SCHEMA and result.get("plan_sha256") == envelope["plan"]["sha256"],
             f"{unit_id}: geometry result is for a different plan")
    evidenced = _file(directory, result.get("artifact"), "geometry-tested output")
    redraw = whole_redraw_enabled(data) and plan.get("finish") == WHOLE_SCENE_REDRAW
    if redraw:
        _require("composite" not in result and generated_background is None,
                 f"{unit_id}: review the original whole-scene generation without product layers")

    candidate = evidenced if artifact is None and generated_background is not None else _artifact_reference(data, artifact)
    _require(_sha(candidate) == _sha(evidenced), f"{unit_id}: geometry evidence is for a different image")
    frame = _frame(plan["frame"])
    _check_png_frame(candidate, frame)
    if plan["mode"] == PROJECTED:
        record, where = _json_reference(directory, result.get("review"), "independent image geometry review")
        _require(record.get("schema") == "uta-projected-image-review/v1"
                 and record.get("plan_sha256") == envelope["plan"]["sha256"]
                 and _sha(_file(where, record.get("artifact"), "reviewed output")) == _sha(candidate),
                 f"{unit_id}: geometry review must bind this image and projection plan")
        _require(_sha(candidate) != plan["guide"]["sha256"], "projection guide cannot be the commercial output")
        reviewer = _text(record.get("reviewer"), "geometry reviewer")
        _require(reviewer.strip().casefold() != str(data.get("producer", "")).strip().casefold(),
                 f"{unit_id}: geometry review requires a reviewer independent of the producer")
        measured = _measure_masks(record, where, frame)
        _require("product" in measured, "review requires a mask traced on the generated product")
        spatial_metrics = None
        if plan.get("spatial"):
            try:
                spatial_metrics = check_observation(
                    plan["spatial"], plan["scene_points"], record.get("observations"), frame, measured)
            except (SpatialError, KeyError, TypeError) as exc:
                raise GeometryError(f"{unit_id}: {exc}") from exc
            if not redraw:
                _verify_projected_composite(plan, result, directory, candidate, generated_background)

        try:
            validate_composition(data, unit_id, {**plan, "targets": measured})
        except CompositionError as exc:
            raise GeometryError(str(exc)) from exc
        projection, expected_where = _json_reference(directory, plan["projection"], "reference projection masks")
        expected_pixels = _mask_pixels(_file(expected_where, projection["masks"]["product"], "target silhouette"), frame)
        actual_pixels = _mask_pixels(_file(where, record["masks"]["product"], "reviewed silhouette"), frame)
        a, b = int.from_bytes(expected_pixels, "little"), int.from_bytes(actual_pixels, "little")
        intersection, union = (a & b).bit_count(), (a | b).bit_count()
        _require(union and intersection / union >= .85, f"{unit_id}: product silhouette overlap is below 85%")
    else:
        record, where = _json_reference(directory, result.get("renderer"), "actual Blender render evidence")
        _check_worker(plan, record, where, "render")
        _require(record["artifact"]["sha256"] == result["artifact"]["sha256"],
                 f"{unit_id}: render and geometry output hashes differ")
        _file(where, record["artifact"], "recorded Blender output")
        measured = _measure_masks(record, where, frame)
        try:
            validate_rendered_composition(data, unit_id, {**plan, "targets": measured}, record)
        except CompositionError as exc:
            raise GeometryError(str(exc)) from exc
    targets = plan["targets"]
    _require(set(measured) == set(targets) and measured["product"] is not None, "missing render masks")
    wanted, actual = targets["product"], measured["product"]
    width_error = _width(actual) / _width(wanted) - 1
    _require(abs(width_error) <= TOLERANCE + 1e-10, f"{unit_id}: product width error {width_error:+.2%} exceeds ±6%")
    if plan["mode"] == PROJECTED:
        height_error = _height(actual) / _height(wanted) - 1
        _require(abs(height_error) <= TOLERANCE + 1e-10, f"{unit_id}: product height exceeds ±6%")
    # Prevent a correctly sized product from being silently shifted or cropped.
    for index in range(4):
        _require(abs(actual[index] - wanted[index]) <= frame[index % 2] * TOLERANCE,
                 f"{unit_id}: product placement differs from the camera plan")
    part_errors = {}
    for key in targets.keys() - {"product"}:
        t, a = targets[key], measured[key]
        _require((t is None) == (a is None), f"{unit_id}/{key}: visibility differs from the planned occlusion")
        if t is None:
            part_errors[key] = None
            continue
        axes = {}
        for axis, span in (("width", _width), ("height", _height)):
            expected_ratio, actual_ratio = span(t) / span(wanted), span(a) / span(actual)
            error = actual_ratio / expected_ratio - 1
            _require(abs(error) <= TOLERANCE + 1e-10,
                     f"{unit_id}/{key}: relative {axis} error {error:+.2%} exceeds ±6%")
            axes[axis] = round(error * 100, 4)
        if plan["mode"] == PROJECTED:
            for axis, index, span in (("x", 0, _width), ("y", 1, _height)):
                expected_offset = (t[index] - wanted[index]) / span(wanted)
                actual_offset = (a[index] - actual[index]) / span(actual)
                _require(abs(actual_offset - expected_offset) <= TOLERANCE,
                         f"{unit_id}/{key}: relative {axis} placement differs from the planned view")
        part_errors[key] = axes
    preflight = result.get("preflight")
    validate_preflight(data, unit_id, plan, preflight, required=data.get("workflow") == "video")
    metrics = {"artifact": str(candidate), "width_error_pct": round(width_error * 100, 4), "parts": part_errors, "preflight": preflight}
    if plan["mode"] == PROJECTED:
        metrics["height_error_pct"] = round(height_error * 100, 4)
    if plan["mode"] == PROJECTED and spatial_metrics is not None:
        metrics["spatial"] = spatial_metrics
        metrics["reviewed_bounds"] = measured
        metrics["reviewed_points"] = record["observations"]["points"]
        metrics["reviewed_details"] = record["observations"]["details"]
    return metrics


def _write_json(path, record):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return _reference(path)


def _keyed(items, label):
    result = {}
    for entry in items:
        key, separator, value = entry.partition("=")
        _require(separator and OBJECT_KEY.fullmatch(key) and value and key not in result,
                 f"{label}: expected a distinct name=value pair")
        result[key] = value
    return result


def _blender(value):
    choices = [value] if value else [shutil.which("blender"), "/Applications/Blender.app/Contents/MacOS/Blender",
                                     str(Path.home() / "Applications/Blender.app/Contents/MacOS/Blender")]
    for item in choices:
        if item:
            found = shutil.which(item)
            if found:
                return found
    raise GeometryError("Blender executable not found; provide --blender")


def _run_worker(args, plan, phase):
    worker = Path(__file__).with_name("controlled_blender.py")
    _require(worker.is_file(), "the repository Blender worker is missing")
    # A .blend file should never execute embedded scripts during the render.
    command = [_blender(args.blender), "--background", "--factory-startup", "--disable-autoexec",
               plan["scene"]["path"], "--python-exit-code", "73", "--python", str(worker), "--",
               "--phase", phase, "--camera", plan["camera_name"], "--out", str(args.out.resolve())]
    if plan.get("product_collection"):
        command.extend(("--product-collection", plan["product_collection"]))
    else:
        for obj in plan["product_objects"]:
            command.extend(("--product-object", obj))
    for key, parts in plan["parts"].items():
        command.extend(("--part", f"{key}={','.join(parts)}"))
    if plan.get("product_frame"):
        command.extend(("--product-frame", plan["product_frame"]))
    for key, point in (plan.get("spatial") or {}).get("points", {}).items():
        command.extend(("--point", f'{key}={point["object"]}'))
    for entry in plan["sources"]:
        command.extend(("--source", f'{entry["id"]}={entry["path"]}'))
    if getattr(args, "samples", None):
        command.extend(("--samples", str(args.samples)))
    _require(not args.out.exists(), "choose a new scene output directory")
    run = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if run.returncode:
        tail = "\n".join(run.stdout.splitlines()[-15:])
        raise GeometryError(f"Blender {phase} failed ({run.returncode}):\n{tail}")
    path = args.out.resolve() / "render-evidence.json"
    return _json(path), path


def _load_cli_data(path):
    path = path.resolve()
    data = _json(path)
    _require(data.get("workflow") in {"style", "video"}, "expected a UTA Style or UTA Video lock")
    _object(data.get("units"), "lock units")
    _object(data.get("assets"), "lock assets")
    data["_directory"] = str(path.parent)
    return data


def _unit_args(args):
    data = _load_cli_data(args.lock)
    unit = _object(data["units"].get(args.unit), args.unit)
    _require(unit.get("route") in PRODUCT_ROUTES, "this tool renders a whole product scene on the reference route")
    return data, unit


def _prepare(args):
    data, unit = _unit_args(args)
    scene = args.scene.resolve()
    _require(scene.is_file() and scene.suffix.lower() == ".blend", "select an existing .blend scene")
    part_objects = {key: sorted(value.split(",")) for key, value in _keyed(args.part, "part").items()}
    product_objects = sorted(_name_list(args.product_object, "product objects")) if args.product_object else []
    inputs = _ordered_inputs(data, args.unit)
    extras = _keyed(args.source, "source")
    _require(not set(extras) & {row["id"] for row in inputs}, "extra source IDs overlap the locked image IDs")
    sources = inputs + [{"id": key, **_reference(value)} for key, value in extras.items()]
    plan = {"schema": PLAN_SCHEMA, "sku": data["sku"], "configuration": data["configuration"],
            "baseline_version": data["baseline_version"], "unit": args.unit, "view": unit["view"],
            "camera": unit["camera"], "camera_name": args.camera_name, "mode": CONTROLLED,
            "dimensions_mm": _dimensions(args.dimensions_mm), "scene": _reference(scene),
            "product_objects": product_objects, "parts": part_objects, "inputs": inputs,
            "sources": sources}
    if args.guide_id:
        guide = next((item for item in inputs if item["id"] == args.guide_id), None)
        _require(guide is not None, "the same-shot guide must be among the locked inputs")
        plan.update(mode=PROJECTED, guide=guide)
        if whole_redraw_enabled(data):
            registered = getattr(args, "catalog_model", None)
            _require(isinstance(registered, dict), "use scene_design to import the approved SKU 360° model")
            data["_catalog_model_360"] = registered
            plan.update(finish=WHOLE_SCENE_REDRAW, model_360=registered["render_glb"])

        if enabled(data):
            _require(getattr(args, "design", None) is not None, "prepare the physical shot with scene_design first")
            plan["design"] = _reference(args.design)
    spatial = _spatial(data, args.unit, plan["mode"])
    if spatial:
        plan["spatial"] = spatial

    if args.product_frame:
        plan["product_frame"] = args.product_frame
    if args.product_collection:
        plan["product_collection"] = args.product_collection
    report, path = _run_worker(args, plan, "plan")
    plan["product_objects"] = report["product_objects"]
    plan.pop("product_collection", None)
    plan["frame"] = report["frame"]
    _check_worker(plan, report, path.parent, "plan")
    plan["targets"] = _measure_masks(report, path.parent, _frame(plan["frame"]))
    _validate_target_map(plan["targets"], tuple(plan["frame"]))
    _require(set(plan["targets"]) == {"product", *part_objects}, "planned masks differ from selected objects")
    plan["projection"] = _reference(path)
    if spatial:
        plan["scene_points"] = _check_spatial(spatial, report, _frame(plan["frame"]), plan["targets"])

    reference = _write_json(path.parent / "scene-plan.json", plan)
    unit["scene_geometry"] = {"plan": reference}
    validate_plan(data, args.unit, required=True)
    return {"scene_geometry": unit["scene_geometry"], "targets": plan["targets"]}


def _render(args):
    data, unit = _unit_args(args)
    if data["workflow"] == "style" and (
        data.get("rules_version") == "3.67" or composition_required(data, args.unit)
    ):
        _require(args.task is not None, "Style controlled output requires the original --task")
        try:
            from check_set import lock_for_execution
            data = lock_for_execution(args.lock, args.task, args.unit)
        except (ImportError, ValueError) as exc:
            raise GeometryError(f"Style formal preflight failed: {exc}") from exc
        _require(isinstance(data, dict), "an original formal Style task is required")
        unit = data["units"][args.unit]
    plan = validate_plan(data, args.unit, required=True)
    validate_image_route(plan, CONTROLLED)
    receipt = _reference(args.preflight) if args.preflight else None
    validate_preflight(data, args.unit, plan, receipt, required=data["workflow"] == "video")
    worker, path = _run_worker(args, plan, "render")
    _check_worker(plan, worker, path.parent, "render")
    artifact = _reference(_file(path.parent, worker.get("artifact"), "Blender still"))
    result = {"schema": RESULT_SCHEMA, "plan_sha256": unit["scene_geometry"]["plan"]["sha256"],
              "renderer": _reference(path), "artifact": artifact, "preflight": receipt}
    result_ref = _write_json(path.parent / "scene-result.json", result)
    unit["scene_geometry"]["result"] = result_ref
    metrics = validate_result(data, args.unit, artifact, required=True)
    submission = {"backend": "verified_runner", "id": result_ref["sha256"], "verified_by": args.verified_by,
                  "evidence": result_ref, "output": artifact,
                  "inputs": [{"path": row["path"], "sha256": row["sha256"]} for row in plan["inputs"]]}
    if receipt:
        submission["scene_geometry"] = {"mode": CONTROLLED, "plan_sha256": result["plan_sha256"],
                                        "preflight": receipt}
    return {"scene_geometry": unit["scene_geometry"], "submission": submission, "metrics": metrics}


def _composed_image(plan, receipt, directory):
    frame = _frame(plan["frame"])
    projection, where = _json_reference(directory, plan["projection"], "CAD visibility record")
    mask = _mask_pixels(_file(where, projection["masks"]["product"], "visible CAD product mask"), frame)
    background = _file(directory, receipt.get("background"), "clean same-camera background")
    layer = _file(directory, receipt.get("layer"), "placed commercial product layer")
    _require(receipt["layer"]["sha256"] not in {item["sha256"] for item in plan["sources"]},
             "product reference source cannot be reused as the commercial product layer")
    foreground = _file(directory, receipt["foreground"], "foreground occluder") if receipt.get("foreground") else None
    try:
        return composite(background, layer, foreground, mask, frame)
    except LayerError as exc:
        raise GeometryError(str(exc)) from exc


def _verify_projected_composite(plan, result, directory, candidate, generated_background=None):
    receipt, where = _json_reference(directory, result.get("composite"), "product placement receipt")
    _require(receipt.get("schema") == "uta-projected-composite/v1"
             and receipt.get("plan_sha256") == result["plan_sha256"]
             and _sha(_file(where, receipt.get("artifact"), "placed image")) == _sha(candidate),
             "product placement receipt differs from the locked plan or final image")
    if generated_background is not None:
        background = _file(where, receipt.get("background"), "clean same-camera background")
        _require(_sha(background) == _sha(Path(generated_background)),
                 "product placement background differs from the image-generator receipt")
    expected = _composed_image(plan, receipt, where)
    from PIL import Image
    with Image.open(candidate) as source:
        _require(source.convert("RGBA").tobytes() == expected.tobytes(),
                 "final image does not contain the locked same-camera product composition")


def _compose_projection(args):
    data, unit = _unit_args(args)
    plan = validate_plan(data, args.unit, required=True)
    validate_image_route(plan, PROJECTED)
    _require(not whole_redraw_enabled(data), "whole-scene redraw disallows product layer composition")
    _require(plan.get("spatial"), "locked product placement requires the spatial projection plan")
    _require(not args.out.exists(), "choose a new output directory")
    receipt = {"schema": "uta-projected-composite/v1", "plan_sha256": unit["scene_geometry"]["plan"]["sha256"],
               "background": _reference(args.background), "layer": _reference(args.layer)}
    if args.foreground:
        receipt["foreground"] = _reference(args.foreground)
    placed = _composed_image(plan, receipt, data["_directory"])
    args.out.mkdir(parents=True, exist_ok=False)
    output = args.out / "placed.png"
    placed.save(output, "PNG")
    receipt["artifact"] = _reference(output)
    return {"artifact": receipt["artifact"], "composite": _write_json(args.out / "placement.json", receipt)}



def _review_projected(args):
    data, unit = _unit_args(args)
    if whole_redraw_enabled(data):
        from product_library import load_product_library, read_model_360

        library = load_product_library(data["sku"], args.product_library, configuration=data["configuration"],
                                       baseline_version=data["baseline_version"], pin=data.get("library"))
        data["_catalog_model_360"] = read_model_360(library)
        library.verify_lock(data)
    plan = validate_plan(data, args.unit, required=True)
    validate_image_route(plan, PROJECTED)
    args.out.mkdir(parents=True, exist_ok=False)
    artifact = _reference(args.image)
    plan_sha = unit["scene_geometry"]["plan"]["sha256"]
    masks = {key: _reference(path) for key, path in _keyed(args.mask, "mask").items()}
    _require(set(masks) == set(plan["targets"]), "review masks must cover the locked product and components")
    review_record = {"schema": "uta-projected-image-review/v1", "plan_sha256": plan_sha,
                     "artifact": artifact, "reviewer": args.reviewer, "masks": masks}
    if plan.get("spatial"):
        _require(args.observations, "require observations measured on the final image")
        if whole_redraw_enabled(data):
            _require(not args.composite, "whole-scene redraw disallows a product placement receipt")
        else:
            _require(args.composite, "require product placement receipt")
        review_record["observations"] = _json(args.observations)
    review = _write_json(args.out / "image-review.json", review_record)
    preflight = _reference(args.preflight) if args.preflight else None
    result_record = {"schema": RESULT_SCHEMA, "plan_sha256": plan_sha,
                     "artifact": artifact, "review": review, "preflight": preflight}
    if args.composite:
        result_record["composite"] = _reference(args.composite)
    result = _write_json(args.out / "scene-result.json", result_record)
    unit["scene_geometry"]["result"] = result
    metrics = validate_result(data, args.unit, artifact, required=True)
    return {"scene_geometry": unit["scene_geometry"], "metrics": metrics}



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "render", "review-projection", "compose-projection"):
        sub = modes.add_parser(name)
        sub.add_argument("--lock", required=True, type=Path)
        sub.add_argument("--unit", required=True)
        sub.add_argument("--out", required=True, type=Path, help="new directory for the evidence and still")
        sub.add_argument("--blender")
        if name == "plan":
            sub.add_argument("--scene", required=True, type=Path)
            sub.add_argument("--camera-name", required=True)
            sub.add_argument("--guide-id", help="select the locked same-shot scene image for projected Codex finish")
            sub.add_argument("--design", type=Path, help="bind the scene_design receipt to this shot")
            sub.add_argument("--dimensions-mm", type=float, nargs=3, required=True)
            selection = sub.add_mutually_exclusive_group(required=True)
            selection.add_argument("--product-object", action="append")
            selection.add_argument("--product-collection")
            sub.add_argument("--product-frame")
            sub.add_argument("--part", action="append", default=[])
            sub.add_argument("--source", action="append", default=[], help="local CAD or other source as ID=PATH")
        elif name == "render":
            sub.add_argument("--preflight", type=Path)
            sub.add_argument("--task", type=Path, help="original UTA Style formal task")
            sub.add_argument("--verified-by", required=True)
            sub.add_argument("--samples", type=int)
        elif name == "compose-projection":
            sub.add_argument("--background", type=Path, required=True)
            sub.add_argument("--layer", type=Path, required=True)
            sub.add_argument("--foreground", type=Path)
        else:
            sub.add_argument("--product-library", type=Path)
            sub.add_argument("--observations", type=Path)
            sub.add_argument("--composite", type=Path)
            sub.add_argument("--image", type=Path, required=True)
            sub.add_argument("--reviewer", required=True)
            sub.add_argument("--mask", action="append", required=True)
            sub.add_argument("--preflight", type=Path)
    args = parser.parse_args(argv)
    try:
        output = {"plan": _prepare, "render": _render, "review-projection": _review_projected, "compose-projection": _compose_projection}[args.command](args)
    except (GeometryError, OSError, KeyError) as exc:
        parser.exit(1, f"Geometry check failed: {exc}\n")
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
