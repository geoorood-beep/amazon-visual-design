"""Connect Style's PW002-S product card to the shared product library."""
import re

from product_library import load_product_library

PRODUCT_KEY = "pw002_s"
SKU = "PW002-S"
REFERENCE = re.compile(r"product-library:PW002-S/([A-Za-z0-9_-]+)")


def camera_fields(asset):
    """Translate the library's exact angle descriptors into Style task fields."""
    view, camera = asset.get("view"), asset.get("camera")
    if view == "top":
        view = "front"
    camera = {"top_down_180": "top_down", "low_wide": "low_angle"}.get(camera, camera)
    return view, camera, asset.get("state")


def resolve_reference(reference, library=None):
    """Resolve an active SKU asset by ID, enforcing the shared index's fingerprint."""
    match = REFERENCE.fullmatch(reference)
    if not match:
        raise ValueError(f"PW002-S: use a product-library:PW002-S/<asset ID> reference, got {reference!r}")
    library = library or load_product_library(SKU)
    return library.resolve(match[1])


def verify_lock(data):
    """Verify a formal Style lock against its canonical product assets."""
    if data["product_key"] != PRODUCT_KEY and data["sku"].upper() != SKU:
        return
    if data["product_key"] != PRODUCT_KEY:
        raise ValueError(f"{SKU}: product_key must be {PRODUCT_KEY}")
    library = load_product_library(SKU)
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
