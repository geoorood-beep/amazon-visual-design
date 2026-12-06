"""Read approved SKU assets from the private product repository checkout."""
import argparse
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
from pathlib import Path, PurePosixPath

from product_lock import LockError, SHA256, check_file

LIBRARY_ENV = "UTA_PRODUCT_LIBRARY"
SKU_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
COMMIT_PATTERN = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
MAIN_REF = "refs/heads/main"
FETCHED_MAIN_REF = "refs/remotes/origin/main"
GITHUB_ORIGIN = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/|git://github\.com/)geoorood-beep/product(?:\.git)?/?", re.IGNORECASE)
VISUAL_RELEASE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
VISUAL_RELEASE_USAGE = "scene_workflow_reference"
VISUAL_RELEASE_SHOTS = {"low", "oblique", "overhead"}


def _git(root, *args, error="Product library requires a readable Git checkout of geoorood-beep/product"):
    try:
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=20).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise LockError(error) from exc


def _remote_main(root):
    raw = _git(root, "ls-remote", "--exit-code", "origin", MAIN_REF,
               error="Cannot verify access to the canonical GitHub product repository main branch")
    fields = raw.decode("ascii").split()
    if len(fields) != 2 or not COMMIT_PATTERN.fullmatch(fields[0]) or fields[1] != MAIN_REF:
        raise LockError("Cannot determine the canonical GitHub product main revision")
    return fields[0]


def _sku_in_tree(root, commit, sku):
    entries = _git(root, "ls-tree", "-z", commit).split(b"\0")
    similar = []
    for entry in filter(None, entries):
        metadata, name = entry.split(b"\t", 1)
        name = os.fsdecode(name)
        if name == sku:
            if metadata.split()[1] != b"tree":
                raise LockError(f"{sku}: canonical SKU path is not a product directory")
            return True
        if name.casefold() == sku.casefold():
            similar.append(name)
    if similar:
        raise LockError(f"{sku}: exact SKU spelling required; catalog contains {', '.join(similar)}")
    return False


class ArchivedProductError(LockError):
    def __init__(self, sku, commit, paths):
        self.commit = commit
        self.paths = paths
        locations = ", ".join(paths)
        super().__init__(f"{sku}: repository materials in {locations} need an approved SKU asset index before formal use")


def _archived_sku_paths(root, commit, sku):
    paths = [f"archive/nine-view-sets/{sku}", f"cad/{sku}"]
    entries = _git(root, "ls-tree", "-z", commit, "--", *paths).split(b"\0")
    return [os.fsdecode(entry.split(b"\t", 1)[1]) for entry in entries if entry]


def _asset_role(asset):
    if asset["role"] == "appearance":
        return "detail"
    if asset["role"] == "capture" and asset.get("file_origin") == "video_frame":
        return "state"
    return asset["role"]


def _committed_index(root, sku, commit):
    return _git(root, "show", f"{commit}:{sku}/asset-index.json",
                error=f"{sku}: product directory exists without a committed asset-index.json")


def _retired_asset_hashes(index, sku):
    if not isinstance(index, dict) or index.get("schema") != "uta-product-assets/v1" or index.get("sku") != sku:
        raise LockError(f"{sku}: invalid product index for asset retirement lookup")
    retired = index.get("retired", [])
    if not isinstance(retired, list):
        raise LockError(f"{sku}: invalid retired product asset list")
    hashes = set()
    for row in retired:
        digest = row.get("sha256") if isinstance(row, dict) else None
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise LockError(f"{sku}: retired product asset requires a valid SHA-256")
        hashes.add(digest)
    return hashes


