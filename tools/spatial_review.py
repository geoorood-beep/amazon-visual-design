"""Numeric scene geometry and exact feature review for projected product imagery."""

import math
import re

KINDS = {"product", "ground", "human", "pet"}
KEY = re.compile(r"[a-zA-Z0-9_.-]{1,64}")
SPATIAL_RULES = {"video": (1, 34), "style": (3, 70)}
FRACTION = .06


class SpatialError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise SpatialError(reason)


def enabled(data):
    floor = SPATIAL_RULES.get(data.get("workflow"))
    version = str(data.get("rules_version", "")).split(".")
    return floor is not None and len(version) == 2 and all(v.isdecimal() for v in version) and tuple(map(int, version)) >= floor


def vector(value, length):
    return isinstance(value, list) and len(value) == length and all(
        type(v) in (int, float) and math.isfinite(v) for v in value)


def valid_key(value):
    return isinstance(value, str) and KEY.fullmatch(value)


def definition(data, unit_id, required):
    unit = data["units"][unit_id]
    composition = unit.get("composition") or {}
    spec = composition.get("spatial")
    if spec is None and not required:
        return None
    require(isinstance(spec, dict), f"{unit_id}: require a measured spatial scene definition")
    require(set(spec) == {"points", "spans", "contacts", "details"}, f"{unit_id}: spatial needs points, spans, contacts and details")
    points = spec["points"]
    require(isinstance(points, dict) and points, f"{unit_id}: missing spatial points")
    for key, item in points.items():
        require(valid_key(key) and isinstance(item, dict) and set(item) == {"object", "kind", "visible"}
                and isinstance(item["object"], str) and item["object"].strip()
                and isinstance(item["kind"], str) and item["kind"] in KINDS and type(item["visible"]) is bool,
                f"{unit_id}: invalid scene point {key}")
    require(len({p["object"] for p in points.values()}) == len(points), f"{unit_id}: scene points need distinct Blender markers")
    for kind in ("product", "ground"):
        require(sum(p["kind"] == kind and p["visible"] for p in points.values()) >= 3,
                f"{unit_id}: need three visible {kind} points to validate perspective")
    known_actors = data.get("_style_scene_actors", {}).get(unit_id, ())
    actor_roles = unit.get("scene_actors", [])
    require(isinstance(actor_roles, list) and all(isinstance(a, str) and a in {"human", "pet"} for a in actor_roles),
            f"{unit_id}: scene_actors must declare human and/or pet")
    active = set(actor_roles) | set(known_actors) | {p["kind"] for p in points.values() if p["kind"] in {"human","pet"}}
    spans, contacts = spec["spans"], spec["contacts"]
    require(isinstance(spans, dict) and spans, f"{unit_id}: missing physical metric spans")
    measured_kinds = set()
    for key, row in spans.items():
        require(valid_key(key) and isinstance(row, dict) and set(row) == {"ends", "mm"},
                f"{unit_id}: invalid physical span {key}")
        ends, mm = row["ends"], row["mm"]
        require(isinstance(ends, list) and len(ends) == 2 and all(valid_key(e) and e in points for e in ends)
                and ends[0] != ends[1] and type(mm) in (int,float) and math.isfinite(mm) and mm > 0
                and all(points[e]["visible"] for e in ends) and points[ends[0]]["kind"] == points[ends[1]]["kind"],
                f"{unit_id}/{key}: specify two visible same-kind points and a physical length")
        measured_kinds.add(points[ends[0]]["kind"])
    require(({"product", "ground"} | active) <= measured_kinds,
            f"{unit_id}: measure product, ground and each visible actor kind")
    require(isinstance(contacts, list) and contacts, f"{unit_id}: missing floor/contact pairs")
    grounded = set()
    for pair in contacts:
        require(isinstance(pair, list) and len(pair) == 2 and all(valid_key(p) and p in points for p in pair)
                and points[pair[0]]["kind"] != "ground" and points[pair[1]]["kind"] == "ground"
                and all(points[p]["visible"] for p in pair),
                f"{unit_id}: each contact pairs a visible subject point with its visible ground point")
        grounded.add(points[pair[0]]["kind"])
    require(({"product"} | active) <= grounded, f"{unit_id}: show contact for product and each visible actor kind")
    details = spec["details"]
    require(isinstance(details, dict), f"{unit_id}: details must be an object")
    for key, row in details.items():
        require(valid_key(key) and isinstance(row, dict) and {"part", "asset_id", "visible"} <= set(row)
                and set(row) <= {"part", "asset_id", "visible", "text", "appearance"}
                and valid_key(row["part"]) and isinstance(row["asset_id"], str)
                and row["asset_id"] in unit.get("references", ()) and type(row["visible"]) is bool,
                f"{unit_id}/{key}: detail requires its product mask, visibility and locked reference")
        require(data["assets"][row["asset_id"]].get("role") in {"geometry","detail","state"},
                f"{unit_id}/{key}: detail reference must show this product")
        require(any(isinstance(row.get(field), str) and row[field].strip() for field in ("text", "appearance"))
                and all(isinstance(row[field], str) and row[field].strip() for field in ("text","appearance") if field in row),
                f"{unit_id}/{key}: require approved text or feature identity")
    for name, check in unit.get("checks", {}).items():
        applicable = {ref for ref in check["assets"] if data["assets"][ref]["role"] in {"detail", "state"}}
        if applicable and check["required_visible"]:
            require(name in details and details[name]["asset_id"] in applicable and details[name]["visible"],
                    f"{unit_id}/{name}: required product detail must be located in the projected scene")
    return spec


