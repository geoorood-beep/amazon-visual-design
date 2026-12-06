"""Build a same-scale storyboard draft from a saved same-SKU Blender source."""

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
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from controlled_blender import camera_pose
from design_layout import actor_landmarks, actor_point, solve_layout
from spatial_review import check_projection


SPEC_SCHEMA = "uta-shot-design/v1"
AXES = ("width", "depth", "height")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def selected_product(scene, spec):
    names = spec.get("product_objects")
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
        raise ValueError("product_objects requires the exact names of the product meshes")
    if len(names) != len(set(names)):
        raise ValueError("product_objects cannot contain duplicate meshes")
    objects = [scene.objects.get(name) for name in names]
    if any(obj is None or obj.type != "MESH" or obj.hide_render for obj in objects):
        raise ValueError("each product object must be an existing renderable mesh in the source scene")
    parts = spec.get("parts", {})
    if not isinstance(parts, dict):
        raise ValueError("parts must map landmark names to product meshes")
    for key, subset in parts.items():
        if (not KEY.fullmatch(key) or key == "product" or not isinstance(subset, list) or not subset
                or not all(isinstance(name, str) and name in names for name in subset)
                or len(subset) != len(set(subset))):
            raise ValueError(f"{key}: select a nonempty subset of the approved product meshes")
    return sorted(names), objects, {key: sorted(names) for key, names in parts.items()}


def bounds(objects):
    graph = bpy.context.evaluated_depsgraph_get()
    result = {}
    for obj in objects:
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.to_mesh()
        try:
            if not mesh.vertices:
                raise ValueError(f"{obj.name}: empty product mesh")
            coordinates = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", coordinates)
            world = np.array(evaluated.matrix_world, dtype=np.float64)
            vertices = coordinates.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
            result[obj.name] = np.stack((vertices.min(axis=0), vertices.max(axis=0)))
        finally:
            evaluated.to_mesh_clear()
    return result


def inputs_for_draft(spec):
    provided = spec.get("source_inputs", [])
    if not isinstance(provided, list):
        raise ValueError("source_inputs must list file IDs and SHA-256 values")
    existing = {}
    for source in provided:
        if (not isinstance(source, dict) or not isinstance(source.get("id"), str)
                or not KEY.fullmatch(source["id"]) or source["id"] in existing
                or not isinstance(source.get("sha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", source["sha256"])):
            raise ValueError("each source input must have a unique ID and a lowercase SHA-256 value")
        existing[source["id"]] = source["sha256"]
    guide_id = spec.get("guide_id", "storyboard-draft")
    if not isinstance(guide_id, str) or not KEY.fullmatch(guide_id) or guide_id in existing:
        raise ValueError("guide_id must be new and distinct from the source input IDs")
    return existing, guide_id


def material(name, color):
    asset = bpy.data.materials.new(name)
    asset.diffuse_color = (*color, 1)
    asset.use_nodes = True
    shader = asset.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = asset.diffuse_color
    shader.inputs["Roughness"].default_value = 0.83
    return asset


def proxy_layout(kind, pose):
    if pose == "seated":
        return (
            ((0, .14, .90), (.20, .20, .10)), ((0, .15, .66), (.28, .26, .20)),
            ((0, .17, .43), (.29, .26, .11)),
            ((-.34, .01, .55), (.11, .31, .10)), ((.34, .01, .55), (.11, .31, .10)),
            ((-.18, -.07, .40), (.14, .27, .10)), ((.18, -.07, .40), (.14, .27, .10)),
            ((-.18, -.30, .20), (.12, .11, .20)), ((.18, -.30, .20), (.12, .11, .20)),
            ((-.18, -.39, .041), (.14, .11, .041)), ((.18, -.39, .041), (.14, .11, .041)),
        )
    # Centers and radii are fractions of each declared width, depth and height.
    if kind == "human":
        return (
            ((-.16, -.12, .90), (.19, .37, .10)), ((0, 0, .66), (.28, .37, .19)),
            ((0, 0, .49), (.26, .34, .11)),
            ((-.39, -.05, .60), (.11, .22, .17)), ((.39, -.05, .60), (.11, .22, .17)),
            ((-.16, 0, .26), (.14, .22, .25)), ((.16, 0, .26), (.14, .22, .25)),
            ((-.16, -.12, .041), (.14, .38, .041)), ((.16, -.12, .041), (.14, .38, .041)),
        )
    if kind == "pet":
        return (
            ((0, .03, .52), (.50, .36, .23)), ((-.12, -.31, .80), (.32, .19, .20)),
            ((-.12, -.39, .72), (.21, .11, .10)), ((0, .42, .61), (.12, .08, .12)),
            ((-.12, -.31, .24), (.13, .09, .24)), ((.22, -.31, .24), (.13, .09, .24)),
            ((-.12, .25, .23), (.13, .09, .23)), ((.22, .25, .23), (.13, .09, .23)),
        )
    raise ValueError(f"unsupported storyboard subject type: {kind}")


def actor_model(name, design, place, mm_per_unit):
    kind = design["kind"]
    width, depth, height = (design["dimensions_mm"][axis] for axis in AXES)
    angle = math.radians(design.get("heading_deg", 0))

    tint = (0.19, 0.44, 0.62) if kind == "human" else (0.66, 0.37, 0.17)
    surface = material(f"UTA proxy {name}", tint)
    for index, (center, radii) in enumerate(proxy_layout(kind, design["pose"]), 1):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=1, location=place(actor_point(design, center)))
        body = bpy.context.object
        body.name = f"UTA {name} Proxy {index}"
        body.rotation_euler.z = angle
        body.scale = tuple(value * size / mm_per_unit for value, size in zip(radii, (width, depth, height)))
        body.data.materials.append(surface)
        for polygon in body.data.polygons:
            polygon.use_smooth = True
    return actor_landmarks(design)


