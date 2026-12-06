"""Run with Blender in background mode against an already saved scene."""

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector
from bpy_extras.object_utils import world_to_camera_view


KEY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
GEOMETRY = {"MESH", "CURVE", "SURFACE", "FONT", "META"}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def file_record(path):
    return {"path": path.name, "sha256": sha256(path)}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("plan", "render", "plate"), required=True)
    parser.add_argument("--camera", required=True, help="Exact active-scene camera object name")
    product = parser.add_mutually_exclusive_group(required=True)
    product.add_argument("--product-object", action="append", help="Exact geometry object name, repeatable")
    product.add_argument("--product-collection", help="Exact collection name, including its nested geometry")
    parser.add_argument("--product-frame", help="Optional exact datum object name for physical bounding axes")
    parser.add_argument("--part", action="append", default=[], help="label=object[,object], repeatable")
    parser.add_argument("--point", action="append", default=[], help="spatial point=exact marker object")
    parser.add_argument("--source", action="append", default=[], help="id=path, repeatable")
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument("--samples", type=int, help="Override the saved Cycles sample count for this still")
    return parser.parse_args(sys.argv[sys.argv.index("--") + 1:])


def keyed(values, purpose):
    records = {}
    for value in values:
        key, separator, item = value.partition("=")
        if not separator or not KEY_PATTERN.fullmatch(key) or key in records or not item:
            raise ValueError(f"Invalid or duplicate {purpose} entry {value!r}")
        records[key] = item
    return records


def sources_for(scene, args):
    supplied = keyed(args.source, "source")
    sources = []
    for key, name in supplied.items():
        path = Path(name).expanduser().resolve(strict=True)
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Source {key!r} must be a nonempty local file")
        sources.append({"id": key, "path": str(path), "sha256": sha256(path)})
    declared = scene.get("uta_source_inputs")
    if declared is None:
        return sources, "caller-supplied-unbound" if sources else "unspecified"
    if not isinstance(declared, str):
        raise ValueError("Saved uta_source_inputs must contain a JSON list")
    entries = json.loads(declared)
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError("Saved uta_source_inputs must contain a JSON list of source declarations")
    expected = {entry.get("id"): entry.get("sha256") for entry in entries}
    if len(entries) != len(expected) or expected != {entry["id"]: entry["sha256"] for entry in sources}:
        raise ValueError("Actual source IDs or SHA-256 values differ from the saved scene declaration")
    return sources, "scene-declaration-matched"


def exact(objects, name, purpose):
    obj = objects.get(name)
    if obj is None:
        raise ValueError(f"{purpose} {name!r} is not an exact name in the saved scene")
    return obj


def members(scene, args):
    if args.product_collection:
        collection = exact(bpy.data.collections, args.product_collection, "Collection")
        names = sorted(obj.name for obj in collection.all_objects if obj.type in GEOMETRY)
    else:
        names = args.product_object
    if not names or len(names) != len(set(names)):
        raise ValueError("The product requires a nonempty set of unique geometry objects")
    objects = {name: exact(scene.objects, name, "Product object") for name in names}
    if any(obj.type not in GEOMETRY for obj in objects.values()):
        raise ValueError("Product members must be explicit renderable geometry objects")
    return objects


def part_groups(args, objects, scene):
    roles = {}
    for label, value in keyed(args.part, "part").items():
        labels = value.split(",")
        if label == "product" or len(labels) != len(set(labels)) or "" in labels:
            raise ValueError(f"Part {label!r} needs unique geometry objects and cannot use the reserved product name")
        selected = [exact(scene.objects, name, f"Part {label!r} object") for name in labels]
        if any(obj.type not in GEOMETRY for obj in selected):
            raise ValueError(f"Part {label!r} must select real geometry")
        roles[label] = {obj.name for obj in selected}
    roles["product"] = set(objects)
    return roles


def require_opaque(material):
    if material is None or not material.use_nodes:
        return
    nodes = material.node_tree.nodes
    for node in nodes:
        if node.mute:
            continue
        if node.type in {"BSDF_TRANSPARENT", "BSDF_GLASS", "BSDF_REFRACTION", "HOLDOUT", "VOLUME_PRINCIPLED",
                         "VOLUME_ABSORPTION", "VOLUME_SCATTER", "GROUP"}:
            raise ValueError(f"{material.name!r} uses a shader whose render visibility needs a different mask route")
        if node.type == "BSDF_PRINCIPLED":
            alpha, transmission = node.inputs["Alpha"], node.inputs["Transmission Weight"]
            if alpha.is_linked or alpha.default_value != 1 or transmission.is_linked or transmission.default_value != 0:
                raise ValueError(f"{material.name!r} has alpha or transmission unsupported by the opaque ray mask")


