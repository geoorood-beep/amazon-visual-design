"""Check product detail continuity across formal Style stills."""

from product_lock import LockError
from spatial_review import enabled


def _detail_plans(units):
    series = {}
    for unit_id, unit in units.items():
        composition = unit.get("composition")
        if not isinstance(composition, dict) or "spatial" not in composition:
            continue
        spatial = composition["spatial"]
        details = spatial.get("details") if isinstance(spatial, dict) else None
        if not isinstance(details, dict):
            raise LockError(f"{unit_id}: record the product details in the shot's spatial plan")
        for detail_id, detail in details.items():
            if not isinstance(detail, dict) or type(detail.get("visible")) is not bool:
                raise LockError(f"{unit_id}/{detail_id}: record whether the product detail is visible")
            for field in ("text", "appearance"):
                if field in detail and not isinstance(detail[field], str):
                    raise LockError(f"{unit_id}/{detail_id}: {field} must be an exact string")
        series[unit_id] = details
    return series


def _state_source(data, unit_id, detail):
    unit = data["units"][unit_id]
    reference = detail.get("asset_id")
    if not isinstance(reference, str) or reference not in unit.get("references", ()):
        return False
    asset = data["assets"][reference]
    return asset["role"] == "state" and asset["state"] == unit["state"]


def _check_detail(data, detail_id, series):
    visible = [(unit_id, details[detail_id]) for unit_id, details in series.items()
               if details[detail_id]["visible"]]
    if not visible:
        return
    first_unit, first_detail = visible[0]
    by_state = {}
    for unit_id, detail in visible:
        if detail.get("text") != first_detail.get("text"):
            raise LockError(f"{unit_id}/{detail_id}: product text differs from {first_unit}")
        state = data["units"][unit_id]["state"]
        appearance = detail.get("appearance")
        previous_unit, previous_appearance = by_state.setdefault(state, (unit_id, appearance))
        if appearance != previous_appearance:
            raise LockError(f"{unit_id}/{detail_id}: product detail differs from {previous_unit} in the same state {state}")
    if len({appearance for _, appearance in by_state.values()}) <= 1:
        return
    for unit_id, detail in visible:
        if not _state_source(data, unit_id, detail):
            raise LockError(f"{unit_id}/{detail_id}: changing this detail requires an approved reference for the locked product state")


def validate_still_series(data):
    if data["workflow"] != "style" or not enabled(data):
        return
    series = _detail_plans(data["units"])
    detail_ids = set().union(*(details.keys() for details in series.values()))
    for unit_id, details in series.items():
        if missing := detail_ids - details.keys():
            names = ", ".join(sorted(missing))
            raise LockError(f"{unit_id}: product detail missing from the shot plan: {names}. Record planned occlusion explicitly.")
    for detail_id in sorted(detail_ids):
        _check_detail(data, detail_id, series)
