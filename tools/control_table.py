"""Check product controls (buttons, switches, indicators) against the SKU's confirmed control table.

Every product with controls keeps one table in the product library: <SKU>/controls.json
(schema uta-product-controls/v1). UTA Style and UTA Video read the same table, so a shot
or image that shows a hand operating the product presses the control the table names,
with the gesture the table names, and never an indicator mark that only looks like a key.

    python tools/control_table.py validate <SKU>/controls.json
    python tools/control_table.py show     <SKU>/controls.json     # the table to confirm with the user
    python tools/control_table.py check    <SKU>/controls.json --control power --gesture short_press

Positions are written relative to the product (see "orientation"), never relative to a
picture: "left of the frame" flips with the camera, which is how keys get swapped.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

SCHEMA = "uta-product-controls/v1"
FILENAME = "controls.json"
OPERABLE = {"button", "switch", "knob", "slider", "touch", "port"}
KINDS = OPERABLE | {"indicator"}
GESTURES = {"short_press", "long_press", "double_press", "press_and_hold", "slide", "turn", "plug", "unplug", "touch"}
# Picture-relative wording: the same key is "left" or "right" depending on the camera.
PICTURE_RELATIVE = re.compile(r"画面|图中|图片|镜头|frame|picture|image|screen", re.I)
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class ControlError(ValueError):
    pass


def _text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ControlError(f"{where}: required text")
    return value.strip()


def validate(table, sku=None):
    """Return the table if it is well formed; raise ControlError otherwise."""
    if not isinstance(table, dict) or table.get("schema") != SCHEMA:
        raise ControlError(f"control table must use schema {SCHEMA}")
    _text(table.get("sku"), "sku")
    if sku is not None and table["sku"] != sku:
        raise ControlError(f"control table is for {table['sku']}, not {sku}")
    if table.get("status") not in ("draft", "confirmed"):
        raise ControlError("status must be draft or confirmed")
    if table["status"] == "confirmed":
        _text(table.get("confirmed_by"), "confirmed_by")
        if not DATE.fullmatch(str(table.get("confirmed_at", ""))):
            raise ControlError("confirmed_at must be YYYY-MM-DD")
    orientation = _text(table.get("orientation"), "orientation")
    if PICTURE_RELATIVE.search(orientation):
        raise ControlError("orientation must be defined by the product itself, not by a picture or camera")
    controls = table.get("controls")
    if not isinstance(controls, list) or not controls:
        raise ControlError("controls must be a non-empty list")
    seen = set()
    for index, control in enumerate(controls):
        where = f"controls[{index}]"
        if not isinstance(control, dict):
            raise ControlError(f"{where}: must be an object")
        cid = _text(control.get("id"), f"{where}.id")
        where = f"control {cid}"
        if cid in seen:
            raise ControlError(f"{where}: repeated id")
        seen.add(cid)
        if control.get("kind") not in KINDS:
            raise ControlError(f"{where}: kind must be one of {', '.join(sorted(KINDS))}")
        _text(control.get("label"), f"{where}.label")
        position = _text(control.get("position"), f"{where}.position")
        if PICTURE_RELATIVE.search(position):
            raise ControlError(f"{where}: write the position relative to the product (orientation), not to a picture")
        actions = control.get("actions", [])
        if control["kind"] == "indicator":
            if actions:
                raise ControlError(f"{where}: an indicator cannot be operated; list it without actions")
            continue
        if not isinstance(actions, list) or not actions:
            raise ControlError(f"{where}: an operable control needs at least one action")
        gestures = set()
        for action in actions:
            if not isinstance(action, dict) or action.get("gesture") not in GESTURES:
                raise ControlError(f"{where}: gesture must be one of {', '.join(sorted(GESTURES))}")
            if action["gesture"] in gestures:
                raise ControlError(f"{where}: repeated gesture {action['gesture']}")
            gestures.add(action["gesture"])
            _text(action.get("effect"), f"{where}.{action['gesture']}.effect")
            if action.get("status") not in ("confirmed", "unverified"):
                raise ControlError(f"{where}.{action['gesture']}: status must be confirmed or unverified")
    _check_lookalikes(controls)
    return table


def _check_lookalikes(controls):
    """An indicator whose label matches an operable control's name must say it is not that control."""
    names = {}
    for control in controls:
        if control["kind"] in OPERABLE:
            for word in re.findall(r"[A-Za-z]{2,}|[一-鿿]{2,}", control["label"] + " " + control["id"]):
                names.setdefault(word.casefold(), control["id"])
    for control in controls:
        if control["kind"] != "indicator":
            continue
        for word in re.findall(r"[A-Za-z]{2,}|[一-鿿]{2,}", control["label"]):
            if word.casefold() in names and not str(control.get("not_to_confuse", "")).strip():
                raise ControlError(f"control {control['id']}: label looks like control {names[word.casefold()]}; "
                                   "add not_to_confuse saying it is only an indicator")


