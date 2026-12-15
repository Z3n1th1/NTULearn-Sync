"""Rebuild bilingual obligations from the durable, in-scope download manifests."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import errno
import json
import os
from pathlib import Path
from time import sleep

try:
    from zoneinfo import ZoneInfo
    SGT = ZoneInfo("Asia/Singapore")
except Exception:
    SGT = timezone(timedelta(hours=8))
POLICY_EFFECTIVE = "2026-11-18"


def atomic_json_write(path, data):
    # Writers of the registry and queue share the same lock.
    temporary = path.with_suffix(path.suffix + ".part")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


@contextmanager
def queue_lock(tools):
    """Serialize offline and online queue writers, including the final validation."""
    folder = Path(tools) / "runs" / "source-refresh"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "bilingual-queue.lock").open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    sleep(0.25)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        # Closing the handle releases the lock even after an exception.
        yield


def current_items(manifest):
    return {
        item["source_key"]: item for item in manifest.get("items", [])
        if item.get("status") not in {"superseded", "failed"}
        and item.get("source_key") and item.get("sha256") and item.get("relative_path")
    }


def mark_manifest_pdf_changes(previous, current, detected_at):
    """Commit the detection evidence in the same file as the downloaded version."""
    before = current_items(previous)
    for key, item in current_items(current).items():
        if Path(item["relative_path"]).suffix.lower() != ".pdf":
            continue
        old = before.get(key)
        if old and old["sha256"] == item["sha256"]:
            continue
        item["bilingual_change"] = {
            "reason": "changed" if old else "new",
            "detected_at": detected_at,
            "sha256": item["sha256"],
        }


def policy_date(value):
    if not value:
        return None
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return None
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=SGT)
    return instant.astimezone(SGT).date()


def reconcile_pdf_registry(tools_dir, report=None):
    tools = Path(tools_dir)
    path = tools / "bilingual-registry.json"
    if path.is_file():
        registry = json.loads(path.read_text(encoding="utf-8"))
    else:
        registry = {"schema": "ntu-bilingual-required-v1", "policy_effective": POLICY_EFFECTIVE, "required": {}}
    required = registry["required"]
    cutoff = date.fromisoformat(registry["policy_effective"])
    from course_session import course_selected, load_config
    cfg = load_config(tools / "config.json")
    report = report or {}
    changes = {
        (course["course"], row["source_key"]): row
        for course in report.get("courses", []) for row in course.get("items", [])
        if row.get("source_key") and row.get("status") in {"new", "changed"}
    }
    dirty = not path.is_file()
    root = cfg["output_root"]
    manifest_paths = sorted(root.glob("*/blackboard-manifest.json")) if root.is_dir() else []
    for manifest_path in manifest_paths:
        course_dir = manifest_path.parent
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        course_name = manifest.get("course") or course_dir.name
        if not course_selected(course_name, cfg["course_codes"]):
            continue
        prior_versions = {row.get("source_key") for row in manifest.get("items", []) if row.get("status") == "superseded"}
        for key, row in current_items(manifest).items():
            relative = Path(row["relative_path"])
            if relative.suffix.lower() != ".pdf":
                continue
            source = course_dir / relative
            if not source.resolve().is_relative_to(course_dir.resolve()):
                raise ValueError(f"Manifest PDF outside course folder: {source}")
            recorded = required.get(key, {})
            version = row["sha256"]
            if recorded.get("source_sha256") == version:
                # An unchanged digest can still move when a course folder is renamed.
                if recorded.get("source") != str(source):
                    required[key] = {**recorded, "source": str(source)}
                    dirty = True
                continue
            marker = row.get("bilingual_change", {})
            change = changes.get((course_name, key)) or changes.get((course_dir.name, key), {})
            when = row.get("downloaded_at")
            reason = "changed" if recorded or key in prior_versions else "new"
            if marker.get("sha256") == version:
                when, reason = marker["detected_at"], marker["reason"]
            elif change.get("new_sha256") == version and Path(change["relative_path"]) == relative:
                when, reason = report["finished_at_sgt"], change["status"]
            elif recorded and not when:
                # Legacy duplicate rows had no downloaded_at. This key is already in scope.
                when = manifest.get("scanned_at") or manifest.get("updated_at")
            if not recorded and (policy_date(when) or date.min) < cutoff:
                continue
            required[key] = {
                **recorded, "course": course_name, "source_key": key, "source": str(source),
                "title": row.get("title", relative.name), "source_sha256": version,
                "detected_at": when, "reason": reason,
            }
            dirty = True
    if dirty:
        atomic_json_write(path, registry)
    return registry