def renderable_geometry(view_layer):
    result = set()

    def visit(layer, ancestor_visible):
        if layer.exclude:
            return
        allowed = ancestor_visible and not layer.collection.hide_render
        if allowed and (layer.holdout or layer.indirect_only):
            raise ValueError(f"Holdout or indirect-only collection {layer.name!r} changes render visibility")
        if allowed:
            result.update(obj.name for obj in layer.collection.objects if not obj.hide_render and obj.visible_camera)
        for child in layer.children:
            visit(child, allowed)

    visit(view_layer.layer_collection, True)
    materials = set()
    for obj in view_layer.objects:
        if obj.name not in result:
            continue
        if obj.instance_type != "NONE" or obj.type in {"VOLUME", "CURVES", "POINTCLOUD", "GREASEPENCIL"}:
            raise ValueError(f"Object {obj.name!r} uses rendering not supported by opaque first-hit measurement")
        if obj.type not in GEOMETRY:
            continue
        if not obj.visible_get(view_layer=view_layer):
            raise ValueError(f"{obj.name!r} is render-visible but absent in the evaluation view layer")
        for modifier in obj.modifiers:
            if modifier.show_render != modifier.show_viewport:
                raise ValueError(f"{obj.name!r} has a modifier with different viewport and render geometry")
            if modifier.show_render and (modifier.type in {"NODES", "PARTICLE_SYSTEM"} or
                    (modifier.type in {"SUBSURF", "MULTIRES"} and modifier.levels != modifier.render_levels)):
                raise ValueError(f"{obj.name!r} has generated or different-resolution render geometry")
        materials.update(slot.material for slot in obj.material_slots)
    for material in materials:
        require_opaque(material)
    return result


def configure(scene, camera, args, view_layer):
    render = scene.render
    if len([layer for layer in scene.view_layers if layer.use]) != 1 or not view_layer.use:
        raise ValueError("The active camera render requires exactly one enabled view layer")
    if view_layer.material_override or render.engine not in {"CYCLES", "BLENDER_EEVEE_NEXT"}:
        raise ValueError("Use an opaque Cycles or EEVEE view layer without a material override")
    if camera.type != "CAMERA" or camera.data.type not in {"PERSP", "ORTHO"}:
        raise ValueError("Select an exact perspective or orthographic camera")
    if render.use_border or render.use_multiview or camera.data.dof.use_dof or render.use_motion_blur:
        raise ValueError("Crop borders, multiview, depth of field and motion blur require another measurement route")
    if scene.sequence_editor and scene.sequence_editor.strips_all and render.use_sequencer:
        raise ValueError("Active sequencer may remap the beauty image")
    if scene.use_nodes and render.use_compositing:
        raise ValueError("Active compositor may remap the beauty image")
    if any(marker.camera for marker in scene.timeline_markers):
        raise ValueError("Camera-switching markers must be evaluated in a dedicated still scene")
    if args.samples is not None:
        if args.samples <= 0 or render.engine != "CYCLES":
            raise ValueError("A sample override requires a positive Cycles sample count")
        scene.cycles.samples = args.samples
    scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
    scene.camera = camera
    bpy.context.view_layer.update()


def dimensions(objects, depgraph, datum, unit_m, *, allow_flat=False):
    # A scaled datum would accidentally redefine the physical metric.
    inverse = datum.matrix_world.to_quaternion().to_matrix().inverted().to_4x4() if datum else Matrix.Identity(4)
    if datum:
        inverse.translation = -(inverse.to_3x3() @ datum.matrix_world.translation)
    low = np.full(3, np.inf)
    high = np.full(3, -np.inf)
    for obj in objects.values():
        evaluated = obj.evaluated_get(depgraph)
        mesh = evaluated.to_mesh()
        if mesh is None:
            raise ValueError(f"Cannot measure evaluated geometry {obj.name!r}")
        try:
            if not len(mesh.vertices):
                raise ValueError(f"Cannot measure empty evaluated geometry {obj.name!r}")
            coordinates = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", coordinates)
            transform = np.asarray(inverse @ evaluated.matrix_world)
            points = np.einsum("ij,kj->ik", coordinates.reshape(-1, 3), transform[:3, :3])
            points += transform[:3, 3]
            low = np.minimum(low, points.min(axis=0))
            high = np.maximum(high, points.max(axis=0))
        finally:
            evaluated.to_mesh_clear()
    result = (high - low) * unit_m * 1000
    if not np.isfinite(result).all() or np.any(result < 0) or (not allow_flat and np.any(result == 0)):
        raise ValueError("The declared geometry does not have finite bounds for the requested dimensions")
    return result.round(6).tolist()


