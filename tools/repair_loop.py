"""Retry failed projected stills using the formal product and image gates."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from composition_preflight import composition_fingerprint
from product_lock import OWN_WORKFLOW, OWNER_REPO, RULES_VERSION, STYLE_SPATIAL_VERSIONS, check_file, digest
from scene_geometry import PREFLIGHT_SCHEMA, PROJECTED

REVIEW_ERRORS = (ValueError, OSError, KeyError, TypeError, AttributeError)
SCHEMA = "uta-static-repair/v1"


class RepairError(ValueError):
    """The repair inputs or adapter response cannot be verified."""


class LockedInputChanged(RepairError):
    """The original task or current accepted work was modified during a run."""


def read_object(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RepairError(f"{path}: expected a JSON object")
    return value


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def unchanged(path, expected):
    if not path.is_file() or path.read_bytes() != expected:
        raise LockedInputChanged(f"locked input changed during repair: {path}")


def reviewed_file(row, directory):
    if not isinstance(row, dict) or not isinstance(row.get("path"), str):
        raise RepairError("adapter must return a hashed absolute file reference")
    path = Path(row["path"])
    if not path.is_absolute() or not path.resolve().is_relative_to(directory.resolve()):
        raise RepairError(f"new candidate or receipt must be inside {directory}")
    if not path.is_file() or digest(path) != row.get("sha256"):
        raise RepairError(f"adapter file missing or changed: {path}")
    return path


class FormalGate:
    def __init__(self, lock, task, product_library=None):
        self.raw = read_object(lock)
        self.workflow = self.raw.get("workflow")
        version = self.raw.get("rules_version")
        if self.workflow in OWNER_REPO and self.workflow != OWN_WORKFLOW:
            raise RepairError(f"repair {self.workflow} locks with {OWNER_REPO[self.workflow]} at the task's pinned commit")
        supported = STYLE_SPATIAL_VERSIONS if self.workflow == "style" else (RULES_VERSION["video"],)
        if self.workflow not in {"video", "style"} or version not in supported:
            raise RepairError("repair requires a supported formal UTA Video or UTA Style lock")
        self.task = task
        self.library = product_library
        if self.workflow == "video":
            import gate_video

            self.api = gate_video
            self.doc = read_object(task)
            self.require(self.api.continuity(self.doc, "board"))
            self.api.load_formal_lock(self.doc, lock, product_library)
            if set(self.units) != {shot["id"] for shot in self.doc["shots"]}:
                raise RepairError("product lock units must match all storyboard shots")
            detail = self.doc["detail_lock"]
            if (detail.get("schema") != 1 or not self.api.valid_text(detail.get("board_version"))
                    or not isinstance(detail.get("components"), dict)
                    or set(detail.get("shots", {})) != set(self.units)):
                raise RepairError("record the storyboard version and each shot's component plan before repair")
        else:
            import check_set

            self.api = check_set
            self.cards = self.api.parse_task(self.api.read_text(task))
            self.api.formal_product_lock(*self.cards, lock, execution_unit="")

    @property
    def units(self):
        if not isinstance(self.raw.get("units"), dict) or not self.raw["units"]:
            raise RepairError("product lock must declare scene or image units")
        return self.raw["units"]

    @staticmethod
    def require(errors):
        if errors:
            raise RepairError("\n".join(errors))

    def style_lock(self, lock, unit=None):
        return self.api.formal_product_lock(*self.cards, lock, execution_unit=unit)

    def prepare(self, lock, unit, folder):
        if self.workflow == "video":
            data = self.api.load_formal_lock(self.doc, lock, self.library)
            plan = self.api.validate_plan(data, unit)
            detail = self.doc["detail_lock"]
            components = detail["shots"][unit].get("components")
            if not isinstance(components, dict) or set(components) != set(detail["components"]):
                raise RepairError(f"{unit}: classify all component visibility and states before repair")
        else:
            data = self.style_lock(lock, unit)
            plan = data["_style_scene_plans"].get(unit)
        if plan is None or plan.get("mode") != PROJECTED:
            raise RepairError(f"{unit}: automated repair requires the approved projected still route")
        inputs = [check_file(data, data["assets"][key]) for key in data["units"][unit]["references"]]
        payload = {
            "inputs": [{"path": str(path), "sha256": row["sha256"]} for path, row in zip(inputs, plan["inputs"])],
            "plan": {"path": str(check_file(data, data["units"][unit]["scene_geometry"]["plan"])),
                     "sha256": data["units"][unit]["scene_geometry"]["plan"]["sha256"]},
        }
        if plan.get("finish") == "whole_scene_redraw":
            payload["finish"] = plan["finish"]
        if self.workflow == "video":
            receipt = self.api.check_static_pre(self.doc, lock, unit, PROJECTED, inputs,
                                                product_library=self.library)
        else:
            receipt = {
                "schema": PREFLIGHT_SCHEMA, "workflow": self.workflow, "unit": unit,
                "sku": plan["sku"], "configuration": plan["configuration"],
                "baseline_version": plan["baseline_version"], "mode": PROJECTED,
                "plan_sha256": payload["plan"]["sha256"], "inputs": payload["inputs"],
            }
            fingerprint = composition_fingerprint(data, unit)
            if fingerprint is not None:
                receipt["composition_sha256"] = fingerprint
        preflight = folder / "preflight.json"
        write_json(preflight, receipt)
        payload["preflight"] = {"path": str(preflight), "sha256": digest(preflight)}
        return payload

    def split_style_exports(self, data, selected):
        from product_lock import check_exports, whole_scene_reference
        from review_form import expected_export_size, image_dimensions

        by_slot = {card.slot: card for card in self.cards[2]}
        mapping = {}
        for sid, row in selected.items():
            approvals = row.get("exports", [])
            card = by_slot[sid]
            expected = 2 if card.kind == "screen" and not whole_scene_reference(data, row) else 1
            if not isinstance(approvals, list) or len(approvals) != expected:
                raise RepairError(f"{sid}: missing or unexpected export variants")
            mapping[sid] = [check_file(data, record["artifact"]) for record in approvals]
            labels = ("电脑端 1464×600", "手机端 600×450") if expected == 2 else ("",)
            sizes = [expected_export_size(card, label, data) for label in labels]
            if any(sizes) and sorted(map(image_dimensions, mapping[sid])) != sorted(sizes):
                raise RepairError(f"{sid}: exported image dimensions differ from the required sizes {sizes}")
        check_exports({**data, "units": selected}, mapping)

    def validate_slot(self, lock, doc, unit):
        if self.workflow == "video":
            self.require(self.api.continuity(doc, "board", shot_id=unit))
            self.require(self.api.validate_details(doc, "board", formal=True, shot_id=unit))
            self.api.check_formal_video(doc, lock, "board", product_library=self.library, shot_id=unit)
        else:
            data = self.style_lock(lock, unit)
            self.split_style_exports(data, {unit: data["units"][unit]})

    def validate_series(self, lock, doc):
        if self.workflow == "video":
            self.require(self.api.continuity(doc, "board"))
            self.require(self.api.validate_details(doc, "board", formal=True))
            self.api.check_formal_video(doc, lock, "board", product_library=self.library)
        else:
            data = self.style_lock(lock)
            self.split_style_exports(data, data["units"])

    def apply(self, raw, doc, unit, response, folder, preflight):
        submission = response["submission"]
        reviewed_file(submission["output"], folder)
        result = read_object(reviewed_file(response["geometry_result"], folder))
        if result.get("preflight") != preflight["preflight"]:
            raise RepairError(f"{unit}: geometry result must use this attempt's formal preflight")
        reviewed_file(result["artifact"], folder)
        row = raw["units"][unit]
        row["submission"] = submission
        row["scene_geometry"]["result"] = response["geometry_result"]
        if self.workflow == "video":
            board = response["board"]
            row["board"] = board
            detail = doc["detail_lock"]
            detail["board_approved"] = False
            review = detail["shots"][unit]
            review.update(board_sha256=board["artifact"]["sha256"],
                          reviewer=board["reviewer"], verdict=board["verdict"])
            for name, component in review["components"].items():
                if component["visibility"] == "readable":
                    component["static_evidence"] = board["checks"][name]["evidence"]["path"]
        else:
            for record in response["exports"]:
                reviewed_file(record["artifact"], folder)
            row["exports"] = response["exports"]
            if submission["backend"] == "image25":
                reviewed_file(response["submission_record"], folder)
                row["submission_record"] = response["submission_record"]
            else:
                row.pop("submission_record", None)


def invoke(adapter, folder, payload):
    request = folder / "request.json"
    response = folder / "response.json"
    write_json(request, {"schema": SCHEMA, **payload, "response": str(response)})
    with (folder / "adapter.log").open("wb") as log:
        completed = subprocess.run([*adapter, str(request)], cwd=folder, stdout=log, stderr=subprocess.STDOUT)
    if completed.returncode:
        raise RepairError(f"adapter exited with code {completed.returncode}; see {folder / 'adapter.log'}")
    result = read_object(response)
    if result.get("schema") != SCHEMA:
        raise RepairError("adapter response has an unsupported schema")
    return result


def repair(gate, original_lock, output, adapter, attempts):
    output.mkdir(parents=True)
    # Keep the original lock directory as the reference base for existing relative paths.
    with tempfile.NamedTemporaryFile(prefix=f"{original_lock.stem}.repair-", suffix=".json",
                                    dir=original_lock.parent, delete=False) as stream:
        lock = Path(stream.name)
    doc = deepcopy(getattr(gate, "doc", None))
    raw = deepcopy(gate.raw)
    original = {path: path.read_bytes() for path in (original_lock, gate.task)}
    task = gate.task if doc is None else output / "storyboard.json"
    report = {"schema": SCHEMA, "status": "CHECKING", "workflow": gate.workflow,
              "candidate_lock": str(lock), "units": {}, "task": str(task)}
    report_path = output / "report.json"

    def save():
        write_json(lock, raw)
        if doc is not None:
            write_json(task, doc)
        write_json(report_path, report)

    def run_adapter(folder, **payload):
        checked = {path: path.read_bytes() for path in (lock, task)}
        if "preflight" in payload:
            preflight = Path(payload["preflight"]["path"])
            checked[preflight] = preflight.read_bytes()
        try:
            return invoke(adapter, folder, {
                "workflow": gate.workflow, "lock": str(lock), "task": str(task), **payload,
            })
        finally:
            for path, content in (checked | original).items():
                unchanged(path, content)

    try:
        save()
        for index, unit in enumerate(gate.units, 1):
            audit = report["units"][unit] = {"attempts": []}
            if gate.units[unit]["route"] == "derived":
                audit["status"] = "SERIES_CHECK_PENDING"
                continue
            try:
                gate.validate_slot(lock, doc, unit)
            except REVIEW_ERRORS as exc:
                issue = str(exc)
            else:
                audit["status"] = "KEPT"
                continue
            audit["initial_failure"] = issue
            audit["status"] = "FAILED"
            previous = None
            for number in range(1, attempts + 1):
                folder = output / f"unit-{index:03d}" / f"attempt-{number:02d}"
                folder.mkdir(parents=True)
                try:
                    preflight = gate.prepare(lock, unit, folder)
                except REVIEW_ERRORS as exc:
                    audit["preflight_failure"] = str(exc)
                    break
                record = {"request": str(folder / "request.json"), "attempt": number, "status": "RUNNING"}
                audit["attempts"].append(record)
                write_json(report_path, report)
                try:
                    reply = run_adapter(folder, phase="shot", unit=unit, attempt=number,
                                        failure=issue, previous_response=previous, **preflight)
                except LockedInputChanged:
                    raise
                except REVIEW_ERRORS as exc:
                    record.update(status="ADAPTER_FAILED", reason=str(exc))
                    break
                candidate = deepcopy(raw)
                candidate_doc = deepcopy(doc)
                try:
                    gate.apply(candidate, candidate_doc, unit, reply, folder, preflight)
                    write_json(lock, candidate)
                    gate.validate_slot(lock, candidate_doc, unit)
                except REVIEW_ERRORS as exc:
                    issue = str(exc)
                    previous = str(folder / "response.json")
                    record.update(status="REJECTED", reason=issue)
                    write_json(lock, raw)
                else:
                    raw, doc = candidate, candidate_doc
                    record["status"] = "PASSED"
                    audit["status"] = "REPAIRED"
                    save()
                    break
        if any(item["status"] == "FAILED" for item in report["units"].values()):
            report["status"] = "UNIT_CHECK_FAILED"
            return report

        try:
            gate.validate_series(lock, doc)
        except REVIEW_ERRORS as exc:
            if gate.workflow != "video":
                report.update(status="SERIES_CHECK_FAILED", reason=str(exc))
                return report
            folder = output / "series"
            folder.mkdir()
            try:
                reply = run_adapter(folder, phase="series", failure=str(exc))
                candidate_doc = deepcopy(doc)
                candidate_doc["detail_lock"]["board_joins"] = reply["board_joins"]
                gate.validate_series(lock, candidate_doc)
                doc = candidate_doc
            except LockedInputChanged:
                raise
            except REVIEW_ERRORS as review_error:
                report.update(status="SERIES_CHECK_FAILED", reason=str(review_error), initial_failure=str(exc))
                return report

        for path, content in original.items():
            unchanged(path, content)
        for audit in report["units"].values():
            if audit["status"] == "SERIES_CHECK_PENDING":
                audit["status"] = "KEPT"
        report["status"] = "PASSED"
    except LockedInputChanged as exc:
        report.update(status="INPUT_CHANGED", reason=str(exc))
    finally:
        save()
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True, help="original current-version product lock")
    parser.add_argument("--task", type=Path, required=True, help="original shot manifest or UTA-TASK")
    parser.add_argument("--out", type=Path, required=True, help="new directory for attempts and audit")
    parser.add_argument("--adapter", required=True, help="approved local runner executable")
    parser.add_argument("--adapter-arg", action="append", default=[], help="fixed executable argument, repeatable")
    parser.add_argument("--max-attempts", type=int, default=3, help="image attempts per failed unit, including first")
    parser.add_argument("--product-library", type=Path, help="Video product-library path if required by the lock")
    args = parser.parse_args(argv)
    if not 1 <= args.max_attempts <= 10:
        parser.error("--max-attempts must be between 1 and 10")
    executable = shutil.which(args.adapter)
    if not executable:
        parser.error("adapter executable is missing or not executable")
    lock, task, output = (path.resolve() for path in (args.lock, args.task, args.out))
    library = args.product_library.resolve() if args.product_library else None
    try:
        report = repair(FormalGate(lock, task, library), lock, output,
                        [str(Path(executable).resolve()), *args.adapter_arg], args.max_attempts)
    except REVIEW_ERRORS as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
    print(f'{report["status"]} {output / "report.json"}')
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    sys.exit(main())