class ProductLibrary:
    def __init__(self, root, sku, commit, fetched_main=None):
        index_path = root / sku / "asset-index.json"
        self.git_commit = commit
        raw = _committed_index(root, sku, commit)
        if not index_path.is_file() or index_path.read_bytes() != raw:
            raise LockError(f"{sku}: product asset index changed outside the checked-out revision")
        index = json.loads(raw)
        if (not isinstance(index, dict) or index.get("schema") != "uta-product-assets/v1" or
                index.get("sku") != sku or index.get("status") != "approved"):
            raise LockError(f"{sku}: product library index is not the approved SKU bundle")
        configuration, version = index.get("configuration"), index.get("package_version")
        if not all(isinstance(value, str) and value.strip() for value in (configuration, version)):
            raise LockError(f"{sku}: product library needs configuration and package version")
        self.sku, self.configuration, self.version = sku, configuration, version
        self.index_sha256 = hashlib.sha256(raw).hexdigest()
        self.dimensions_mm = index.get("dimensions_mm")
        self.approval = index.get("approval")
        self._directory = index_path.parent
        self.assets = {}
        self._excluded = {}
        self._retired_hashes = _retired_asset_hashes(index, sku)
        if fetched_main and fetched_main != commit and _sku_in_tree(root, fetched_main, sku):
            latest_index = json.loads(_committed_index(root, sku, fetched_main))
            self._retired_hashes.update(_retired_asset_hashes(latest_index, sku))
        self.routing = index.get("routing", {})
        if not isinstance(self.routing, dict) or not isinstance(index.get("assets"), list):
            raise LockError(f"{sku}: invalid product asset inventory")
        provenance = set(self.routing.get("provenance_only", []))
        for asset in index["assets"]:
            self._register(asset, provenance)
        if not self.assets:
            raise LockError(f"{sku}: no callable product assets")

    def _register(self, asset, provenance):
        if not isinstance(asset, dict):
            raise LockError(f"{self.sku}: invalid product asset row")
        key, path = asset.get("id"), asset.get("path")
        if not isinstance(key, str) or not key or key in self.assets or key in self._excluded:
            raise LockError(f"{self.sku}: missing or duplicate product asset ID")
        if not isinstance(path, str) or not path or "\\" in path:
            raise LockError(f"{self.sku}/{key}: invalid asset path")
        relative = PurePosixPath(path)
        absolute = (self._directory / path).resolve()
        if relative.is_absolute() or ".." in relative.parts or not absolute.is_relative_to(self._directory):
            raise LockError(f"{self.sku}/{key}: asset path leaves the SKU directory")
        row = {**asset, "path": str(absolute)}
        if key in provenance or asset.get("role") == "provenance":
            self._excluded[key] = row
        elif asset.get("role") not in {"geometry", "detail", "state", "appearance", "capture"}:
            raise LockError(f"{self.sku}/{key}: unsupported product asset role")
        else:
            self.assets[key] = row

    @property
    def pin(self):
        return {"git_commit": self.git_commit, "index_sha256": self.index_sha256}

    @property
    def reference_hashes(self):
        return self._retired_hashes | {
            sha256 for rows in (self.assets, self._excluded) for row in rows.values()
            if isinstance(sha256 := row.get("sha256"), str)
        }

    def resolve(self, asset_id):
        row = self.assets.get(asset_id)
        if row is None:
            raise LockError(f"{self.sku}/{asset_id}: unknown or provenance-only product asset")
        if row.get("sha256") in self._retired_hashes:
            raise LockError(f"{self.sku}/{asset_id}: retired product asset cannot be used")
        check_file({"_directory": self._directory}, row)
        return dict(row)

    def verify_lock(self, data):
        if (data.get("sku") != self.sku or data.get("configuration") != self.configuration or
                data.get("baseline_version") != self.version or data.get("library") != self.pin):
            raise LockError(f"{self.sku}: formal lock differs from approved product library version or revision")
        excluded_hashes = {row.get("sha256") for row in self._excluded.values()}
        catalog_hashes = {row.get("sha256") for row in self.assets.values()}
        for asset in data["assets"].values():
            role, key = asset["role"], asset["id"]
            if asset["sha256"] in self._retired_hashes:
                raise LockError(f"{self.sku}/{key}: retired product asset cannot be submitted")
            if key in self._excluded or asset["sha256"] in excluded_hashes:
                raise LockError(f"{self.sku}/{key}: provenance assets cannot be submitted")
            if role in {"style", "scene"}:
                if asset["sha256"] in catalog_hashes:
                    raise LockError(f"{self.sku}/{key}: product asset used as {role}")
                continue
            if role in {"product_layer", "capture"} and key not in self.assets:
                sources = asset.get("source_assets")
                if not isinstance(sources, list) or not sources or not all(isinstance(item, str) for item in sources):
                    raise LockError(f"{self.sku}/{key}: local product layer or capture needs approved source asset IDs")
                roles = {_asset_role(self.resolve(source)) for source in sources}
                acceptable = {"geometry"} if role == "product_layer" else {"geometry", "state", "capture"}
                if not roles & acceptable:
                    raise LockError(f"{self.sku}/{key}: local product layer or capture lacks a suitable approved source")
                if asset["sha256"] in catalog_hashes:
                    raise LockError(f"{self.sku}/{key}: cannot relabel a registered original as {role}")
                continue
            original = self.resolve(key)
            actual = check_file(data, asset)
            if role == "state" and asset.get("state") != original.get("state"):
                raise LockError(f"{self.sku}/{key}: state differs from the approved evidence")
            if (role != _asset_role(original) or actual != Path(original["path"]) or
                    asset["sha256"] != original["sha256"] or asset["version"] != self.version):
                raise LockError(f"{self.sku}/{key}: submitted product asset differs from the approved original")


