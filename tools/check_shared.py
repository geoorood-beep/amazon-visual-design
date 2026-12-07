"""Check the files UTA Style and UTA Video share, and the versions they record for each other.

Run from either repository with the other checked out next to it:

    python tools/check_shared.py --other ../utavideo
    python tools/check_shared.py --other ../amazon-visual-design

Exits non-zero when a shared file differs or a recorded version does not match
the other repository's entry document.
"""

import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Files that must stay byte-identical in both repositories.
SHARED = (
    "AUDIT_REPORT.md",
    "CHOICE_UI.md",
    "tools/check_shared.py",
    "tools/design_blender.py",
    "tools/design_layout.py",
    "tools/locked_composite.py",
    "tools/scene_design.py",
    "tools/spatial_review.py",
    "tools/test_workflow_gate.py",
    "tools/workflow_gate.py",
)

# Where each repository states its own current version.
ENTRY = {
    "style": ("UTA_STYLE.md", r"版本 (\d+\.\d+)"),
    "video": ("utavideo.md", r"版本 \*\*(\d+\.\d+)\*\*"),
}


def workflow_of(root):
    if (root / ENTRY["style"][0]).is_file():
        return "style"
    if (root / ENTRY["video"][0]).is_file():
        return "video"
    raise SystemExit(f"{root}: not a UTA Style or UTA Video checkout")


def entry_version(root, workflow):
    name, pattern = ENTRY[workflow]
    match = re.search(pattern, (root / name).read_text(encoding="utf-8"))
    if not match:
        raise SystemExit(f"{root / name}: version line not found")
    return match.group(1)


def recorded_versions(root):
    text = (root / "tools" / "product_lock.py").read_text(encoding="utf-8")
    match = re.search(r'RULES_VERSION = \{"style": "([\d.]+)", "video": "([\d.]+)"\}', text)
    if not match:
        raise SystemExit(f"{root}: RULES_VERSION not found in tools/product_lock.py")
    return {"style": match.group(1), "video": match.group(2)}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def problems(here, other):
    found = []
    for name in SHARED:
        a, b = here / name, other / name
        if not a.is_file() or not b.is_file():
            found.append(f"{name}: missing in {'this' if not a.is_file() else 'the other'} repository")
        elif digest(a) != digest(b):
            found.append(f"{name}: differs between the two repositories")
    roots = {workflow_of(here): here, workflow_of(other): other}
    if len(roots) != 2:
        found.append("both checkouts are the same workflow")
        return found
    actual = {workflow: entry_version(root, workflow) for workflow, root in roots.items()}
    for root in (here, other):
        for workflow, version in recorded_versions(root).items():
            if version != actual[workflow]:
                found.append(f"{root.name}/tools/product_lock.py records {workflow} {version}, "
                             f"but the {workflow} entry is {actual[workflow]}")
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--other", type=Path, required=True, help="checkout of the other UTA repository")
    args = parser.parse_args(argv)
    found = problems(ROOT, args.other.resolve())
    for line in found:
        print(f"MISMATCH {line}")
    if found:
        return 1
    print(f"Shared files and cross versions match ({len(SHARED)} files).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
