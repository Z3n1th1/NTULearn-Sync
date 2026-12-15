"""Log in once, refresh configured NTULearn courses, then check assignment briefs."""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import blackboard_batch_download as downloader
from course_session import clear_proxy, course_code, course_selected, get_config
from source_registry import mark_manifest_pdf_changes

# Reuse one diagnostic workspace across chats/runs; source versions stay preserved.
WORK = Path(__file__).resolve().parent / "runs" / "source-refresh"


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def main() -> int:
    cfg = get_config()
    root = cfg["output_root"]
    downloader.set_host(cfg["host"])

    def stamp() -> str:
        return datetime.now(cfg["timezone"]).isoformat(timespec="seconds")

    def digest(path: Path) -> str:
        return downloader.file_sha256(path)

    started = stamp()
    before: dict[str, dict] = {}
    fetches: list[dict] = []
    discoveries: dict[str, dict] = {}
    WORK.mkdir(parents=True, exist_ok=True)
    backup = WORK / "before"
    backup.mkdir(exist_ok=True)
    if root.is_dir():
        for manifest in sorted(root.glob("*/blackboard-manifest.json")):
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if not course_selected(data.get("course") or manifest.parent.name, cfg["course_codes"]):
                continue
            (backup / (manifest.parent.name + ".json")).write_bytes(manifest.read_bytes())
            before[manifest.parent.name] = data
            for item in data.get("items", []):
                if item.get("relative_path"):
                    path = manifest.parent / item["relative_path"]
                    if path.is_file():
                        item["actual_local_sha256"] = digest(path)
    (backup / "local-hashes.json").write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
    known_courses = {
        data["course_id"]: course_code(data.get("course") or folder)
        for folder, data in before.items()
        if data.get("course_id")
    }

    original_unchanged = downloader.source_file_is_unchanged
    original_fetch = downloader.fetch_attachment
    original_discover = downloader.discover_course_materials
    original_save = downloader.save_manifest

    async def force_fetch(context, row, headers, timeout_ms):
        response, body, label, kind = await original_fetch(
            context,
            row,
            {"Cache-Control": "no-cache", "Pragma": "no-cache"},
            timeout_ms,
        )
        if response.status == 304 or not body:
            raise RuntimeError("Forced audit did not receive attachment bytes")
        fetches.append({
            "source_key": row.get("source_key") or downloader.normalise_url(row["href"]),
            "title": label,
            "sha256": hashlib.sha256(body).hexdigest(),
            "size": len(body),
            "http_status": response.status,
            "last_modified": response.headers.get("last-modified"),
            "etag": response.headers.get("etag"),
            "checked_at_sgt": stamp(),
        })
        return response, body, label, kind

    async def tracked_discover(context, course_id, course_url, timeout_ms, max_depth=8):
        try:
            rows = await original_discover(context, course_id, course_url, timeout_ms, max_depth)
        except Exception as exc:
            discoveries[course_id] = {"status": "failed", "error": str(exc), "checked_at_sgt": stamp()}
            raise
        items = []
        for row in rows:
            key = row.get("source_key") or downloader.normalise_url(row["href"])
            if row.get("content_text") is not None and not row.get("source_key"):
                key += "#content:" + row.get("content_title", row["label"])
            items.append({
                "source_key": key,
                "title": row["label"],
                "section": row.get("section", ""),
                "order": row.get("order"),
                "source_modified": row.get("source_modified"),
                "kind": "html_text" if row.get("content_text") is not None else "file",
            })
        discoveries[course_id] = {
            "status": "complete",
            "checked_at_sgt": stamp(),
            "items": items,
            "max_tree_depth": max_depth,
        }
        return rows

    def save_checked_manifest(path, data):
        # A retry can reconstruct the queue even if the process ends immediately
        # after the downloader atomically commits this manifest.
        mark_manifest_pdf_changes(before.get(path.parent.name) or {"items": []}, data, stamp())
        discovery = discoveries.get(data.get("course_id"))
        if discovery and discovery.get("status") == "complete":
            visible = {item["source_key"] for item in discovery["items"]}
            data["latest_visible_source_keys"] = sorted(visible)
            data["latest_visibility_checked_at_sgt"] = discovery["checked_at_sgt"]
            for item in data.get("items", []):
                item["visible_in_latest_scan"] = item.get("source_key") in visible
        if data.get("scan_status") in {"materials_found", "partial"}:
            data.pop("scan_message", None)
            data["verification_method"] = "forced_download_sha256"
            data["verified_at_sgt"] = stamp()
            by_key = {x["source_key"]: x for x in fetches}
            for item in data.get("items", []):
                verified = by_key.get(item.get("source_key"))
                if verified and verified["sha256"] == item.get("sha256"):
                    item["verified_at_sgt"] = verified["checked_at_sgt"]
        original_save(path, data)

    # Bypass metadata-only and conditional HTTP shortcuts for this audit.
    downloader.source_file_is_unchanged = lambda *args: False
    downloader.fetch_attachment = force_fetch
    downloader.discover_course_materials = tracked_discover
    downloader.save_manifest = save_checked_manifest

    args = SimpleNamespace(
        course_url=cfg["course_list"],
        all_courses=True,
        course=None,
        course_codes=list(cfg["course_codes"]),
        known_courses=known_courses if cfg["course_codes"] else {},
        output_root=str(root),
        profile_dir=cfg["profile_dir"],
        browser_executable=cfg["browser_executable"] or None,
        browser_channel=cfg["browser_channel"],
        login_timeout=cfg["login_timeout"],
        request_timeout=cfg["request_timeout"],
        settle_ms=cfg["settle_ms"],
        crawl_depth=cfg["crawl_depth"],
        include=None,
    )
    clear_proxy()
    exit_code = None
    fatal = None
    assignment_result: dict = {}

    async def refresh_session():
        async def before_close(context, page):
            del page
            downloader.fetch_attachment = original_fetch
            try:
                from check_assignments import check_open_session
                assignment_result["exit_code"] = await check_open_session(context)
            except Exception as exc:
                assignment_result["error"] = str(exc)
        return await downloader.run(args, before_close=before_close)

    try:
        exit_code = asyncio.run(refresh_session())
    except Exception as exc:
        fatal = str(exc)
    finally:
        downloader.source_file_is_unchanged = original_unchanged
        downloader.fetch_attachment = original_fetch
        downloader.discover_course_materials = original_discover
        downloader.save_manifest = original_save

        current: dict[str, dict] = {}
        if root.is_dir():
            for manifest in sorted(root.glob("*/blackboard-manifest.json")):
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if course_selected(data.get("course") or manifest.parent.name, cfg["course_codes"]):
                    current[manifest.parent.name] = data
        courses = []
        for course in list(dict.fromkeys([*before.keys(), *current.keys()])):
            old_data = before.get(course) or {"items": []}
            manifest = root / course / "blackboard-manifest.json"
            new_data = current.get(course)
            if new_data is None:
                if not manifest.is_file():
                    continue
                new_data = json.loads(manifest.read_text(encoding="utf-8"))
            old_current = {
                i.get("source_key"): i
                for i in old_data.get("items", [])
                if i.get("sha256") and i.get("status") != "superseded"
            }
            new_current = {
                i.get("source_key"): i
                for i in new_data.get("items", [])
                if i.get("sha256") and i.get("status") != "superseded"
            }
            entries = []
            for key, item in new_current.items():
                previous = old_current.get(key)
                found = next((f for f in reversed(fetches) if f["source_key"] == key), None)
                status = (
                    "new" if not previous else "changed" if previous.get("sha256") != item["sha256"] else "unchanged"
                ) if found else "not_byte_verified"
                path = root / course / item["relative_path"]
                actual = digest(path) if path.is_file() else None
                entries.append({
                    "title": item["title"],
                    "source_key": key,
                    "status": status,
                    "previous_path": previous.get("relative_path") if previous else None,
                    "relative_path": item["relative_path"],
                    "old_sha256": previous.get("actual_local_sha256", previous.get("sha256")) if previous else None,
                    "new_sha256": item["sha256"],
                    "actual_local_sha256": actual,
                    "local_integrity_ok": actual == item["sha256"],
                    "remote_byte_check": found,
                })
            counts = {
                name: sum(e["status"] == name for e in entries)
                for name in ("new", "changed", "unchanged", "not_byte_verified")
            }
            discovery = discoveries.get(new_data.get("course_id") or old_data.get("course_id"), {"status": "not_scanned"})
            removed = []
            if discovery.get("status") == "complete":
                visible = {i["source_key"] for i in discovery["items"]}
                removed = [
                    {
                        "source_key": k,
                        "title": i.get("title"),
                        "relative_path": i.get("relative_path"),
                        "reason": "Previously recorded source not present in current visible course-content tree; preserved locally, not inferred permanently deleted.",
                    }
                    for k, i in old_current.items()
                    if k not in visible
                ]
            counts["not_visible_in_latest_scan"] = len(removed)
            courses.append({
                "course": new_data.get("course") or course,
                "scan_status": new_data.get("scan_status"),
                "scanned_at": new_data.get("scanned_at"),
                "failed_count": new_data.get("failed_count"),
                "counts": counts,
                "items": entries,
                "discovery": discovery,
                "not_visible_in_latest_scan": removed,
            })
        report = {
            "started_at_sgt": started,
            "finished_at_sgt": stamp(),
            "method": "Existing Blackboard downloader with metadata skip and conditional HTTP disabled; SHA-256 of fresh response bodies compared to preserved local source files.",
            "backup_directory": str(backup),
            "exit_code": exit_code,
            "fatal_error": fatal,
            "assignments": assignment_result,
            "courses": courses,
            "fresh_responses": fetches,
        }
        _atomic_write_json(WORK / "sync-report.json", report)
        # Automatically promote latest-source-report.json on a clean, fully byte-verified scan.
        if fatal is None and (exit_code or 0) == 0 and courses and all(c["counts"].get("not_byte_verified", 0) == 0 for c in courses):
            latest_path = Path(__file__).resolve().parent / "latest-source-report.json"
            if latest_path.is_file():
                (backup / "latest-source-report-before.json").write_bytes(latest_path.read_bytes())
            _atomic_write_json(latest_path, report)
        # Source downloads and bilingual publication are separate completion states.
        from bilingual_queue import enqueue_pdf_updates
        bilingual_status = enqueue_pdf_updates(report, Path(__file__).resolve().parent)
        print(
            json.dumps({
                "bilingual_delivery": bilingual_status["status"],
                "pending_pdfs": bilingual_status["pending_pdf_count"],
                "queue": str(Path(__file__).resolve().parent / "pending-bilingual.json"),
            }, ensure_ascii=False),
            flush=True,
        )
        print(json.dumps({k: v for k, v in report.items() if k not in ("courses", "fresh_responses")}, ensure_ascii=False), flush=True)
        print(
            json.dumps([{"course": c["course"], "counts": c["counts"], "failed_count": c["failed_count"]} for c in courses], ensure_ascii=False),
            flush=True,
        )
        if assignment_result:
            print(json.dumps({"assignments": assignment_result}, ensure_ascii=False), flush=True)
    if fatal:
        raise RuntimeError(fatal)
    assignment_failed = bool(assignment_result.get("error")) or (assignment_result.get("exit_code") or 0) != 0
    return 1 if (exit_code or assignment_failed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
