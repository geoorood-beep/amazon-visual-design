"""Build the review form (UTA_STYLE.md 4.5) after a round of images is done.

Usage (Codex, UTA_STYLE.md 3.2 step 10):

    python tools/review_form.py --task outputs/task.md --report outputs/report.md

It reads the task sheet (what each card asked for), finds the newest output
file of every card under outputs/<product>/ by the names check_card.py prints,
optionally reads the report (V1-V5 lines and the picture description), and
writes one self-contained page outputs/<product>/review_vNN.html from
grok/review_template.html. Images are embedded as JPEG previews (long edge
1024 px, quality 80) so the page stays a few MB and opens in chat previews;
each figure also links the original file by relative path. Pass --full to
embed the originals as before, or --link to reference them by path only.

The person reviewing writes a suggestion only under images that need work;
anything left blank passes. The page turns that into a UTA-REVIEW v1 block
for Grok, which edits the cards and sends a patch task back to Codex.

Standard library only. Previews use Pillow when it is installed, otherwise
macOS `sips`; with neither, the original is embedded and a warning printed.
"""
import argparse
import base64
import datetime
import hashlib
import io
import json
import os
import re
from workflow_gate import strict_version
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_set  # noqa: E402

ROOT = os.path.dirname(HERE)
TEMPLATE = os.path.join(ROOT, "grok", "review_template.html")
SHEET_RE = re.compile(r'(<script id="sheet" type="application/json">)(.*?)(</script>)', re.S)
IMAGE_EXT = ("png", "jpg", "jpeg", "webp")
MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
FACT_ROW = re.compile(r"^\|\s*(F\d+)\s*\|\s*([^|]*)\|")
KIND_LABEL = {"main": "主图", "sub": "副图", "panel": "A+ 小格"}
PREVIEW_EDGE = 1024
PREVIEW_QUALITY = 80
WARNINGS = []


def newest(folder, stem, suffix=""):
    """Newest '<stem><suffix>_vNN.<ext>' in folder, or None."""
    if not os.path.isdir(folder):
        return None
    pattern = re.compile(re.escape(stem + suffix) + r"_v(\d+)\.(%s)$" % "|".join(IMAGE_EXT), re.I)
    best = None
    for name in os.listdir(folder):
        m = pattern.match(name)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), name)
    return os.path.join(folder, best[1]) if best else None


def card_images(card, folder):
    stem = os.path.splitext(os.path.basename(card.path))[0]
    if card.kind == "screen":
        pairs = [("电脑端 1464×600", newest(folder, stem, "_desktop_1464x600")),
                 ("手机端 600×450", newest(folder, stem, "_mobile_600x450"))]
        found = [(label, path) for label, path in pairs if path]
        if found:
            return found
    single = newest(folder, stem)
    return [("成图", single)] if single else []


def data_uri(data, mime):
    return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))


def preview_bytes(path, edge=PREVIEW_EDGE, quality=PREVIEW_QUALITY):
    """JPEG bytes of path shrunk to fit edge x edge (never enlarged), or None."""
    try:
        from PIL import Image
    except ImportError:
        Image = None
    if Image is not None:
        try:
            with Image.open(path) as im:
                im.thumbnail((edge, edge))
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    flat = Image.new("RGB", im.size, (255, 255, 255))
                    flat.paste(im, mask=im.split()[-1])
                    im = flat
                elif im.mode != "RGB":
                    im = im.convert("RGB")
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=quality, optimize=True)
                return buf.getvalue()
        except OSError:
            return None
    if shutil.which("sips"):
        dims = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                              capture_output=True, text=True).stdout
        sizes = [int(n) for n in re.findall(r"pixel(?:Width|Height):\s*(\d+)", dims)]
        cmd = ["sips", "-s", "format", "jpeg", "-s", "formatOptions", str(quality)]
        if sizes and max(sizes) > edge:
            cmd += ["-Z", str(edge)]
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "preview.jpg")
            done = subprocess.run(cmd + [path, "--out", out], capture_output=True)
            if done.returncode == 0 and os.path.isfile(out):
                with open(out, "rb") as fh:
                    return fh.read()
    return None


def rel(path, out_path):
    return os.path.relpath(path, os.path.dirname(os.path.abspath(out_path))).replace(os.sep, "/")