def camera_pose(camera, frame, unit_m):
    millimeters = unit_m * 1000
    rotation = camera.matrix_world.to_quaternion()
    forward = (rotation @ Vector((0, 0, -1))).normalized()
    data = camera.data
    is_perspective = data.type == "PERSP"
    bounds_x = [point.x for point in frame]
    left, right = min(bounds_x), max(bounds_x)
    result = {
        "projection": "perspective" if is_perspective else "orthographic",
        "world_position_mm": [round(value * millimeters, 6) for value in camera.matrix_world.translation],
        "world_forward": [round(value, 9) for value in forward],
        "lens_shift": [round(value, 9) for value in (data.shift_x, data.shift_y)],
    }
    if is_perspective:
        depth = -frame[0].z
        result["horizontal_fov_degrees"] = round(math.degrees(math.atan2(right, depth) - math.atan2(left, depth)), 6)
    else:
        result["horizontal_span_mm"] = round((right - left) * millimeters, 6)
    return result


def first_hit(scene, depsgraph, origin, direction, max_distance, renderable):
    while max_distance > 0:
        hit, location, _, _, obj, _ = scene.ray_cast(depsgraph, origin, direction, distance=max_distance)
        if not hit:
            return None
        if obj.name in renderable:
            return obj.name
        advance = (location - origin).length + 1e-5
        max_distance -= advance
        origin += direction * advance
    return None


def measure(scene, camera, frame, depgraph, width, height, groups, renderable):
    min_x, max_x = min(point.x for point in frame), max(point.x for point in frame)
    min_y, max_y = min(point.y for point in frame), max(point.y for point in frame)
    local_z = sum(point.z for point in frame) / len(frame)
    location = camera.matrix_world.translation
    rotation = camera.matrix_world.to_quaternion()
    near, far = camera.data.clip_start, camera.data.clip_end
    perspective = camera.data.type == "PERSP"
    straight = rotation @ Vector((0, 0, -1))
    x_values = [min_x + (x + .5) * (max_x - min_x) / width for x in range(width)]
    y_values = [max_y - (y + .5) * (max_y - min_y) / height for y in range(height)]
    masks = {group: bytearray(width * height) for group in groups}
    by_object = {}
    for group, names in groups.items():
        for name in names:
            by_object.setdefault(name, []).append(masks[group])
    for y, local_y in enumerate(y_values):
        for x, local_x in enumerate(x_values):
            if perspective:
                camera_ray = Vector((local_x, local_y, local_z)).normalized()
                direction = rotation @ camera_ray
                plane_scale = -1 / camera_ray.z
                origin = location + direction * (near * plane_scale)
                distance = (far - near) * plane_scale
            else:
                direction = straight
                origin = location + rotation @ Vector((local_x, local_y, -near))
                distance = far - near
            selected = first_hit(scene, depgraph, origin, direction, distance, renderable)
            for mask in by_object.get(selected, ()):
                mask[y * width + x] = 255
    return masks


def write_masks(out, masks, width, height):
    header = f"P5\n{width} {height}\n255\n".encode("ascii")
    records = {}
    for group, pixels in masks.items():
        path = out / f"{group}.pgm"
        with path.open("wb") as stream:
            stream.write(header)
            stream.write(pixels)
        records[group] = file_record(path)
    return records


def render_still(scene, out, width, height, name="beauty.png"):
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(out / name)
    bpy.ops.render.render(write_still=True, scene=scene.name)
    path = out / name
    with path.open("rb") as stream:
        header = stream.read(24)
    if (header[:8] != b"\x89PNG\r\n\x1a\n" or
            int.from_bytes(header[16:20], "big") != width or int.from_bytes(header[20:24], "big") != height):
        raise ValueError("Blender output dimensions differ from the measured frame")
    return file_record(path)


def render_product_plate(scene, out, width, height, product_objects):
    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    for obj in scene.objects:
        if obj.name in product_objects or obj.type in {"LIGHT", "CAMERA", "EMPTY"}:
            continue
        if scene.render.engine == "CYCLES":
            # Preserve reflections, bounce and shadows from the same staged lighting.
            obj.visible_camera = False
        else:
            obj.hide_render = True
    return render_still(scene, out, width, height)


