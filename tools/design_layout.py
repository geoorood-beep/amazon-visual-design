"""Fit a planned product and ground-level subjects to one physical camera."""

import argparse
from itertools import combinations, product
import json
import math
from pathlib import Path
import re
import sys


class LayoutError(ValueError):
    """The scene brief cannot be projected with its chosen physical settings."""


def number(value, label, *, positive=False):
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or (positive and value <= 0):
        raise LayoutError(f"{label} must be a {'positive ' if positive else ''}finite number")
    return value


def coordinates(value, count, label):
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise LayoutError(f"{label} needs {count} coordinates")
    return tuple(number(item, label) for item in value)


def dimensions(value, label):
    keys = ("width", "depth", "height")
    if isinstance(value, dict):
        value = [value.get(key) for key in keys]
    if not isinstance(value, (list, tuple)) or len(value) != len(keys):
        raise LayoutError(f"{label} needs left-right width, front-back depth, and height in mm")
    return {key: number(item, f"{label}.{key}", positive=True) for key, item in zip(keys, value)}


def dot(first, second):
    return sum(a * b for a, b in zip(first, second))


def ground_axes(heading):
    angle = math.radians(heading)
    c, s = math.cos(angle), math.sin(angle)
    return ((c, s), (-s, c))


def object_record(kind, position, size, heading, support=None):
    width, depth = size["width"], size["depth"]
    footprint = (width, depth) if support is None else coordinates(support, 2, "support_dimensions_mm")
    if any(a <= 0 or a > b for a, b in zip(footprint, (width, depth))):
        raise LayoutError("ground support dimensions must be positive and inside the subject envelope")
    return {"kind": kind, "position_mm": [*position, 0], "dimensions_mm": size,
            "heading_deg": heading, "support_dimensions_mm": list(footprint)}


def collision(first, second):
    axes_first = ground_axes(first["heading_deg"])
    axes_second = ground_axes(second["heading_deg"])
    distance = [a - b for a, b in zip(first["position_mm"], second["position_mm"])]

    def radius(obj, axes, axis):
        return sum(size * abs(dot(direction, axis)) / 2
                   for size, direction in zip(obj["support_dimensions_mm"], axes))

    for axis in (*axes_first, *axes_second):
        reach = radius(first, axes_first, axis) + radius(second, axes_second, axis)
        if abs(dot(distance, axis)) >= reach - 1e-8:
            return False
    return True


def corners(row):
    (xx, xy), (yx, yy) = ground_axes(row["heading_deg"])
    x, y, _ = row["position_mm"]
    size = row["dimensions_mm"]
    for wi, di, hi in product((-0.5, 0.5), (-0.5, 0.5), (0, 1)):
        w, d = wi * size["width"], di * size["depth"]
        yield (x + xx * w + yx * d, y + xy * w + yy * d, hi * size["height"])


