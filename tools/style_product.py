"""Bind Style product cards and tasks to the exact shared product SKU."""
import re
from pathlib import Path

from product_library import SKU_PATTERN, load_product_library, resolve_product_source

PRODUCT_KEY = "pw002_s"
SKU = "PW002-S"
REFERENCE = re.compile(r"product-library:([A-Za-z0-9][A-Za-z0-9_-]*)/([A-Za-z0-9_-]+)")
SKU_FIELD = re.compile(r"^SKU\s*[:：][ \t]*(\S+)[ \t]*$", re.I | re.M)


def reference_parts(reference):
    if not reference.startswith("product-library:"):
        return None
    match = REFERENCE.fullmatch(reference)
    if not match:
        raise ValueError(f"Use product-library:<exact SKU>/<asset ID>, got {reference!r}")
    return match.groups()


def exact_sku(root, product, sku=None, references=()):
    """Read explicit identities. A Style product key alone is usually an internal alias."""
    candidates = [sku] if sku is not None else []
    if product == PRODUCT_KEY:
        candidates.append(SKU)
    if re.fullmatch(r"[a-z0-9_]+", product):
        card = Path(root) / "products" / product / "PRODUCT.md"
        if card.is_file():
            candidates.extend(SKU_FIELD.findall(card.read_text(encoding="utf-8-sig")))
    for reference in references:
        parts = reference_parts(reference)
        if parts:
            candidates.append(parts[0])
    if not candidates:
        return None
    if not all(isinstance(value, str) and SKU_PATTERN.fullmatch(value) for value in candidates):
        raise ValueError("Style task requires an exact product SKU")
    if len(set(candidates)) != 1:
        raise ValueError(f"Product card, task SKU and library reference disagree: {', '.join(dict.fromkeys(candidates))}")
    return candidates[0]


def camera_fields(asset):
    """Translate the library's exact angle descriptors into Style task fields."""
    view, camera = asset.get("view"), asset.get("camera")
    if view == "top":
        view = "front"
    camera = {"top_down_180": "top_down", "low_wide": "low_angle"}.get(camera, camera)
    return view, camera, asset.get("state")


def resolve_reference(reference, library=None):
    """Resolve an active SKU asset by ID, enforcing the shared index's fingerprint."""
    parts = reference_parts(reference)
    if not parts:
        raise ValueError(f"Use product-library:<exact SKU>/<asset ID>, got {reference!r}")
    sku, asset_id = parts
    library = library or load_product_library(sku)
    if library is None or library.sku != sku:
        raise ValueError(f"{sku}: reference does not belong to the selected approved product library")
    return library.resolve(asset_id)


def verify_lock(data):
    """Verify a formal Style lock against its canonical product assets."""
    if data["sku"].upper() == SKU and data["product_key"] != PRODUCT_KEY:
        raise ValueError(f"{SKU}: product_key must be {PRODUCT_KEY}")
    sku = exact_sku(Path(__file__).resolve().parents[1], data["product_key"], data["sku"])
    library, catalog_commit = resolve_product_source(
        sku, configuration=data["configuration"], baseline_version=data["baseline_version"], pin=data.get("library"))
    if library is None:
        return library, catalog_commit
    library.verify_lock(data)
    for asset in data["assets"].values():
        if asset["role"] == "geometry":
            registered = library.assets[asset["id"]]
            if tuple(asset[field] for field in ("view", "camera", "state")) != camera_fields(registered):
                raise ValueError(f"{asset['id']}: side, camera or state differs from the registered asset")
    for key, unit in data["units"].items():
        sources = unit.get("source")
        if not isinstance(sources, str) or sources not in data["assets"]:
            continue
        source = data["assets"][sources]
        if source["role"] != "product_layer":
            continue
        angle = (unit.get("view"), unit.get("camera"), unit.get("structure_state", unit.get("state")))
        if not any(library.assets[asset_id]["role"] == "geometry" and
                   camera_fields(library.assets[asset_id]) == angle for asset_id in source["source_assets"]):
            raise ValueError(f"{key}: product layer lacks a registered source for its geometry and camera")
    return library, catalog_commit
