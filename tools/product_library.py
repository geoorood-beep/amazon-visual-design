"""Read approved SKU assets from the private product repository checkout."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

from product_lock import LockError, check_file

LIBRARY_ENV = "UTA_PRODUCT_LIBRARY"
LIBRARY_SKUS = {"PW002-S"}
SKU_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
GITHUB_ORIGIN = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/|git://github\.com/)geoorood-beep/product(?:\.git)?/?", re.IGNORECASE)


def _git(root, *args):
    try:
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise LockError("Product library requires a readable Git checkout of geoorood-beep/product") from exc


def _asset_role(asset):
    if asset["role"] == "appearance":
        return "detail"
    if asset["role"] == "capture" and asset.get("file_origin") == "video_frame":
        return "state"
    return asset["role"]


class ProductLibrary:
    def __init__(self, root, sku):
        index_path = root / sku / "asset-index.json"
        git_root = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve()
        origin = _git(root, "remote", "get-url", "origin").decode("utf-8").strip()
        if git_root != root or not GITHUB_ORIGIN.fullmatch(origin):
            raise LockError("Product library root must be the geoorood-beep/product checkout")
        self.git_commit = _git(root, "rev-parse", "HEAD").decode("ascii").strip()
        entry = f"{sku}/asset-index.json"
        raw = index_path.read_bytes()
        if raw != _git(root, "show", f"{self.git_commit}:{entry}"):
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

    def resolve(self, asset_id):
        row = self.assets.get(asset_id)
        if row is None:
            raise LockError(f"{self.sku}/{asset_id}: unknown or provenance-only product asset")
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


def load_product_library(sku, root=None):
    """Require the canonical bundle for registered SKUs and retain other existing workflows."""
    if not isinstance(sku, str) or not SKU_PATTERN.fullmatch(sku):
        raise LockError("Product library requires an exact SKU")
    if sku.upper() in LIBRARY_SKUS and sku not in LIBRARY_SKUS:
        raise LockError(f"Use the exact product library SKU {sku.upper()}")
    configured_root = root or os.getenv(LIBRARY_ENV)
    if not configured_root:
        if sku in LIBRARY_SKUS:
            raise LockError(f"{sku}: set {LIBRARY_ENV} to the approved product repository checkout")
        return None
    root = Path(configured_root).expanduser().resolve()
    index = root / sku / "asset-index.json"
    if not index.is_file():
        if sku in LIBRARY_SKUS:
            raise LockError(f"{sku}: approved product library index not found in the checkout")
        return None
    return ProductLibrary(root, sku)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sku", required=True)
    parser.add_argument("--root", help=f"Product repository checkout, defaults to {LIBRARY_ENV}")
    parser.add_argument("--asset", action="append", help="Select an asset ID, repeat to select multiple")
    args = parser.parse_args(argv)
    try:
        library = load_product_library(args.sku, args.root)
        if library is None:
            raise LockError(f"{args.sku}: no approved library entry; use its existing intake")
        selected = {key: library.resolve(key) for key in (args.asset or library.assets)}
        output = {"sku": library.sku, "configuration": library.configuration,
                  "baseline_version": library.version, "library": library.pin,
                  "dimensions_mm": library.dimensions_mm, "approval": library.approval,
                  "assets": selected}
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except (LockError, TypeError, ValueError, OSError) as exc:
        print(f"Product library blocked: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
