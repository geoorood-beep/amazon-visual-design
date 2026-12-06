"""Validate the recorded composition for a newly generated product frame."""

import hashlib
import json
import math


COMPOSITION_VERSIONS = {"style": (3, 68), "video": (1, 32)}
PART_ROLES = {"geometry", "detail"}
VISIBILITIES = {"visible", "readable", "occluded"}


class CompositionError(ValueError):
    """A product frame lacks a supported composition or deviates from it."""


def composition_required(data, unit_id):
    minimum = COMPOSITION_VERSIONS.get(data.get("workflow"))
    version = str(data.get("rules_version", "")).split(".")
    return (
        minimum is not None and len(version) >= 2 and all(part.isdecimal() for part in version)
        and tuple(map(int, version)) >= minimum and data["units"][unit_id]["route"] == "reference"
    )


def _need(condition, unit_id, message):
    if not condition:
        raise CompositionError(f"{unit_id}: {message}")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _numbers(value, count):
    return (
        isinstance(value, list)
        and len(value) == count
        and all(type(item) in (int, float) and math.isfinite(item) for item in value)
    )


def _size(value):
    return _numbers(value, 3) and all(item > 0 for item in value)


def _part_size(value):
    return _numbers(value, 3) and all(item >= 0 for item in value) and sum(item > 0 for item in value) >= 2


def _positive_pixels(value):
    return isinstance(value, list) and len(value) == 2 and all(type(n) is int and n > 0 for n in value)


def _contains(outer, inner):
    return outer[0] <= inner[0] < inner[2] <= outer[2] and outer[1] <= inner[1] < inner[3] <= outer[3]


def _camera(data, unit_id):
    _need(isinstance(data, dict), unit_id, "composition needs an explicit camera pose")
    _need(_numbers(data.get("world_position_mm"), 3), unit_id, "camera position needs three coordinates in mm")
    direction = data.get("world_forward")
    _need(_numbers(direction, 3) and math.isclose(math.hypot(*direction), 1, abs_tol=0.001),
          unit_id, "camera forward direction needs a unit vector")
    _need(_numbers(data.get("lens_shift"), 2), unit_id, "camera needs horizontal and vertical lens shift")
    projection = data.get("projection")
    _need(projection in ("perspective", "orthographic"), unit_id, "unknown camera projection")
    field = "horizontal_fov_degrees" if projection == "perspective" else "horizontal_span_mm"
    value = data.get(field)
    _need(type(value) in (int, float) and math.isfinite(value) and value > 0
          and (projection == "orthographic" or value < 180), unit_id, f"invalid camera {field}")


def _parts(parts, unit, unit_id, references, checks, plan, crop):
    targets = plan["targets"] if plan else None
    if targets is not None:
        _need(set(targets) - {"product"} == set(parts), unit_id,
              "geometry targets must cover exactly the planned product parts")
        _need(_contains(crop, targets["product"]), unit_id, "product silhouette leaves the delivery crop")
    covered_checks = set()
    for name, part in parts.items():
        where = f"{unit_id}/{name}"
        _need(_text(name) and isinstance(part, dict) and _part_size(part.get("dimensions_mm")),
              where, "part needs sourced assembly dimensions in mm")
        ids = part.get("reference_ids")
        _need(isinstance(ids, list) and bool(ids)
              and all(_text(ref) and ref in references for ref in ids),
              where, "part needs attached geometry or detail reference IDs")
        visibility = part.get("visibility")
        _need(_text(visibility) and visibility in VISIBILITIES, where, "choose visible, readable or occluded")
        if visibility == "occluded":
            _need(_text(part.get("reason")), where, "planned occlusion needs a reason")
            continue
        for key, check in checks.items():
            bound = unit.get("checks", {}).get(key, {}).get("assets", ())
            if set(ids).intersection(bound) and (check["role"] != "detail" or visibility == "readable"):
                covered_checks.add(key)
        minimum = part.get("min_size_px")
        _need(_positive_pixels(minimum) and minimum[0] <= crop[2] - crop[0]
              and minimum[1] <= crop[3] - crop[1], where, "choose a valid native-frame minimum visible size")
        if targets is not None:
            bounds = targets[name]
            _need(bounds is not None and _contains(crop, bounds), where, "required part is hidden or cropped")
            width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
            _need(width >= minimum[0] and height >= minimum[1], where,
                  f"visible area {width} × {height} px is smaller than the planned {minimum[0]} × {minimum[1]} px")
    missing = set(checks) - covered_checks
    _need(not missing, unit_id, f"visible baseline checks need matching planned parts: {', '.join(sorted(missing))}")


