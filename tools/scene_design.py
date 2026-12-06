"""Set up a same-camera storefront storyboard before any commercial generation."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import sys

from product_library import load_product_library, read_model_360
from scene_geometry import (
    DESIGN_SCHEMA, GeometryError, _blender, _dimensions, _frame, _json, _keyed, _load_cli_data,
    _object, _ordered_inputs, _prepare, _reference, _require, _write_json, whole_redraw_enabled,
)
from spatial_review import enabled

BRIEF = "uta-shot-design/v1"


def absolute_references(value, root):
    if isinstance(value, list):
        return [absolute_references(item, root) for item in value]
    if isinstance(value, dict):
        result = {k: absolute_references(v, root) for k, v in value.items()}
        if isinstance(value.get("path"), str) and "sha256" in value:
            result["path"] = str((root / value["path"]).resolve())
        return result
    return value


def orbit_settings(record, model):
    """Transfer a 360° view angle and lens while keeping the shot's planned framing."""
    _require(isinstance(record, dict) and record.get("schema") == "uta-orbit-camera/v1"
             and record.get("sku") == model["sku"]
             and record.get("model_sha256") == model["glb"]["sha256"],
             "the exported orbit camera must come from the same approved 360° model")
    camera = record.get("camera")
    _require(isinstance(camera, dict) and camera.get("projection") == "perspective",
             "the exported orbit camera needs a perspective pose")
    fields = {"azimuth_deg": (0, 360), "elevation_deg": (0, 90),
              "horizontal_fov_deg": (0.01, 179.99)}
    values = {}
    for field, (low, high) in fields.items():
        value = camera.get(field)
        _require(type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
                 f"invalid orbit camera {field}; floor scenes use a camera at or above the ground")
        values[field] = value
    return {"projection": "perspective", **values}