def resolve_product_source(sku, root=None, *, configuration=None, baseline_version=None, pin=None):
    """Return (approved library or None, catalog commit), with None only for verified absence."""
    if not isinstance(sku, str) or not SKU_PATTERN.fullmatch(sku):
        raise LockError("Product library requires an exact SKU")
    configured_root = root or os.getenv(LIBRARY_ENV)
    if not configured_root:
        default_root = Path.home() / "Documents" / "UTA-Product"
        if not default_root.is_dir():
            raise LockError(f"{sku}: set {LIBRARY_ENV} to the approved product repository checkout")
        configured_root = default_root
    root = Path(configured_root).expanduser().resolve()
    git_root = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve()
    origin = _git(root, "config", "--get", "remote.origin.url").decode("utf-8").strip()
    if git_root != root or not GITHUB_ORIGIN.fullmatch(origin):
        raise LockError("Product library root must be the geoorood-beep/product checkout")

    fetched_main = None
    if pin is None:
        commit = _remote_main(root)
        if _git(root, "rev-parse", "HEAD").decode("ascii").strip() != commit:
            raise LockError(f"{sku}: product checkout is stale or on the wrong revision; sync to verified GitHub main")
    else:
        commit = pin.get("git_commit") if isinstance(pin, dict) else None
        if not isinstance(commit, str) or not COMMIT_PATTERN.fullmatch(commit):
            raise LockError(f"{sku}: invalid pinned product catalog revision")
        fetched_main = _git(root, "rev-parse", "--verify", f"{FETCHED_MAIN_REF}^{{commit}}",
                            error=f"{sku}: fetched GitHub main history is unavailable").decode("ascii").strip()
        _git(root, "merge-base", "--is-ancestor", commit, fetched_main,
             error=f"{sku}: pinned product catalog revision is not in the fetched GitHub main history")

    if not _sku_in_tree(root, commit, sku):
        if paths := _archived_sku_paths(root, commit, sku):
            raise ArchivedProductError(sku, commit, paths)
        if pin is not None:
            raise LockError(f"{sku}: SKU is missing from the pinned product revision")
        return None, commit

    library = ProductLibrary(root, sku, commit, fetched_main)
    if pin is not None and pin != library.pin:
        raise LockError(f"{sku}: formal lock differs from approved product library version or revision")
    if configuration is not None and configuration != library.configuration:
        raise LockError(f"{sku}: requested configuration differs from the approved product package")
    if baseline_version is not None and baseline_version != library.version:
        raise LockError(f"{sku}: requested baseline version differs from the approved product package")
    return library, commit


def load_product_library(sku, root=None, *, configuration=None, baseline_version=None, pin=None):
    library, _ = resolve_product_source(sku, root, configuration=configuration,
                                        baseline_version=baseline_version, pin=pin)
    return library


def _release_file(root, commit, relative):
    path = root
    for part in relative.split("/"):
        path = path / part
        if path.is_symlink():
            raise LockError(f"{relative}: visual release files cannot use symlinks")
    entry = _git(root, "ls-tree", "-z", commit, "--", f":(literal){relative}")
    header, separator, name = entry.partition(b"\t")
    if (not separator or name != os.fsencode(relative) + b"\0" or
            header.split()[:2] not in ([b"100644", b"blob"], [b"100755", b"blob"])):
        raise LockError(f"{relative}: visual release file is not a regular committed file")
    original = _git(root, "show", f"{commit}:{relative}", error=f"{relative}: cannot read the committed release file")
    if not original or not path.is_file() or path.read_bytes() != original:
        raise LockError(f"{relative}: visual release file differs from the committed bytes")
    return path, original


