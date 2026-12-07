"""Strict UTA intake and evidence checks. Operator verifies the conversation source."""
import hashlib
import json
import math
import re
import shutil
import subprocess
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

class GateError(ValueError):
    pass

def require(condition, message):
    if not condition:
        raise GateError(message)

def strict_version(workflow, version):
    ranges = {"style": (3, 73), "video": (1, 40)}
    match = re.fullmatch(r"(\d+)\.(\d+)", str(version))
    return bool(match and tuple(map(int, match.groups())) >= ranges[workflow])

def digest_payload(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def text(value):
    return isinstance(value, str) and bool(value.strip())

def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed
    except (AttributeError, ValueError, OverflowError):
        pass
    raise GateError("approval must have a valid timezone-aware timestamp")

def response(entry, owner, subject, after=None, *, explicit=False):
    require(isinstance(entry, dict), "missing confirmation receipt")
    require(text(owner) and entry.get("author_id") == owner, "confirmation needs the same verified user")
    require(entry.get("decision") == "confirmed" and entry.get("subject_sha256") == digest_payload(subject),
            "user confirmation is missing or is for a different version")
    ids = [entry.get(k) for k in ("room_id", "proposal_id", "reply_id")]
    if explicit and entry.get("source") == "explicit_instruction":
        require(text(ids[0]) and text(ids[2]) and ids[1] is None and entry.get("reply_to_id") is None,
                "explicit mode selection must cite its real original message")
    else:
        require(all(map(text, ids)) and ids[1] != ids[2] and entry.get("reply_to_id") == ids[1],
                "confirmation must cite the actual proposal and reply")
    at = timestamp(entry.get("at"))
    if after is not None:
        require(at > after, "confirmation stages are out of order")
    return at

def style_subject(header, cards):
    return {"header": header, "cards": [{"path": c.path, "fields": c.fields, "references": c.refs} for c in cards]}

def check_intake(record, workflow, subject, *, route=None, board=None):
    require(isinstance(record, dict) and record.get("mode") == "uta", "select UTA before using a formal gate")
    require(text(record.get("task_id")) and re.fullmatch(r"[0-9a-f]{40}", str(record.get("rules_commit", "")))
            and set(record["rules_commit"]) != {"0"}, "record task ID and pinned Git commit")
    owner = record.get("owner_id")
    mode = {"task_id": record["task_id"], "mode": "uta", "workflow": workflow}
    t0 = response(record.get("mode_confirmation"), owner, mode, explicit=True)
    choices = record.get("choices")
    keys = ({"style", "selling_points", "scope", "story", "mood", "per_image", "hero_shots"} if workflow == "style"
            else {"sku", "placement", "format", "style", "selling_points", "content_type", "spec"})
    require(isinstance(choices, dict) and keys <= set(choices), "missing formal UTA choice fields")
    require(all(text(choices[k]) or isinstance(choices[k], (dict, list)) and bool(choices[k])
                for k in keys - {"selling_points"}), "blank formal UTA choice fields")
    points = choices["selling_points"]
    require(isinstance(points, list) and all(map(text, points)), "selling_points must be a selected list; use [] for appearance only")
    require(bool(points) or choices.get("appearance_only") is True, "empty selling points must be explicitly appearance-only")
    t1 = response(record.get("choices_confirmation"), owner, {"mode": mode, "choices": choices}, t0)
    approved = {"mode": mode, "choices": choices, "approved_content": subject}
    t2 = response(record.get("content_confirmation"), owner, approved, t1)
    entries = [record["mode_confirmation"], record["choices_confirmation"], record["content_confirmation"]]
    if workflow == "video":
        require(route in {"storyboard_codex", "glb_direct"} and record.get("route") == route,
                "choose a matching production route after script confirmation")
        route_payload = {"content_sha256": digest_payload(approved), "route": route}
        t3 = response(record.get("route_confirmation"), owner, route_payload, t2)
        entries.append(record["route_confirmation"])
        if board is not None:
            response(record.get("board_confirmation"), owner, {"route": route_payload, "board": board}, t3)
            entries.append(record["board_confirmation"])
    require(len({row["room_id"] for row in entries}) == 1 and len({row["reply_id"] for row in entries}) == len(entries),
            "approval receipts must be distinct and come from the same conversation")

IMAGE_CHECKS = {"product_geometry", "scale_contact", "style_light_depth", "detail", "placement_crop"}
VIDEO_CHECKS = {"product_geometry", "scale_contact", "style_light_depth", "details_states", "motion", "cuts", "placement_crop"}

def image_size(path):
    try:
        from PIL import Image
    except ImportError as exc:
        raise GateError("formal image review requires Pillow") from exc
    try:
        with Image.open(path) as img:
            img.load()
            return img.size
    except (OSError, ValueError, SyntaxError) as exc:
        raise GateError(f"undecodable review image: {Path(path).name}") from exc

def review_record(review, sha, producer, checks, evidence_file):
    require(isinstance(review, dict) and review.get("artifact_sha256") == sha, "review must bind the actual artifact")
    reviewer = review.get("reviewer")
    require(text(reviewer) and text(producer) and reviewer.strip().casefold() != producer.strip().casefold(),
            "independent reviewer required")
    records = review.get("checks")
    require(isinstance(records, dict) and checks <= set(records), "missing required visual review checks")
    for key in checks:
        row = records[key]
        require(isinstance(row, dict) and row.get("result") == "pass" and text(row.get("location"))
                and text(row.get("observation")), f"{key}: missing or unverified observation")
        image_size(evidence_file(row.get("evidence")))
    return reviewer

class ReviewedArtifacts(HTMLParser):
    """Collect the reviewed artifact hashes declared in an HTML report."""

    def __init__(self):
        super().__init__()
        self.hashes = set()
        self.image_count = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("name") == "uta-reviewed-sha256":
            self.hashes.add(attributes.get("content"))
        if tag == "img" and (attributes.get("src") or "").startswith("data:image/"):
            self.image_count += 1


def requires_comparison_report(workflow, version):
    match = re.fullmatch(r"(\d+)\.(\d+)", str(version))
    threshold = {"style": (3, 75), "video": (1, 43)}[workflow]
    return bool(match and tuple(map(int, match.groups())) >= threshold)


def comparison_report(review, artifact_sha, evidence_file):
    ref = review.get("comparison_report") if isinstance(review, dict) else None
    require(isinstance(ref, dict), "missing side-by-side comparison report")
    report = Path(evidence_file(ref))
    require(report.suffix.lower() in {".html", ".htm"}, "comparison report must be HTML")
    parser = ReviewedArtifacts()
    try:
        parser.feed(report.read_text(encoding="utf-8"))
        parser.close()
    except (OSError, UnicodeError) as exc:
        raise GateError("comparison report could not be read") from exc
    require(artifact_sha in parser.hashes, "comparison report does not bind the reviewed artifact")
    require(parser.image_count >= 2, "comparison report must embed both reference and actual images")
    return report, ref["sha256"]


def review_image(path, sha, producer, review, evidence_file):
    image_size(path)
    return review_record(review, sha, producer, IMAGE_CHECKS, evidence_file)

def _run(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GateError("could not finish decoding the actual video") from exc
    require(result.returncode == 0, "actual video could not be opened or decoded")
    return result.stdout

def probe_video(path):
    probe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
    require(probe and ffmpeg, "formal video review requires ffprobe and ffmpeg")
    raw = _run([probe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)])
    info = json.loads(raw)
    streams = info.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    require(bool(videos), "delivery has no real video stream")
    v = videos[0]
    try:
        duration = float(v.get("duration") or info.get("format", {}).get("duration", 0))
    except ValueError as exc:
        raise GateError("video duration is not readable") from exc
    require(math.isfinite(duration) and duration > 0 and v.get("width", 0) > 0 and v.get("height", 0) > 0,
            "invalid decoded video dimensions or duration")
    _run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-map", f"0:{v['index']}",
          "-map", "0:a?", "-f", "null", "-"])
    return {"duration": duration, "size": [v["width"], v["height"]],
            "has_audio": any(s.get("codec_type") == "audio" for s in streams)}