def design(args):
    original = args.lock.resolve()
    data = _load_cli_data(original)
    data["_directory"] = original.parent
    _require(enabled(data), "use the current formal storyboard or still-image rules")
    unit = data["units"].get(args.unit)
    _require(isinstance(unit, dict) and unit.get("route") == "reference",
             "the design stage needs a planned reference unit with a same-SKU product")
    redraw = whole_redraw_enabled(data)
    if not redraw:
        _require(args.scene and args.scene.is_file() and args.scene.suffix.lower() == ".blend",
                 "choose the product assembly .blend")
    _require(not args.out.exists(), "choose a new shot design directory")

    brief = _json(args.brief)
    _require(brief.get("schema") == BRIEF, "unsupported shot design brief")
    assembly = brief.get("dimensions_mm")
    _require(isinstance(assembly, dict), "shot design needs the product's approved axis sizes in mm")
    dimensions = _dimensions([assembly.get(name) for name in ("width", "depth", "height")])
    _frame(brief.get("frame"))
    composition = unit.get("composition")
    _require(isinstance(composition, dict), "define dimensions_ref, product parts and close-up checks before blocking this shot")
    if "dimensions_mm" in composition:
        _require(dimensions == composition["dimensions_mm"], "brief dimensions differ from the locked product")
    if "frame" in composition:
        _require(brief["frame"] == composition["frame"], "brief frame differs from the shot's native frame")

    library = load_product_library(data["sku"], args.product_library, configuration=data["configuration"],
                                   baseline_version=data["baseline_version"], pin=data.get("library"))
    if library:
        if redraw and "library" not in data:
            data["library"] = library.pin
        library.verify_lock(data)
        approved = library.dimensions_mm or {}
        if "assembled" in approved:
            _require(dimensions == approved["assembled"], "brief dimensions differ from the approved GitHub SKU")
    model = read_model_360(library) if redraw else None
    orbit_camera = getattr(args, "orbit_camera", None)
    _require(orbit_camera is None or model is not None, "use a registered 360° model for an exported orbit camera")
    if orbit_camera is not None:
        pose = orbit_settings(_json(orbit_camera), model)
        brief["camera"] = {**_object(brief.get("camera"), "shot camera"), **pose}
        _require(not any(entry.startswith("orbit-camera=") for entry in args.source),
                 "provide the orbit camera through --orbit-camera")
        args.source = [*args.source, f"orbit-camera={orbit_camera.resolve()}"]
    if model is not None:
        model_path = Path(model["render_glb"]["path"])
        _require(args.scene is None or args.scene.resolve() == model_path,
                 "whole-scene redraw imports the registered 360° product model")
        _require(not any(entry.startswith("model-360=") for entry in args.source),
                 "the model-360 source comes from the approved catalog")
        args.source = [*args.source, f"model-360={model_path}"]
        source_scene = model_path
    else:
        source_scene = args.scene.resolve()
    guide_id = args.guide_id or f"{args.unit}-draft"
    if redraw:
        composition.setdefault("dimensions_ref", guide_id)
    _require(guide_id not in data["assets"], "choose a new scene draft asset ID")
    refs = _ordered_inputs(data, args.unit)
    extras = _keyed(args.source, "source")
    _require(not set(extras) & {guide_id, *(item["id"] for item in refs)}, "duplicate source IDs")
    sources = refs + [{"id": name, **_reference(path)} for name, path in extras.items()]
    details = brief.get("details", (composition.get("spatial") or {}).get("details", {}))
    _require(isinstance(details, dict), "design details need a mapping to locked product references")

    args.out.mkdir(parents=True, exist_ok=False)
    request = args.out / "design-request.json"
    _write_json(request, {**brief, "guide": True, "guide_id": guide_id, "source_inputs": [
        {"id": item["id"], "sha256": item["sha256"]} for item in sources
    ]})
    scene_out = args.out / "blocking"
    worker = Path(__file__).with_name("design_blender.py")
    command = [_blender(args.blender), "--background", "--factory-startup", "--disable-autoexec",
               *([] if redraw else [str(source_scene)]), "--python-exit-code", "74", "--python", str(worker), "--",
               "--spec", str(request), "--out", str(scene_out)]
    if redraw:
        command.extend(["--model", str(source_scene)])
    run = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if run.returncode:
        raise GeometryError("Blender shot design failed:\n" + "\n".join(run.stdout.splitlines()[-15:]))
    blocking = _json(scene_out / "design.json")
    _require(blocking["frame"] == brief["frame"], "blocking changed the native frame")
    guide = _reference(scene_out / "draft.png")
    scene = _reference(scene_out / "scene.blend")
    receipt = args.out / "scene-design.json"

    composition.update(
        dimensions_mm=dimensions, support=brief.get("support", "floor"),
        camera=blocking["camera"], frame=blocking["frame"], crop=brief.get("crop", [0, 0, *brief["frame"]]),
        anchors=blocking["anchors"], spatial={**blocking["spatial"], "details": details},
    )
    unit["scene_context"] = unit.get("scene_context", "scene") if redraw else "scene"
    unit["scene_actors"] = blocking["actors"]
    data["assets"][guide_id] = {
        "id": guide_id, "version": data["baseline_version"], "role": "scene", **guide,
    }
    unit["references"].append(guide_id)
    _write_json(receipt, {
        "schema": DESIGN_SCHEMA, "sku": data["sku"], "configuration": data["configuration"],
        "baseline_version": data["baseline_version"], "unit": args.unit,
        "brief": _reference(args.brief), "blocking": _reference(scene_out / "design.json"),
        "source_scene": _reference(source_scene), "scene": scene, "guide": {"id": guide_id, **guide},
    })
    data.pop("_directory")
    data.pop("_catalog_reference_hashes", None)
    data = absolute_references(data, original.parent)
    unit = data["units"][args.unit]
    _require(set(blocking["parts"]) == set(composition.get("parts", {})),
             "draft component objects must cover the locked product parts")
    working = args.out / ".working-lock.json"
    lock = args.out / "designed-lock.json"
    _write_json(working, data)
    options = argparse.Namespace(
        lock=working, unit=args.unit, scene=Path(scene["path"]), out=args.out / "projection",
        camera_name=blocking["camera_name"], guide_id=guide_id, dimensions_mm=dimensions,
        product_object=blocking["product_objects"], product_frame=blocking.get("product_frame"),
        product_collection=None, design=receipt, blender=args.blender, source=args.source, catalog_model=model,
        part=[f'{name}={",".join(names)}' for name, names in blocking["parts"].items()],
    )
    prepared = _prepare(options)
    unit["scene_geometry"] = prepared["scene_geometry"]
    _write_json(lock, data)
    working.unlink()
    return {"design": _reference(receipt), "draft": guide, "scene": scene, "product_lock": str(lock),
            "scene_actors": unit["scene_actors"], "targets": prepared["targets"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", required=True, type=Path)
    parser.add_argument("--unit", required=True)
    parser.add_argument("--brief", required=True, type=Path)
    parser.add_argument("--scene", type=Path, help="validated same-SKU .blend for historical versions")
    parser.add_argument("--orbit-camera", type=Path, help="exported angle and lens from the same 360° viewer")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--guide-id", help="override the generated per-unit draft asset ID")
    parser.add_argument("--source", action="append", default=[], help="source CAD file as ID=PATH, repeatable")
    parser.add_argument("--product-library", type=Path)
    parser.add_argument("--blender")
    args = parser.parse_args(argv)
    args.out = args.out.resolve()
    try:
        result = design(args)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.exit(1, f"Shot design failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