def render_contact_shadow(scene, out, width, height, product_objects):
    floor_name = scene.get("uta_product_shadow_floor")
    if not floor_name:
        return None
    if scene.render.engine != "CYCLES":
        raise ValueError("The same-camera contact shadow requires Cycles")
    floor = exact(scene.objects, floor_name, "Contact shadow floor")
    if floor.type != "MESH" or floor.hide_render or floor.name in product_objects:
        raise ValueError("The contact shadow floor must be a separate visible mesh")
    for obj in scene.objects:
        if obj.type in {"LIGHT", "CAMERA", "EMPTY"}:
            continue
        if obj.name != floor.name and obj.name not in product_objects:
            obj.hide_render = True
        obj.visible_camera = False
    floor.visible_camera = True
    floor.is_shadow_catcher = True
    return render_still(scene, out, width, height, "contact-shadow.png")


def main():
    args = arguments()
    source_scene = Path(bpy.data.filepath)
    if not source_scene.is_file():
        raise ValueError("Load a saved .blend file before running this worker")
    original_digest = sha256(source_scene)
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    camera = exact(scene.objects, args.camera, "Camera")
    product_objects = members(scene, args)
    groups = part_groups(args, product_objects, scene)
    inputs, source_binding = sources_for(scene, args)
    datum = exact(scene.objects, args.product_frame, "Product datum") if args.product_frame else None
    configure(scene, camera, args, view_layer)
    renderable = renderable_geometry(view_layer)
    depgraph = bpy.context.evaluated_depsgraph_get()
    percent = scene.render.resolution_percentage
    width = scene.render.resolution_x * percent // 100
    height = scene.render.resolution_y * percent // 100
    if not width or not height:
        raise ValueError("The saved render resolution is empty")
    unit_m = scene.unit_settings.scale_length
    if datum:
        datum = datum.evaluated_get(depgraph)
    size = dimensions(product_objects, depgraph, datum, unit_m)
    part_sizes = {
        group: dimensions({name: scene.objects[name] for name in names}, depgraph, datum, unit_m, allow_flat=True)
        for group, names in groups.items() if group != "product"
    }
    measured_camera = camera.evaluated_get(depgraph)
    frustum = measured_camera.data.view_frame(scene=scene)
    scene_points = {}
    for key, name in keyed(args.point, "spatial point").items():
        marker = exact(scene.objects, name, "Spatial marker")
        if marker.type != "EMPTY":
            raise ValueError(f"{name!r}: use an Empty to mark the exact scene landmark")
        world = marker.evaluated_get(depgraph).matrix_world.translation
        pixel = world_to_camera_view(scene, measured_camera, world)
        scene_points[key] = {
            "object": name,
            "world_mm": [round(v * unit_m * 1000, 6) for v in world],
            "pixel": [round(pixel.x * width, 4), round((1 - pixel.y) * height, 4)] if pixel.z > 0 else None,
        }

    out = args.out.expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise ValueError(f"Output directory already exists: {out}")
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        masks = measure(scene, measured_camera, frustum, depgraph, width, height, groups, renderable)
        if not any(masks["product"]):
            raise ValueError("No member of the declared product is visible to the selected camera")
        artifact = None
        shadow = None
        if args.phase == "render":
            artifact = render_still(scene, staging, width, height)
        elif args.phase == "plate":
            artifact = render_product_plate(scene, staging, width, height, product_objects)
            shadow = render_contact_shadow(scene, staging, width, height, product_objects)
        evidence = {
            "schema": "uta-blender-scene/v1",
            "phase": args.phase,
            "scene_sha256": original_digest,
            "camera": camera.name,
            "camera_pose": camera_pose(measured_camera, frustum, unit_m),
            "frame": [width, height],
            "product_dimensions_mm": size,
            "part_dimensions_mm": part_sizes,
            "masks": write_masks(staging, masks, width, height),
            "artifact": artifact,
            "product_objects": sorted(product_objects),
            "parts": {group: sorted(names) for group, names in groups.items() if group != "product"},
            "sources": inputs,
            "source_binding": source_binding,
            "measurement": "opaque first hit at native camera pixel center",
            "product_dimensions_basis": datum.name if datum else "scene_world_axes",
            "blender_version": bpy.app.version_string,
        }
        if shadow is not None:
            evidence["shadow"] = shadow
        if scene_points:
            evidence["scene_points"] = scene_points
        (staging / "render-evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
        if sha256(source_scene) != original_digest:
            raise ValueError("The saved input scene changed while this job was running")
        if any(sha256(Path(source["path"])) != source["sha256"] for source in inputs):
            raise ValueError("A declared source changed while this job was running")
        staging.rename(out)
    except BaseException:
        shutil.rmtree(staging)
        raise


if __name__ == "__main__":
    main()
