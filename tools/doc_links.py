"""Find broken relative links and heading anchors in the active Markdown of a UTA repository."""

import re
from pathlib import Path

SKIP_DIRS = {".git", "archive", "docs", "node_modules"}
LINK = re.compile(r"\]\(([^)\s]+)\)")


def slug(heading):
    """GitHub-style anchor for a Markdown heading."""
    text = re.sub(r"[`*_\[\]()（）]", "", heading.strip().lower())
    text = re.sub(r"[^\w一-鿿\- ]", "", text)
    return text.replace(" ", "-")


def headings(path):
    return [m.group(1) for m in re.finditer(r"^#{1,6}\s+(.+)$", path.read_text(encoding="utf-8"), re.M)]


def anchors(path):
    text = path.read_text(encoding="utf-8")
    found = {slug(h) for h in headings(path)}
    found.update(re.findall(r'<a (?:name|id)="([^"]+)"', text))
    return found


def active_markdown(root):
    root = Path(root)
    return sorted(p for p in root.rglob("*.md") if not SKIP_DIRS & set(p.relative_to(root).parts))


def broken_links(root):
    """Return 'file -> target' for every relative link whose file or heading anchor is missing."""
    root = Path(root)
    problems = []
    for md in active_markdown(root):
        for target in LINK.findall(md.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            file_part, _, anchor = target.partition("#")
            dest = (md.parent / file_part).resolve() if file_part else md
            if not dest.exists():
                problems.append(f"{md.relative_to(root)} -> {target} (missing file)")
            elif anchor and dest.suffix == ".md" and slug(anchor) not in anchors(dest) and anchor not in anchors(dest):
                problems.append(f"{md.relative_to(root)} -> {target} (missing heading)")
    return problems


if __name__ == "__main__":
    import sys

    found = broken_links(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
    print("\n".join(found) or "All relative links resolve.")
    sys.exit(1 if found else 0)