def review_video(path, sha, producer, review, spec, evidence_file, shots=None):
    checks = VIDEO_CHECKS | ({"audio"} if spec.get("audio") == "required" else set())
    require(spec.get("audio") in {"required", "silent"}, "specify required sound or silent video")
    reviewer = review_record(review, sha, producer, checks, evidence_file)
    actual = probe_video(path)
    if "duration_s" in spec:
        require(type(spec["duration_s"]) in (int, float) and abs(actual["duration"]-spec["duration_s"]) <= 0.15,
                "decoded duration differs from the approved duration")
    require(spec.get("size") == actual["size"], "decoded size differs from approved placement")
    require(actual["has_audio"] == (spec["audio"] == "required"), "delivered audio differs from approved specification")
    require(review.get("full_playback") is True and review.get("actual_size") == actual["size"],
            "independent real playback must be logged at the actual size")
    locations = review.get("shot_checks")
    if shots is not None:
        require(isinstance(locations, dict) and set(locations) == set(shots), "every retained shot needs an actual playback check")
        previous_middle = -1
        for sid in shots:
            row = locations[sid]
            require(isinstance(row, dict) and row.get("result") == "pass" and text(row.get("observation")),
                    f"{sid}: actual playback is unverified")
            sample = row.get("seconds")
            require(isinstance(sample, list) and len(sample) == 3
                    and all(type(t) in (float, int) and 0 <= t < actual["duration"] for t in sample)
                    and sample[0] < sample[1] < sample[2], f"{sid}: require three actual start/middle/end times")
            require(sample[1] > previous_middle, f"{sid}: actual playback checks are out of shot order")
            previous_middle = sample[1]
            image_size(evidence_file(row.get("evidence")))
    if spec["audio"] == "required":
        require(review.get("sound_listened") is True, "actual audio listening is missing")
    return reviewer