def _release_asset(root, commit, directory, record, used_paths, *, image=False):
    relative = record.get("path") if isinstance(record, dict) else None
    if (not isinstance(relative, str) or not relative or "\\" in relative or
            any(ord(char) < 32 for char in relative) or
            any(part in {"", ".", ".."} for part in relative.split("/"))):
        raise LockError("visual release asset path must stay inside the release directory")
    if relative in used_paths:
        raise LockError(f"{relative}: repeated visual release asset path")
    used_paths.add(relative)
    if record.get("role", VISUAL_RELEASE_USAGE) not in (VISUAL_RELEASE_USAGE, "scene"):
        raise LockError(f"{relative}: unsupported visual release asset role")
    digest = record.get("sha256")
    if not isinstance(digest, str) or not SHA256.fullmatch(digest):
        raise LockError(f"{relative}: visual release asset requires a SHA-256")
    path, raw = _release_file(root, commit, f"{directory}/{relative}")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise LockError(f"{relative}: visual release asset SHA-256 differs from the manifest")
    result = {"path": str(path), "sha256": digest}
    if image:
        size = record.get("size_px")
        if (not isinstance(size, list) or len(size) != 2 or
                any(type(value) is not int or not 0 < value < 2**31 for value in size)):
            raise LockError(f"{relative}: visual release PNG needs a native pixel size")
        if (path.suffix.lower() != ".png" or len(raw) < 33 or
                raw[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" or
                list(struct.unpack(">II", raw[16:24])) != size):
            raise LockError(f"{relative}: visual release PNG dimensions differ from the manifest")
        result["size_px"] = size
    return result


def read_model_360(library):
    """Read the approved SKU's separate model registration from its pinned catalog revision."""
    if not isinstance(library, ProductLibrary):
        raise LockError("Whole-scene redraw requires an approved product catalog and 360° model")
    root = library._directory.parent
    directory = library.sku
    path, raw = _release_file(root, library.git_commit, f"{directory}/model-360.json")
    try:
        manifest = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise LockError(f"{library.sku}: invalid 360° model manifest") from exc
    identity = {"schema": "uta-product-model/v1", "sku": library.sku,
                "configuration": library.configuration, "baseline_version": library.version,
                "asset_index_sha256": library.index_sha256,
                "dimensions_mm": (library.dimensions_mm or {}).get("assembled")}
    if (not isinstance(manifest, dict) or identity["dimensions_mm"] is None
            or any(manifest.get(key) != value for key, value in identity.items())):
        raise LockError(f"{path.name}: model identity differs from the approved SKU index")
    details = manifest.get("required_details", [])
    if (not isinstance(details, list)
            or any(not isinstance(key, str) or not VISUAL_RELEASE_PATTERN.fullmatch(key) for key in details)
            or len(set(details)) != len(details)):
        raise LockError(f"{path.name}: invalid mandatory product-detail list")
    used = set()
    files = {name: _release_asset(root, library.git_commit, directory, manifest.get(name), used)
             for name in ("viewer", "glb", "render_glb")}
    for name, ext in (("viewer", ".html"), ("glb", ".glb"), ("render_glb", ".glb")):
        if Path(files[name]["path"]).suffix.lower() != ext:
            raise LockError(f"{path.name}: {name} must be a {ext} file")
    return {**identity, **files, "required_details": details}


def read_visual_release(library, release_id):
    """Resolve one approved pilot's scene references from the selected product commit."""
    if not isinstance(release_id, str) or not VISUAL_RELEASE_PATTERN.fullmatch(release_id):
        raise LockError("visual release requires a valid release ID")
    if not isinstance(library, ProductLibrary):
        raise LockError("visual release requires an approved SKU product library")
    root = library._directory.parent
    commit = library.git_commit
    directory = f"visual-releases/{release_id}"
    manifest_file, raw = _release_file(root, commit, f"{directory}/manifest.json")
    try:
        manifest = json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise LockError(f"{release_id}: invalid visual release manifest") from exc
    if (not isinstance(manifest, dict) or manifest.get("schema") != "uta-visual-release/v1" or
            manifest.get("release_id") != release_id or manifest.get("status") != "pilot_approved" or
            manifest.get("usage") != VISUAL_RELEASE_USAGE or
            manifest.get("role", "scene") not in ("scene", VISUAL_RELEASE_USAGE)):
        raise LockError(f"{release_id}: expected an approved visual pilot for scene workflow reference")
    products = manifest.get("products")
    product = products.get(library.sku) if isinstance(products, dict) else None
    if not isinstance(product, dict):
        raise LockError(f"{release_id}: no visual release entry for exact SKU {library.sku}")
    if (product.get("configuration") != library.configuration or product.get("baseline_version") != library.version or
            product.get("index_sha256") != library.index_sha256):
        raise LockError(f"{library.sku}: visual release differs from the approved product baseline")
    size = product.get("assembled_mm")
    catalog_size = library.dimensions_mm.get("assembled") if isinstance(library.dimensions_mm, dict) else None
    if (not isinstance(size, list) or len(size) != 3 or
            any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in size) or
            size != catalog_size):
        raise LockError(f"{library.sku}: visual release dimensions differ from the approved product baseline")
    if product.get("role", VISUAL_RELEASE_USAGE) not in (VISUAL_RELEASE_USAGE, "scene"):
        raise LockError(f"{library.sku}: unsupported visual release product role")
    shots = product.get("shots")
    if (not isinstance(shots, list) or len(shots) != len(VISUAL_RELEASE_SHOTS) or
            any(not isinstance(shot, dict) or not isinstance(shot.get("id"), str) for shot in shots) or
            {shot["id"] for shot in shots} != VISUAL_RELEASE_SHOTS):
        raise LockError(f"{library.sku}: visual release needs low, oblique and overhead shots")
    used_paths = {"manifest.json"}
    review = _release_asset(root, commit, directory, manifest.get("review"), used_paths)
    canonical_hashes = {row.get("sha256") for row in (*library.assets.values(), *library._excluded.values())}
    canonical_hashes.update(library._retired_hashes)
    output = []
    for shot in shots:
        if shot.get("role", VISUAL_RELEASE_USAGE) not in (VISUAL_RELEASE_USAGE, "scene"):
            raise LockError(f"{library.sku}/{shot['id']}: unsupported visual release shot role")
        row = {"id": shot["id"]}
        for kind in ("image", "projection"):
            asset = _release_asset(root, commit, directory, shot.get(kind), used_paths, image=True)
            if asset["sha256"] in canonical_hashes:
                raise LockError(f"{library.sku}/{shot['id']}: visual release cannot relabel a catalog asset")
            row[kind] = asset
        output.append(row)
    return {"source": "github_product_visual_release", "release_id": release_id,
            "status": "pilot_approved", "usage": VISUAL_RELEASE_USAGE, "role": "scene", "sku": library.sku,
            "configuration": library.configuration, "baseline_version": library.version, "catalog_commit": commit,
            "library": library.pin, "assembled_mm": size, "review": review, "shots": output,
            "manifest": {"path": str(manifest_file), "sha256": hashlib.sha256(raw).hexdigest()}}