def image_src(path, out_path, mode="preview"):
    """mode: 'preview' (embedded JPEG preview), 'full' (embedded original), 'link' (relative path)."""
    if mode == "link":
        return rel(path, out_path)
    if mode == "preview":
        data = preview_bytes(path)
        if data is not None:
            return data_uri(data, "image/jpeg")
        WARNINGS.append("no preview for %s (Pillow and sips unavailable or failed); embedded the original"
                        % os.path.basename(path))
    ext = path.rsplit(".", 1)[-1].lower()
    with open(path, "rb") as fh:
        return data_uri(fh.read(), MIME.get(ext, "image/png"))


def load_facts(root, product):
    facts = {}
    path = os.path.join(root, "products", product, "PRODUCT.md")
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                m = FACT_ROW.match(line)
                if m:
                    facts[m.group(1)] = m.group(2).strip()
    return facts


def parse_report(text):
    """{slot: {'result', 'seen', 'checks', 'panels'}} from a 4.4 report."""
    blocks, slot = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        m = re.match(r"^图位[:：]\s*([A-Za-z0-9]+)", line)
        if m:
            slot = m.group(1)
            blocks[slot] = {"result": "", "seen": "", "checks": [], "panels": ""}
            continue
        if slot is None or not line:
            continue
        b = blocks[slot]
        if re.match(r"^V\d", line) or line.startswith("生成次数"):
            b["checks"].append(line)
        elif line.startswith("画面说明"):
            b["seen"] = re.split(r"[:：]", line, 1)[1].strip()
        elif line.startswith("小格"):
            b["panels"] = re.split(r"[:：]", line, 1)[1].strip()
            b["checks"].append(line)
        elif line.startswith("汇总"):
            slot = None
    for b in blocks.values():
        failed = [c.split()[0] for c in b["checks"] if re.match(r"^V\d", c) and re.search(r"不合格|不通过|未通过", c)]
        b["result"] = ("候选（%s 没过）" % "、".join(failed)) if failed else ("通过" if b["checks"] else "")
    return blocks


def panel_result(blocks, slot):
    module = re.match(r"(P\d)", slot).group(1)
    panels = blocks.get(module, {}).get("panels", "")
    m = re.search(re.escape(slot) + r"\s*([^，,；;]+)", panels)
    if not m:
        return {}
    status = m.group(1).strip()
    return {"result": status if "通过" in status else "候选（%s）" % status, "seen": "", "checks": []}


def has(v):
    return bool(v) and v.strip().lower() != "none"