def create_camera(scene, layout, place, mm_per_unit):
    view = layout["camera"]
    camera = bpy.data.objects.new("UTA Shot Camera", bpy.data.cameras.new("UTA Shot Lens"))
    scene.collection.objects.link(camera)
    matrix = Matrix(view["matrix_world"])
    matrix.translation = place(matrix.translation)
    camera.matrix_world = matrix
    lens = camera.data
    lens.sensor_fit = "HORIZONTAL"
    lens.clip_start = max(.001, view.get("near_clip_mm", 10) / mm_per_unit)
    lens.clip_end = max(100000, view["far_clip_mm"]) / mm_per_unit
    if view["projection"] == "perspective":
        lens.type = "PERSP"
        lens.angle_x = math.radians(view["horizontal_fov_deg"])
    else:
        lens.type = "ORTHO"
        lens.ortho_scale = view["horizontal_span_mm"] / mm_per_unit
    scene.camera = camera
    return camera


def lighting(scene, place, look):
    scene.world = bpy.data.worlds.new("UTA Neutral Draft Environment")
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.63, 0.66, 0.7, 1)
    background.inputs["Strength"].default_value = .55
    light = bpy.data.lights.new("UTA Draft Key", type="AREA")
    light.energy = 430
    light.shape = "DISK"
    light.size = (place((2200, 0, 0)) - place((0, 0, 0))).length
    key = bpy.data.objects.new("UTA Draft Key", light)
    scene.collection.objects.link(key)
    key.location = place((-1200, -1600, 2600))
    key.rotation_euler = (place((0, 0, 300)) - key.location).to_track_quat("-Z", "Y").to_euler()
    if look == "warm_window":
        key.location = place((-2100, -820, 1880))
        key.rotation_euler = (place((0, 0, 180)) - key.location).to_track_quat("-Z", "Y").to_euler()
        light.shape = "RECTANGLE"
        light.size = (place((1100, 0, 0)) - place((0, 0, 0))).length
        light.size_y = (place((1500, 0, 0)) - place((0, 0, 0))).length
        light.energy = 385
        light.color = (1, .90, .77)
        background.inputs["Strength"].default_value = .29