def check_operation(table, control_id, gesture):
    """Return (control, action) for an operation the table confirms; raise ControlError otherwise."""
    if table.get("status") != "confirmed":
        raise ControlError(f"{table.get('sku')}: control table is still a draft; confirm it with the user first")
    control = next((c for c in table["controls"] if c["id"] == control_id), None)
    if control is None:
        known = ", ".join(c["id"] for c in table["controls"] if c["kind"] in OPERABLE)
        raise ControlError(f"{table['sku']}: no control {control_id!r} (operable: {known})")
    if control["kind"] == "indicator":
        raise ControlError(f"{table['sku']}: {control_id} ({control['label']}) is an indicator, not something to press")
    action = next((a for a in control["actions"] if a["gesture"] == gesture), None)
    if action is None:
        listed = ", ".join(a["gesture"] for a in control["actions"])
        raise ControlError(f"{table['sku']}: {control_id} has no {gesture} (listed: {listed})")
    if action["status"] != "confirmed":
        raise ControlError(f"{table['sku']}: {control_id} {gesture} is not confirmed by real footage yet")
    return control, action


def parse_operation(text):
    """'power short_press' -> ('power', 'short_press')."""
    parts = str(text).split()
    if len(parts) != 2:
        raise ControlError("operation must be '<control id> <gesture>', for example 'power short_press'")
    return parts[0], parts[1]


def load(path, sku=None):
    return validate(json.loads(Path(path).read_text(encoding="utf-8")), sku)


def load_from_library(library):
    """Read <SKU>/controls.json at the product library's pinned commit; None when the SKU has no table."""
    root = Path(library._directory).parent
    shown = subprocess.run(["git", "-C", str(root), "show", f"{library.git_commit}:{library.sku}/{FILENAME}"],
                           capture_output=True)
    if shown.returncode != 0:
        return None
    return validate(json.loads(shown.stdout.decode("utf-8")), library.sku)


def check_operations(library, operations):
    """Check every (control, gesture) against the library's table; return the matching rows."""
    if not operations:
        return []
    if library is None:
        raise ControlError("operating a control needs the exact SKU from the product library")
    table = load_from_library(library)
    if table is None:
        raise ControlError(f"{library.sku}: no {FILENAME} in the product library; build and confirm the control table first")
    return [check_operation(table, control, gesture) for control, gesture in operations]


def describe(table):
    lines = [f"{table['sku']} 按键表（{table['status']}）", f"方向：{table['orientation']}"]
    for control in table["controls"]:
        head = f"- {control['id']}｜{control['label']}｜{control['kind']}｜{control['position']}"
        if control["kind"] == "indicator":
            note = control.get("not_to_confuse")
            lines.append(head + "｜只是指示，不能按" + (f"（{note}）" if note else ""))
            continue
        lines.append(head)
        for action in control["actions"]:
            mark = "" if action["status"] == "confirmed" else "（未经实拍核实）"
            lines.append(f"    {action['gesture']}：{action['effect']}{mark}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("validate", "show", "check"))
    parser.add_argument("table", type=Path)
    parser.add_argument("--control")
    parser.add_argument("--gesture")
    args = parser.parse_args(argv)
    try:
        table = load(args.table)
        if args.command == "show":
            print(describe(table))
        elif args.command == "check":
            if not (args.control and args.gesture):
                parser.error("check needs --control and --gesture")
            control, action = check_operation(table, args.control, args.gesture)
            print(f"OK {table['sku']} {control['id']} {action['gesture']}: {action['effect']}")
        else:
            print(f"OK {table['sku']} control table ({table['status']}, {len(table['controls'])} controls)")
    except (ControlError, OSError, json.JSONDecodeError) as exc:
        print(f"FAIL {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