def load_blind(folder):
    """Results of tools/blind_check.py for this product, by image file name (UTA_STYLE.md 4.7)."""
    path = os.path.join(folder, "blind_check.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError:
        WARNINGS.append("blind_check.json is not valid JSON; independent check results left out")
        return {}


def blind_summary(blind, paths):
    """What the independent check said about this card's images: wrong answers first."""
    found = [blind[os.path.basename(p)] for p in paths if os.path.basename(p) in blind]
    if not found:
        return {}
    fails, hints, right, unseen = [], [], 0, False
    for e in found:
        if e.get("seen") is False:
            unseen = True
        for r in e.get("results", []):
            if r.get("hint") and r.get("verdict") == "错":
                hints.append({"image": os.path.basename(e.get("image", "")), "id": r.get("id"), "question": r.get("question"),
                              "answer": r.get("answer"), "expect": r.get("expect", [])})
            if not r.get("counts"):
                continue
            if r.get("verdict") in ("错", "无效", "没答"):
                fails.append({"image": os.path.basename(e.get("image", "")), "id": r.get("id"), "question": r.get("question"),
                              "answer": r.get("answer"), "expect": r.get("expect", [])})
            elif r.get("verdict") == "对":
                right += 1
    return {"ran": True, "fail": fails, "hints": hints, "right": right, "unseen": unseen}


def entry(card, facts, blocks, folder, out_path, mode, blind=None, images=None):
    f = card.f
    imgs = card_images(card, folder) if images is None else images
    kind = KIND_LABEL.get(card.kind, "")
    if card.kind == "screen":
        kind = "A+ 单场景" if card.module == "scene" else "A+ 模块"
    pet = f("pet")
    person = f("human_action") if has(f("human_action")) else ""
    if has(f("person_id")) and f("person_id").strip() != "hands":
        person = (f("person_id") + " " + person).strip()
    codex = blocks.get(card.slot) or (panel_result(blocks, card.slot) if card.kind == "panel" else {})
    fact = f("selling_point")
    return {
        "slot": card.slot, "card": card.path, "kind": kind,
        "module": card.module if card.kind == "screen" and card.module != "scene" else "",
        "fact": fact if has(fact) else "", "fact_text": facts.get(fact, ""),
        "story": f("story") if has(f("story")) else "", "evidence": f("evidence") if has(f("evidence")) else "",
        "scene": f("scene") if has(f("scene")) else "", "pet": pet if has(pet) else "", "person": person,
        "lens": f("lens") if has(f("lens")) and f("lens") != "standard" else "",
        "shot": {"size": f("shot_size"), "camera": f("camera"), "view": f("product_view"), "light": f("light_setup")},
        "eyebrow": f("eyebrow"), "headline": f("headline"), "subtitle": f("subtitle"),
        "hero": f("hero_number"), "label": f("label"), "fix": f("fix") if has(f("fix")) else "",
        "codex": {"result": codex.get("result", ""), "seen": codex.get("seen", ""), "checks": codex.get("checks", [])},
        "blind": blind_summary(blind or {}, [path for _label, path in imgs]),
        "images": [{"label": label, "name": os.path.basename(path), "src": image_src(path, out_path, mode),
                    "full": rel(path, out_path)}
                   for label, path in imgs],
    }


def next_form(folder):
    taken = [int(m.group(1)) for m in (re.match(r"review_v(\d+)\.html$", n) for n in
             (os.listdir(folder) if os.path.isdir(folder) else [])) if m]
    n = max(taken) + 1 if taken else 1
    return os.path.join(folder, "review_v%02d.html" % n), n


def formal_images(lock, cards, folder):
    """Use the approved raw scene master or the requested listing exports."""
    from product_lock import LockError, check_exports, check_file, whole_scene_reference

    chosen = {}
    try:
        for card in cards:
            unit = lock["units"][card.slot]
            if whole_scene_reference(lock, unit):
                approvals = unit.get("exports")
                if not isinstance(approvals, list) or len(approvals) != 1 or not isinstance(approvals[0], dict):
                    raise LockError(f"{card.slot}: 需要一张审核通过的原生整图")
                images = [("整图重绘原稿", str(check_file(lock, approvals[0].get("artifact"))))]
            else:
                images = card_images(card, folder)
                expected = 2 if card.kind == "screen" else 1
                if len(images) != expected:
                    raise LockError("%s 正式成图缺失，A+ 整屏需有电脑端和手机端两个版本" % card.slot)
            chosen[card.slot] = images
        check_exports(lock, {slot: [path for _label, path in images] for slot, images in chosen.items()})
    except LockError as exc:
        raise check_set.TaskError(str(exc)) from exc
    return chosen


def image_dimensions(path):
    try:
        from PIL import Image
    except ImportError:
        if shutil.which("sips"):
            result = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                                    capture_output=True, text=True)
            size = re.findall(r"pixel(?:Width|Height):\s*(\d+)", result.stdout)
            if result.returncode == 0 and len(size) == 2:
                return tuple(int(n) for n in size)
        raise check_set.TaskError("无法确认正式原图尺寸，需要 Pillow 或可运行的 sips")
    with Image.open(path) as im:
        observed = im.size
        if im.format not in ("PNG", "JPEG"):
            raise check_set.TaskError("正式交付使用 PNG 或 JPEG：%s" % path)
        im.verify()
        return observed


def expected_export_size(card, label, lock=None):
    if lock:
        from product_lock import whole_scene_reference

        unit = lock["units"][card.slot]
        if whole_scene_reference(lock, unit):
            return tuple(unit["composition"]["frame"])
    if card.kind == "main":
        return (3840, 3840)
    if card.kind == "sub":
        return (3840, 4800)
    if card.kind == "screen":
        return (1464, 600) if label == "电脑端 1464×600" else (600, 450)
    return None  # The panel is a reviewed source rather than a standalone listing upload.


