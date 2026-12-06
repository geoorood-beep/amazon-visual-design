"""Render and verify a native RGBA product plate from its locked Blender scene."""

import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace

SCHEMA = "uta-rendered-product-plate/v1"
MINIMUM_RULES = {"video": (1, 36), "style": (3, 72)}


def require_plate(data):
    minimum = MINIMUM_RULES.get(data.get("workflow"))
    fields = str(data.get("rules_version", "")).split(".")
    return (minimum is not None and len(fields) == 2 and all(value.isdecimal() for value in fields)
            and tuple(map(int, fields)) >= minimum)


def _identity(data, unit, plan):
    return {
        "schema": SCHEMA,
        "workflow": data["workflow"],
        "unit": unit,
        "sku": plan["sku"],
        "configuration": plan["configuration"],
        "baseline_version": plan["baseline_version"],
        "frame": plan["frame"],
        "camera_name": plan["camera_name"],
        "scene": plan["scene"],
        "plan_sha256": data["units"][unit]["scene_geometry"]["plan"]["sha256"],
    }


def _verified_render(data, unit, plan, worker_path):
    from scene_geometry import _check_worker, _file, _json, _json_reference, _require

    directory = data["_directory"]
    plan_path = _file(directory, data["units"][unit]["scene_geometry"]["plan"], "plate scene plan")
    projection, projected_dir = _json_reference(plan_path.parent, plan["projection"], "plate projection")
    worker = _json(worker_path)
    _check_worker(plan, worker, worker_path.parent, "plate")
    _require(worker.get("camera_pose") == projection.get("camera_pose"),
             "product plate camera pose differs from the locked shot")
    _require(worker.get("scene_points") == projection.get("scene_points"),
             "product plate landmarks differ from the locked shot")
    masks = worker.get("masks", {})
    _require(isinstance(masks, dict) and masks.keys() == projection["masks"].keys(),
             "product plate visibility masks differ from the locked shot")
    for key, target in projection["masks"].items():
        _file(projected_dir, target, f"locked {key} visibility")
        _file(worker_path.parent, masks[key], f"rendered {key} visibility")
        _require(masks[key]["sha256"] == target["sha256"],
                 f"product plate {key} visibility differs from the locked shot")
    raw = _file(worker_path.parent, worker["artifact"], "native Blender product RGBA")
    contact = _file(worker_path.parent, worker["shadow"], "same-camera contact shadow") if "shadow" in worker else None
    if contact is not None:
        from PIL import Image
        with Image.open(contact) as sample:
            _require(sample.format == "PNG" and sample.mode == "RGBA"
                     and sample.size == tuple(plan["frame"]) and sample.getchannel("A").getextrema()[0] == 0,
                     "contact shadow must be a transparent RGBA PNG at the locked native frame")
    return raw, _file(projected_dir, projection["masks"]["product"], "locked product visibility"), contact


def _edge_coverage(raw, mask, frame):
    from scene_geometry import _mask_pixels, _require
    from PIL import Image, ImageChops, ImageFilter

    with Image.open(raw) as source:
        _require(source.format == "PNG" and source.mode == "RGBA" and source.size == frame,
                 "product plate must be a native-frame RGBA PNG")
        image = source.copy()
    alpha = image.getchannel("A")
    _require(alpha.getextrema() == (0, 255), "product plate requires transparent and opaque pixels")
    visible = Image.frombytes("L", frame, _mask_pixels(mask, frame))
    opaque = alpha.point(lambda value: 255 if value >= 128 else 0)
    missing = ImageChops.subtract(visible, opaque)
    count = missing.histogram()[255]
    if count:
        touches_edge = opaque.filter(ImageFilter.MaxFilter(3))
        transparent = alpha.point(lambda value: 255 if value == 0 else 0)
        _require(count <= max(1, visible.histogram()[255] // 5000)
                 and not ImageChops.subtract(missing, touches_edge).getbbox()
                 and not ImageChops.multiply(missing, transparent).getbbox(),
                 "native product plate does not cover the locked CAD mask")
        image.putalpha(Image.composite(Image.new("L", frame, 128), alpha, missing))
    return image, count


def render_plate(data, unit_id, plan, *, out, blender=None, samples=None, preflight=None):
    from scene_geometry import (
        PROJECTED, _reference, _require, _run_worker, validate_image_route, validate_preflight,
    )

    validate_image_route(plan, PROJECTED)
    preflight = _reference(preflight) if preflight is not None else None
    validate_preflight(data, unit_id, plan, preflight, required=data["workflow"] == "video")
    out = Path(out).resolve()
    _require(not out.exists(), "choose a new product plate output directory")
    _require(samples is None or type(samples) is int and samples > 0,
             "product plate samples must be a positive integer")
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        options = SimpleNamespace(out=staging / "render", blender=blender, samples=samples)
        _, worker = _run_worker(options, plan, "plate")
        raw, mask, contact = _verified_render(data, unit_id, plan, worker)
        plate, adjusted = _edge_coverage(raw, mask, tuple(plan["frame"]))
        artifact = staging / "product.png"
        plate.save(artifact, "PNG")
        worker_record = {**_reference(worker), "path": str(worker.relative_to(staging))}
        artifact_record = {**_reference(artifact), "path": artifact.name}
        receipt = {
            **_identity(data, unit_id, plan),
            "worker": worker_record,
            "artifact": artifact_record,
            "edge_adjusted_px": adjusted,
            "preflight": preflight,
        }
        if contact is not None:
            receipt["shadow"] = {**_reference(contact), "path": str(contact.relative_to(staging))}
        (staging / "plate.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
        staging.rename(out)
    except BaseException:
        shutil.rmtree(staging)
        raise
    return {"plate": _reference(out / "plate.json"), "artifact": _reference(out / artifact.name),
            "edge_adjusted_px": adjusted}


def _validated_plate(data, unit_id, plan, plate_path):
    from scene_geometry import _file, _json, _require, validate_preflight
    from PIL import Image

    path = Path(plate_path).resolve()
    receipt = _json(path)
    _require(all(receipt.get(key) == value for key, value in _identity(data, unit_id, plan).items()),
             f"{unit_id}: product plate receipt belongs to a different shot, SKU, camera, frame or plan")
    validate_preflight(data, unit_id, plan, receipt.get("preflight"), required=data["workflow"] == "video")
    worker = _file(path.parent, receipt.get("worker"), "product plate Blender evidence")
    raw, mask, contact = _verified_render(data, unit_id, plan, worker)
    actual_shadow = _file(path.parent, receipt["shadow"], "bound same-camera shadow") if "shadow" in receipt else None
    _require(actual_shadow == contact, "product plate shadow differs from the Blender render")
    expected, adjusted = _edge_coverage(raw, mask, tuple(plan["frame"]))
    artifact = _file(path.parent, receipt.get("artifact"), "verified product plate RGBA")
    with Image.open(artifact) as actual:
        _require(actual.format == "PNG" and actual.mode == "RGBA" and actual.size == expected.size
                 and actual.tobytes() == expected.tobytes() and adjusted == receipt.get("edge_adjusted_px"),
                 "product plate was altered after the same-camera render")
    return artifact, contact


def validate_plate(data, unit_id, plan, plate_path):
    return _validated_plate(data, unit_id, plan, plate_path)[0]


def composition_layers(data, unit_id, plan, plate_path):
    return _validated_plate(data, unit_id, plan, plate_path)
