"""Keep this repository's copy of UTA Core identical to geoorood-beep/product/uta-core.

UTA Core is the single source for files that UTA Style and UTA Video share. Each
repository keeps an exact copy, so a task locked to one repository commit still
has every tool it needs. Change shared files in product/uta-core first, then:

    python tools/uta_core.py sync  --core ../product/uta-core   # copy core into this repo
    python tools/uta_core.py check --core ../product/uta-core   # what CI runs

`check` also confirms that tools/product_lock.py records the same version as
this repository's entry page.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Where each repository states its own current version.
ENTRY = {
    "style": ("UTA_STYLE.md", r"版本 (\d+\.\d+)"),
    "video": ("utavideo.md", r"版本 \*\*(\d+\.\d+)\*\*"),
}


def workflow_of(root):
    for workflow, (name, _) in ENTRY.items():
        if (root / name).is_file():
            return workflow
    raise SystemExit(f"{root}: not a UTA Style or UTA Video checkout")


def entry_version(root, workflow):
    name, pattern = ENTRY[workflow]
    match = re.search(pattern, (root / name).read_text(encoding="utf-8"))
    if not match:
        raise SystemExit(f"{root / name}: version line not found")
    return match.group(1)


def recorded_version(root, workflow):
    text = (root / "tools" / "product_lock.py").read_text(encoding="utf-8")
    match = re.search(r'RULES_VERSION = \{"%s": "([\d.]+)"\}' % workflow, text)
    if not match:
        raise SystemExit(f"{root}: tools/product_lock.py must declare RULES_VERSION = {{\"{workflow}\": ...}}")
    return match.group(1)


def core_files(core):
    manifest = json.loads((core / "manifest.json").read_text(encoding="utf-8"))
    files = manifest.get("files")
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        raise SystemExit(f"{core / 'manifest.json'}: expected a list of shared file paths")
    return files


def normalized(path):
    # Compare text with LF line endings so Windows checkouts do not report false differences.
    return path.read_bytes().replace(b"\r\n", b"\n")


def problems(root, core):
    found = []
    for name in core_files(core):
        here, source = root / name, core / name
        if not source.is_file():
            found.append(f"{name}: listed in the core manifest but missing from core")
        elif not here.is_file():
            found.append(f"{name}: missing here; run `python tools/uta_core.py sync`")
        elif hashlib.sha256(normalized(here)).digest() != hashlib.sha256(normalized(source)).digest():
            found.append(f"{name}: differs from UTA Core; change it in product/uta-core, then sync")
    workflow = workflow_of(root)
    entry, recorded = entry_version(root, workflow), recorded_version(root, workflow)
    if entry != recorded:
        found.append(f"tools/product_lock.py records {workflow} {recorded}, but the entry page says {entry}")
    return found


def sync(root, core):
    for name in core_files(core):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(core / name, target)
        print(f"synced {name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("check", "sync"))
    parser.add_argument("--core", type=Path, required=True, help="checkout of geoorood-beep/product/uta-core")
    args = parser.parse_args(argv)
    core = args.core.resolve()
    if core == ROOT:
        raise SystemExit("run the copy in tools/ of UTA Style or UTA Video, not the one inside uta-core")
    if args.command == "sync":
        sync(ROOT, core)
        return 0
    found = problems(ROOT, core)
    for line in found:
        print(f"MISMATCH {line}")
    if found:
        return 1
    print(f"UTA Core copy and version match ({len(core_files(core))} files).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