def _pixel(value, frame):
    return vector(value, 2) and all(0 <= n < span for n, span in zip(value, frame))


def _area(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def check_projection(spec, measurements, frame, targets):
    require(isinstance(measurements, dict) and set(measurements) == set(spec["points"]), "Blender did not measure the locked scene points")
    result = {}
    for key, item in measurements.items():
        chosen = spec["points"][key]
        require(isinstance(item, dict) and item.get("object") == chosen["object"] and vector(item.get("world_mm"),3),
                f"{key}: Blender measurement is not from its locked marker")
        px = item.get("pixel")
        require(not chosen["visible"] or _pixel(px, frame), f"{key}: intended visible point is off-camera")
        result[key] = item
    for kind in ("product","ground"):
        pixels = [result[name]["pixel"] for name, point in spec["points"].items() if point["kind"] == kind and point["visible"]]
        require(any(abs(_area(a,b,c)) >= 1 for i,a in enumerate(pixels)
                    for j,b in enumerate(pixels[i+1:], i+1) for c in pixels[j+1:]),
                f"{kind}: projected perspective points are collinear")
    for name, item in spec["spans"].items():
        a,b = (result[p] for p in item["ends"])
        require(abs(math.dist(a["world_mm"],b["world_mm"])/item["mm"]-1)<=FRACTION,
                f"{name}: Blender marker span differs from declared physical size")
        require(math.dist(a["pixel"],b["pixel"]) >= 2, f"{name}: physical span is not measurable at this camera")
    for first,second in spec["contacts"]:
        require(math.dist(result[first]["world_mm"],result[second]["world_mm"]) <= 2,
                f"{first}: Blender contact is separated from {second}")
    for name, detail in spec["details"].items():
        require(detail["part"] in targets and (targets[detail["part"]] is not None) == detail["visible"],
                f"{name}: detail visibility differs from its Blender part mask")
    return result


def _rect(value, frame):
    return (isinstance(value,list) and len(value)==4 and all(type(n) is int for n in value)
            and 0 <= value[0] < value[2] <= frame[0] and 0 <= value[1] < value[3] <= frame[1])


def check_observation(spec, expected, review, frame, measured):
    require(isinstance(review,dict) and set(review) == {"points","details"}, "require independent spatial and detail observations on the final image")
    points = review["points"]
    require(isinstance(points,dict) and set(points) == set(spec["points"]), "observed scene points differ from the plan")
    product = measured["product"]
    size = min(product[2]-product[0],product[3]-product[1])
    tol = max(2, FRACTION * size)
    max_drift = 0
    for name, item in spec["points"].items():
        px = points[name]
        if not item["visible"]:
            require(px is None, f"{name}: unexpected visibility")
            continue
        require(_pixel(px, frame), f"{name}: point missing from the generated image")
        drift = math.dist(px, expected[name]["pixel"])
        require(drift <= tol, f"{name}: spatial point moved {drift:.1f}px (limit {tol:.1f}px)")
        max_drift = max(max_drift, drift)
    spans = {}
    for name, item in spec["spans"].items():
        a, b = item["ends"]
        planned = math.dist(expected[a]["pixel"],expected[b]["pixel"])
        actual = math.dist(points[a],points[b])
        require(abs(actual-planned) <= max(2,planned*FRACTION), f"{name}: generated span differs from the projected physical scale")
        spans[name] = {"physical_mm": item["mm"], "expected_px": round(planned, 3),
                       "observed_px": round(actual, 3), "deviation_pct": round((actual / planned - 1) * 100, 3)}
    for subject, floor in spec["contacts"]:
        require(math.dist(points[subject], points[floor]) <= max(2, tol/3), f"{subject}: generated contact separates from {floor}")
    details = review["details"]
    require(isinstance(details,dict) and set(details)==set(spec["details"]), "missing or unexpected final detail observations")
    for name, expected_detail in spec["details"].items():
        actual = details[name]
        if not expected_detail["visible"]:
            require(actual is None, f"{name}: an occluded detail appeared")
            continue
        require(isinstance(actual,dict) and _rect(actual.get("crop"), frame), f"{name}: need final-image crop coordinates")
        for key in ("text","appearance"):
            if key in expected_detail:
                require(actual.get(key)==expected_detail[key], f"{name}: {key} differs from the approved reference")
        x,y,X,Y = actual["crop"]
        bounds = measured.get(expected_detail["part"])
        require(bounds is not None, f"{name}: visible feature is missing from the reviewed part masks")
        a,b,A,B = bounds
        require(a <= x < X <= A and b <= y < Y <= B, f"{name}: crop is outside the measured product part")
    return {"max_landmark_error_px": round(max_drift, 3), "max_allowed_px": round(tol, 3), "spans": spans}