def validate_export_size(path, expected):
    if expected is None:
        return
    if Path(path).suffix.lower() not in (".png", ".jpg", ".jpeg"):
        raise check_set.TaskError("正式交付使用 PNG 或 JPEG：%s" % path)
    actual = image_dimensions(path)
    if actual != expected:
        raise check_set.TaskError("%s 尺寸为 %d×%d，要求 %d×%d" % (Path(path).name, *actual, *expected))


def package_delivery(delivery_dir, lock, cards, chosen):
    """Stage approved listing bytes and publish the new directory after every digest matches."""
    from product_lock import check_file, whole_scene_reference

    dest = Path(delivery_dir).expanduser().absolute()
    if dest.exists() or dest.is_symlink():
        raise check_set.TaskError("交付目录必须为新目录：%s" % dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".uta_delivery_", dir=dest.parent) as work:
        staged = Path(work) / "delivery"
        staged.mkdir()
        delivered = []
        reports = {}
        for card in cards:
            unit = lock["units"][card.slot]
            redraw = whole_scene_reference(lock, unit)
            if card.kind == "panel" and not redraw:
                continue
            by_path = {check_file(lock, approval["artifact"]): approval for approval in unit["exports"]}
            for label, path in chosen[card.slot]:
                path = Path(path).resolve()
                raw = path.read_bytes()
                sha = hashlib.sha256(raw).hexdigest()
                approval = by_path.get(path)
                if approval is None or sha != approval["artifact"]["sha256"]:
                    raise check_set.TaskError("%s 的正式成图在验收后已改变" % path.name)
                report_record = None
                if strict_version("style", lock.get("rules_version")):
                    from workflow_gate import GateError, comparison_report, requires_comparison_report, review_image
                    try:
                        reviewer = review_image(path, sha, lock["producer"], approval.get("actual_review"),
                                                lambda ref: check_file(lock, ref))
                        if reviewer != approval.get("reviewer"):
                            raise GateError("actual-image reviewer differs from export sign-off")
                        if requires_comparison_report("style", lock.get("rules_version")):
                            report, report_sha = comparison_report(approval["actual_review"], sha,
                                                                  lambda ref: check_file(lock, ref))
                            if report_sha not in reports:
                                report_name = f"comparison-{report_sha}.html"
                                report_bytes = report.read_bytes()
                                if hashlib.sha256(report_bytes).hexdigest() != report_sha:
                                    raise GateError("comparison report changed during delivery")
                                (staged / report_name).write_bytes(report_bytes)
                                reports[report_sha] = {"path": report_name, "sha256": report_sha}
                            report_record = reports[report_sha]
                    except GateError as exc:
                        raise check_set.TaskError(f"{card.slot}/{label}: {exc}") from exc
                target = staged / (f"{card.slot}-redraw.png" if redraw else path.name)
                with target.open("xb") as fh:
                    fh.write(raw)
                size = expected_export_size(card, label, lock)
                validate_export_size(target, size)
                entry = {"slot": card.slot, "variant": label, "path": target.name, "size": size, "sha256": sha}
                if report_record:
                    entry["comparison_report"] = report_record
                if redraw:
                    entry["finish"] = "whole_scene_redraw"
                if (unit["route"] == "reference" and unit.get("scene_geometry")
                        and unit.get("composition", {}).get("spatial") and "export_transform" in approval):
                    source = approval["candidate"]
                    if source["sha256"] != sha:
                        crop = approval["export_transform"]["crop"]
                        entry.update(native_size=image_dimensions(check_file(lock, source)), crop=crop,
                                     resampled=size != (crop[2] - crop[0], crop[3] - crop[1]))
                delivered.append(entry)
        manifest = {k: lock[k] for k in ("sku", "product_key", "configuration", "baseline_version", "rules_version")}
        manifest["files"] = delivered
        (staged / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
        if dest.exists() or dest.is_symlink():
            raise check_set.TaskError("交付目录必须为新目录：%s" % dest)
        staged.rename(dest)
    return str(dest)


def build(task_path, report_path=None, out_path=None, link=False, root=ROOT, template=TEMPLATE, mode=None,
          product_lock=None, delivery_dir=None):
    """mode: 'preview' (default), 'full' or 'link'; link=True stays as an alias for mode='link'."""
    mode = mode or ("link" if link else "preview")
    with open(task_path, encoding="utf-8-sig") as fh:
        version, header, cards = check_set.parse_task(fh.read())
    lock = check_set.formal_product_lock(version, header, cards, product_lock)
    if delivery_dir and not lock:
        raise check_set.TaskError("--delivery-dir 需要正式产品锁定清单")
    product = header["product"]
    folder = os.path.join(root, "outputs", product)
    chosen = formal_images(lock, cards, folder) if lock else {}
    if lock:
        for card in cards:
            for label, path in chosen[card.slot]:
                validate_export_size(path, expected_export_size(card, label, lock))
    if out_path:
        m = re.search(r"review_v(\d+)\.html$", out_path)
        round_no = int(m.group(1)) if m else 1
    else:
        out_path, round_no = next_form(folder)
    blocks = {}
    if report_path and os.path.isfile(report_path):
        with open(report_path, encoding="utf-8-sig") as fh:
            blocks = parse_report(fh.read())
    facts = load_facts(root, product)
    blind = load_blind(folder)
    items = [entry(c, facts, blocks, folder, out_path, mode, blind, images=chosen.get(c.slot)) for c in cards]
    data = {
        "product": product, "round": round_no,
        "blind_flagged": [it["slot"] for it in items if it["blind"] and (it["blind"]["fail"] or it["blind"]["unseen"])],
        "form": os.path.relpath(out_path, root).replace(os.sep, "/"),
        "task": os.path.relpath(task_path, root).replace(os.sep, "/"),
        "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "items": items,
    }
    if lock:
        data["product_lock"] = {"baseline_version": lock["baseline_version"], "configuration": lock["configuration"],
                                "status": "verified"}
    with open(template, encoding="utf-8") as fh:
        page = fh.read()
    payload = json.dumps(data, ensure_ascii=False, indent=1).replace("</", "<\\/")
    page, count = SHEET_RE.subn(lambda m: m.group(1) + "\n" + payload + "\n" + m.group(3), page, count=1)
    if count != 1:
        raise check_set.TaskError("模板里找不到 id 为 sheet 的 JSON：%s" % template)
    if delivery_dir:
        data["delivery_dir"] = package_delivery(delivery_dir, lock, cards, chosen)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(page)
    return out_path, data


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the review form (UTA_STYLE.md 4.5).")
    parser.add_argument("--task", default="outputs/task.md", help="task sheet of this round")
    parser.add_argument("--report", default="outputs/report.md", help="this round's report (4.4), optional")
    parser.add_argument("--out", help="output page; default outputs/<product>/review_vNN.html")
    parser.add_argument("--product-lock", help="核对正式成图的产品锁定清单 JSON")
    parser.add_argument("--delivery-dir", help="仅复制验收合格成图到该新目录，另写 SHA-256 清单")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--link", action="store_true", help="link images by relative path instead of embedding")
    how.add_argument("--full", action="store_true", help="embed the original images instead of JPEG previews")
    args = parser.parse_args(argv)
    mode = "link" if args.link else ("full" if args.full else "preview")
    del WARNINGS[:]
    try:
        out_path, data = build(args.task, args.report, args.out, mode=mode,
                               product_lock=args.product_lock, delivery_dir=args.delivery_dir)
    except (OSError, ValueError, check_set.TaskError) as exc:
        print("REVIEW FORM ERROR: %s" % exc)
        return 1
    missing = [it["slot"] for it in data["items"] if not it["images"]]
    print("REVIEW FORM %s  round %d  cards %d  with images %d  size %.1f MB" % (
        os.path.relpath(out_path, ROOT).replace(os.sep, "/"), data["round"], len(data["items"]),
        len(data["items"]) - len(missing), os.path.getsize(out_path) / 1048576.0))
    for warning in WARNINGS:
        print("! %s" % warning)
    if missing:
        print("no image: %s" % ", ".join(missing))
    if data.get("product_lock"):
        print("PRODUCT LOCK verified for the exact reviewed output files")
    if data.get("delivery_dir"):
        print("DELIVERY %s" % data["delivery_dir"])
    print("Add this line at the end of the report: 验收表单：%s" % data["form"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
