"""Keep this repository's copy of UTA Core identical to geoorood-beep/product/uta-core.

UTA Core is the single source for files that UTA Style and UTA Video share. Each
repository keeps an exact copy, so a task locked to one repository commit still
has every tool it needs. Change shared files in product/uta-core first, then:

    python tools/uta_core.py sync  --core ../product/uta-core   # copy core into this repo
    python tools/uta_core.py check --core ../product/uta-core   # what CI runs

Releasing a new version (each push to main is one version):

    python tools/uta_core.py bump      # next version in every place below + a CHANGELOG stub
    python tools/uta_core.py version   # every place agrees, CHANGELOG entry written
    python tools/uta_core.py version --base origin/main   # ...and newer than main (CI)

`check` runs `version` too.
"""

import argparse
import hashlib
import json
import re
import datetime
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Where each repository states its own current version.
ENTRY = {
    "style": ("UTA_STYLE.md", r"版本 (\d+\.\d+)"),
    "video": ("utavideo.md", r"版本 \*\*(\d+\.\d+)\*\*"),
}

# Every place that must carry the current version. Each pattern has a group <v> for the
# version and may have a group <d> for the release date. `bump` rewrites exactly these.
VERSION_PLACES = {
    "style": [
        ("UTA_STYLE.md", r"^版本 (?P<v>\d+\.\d+)（(?P<d>\d{4}-\d\d-\d\d)）"),
        ("UTA_STYLE.md", r"`rules_version: (?P<v>\d+\.\d+)`"),
        ("UTA_STYLE.md", r"以下步骤用于历史任务和创意预览。(?P<v>\d+\.\d+) 正式产品图"),
        ("UTA_STYLE_START.md", r"^版本 (?P<v>\d+\.\d+)（(?P<d>\d{4}-\d\d-\d\d)）"),
        ("UTA_STYLE_START.md", r"^## (?P<v>\d+\.\d+) 调用规则与交付"),
        ("README.md", r"^规则版本 \*\*(?P<v>\d+\.\d+)\*\*（(?P<d>\d{4}-\d\d-\d\d)）"),
        ("WORKFLOW_GATES.md", r"rules_version: (?P<v>\d+\.\d+)"),
        ("tools/product_lock.py", r'^RULES_VERSION = \{"style": "(?P<v>\d+\.\d+)"\}'),
    ],
    "video": [
        ("utavideo.md", r"^版本 \*\*(?P<v>\d+\.\d+)\*\*"),
        ("tools/product_lock.py", r'^RULES_VERSION = \{"video": "(?P<v>\d+\.\d+)"\}'),
    ],
}
CHANGELOG_HEADING = {"style": "## v{v} — {d}", "video": "## {v} — {d}"}
STUB = "- （待填写：本版改了什么）"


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
    return found + version_problems(root)


def _places(root, workflow, read=None):
    read = read or (lambda name: (root / name).read_text(encoding="utf-8"))
    for name, pattern in VERSION_PLACES[workflow]:
        text = read(name)
        matches = list(re.finditer(pattern, text, re.M))
        yield name, pattern, text, matches


def _key(version):
    return tuple(int(n) for n in version.split("."))


def version_problems(root, base=None):
    """Every version place agrees, the CHANGELOG has a written entry, and (with base) the version went up."""
    workflow = workflow_of(root)
    current = entry_version(root, workflow)
    found = []
    for name, pattern, _, matches in _places(root, workflow):
        if len(matches) != 1:
            found.append(f"{name}: expected exactly one version line matching {pattern!r}, found {len(matches)}")
        elif matches[0]["v"] != current:
            found.append(f"{name}: says {matches[0]['v']}, but the entry page says {current}")
    log = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = re.search(r"^## v?(\d+\.\d+)\b.*$", log, re.M)
    if not heading or heading.group(1) != current:
        found.append(f"CHANGELOG.md: the top entry must be {current}; run `python tools/uta_core.py bump` or add it")
    else:
        body = log[heading.end():].split("\n## ", 1)[0]
        if STUB in body or not re.search(r"^- \S", body, re.M):
            found.append(f"CHANGELOG.md: write what {current} changed under its heading")
    if base:
        before = _version_at(root, workflow, base)
        if before and _key(current) <= _key(before) and _changed_since(root, base):
            found.append(f"version is still {current} but {base} already has {before}; every push to main raises it by one (run bump)")
    return found


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8")


def _version_at(root, workflow, ref):
    name, pattern = ENTRY[workflow]
    shown = _git(root, "show", f"{ref}:{name}")
    if shown.returncode != 0:
        return None  # new branch or unknown base: nothing to compare against
    match = re.search(pattern, shown.stdout)
    return match.group(1) if match else None


def _changed_since(root, ref):
    return _git(root, "diff", "--quiet", ref, "HEAD").returncode != 0


def bump(root, today=None):
    """Raise the version by one step in every version place and open a CHANGELOG entry."""
    workflow = workflow_of(root)
    current = entry_version(root, workflow)
    major, minor = current.split(".")
    new = f"{major}.{int(minor) + 1:0{len(minor)}d}"
    today = today or datetime.date.today().isoformat()
    edits = {}
    for name, pattern, text, matches in _places(root, workflow, read=lambda n: edits.get(n) or (root / n).read_text(encoding="utf-8")):
        if len(matches) != 1:
            raise SystemExit(f"{name}: expected exactly one version line matching {pattern!r}; fix it before bumping")
        m = matches[0]
        line = m.group(0)
        spans = sorted(((m.start(g) - m.start(), m.end(g) - m.start(), new if g == "v" else today)
                        for g in ("v", "d") if g in m.re.groupindex), reverse=True)
        for start, end, value in spans:
            line = line[:start] + value + line[end:]
        edits[name] = text[:m.start()] + line + text[m.end():]
    log = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    first = re.search(r"^## ", log, re.M)
    entry = CHANGELOG_HEADING[workflow].format(v=new, d=today) + "\n\n" + STUB + "\n\n"
    edits["CHANGELOG.md"] = log[:first.start()] + entry + log[first.start():] if first else log.rstrip() + "\n\n" + entry
    for name, text in edits.items():
        crlf = b"\r\n" in (root / name).read_bytes()  # keep the file's own line endings
        with open(root / name, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as handle:
            handle.write(text)
    print(f"{workflow} {current} -> {new}: updated {', '.join(sorted(edits))}")
    print("Now replace the CHANGELOG placeholder with what this version changed.")
    return new


def sync(root, core):
    for name in core_files(core):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(core / name, target)
        print(f"synced {name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("check", "sync", "version", "bump"))
    parser.add_argument("--core", type=Path, help="checkout of geoorood-beep/product/uta-core (check, sync)")
    parser.add_argument("--base", help="git ref of the last released commit (version); the version must be newer")
    args = parser.parse_args(argv)
    if args.command == "bump":
        bump(ROOT)
        return 0
    if args.command == "version":
        return _report(version_problems(ROOT, args.base), f"Version {entry_version(ROOT, workflow_of(ROOT))} is consistent.")
    if args.core is None:
        parser.error(f"{args.command} needs --core")
    core = args.core.resolve()
    if core == ROOT:
        raise SystemExit("run the copy in tools/ of UTA Style or UTA Video, not the one inside uta-core")
    if args.command == "sync":
        sync(ROOT, core)
        return 0
    return _report(problems(ROOT, core), f"UTA Core copy and version match ({len(core_files(core))} files).")


def _report(found, ok):
    for line in found:
        print(f"MISMATCH {line}")
    if found:
        return 1
    print(ok)
    return 0


if __name__ == "__main__":
    sys.exit(main())