def main(argv=None, *, release_only=False):
    parser = argparse.ArgumentParser(prog="check_set.py visual-release" if release_only else None,
                                     description=__doc__)
    parser.add_argument("--sku", required=True)
    parser.add_argument("--root", help=f"Product repository checkout, defaults to {LIBRARY_ENV} or ~/Documents/UTA-Product")
    parser.add_argument("--configuration", help="Require this approved configuration")
    parser.add_argument("--baseline-version", help="Require this approved product package version")
    if release_only:
        parser.add_argument("visual_release", metavar="ID", help="Approved scene-workflow pilot ID")
        parser.set_defaults(lookup=False, asset=None)
    else:
        parser.add_argument("--lookup", action="store_true", help="Return the verified source decision")
        parser.add_argument("--asset", action="append", help="Select an asset ID, repeat to select multiple")
        parser.add_argument("--visual-release", metavar="ID", help="Read an approved scene-workflow pilot for this SKU")
    args = parser.parse_args(argv)
    if args.visual_release is not None and (args.lookup or args.asset):
        parser.error("--visual-release cannot be combined with --lookup or --asset")
    try:
        library, commit = resolve_product_source(args.sku, args.root, configuration=args.configuration,
                                                 baseline_version=args.baseline_version)
        if args.visual_release is not None:
            output = read_visual_release(library, args.visual_release)
        elif library is None:
            if not args.lookup:
                raise LockError(f"{args.sku}: exact SKU directory absent from verified GitHub main; use design manuscript intake")
            output = {"source": "design_manuscript", "sku": args.sku, "catalog_commit": commit}
        else:
            asset_ids = args.asset if args.lookup else args.asset or library.assets
            selected = {key: library.resolve(key) for key in (asset_ids or ())}
            output = {"source": "github_product", "sku": library.sku, "catalog_commit": commit,
                      "configuration": library.configuration, "baseline_version": library.version, "library": library.pin,
                      "dimensions_mm": library.dimensions_mm, "approval": library.approval, "assets": selected}
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except ArchivedProductError as exc:
        if args.lookup:
            print(json.dumps({"source": "github_product_archive", "sku": args.sku,
                              "catalog_commit": exc.commit, "status": "needs_approval",
                              "available_paths": exc.paths}, ensure_ascii=False, indent=2))
        print(f"Product library blocked: {exc}", file=sys.stderr)
        return 1
    except (LockError, TypeError, ValueError, OSError) as exc:
        print(f"Product library blocked: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