def design_scene(source, spec, staging):
    names, objects, parts = selected_product(source, spec)
    source_inputs, guide_id = inputs_for_draft(spec)
    measured = bounds(objects)
    low = np.min([extent[0] for extent in measured.values()], axis=0)
    high = np.max([extent[1] for extent in measured.values()], axis=0)
    mm_per_unit = source.unit_settings.scale_length * 1000
    if not math.isfinite(mm_per_unit) or mm_per_unit <= 0:
        raise ValueError("source scene needs a positive physical unit scale")
    origin = Vector(((low[0]+high[0])/2, (low[1]+high[1])/2, low[2]))

    def place(point):
        return origin + Vector(point) / mm_per_unit

    layout = solve_layout(spec)
    layout_product = layout["objects"]["product"]
    if layout_product["heading_deg"] != 0:
        raise ValueError("use the saved product orientation and move the camera around it")
    product_size = [layout_product["dimensions_mm"][name] for name in AXES]
    actual_size = (high - low) * mm_per_unit
    if any(abs(actual - locked) > max(1, locked * .02) for actual, locked in zip(actual_size, product_size)):
        raise ValueError(f"saved product measures {actual_size.round(3).tolist()} mm, different from approved {product_size} mm")

    scene = bpy.data.scenes.new("UTA Storyboard Draft")
    bpy.context.window.scene = scene
    scene.unit_settings.system = source.unit_settings.system
    scene.unit_settings.scale_length = source.unit_settings.scale_length
    scene.frame_set(source.frame_current, subframe=source.frame_subframe)
    scene.render.resolution_x, scene.render.resolution_y = layout["frame"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 6
    scene.cycles.use_denoising = True
    product = bpy.data.collections.new("UTA Approved Product")
    scene.collection.children.link(product)
    for obj in objects:
        product.objects.link(obj)
    bpy.context.view_layer.update()
    for name, extent in bounds(objects).items():
        if not np.allclose(extent, measured[name], rtol=0, atol=.1/mm_per_unit):
            raise ValueError(f"{name}: product geometry changed in the isolated storyboard scene")

    camera = create_camera(scene, layout, place, mm_per_unit)
    look = spec.get("lighting", "neutral")
    if look not in ("neutral", "warm_window"):
        raise ValueError("lighting must be neutral or warm_window")
    lighting(scene, place, look)
    bpy.ops.mesh.primitive_plane_add(size=50000/mm_per_unit, location=place((0, 0, -.01)))
    bpy.context.object.name = "UTA Draft Floor"
    floor = bpy.context.object
    floor_color = (0.31, 0.19, 0.095) if look == "warm_window" else (0.34, 0.34, 0.32)
    floor.data.materials.append(material("UTA Draft Floor", floor_color))
    contact_shadow = spec.get("contact_shadow", False)
    if type(contact_shadow) is not bool:
        raise ValueError("contact_shadow must be true or false")
    if contact_shadow:
        scene["uta_product_shadow_floor"] = floor.name

    points, spans, contacts, anchors, actor_kinds = {}, {}, [], [], set()
    measurements = {}
    frame = layout["frame"]
    overhead = spec["camera"].get("elevation_deg", 20) >= 65

    def mark(key, kind, point, visible=True):
        if not KEY.fullmatch(key):
            raise ValueError(f"{key}: choose short alphanumeric landmark and subject IDs")
        obj = bpy.data.objects.new(f"UTA Landmark {key}", None)
        scene.collection.objects.link(obj)
        obj.location = place(point)
        points[key] = {"kind": kind, "object": obj.name, "visible": visible}
        pixel = world_to_camera_view(scene, camera, obj.location)
        measurements[key] = {"object": obj.name, "world_mm": [value * mm_per_unit for value in obj.location],
                             "pixel": [pixel.x * frame[0], (1 - pixel.y) * frame[1]] if pixel.z > 0 else None}

    def ground_contact(subject, location):
        floor_key = f"ground.{subject}"
        mark(floor_key, "ground", location)
        contacts.append([subject, floor_key])

    w, d, h = actual_size
    camera_xy = layout["camera"]["location_mm"][:2]
    if overhead:
        edge_a, edge_b, top, base = (-w/2, 0, h), (w/2, 0, h), (0, d/2, h), (0, -d/2, 0)
        product_span = float(w)
    elif abs(camera_xy[0]) <= abs(camera_xy[1]):
        side = math.copysign(d/2, camera_xy[1])
        edge_a, edge_b, top, base = (-w/2, side, h/2), (w/2, side, h/2), (0, side, h), (0, side, 0)
        product_span = float(w)
    else:
        side = math.copysign(w/2, camera_xy[0])
        edge_a, edge_b, top, base = (side, -d/2, h/2), (side, d/2, h/2), (side, 0, h), (side, 0, 0)
        product_span = float(d)
    for key, coordinate in (("edge_a", edge_a), ("edge_b", edge_b), ("top", top), ("base", base)):
        mark(f"product.{key}", "product", coordinate)
    spans["product_side"] = {"ends": ["product.edge_a", "product.edge_b"], "mm": product_span}
    if not overhead:
        spans["product_height"] = {"ends": ["product.base", "product.top"], "mm": float(h)}
    ground_contact("product.base", base)
    if overhead or abs(camera_xy[0]) <= abs(camera_xy[1]):
        ground = {"left": (-w/2, 0, 0), "right": (w/2, 0, 0), "back": (0, d/2, 0)}
    else:
        ground = {"left": (0, -d/2, 0), "right": (0, d/2, 0), "back": (-w/2, 0, 0)}
    for key, coordinate in ground.items():
        mark(f"ground.{key}", "ground", coordinate)
    spans["ground_reference"] = {"ends": ["ground.left", "ground.right"], "mm": product_span}
    anchors.append({"name": "floor", "source": "measured reference region on the draft floor",
                    "position_mm": [round(coord * mm_per_unit, 6) for coord in origin],
                    "dimensions_mm": [float(w), float(d), 1]})

    for name, item in layout["objects"].items():
        if name == "product":
            continue
        kind = item["kind"]
        actor_kinds.add(kind)
        marks = actor_model(name, item, place, mm_per_unit)
        foot, top, joint = marks["base"], marks["top"], marks["joint"]
        base_key = f"{name}.base"
        mark(base_key, kind, foot)
        ground_contact(base_key, foot)
        if overhead:
            left_key, right_key = f"{name}.left", f"{name}.right"
            mark(left_key, kind, marks["left"])
            mark(right_key, kind, marks["right"])
            spans[f"{name}_width"] = {"ends": [left_key, right_key], "mm": item["dimensions_mm"]["width"]}
        else:
            top_key = f"{name}.top"
            mark(top_key, kind, top, item["top_visible"])
            if item["top_visible"]:
                spans[f"{name}_height"] = {"ends": [base_key, top_key], "mm": math.dist(foot, top)}
            joint_name = "knee" if kind == "human" else "shoulder"
            joint_key = f"{name}.{joint_name}"
            mark(joint_key, kind, joint)
            spans[f"{name}_{joint_name}_height"] = {"ends": [base_key, joint_key], "mm": math.dist(foot, joint)}
        anchors.append({"name": name, "source": f"planned {kind} {item['pose']} proxy",
                        "position_mm": [round(coord * mm_per_unit, 6) for coord in place(item["position_mm"])],
                        "dimensions_mm": [item["dimensions_mm"][axis] for axis in AXES]})

    spatial = {"points": points, "spans": spans, "contacts": contacts}
    check_projection({**spatial, "details": {}}, measurements, frame, {})
    bpy.context.view_layer.update()
    draft = staging / "draft.png"
    scene.render.filepath = str(draft)
    bpy.ops.render.render(write_still=True, scene=scene.name)
    if not draft.is_file():
        raise ValueError("Blender did not write the storyboard draft PNG")
    source_inputs[guide_id] = hashlib.sha256(draft.read_bytes()).hexdigest()
    scene["uta_source_inputs"] = json.dumps([{"id": key, "sha256": digest} for key, digest in source_inputs.items()])
    scene.render.filepath = "//draft.png"
    saved = staging / "scene.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), check_existing=False)
    evidence = {"schema": "uta-shot-design-result/v1", "camera": camera_pose(camera, camera.data.view_frame(scene=scene), mm_per_unit/1000),
                "camera_name": camera.name, "frame": layout["frame"], "product_objects": names, "parts": parts,
                "spatial": spatial, "actors": sorted(actor_kinds),
                "anchors": anchors, "layout": layout, "scene_name": scene.name}
    (staging / "design.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if not bpy.data.filepath or not Path(bpy.data.filepath).is_file():
        raise ValueError("load the saved same-SKU product .blend before designing the shot")
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or spec.get("schema") != SPEC_SCHEMA:
        raise ValueError(f"unsupported storyboard specification, expected {SPEC_SCHEMA}")
    out = args.out.resolve()
    if out.exists():
        raise ValueError("choose a new storyboard output directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        design_scene(bpy.context.scene, spec, staging)
        staging.rename(out)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


if __name__ == "__main__":
    main()