def scene_objects(spec):
    product_setup = spec.get("product", {})
    if not isinstance(product_setup, dict):
        raise LayoutError("product setup must be an object")
    product_heading = number(product_setup.get("heading_deg", 0), "product.heading_deg") % 360
    rows = {"product": object_record("product", (0, 0), dimensions(spec.get("dimensions_mm"), "product"), product_heading)}
    subjects = spec.get("subjects", [])
    if not isinstance(subjects, list):
        raise LayoutError("subjects must be a list of ground participants")
    for subject in subjects:
        if not isinstance(subject, dict):
            raise LayoutError("subject must be an object")
        subject_id, kind = subject.get("id"), subject.get("kind")
        if not isinstance(subject_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", subject_id) or subject_id in rows:
            raise LayoutError(f"invalid or repeated subject ID: {subject_id!r}")
        if kind not in {"human", "pet"}:
            raise LayoutError(f"{subject_id}: kind must be human or pet")
        position = coordinates(subject.get("position_mm"), 2, f"{subject_id}.position_mm")
        size = dimensions(subject.get("dimensions_mm"), subject_id)
        heading = number(subject.get("heading_deg", 0), f"{subject_id}.heading_deg") % 360
        pose = subject.get("pose", "upright")
        if pose not in ("upright", "seated") or pose == "seated" and kind != "human":
            raise LayoutError(f"{subject_id}: use an upright actor or seated human pose")
        top_visible = subject.get("top_visible", True)
        if type(top_visible) is not bool:
            raise LayoutError(f"{subject_id}: top_visible must be true or false")
        rows[subject_id] = object_record(kind, position, size, heading, subject.get("support_dimensions_mm"))
        rows[subject_id].update(pose=pose, top_visible=top_visible)
    for first, second in combinations(rows, 2):
        if collision(rows[first], rows[second]):
            raise LayoutError(f"{first} and {second} ground supports overlap")
    return rows


def actor_point(row, local):
    size = row["dimensions_mm"]
    a, b, z = (value * size[axis] for value, axis in zip(local, ("width", "depth", "height")))
    x, y, _ = row["position_mm"]
    (xx, xy), (yx, yy) = ground_axes(row["heading_deg"])
    return x + xx * a + yx * b, y + xy * a + yy * b, z


def actor_landmarks(row):
    if row["kind"] == "pet":
        foot, top, joint, depth_z = (-.12, -.31, 0), (-.12, -.31, 1), (-.12, -.31, .54), (.03, .52)
    elif row["pose"] == "seated":
        foot, top, joint, depth_z = (-.18, -.39, 0), (0, .14, 1), (-.18, -.25, .40), (.12, .72)
    else:
        foot, top, joint, depth_z = (-.16, -.12, 0), (-.16, -.12, 1), (-.16, -.12, .32), (-.05, .60)
    return {name: actor_point(row, point) for name, point in {
        "base": foot, "top": top, "joint": joint,
        "left": (-.50, *depth_z), "right": (.50, *depth_z),
    }.items()}


def camera_basis(azimuth, elevation):
    a, e = math.radians(azimuth), math.radians(elevation)
    ca, sa, ce, se = math.cos(a), math.sin(a), math.cos(e), math.sin(e)
    # Local axes of a Blender camera looking down -Z with +Y up.
    return (ca, sa, 0), (-sa * se, ca * se, ce), (sa * ce, -ca * ce, se)


def center(points):
    return [(min(axis) + max(axis)) / 2 for axis in zip(*points)]


def position_relative_to_target(point, target, basis):
    offset = [a - b for a, b in zip(point, target)]
    return tuple(dot(offset, axis) for axis in basis)


def project(points, frame, distance, width_scale, perspective):
    width, height = frame
    pixels = []
    for x, y, depth_toward_camera in points:
        span = width_scale * (distance - depth_toward_camera) if perspective else width_scale
        pixels.append((width / 2 + x * width / span, height / 2 - y * width / span))
    xx, yy = zip(*pixels)
    return [math.floor(min(xx) + 1e-8), math.floor(min(yy) + 1e-8),
            math.ceil(max(xx) - 1e-8), math.ceil(max(yy) - 1e-8)]


def solve_layout(spec):
    """Return a millimetre-scale scene and one camera fitted to all subject envelopes."""
    if not isinstance(spec, dict):
        raise LayoutError("scene brief must be a JSON object")
    frame = spec.get("frame")
    if (not isinstance(frame, (list, tuple)) or len(frame) != 2
            or any(type(n) is not int or n < 1 for n in frame) or math.prod(frame) > 20_000_000):
        raise LayoutError("frame needs valid positive integer width and height (up to 20 million pixels)")
    settings = spec.get("camera")
    if not isinstance(settings, dict):
        raise LayoutError("camera settings must be an object")
    mode = settings.get("projection", "perspective")
    if mode not in ("perspective", "orthographic"):
        raise LayoutError("camera projection must be perspective or orthographic")
    azimuth = number(settings.get("azimuth_deg", 0), "azimuth_deg") % 360
    elevation = number(settings.get("elevation_deg", 20), "elevation_deg")
    if not 0 <= elevation <= 90:
        raise LayoutError("elevation_deg must be within 0 to 90 degrees")
    margin = number(settings.get("margin", 0.1), "margin")
    if not 0 <= margin < 0.5:
        raise LayoutError("margin must be at least zero and less than half the frame")
    near = number(settings.get("near_clip_mm", 10), "near_clip_mm", positive=True)
    height_pin = settings.get("height_mm")
    if height_pin is not None:
        height_pin = number(height_pin, "height_mm", positive=True)
    rows = scene_objects(spec)
    world = {}
    for name, row in rows.items():
        if row.get("top_visible", True):
            world[name] = list(corners(row))
        else:
            if elevation >= 65:
                raise LayoutError(f"{name}: cropped actor landmarks require a view below 65 degrees")
            marks = actor_landmarks(row)
            world[name] = [marks["base"], marks["joint"]]
    all_world = [point for group in world.values() for point in group]
    target = list(coordinates(settings["target_mm"], 3, "target_mm")) if "target_mm" in settings else center(all_world)
    basis = camera_basis(azimuth, elevation)
    rise = basis[2][2]
    if height_pin is not None and rise == 0 and "target_mm" not in settings:
        target[2] = height_pin
    if target[2] < 0:
        raise LayoutError("camera target must be on or above the shared ground")
    view = {name: [position_relative_to_target(point, target, basis) for point in group]
            for name, group in world.items()}
    all_view = [point for group in view.values() for point in group]
    aspect = frame[0] / frame[1]
    usable = 1 - 2 * margin
    minimum = max(z + near for _, _, z in all_view)
    details = {}
    if mode == "perspective":
        fov = number(settings.get("horizontal_fov_deg", 50), "horizontal_fov_deg")
        if not 0 < fov < 180:
            raise LayoutError("horizontal_fov_deg must be strictly within 0 to 180 degrees")
        scale = 2 * math.tan(math.radians(fov) / 2)
        half_usable = scale * usable / 2
        if not half_usable:
            raise LayoutError("field of view is too small to project the scene")
        minimum = max(minimum, max(z + max(abs(x), abs(y) * aspect) / half_usable for x, y, z in all_view))
        details["horizontal_fov_deg"] = fov
    else:
        scale = 2 * max(max(abs(x), abs(y) * aspect) for x, y, _ in all_view) / usable
        details["horizontal_span_mm"] = scale
    distance = minimum if mode == "perspective" else max(minimum, scale)
    if height_pin is not None:
        if rise == 0:
            if not math.isclose(height_pin, target[2], abs_tol=1e-6):
                raise LayoutError("a level camera and its target must be at the same height")
        else:
            distance = (height_pin - target[2]) / rise
            if distance < minimum and not math.isclose(distance, minimum, abs_tol=1e-6):
                raise LayoutError("pinned camera height cannot fit the planned bounds at this angle and margin")
    location = [t + distance * axis for t, axis in zip(target, basis[2])]
    far = max(distance - point[2] for point in all_view) + near
    if (not all(math.isfinite(value) for value in (*location, distance, scale, far))
            or location[2] <= 0 or scale <= 0):
        raise LayoutError("the computed camera must be finite and above the shared ground")
    matrix = [[axis[i] for axis in basis] + [loc] for i, loc in enumerate(location)]
    matrix.append([0, 0, 0, 1])
    for name, points in view.items():
        rows[name]["bounds_px"] = project(points, frame, distance, scale, mode == "perspective")
    return {
        "frame": list(frame), "scene_unit_mm": 1000,
        "camera": {"projection": mode, "location_mm": location, "target_mm": target,
                   "up": list(basis[1]), "matrix_world": matrix,
                   "near_clip_mm": near, "far_clip_mm": far, "margin": margin, **details},
        "objects": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path, help="scene brief JSON with catalog dimensions and camera/actor plan")
    args = parser.parse_args(argv)
    try:
        layout = solve_layout(json.loads(args.spec.read_text(encoding="utf-8")))
    except (ValueError, OSError, OverflowError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(layout, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