def validate_composition(data, unit_id, plan=None):
    """Require shot-specific scale, blocking, optics, crop and part intent."""
    if not composition_required(data, unit_id):
        return
    unit = data["units"][unit_id]
    value = unit.get("composition")
    _need(isinstance(value, dict), unit_id, "complete the product composition before generation")
    dimensions = value.get("dimensions_mm")
    _need(_size(dimensions), unit_id, "composition needs left-right, front-back and height in mm")
    references = {
        key for key in unit.get("references", ())
        if data["assets"][key]["role"] in PART_ROLES
    }
    redraw = data.get("workflow") == "style" and plan and plan.get("finish") == "whole_scene_redraw"
    if redraw:
        guide_id = plan["guide"]["id"]
        if guide_id in unit["references"] and data["assets"][guide_id]["role"] == "scene":
            references.add(guide_id)
    ref = value.get("dimensions_ref")
    _need(_text(ref) and ref in references, unit_id, "attach the exact dimension source in the product references")
    catalog = data.get("_catalog_dimensions_mm")
    if isinstance(catalog, dict) and "assembled" in catalog:
        _need(dimensions == catalog["assembled"], unit_id, "composition dimensions differ from approved catalog")
    _need(_text(value.get("support")), unit_id, "identify the supporting surface or hand contact")
    anchors = value.get("anchors")
    _need(isinstance(anchors, list), unit_id, "record scene anchors, or an empty list for a plain studio setup")
    reviewed_context = (unit.get("board") or {}).get("scene_integration", {}).get("context")
    contexts = (unit.get("scene_context"), reviewed_context)
    is_scene = "scene" in contexts or unit_id in data.get("_style_scene_units", ()) or any(
        data["assets"][key]["role"] == "scene" for key in unit.get("references", ())
    )
    _need(not is_scene or bool(anchors), unit_id, "scene needs at least one measured or designed scale anchor")
    names = set()
    for anchor in anchors:
        _need(isinstance(anchor, dict) and _text(anchor.get("name")) and _text(anchor.get("source"))
              and _numbers(anchor.get("position_mm"), 3) and _size(anchor.get("dimensions_mm")),
              unit_id, "each anchor needs a name, source, XYZ position and dimensions in mm")
        _need(anchor["name"] not in names, unit_id, "scene anchor names must be distinct")
        names.add(anchor["name"])
    _camera(value.get("camera"), unit_id)
    frame, crop = value.get("frame"), value.get("crop")
    _need(_positive_pixels(frame), unit_id, "record native frame width and height")
    _need(isinstance(crop, list) and len(crop) == 4 and all(type(n) is int for n in crop)
          and _contains([0, 0, *frame], crop), unit_id, "record a valid delivery crop in native pixels")
    if redraw:
        _need(crop == [0, 0, *frame], unit_id, "whole-scene redraw is reviewed and delivered at its native frame")
    parts = value.get("parts")
    _need(isinstance(parts, dict) and (bool(parts) or _text(value.get("no_parts_reason"))),
          unit_id, "register critical parts or document why the product has none")
    checks = {
        key: policy for key, policy in data.get("required_checks", {}).items()
        if policy["role"] == "detail" and policy["required_visible"]
        and all(unit.get(field) == desired for field, desired in policy.get("when", {}).items())
    }
    if plan:
        _need(frame == plan["frame"], unit_id, "composition frame differs from the rendered frame")
        _need(dimensions == plan["dimensions_mm"], unit_id, "composition dimensions differ from the geometry plan")
    _parts(parts, unit, unit_id, references, checks, plan, crop)


def validate_rendered_composition(data, unit_id, plan, evidence):
    """Compare the stamped plan with actual evaluated camera and assembly."""
    if not composition_required(data, unit_id):
        return
    validate_composition(data, unit_id, plan)
    expected = data["units"][unit_id]["composition"]
    actual = evidence.get("camera_pose")
    _camera(actual, unit_id)
    camera = expected["camera"]
    _need(camera["projection"] == actual["projection"], unit_id, "render camera uses a different projection")
    optics = "horizontal_fov_degrees" if camera["projection"] == "perspective" else "horizontal_span_mm"
    _need(math.isclose(camera[optics], actual[optics], abs_tol=0.001), unit_id, "render camera optics differ from plan")
    for field, absolute_tolerance in (("world_position_mm", 0.01), ("world_forward", 0.00001), ("lens_shift", 0.00001)):
        _need(all(math.isclose(a, b, abs_tol=absolute_tolerance) for a, b in zip(camera[field], actual[field])),
              unit_id, f"render camera {field} differs from plan")
    measured = evidence.get("part_dimensions_mm", {})
    for name, part in expected["parts"].items():
        dimensions = measured.get(name)
        _need(_numbers(dimensions, 3), unit_id, f"{name}: renderer did not verify physical part dimensions")
        _need(all(math.isclose(found, wanted, abs_tol=max(0.01, wanted * 0.06), rel_tol=0)
                  for found, wanted in zip(dimensions, part["dimensions_mm"])),
              unit_id, f"{name}: physical part dimensions differ from the assembly plan by more than 6%")


def composition_fingerprint(data, unit_id):
    """Bind a preflight receipt to the current shot-specific composition."""
    if not composition_required(data, unit_id):
        return None
    value = data["units"][unit_id].get("composition")
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
