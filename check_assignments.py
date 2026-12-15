"""Read-only assignment check for the courses selected in config.json.

Uses the same browser profile and Blackboard content API as the lecture
downloader. It saves teacher briefs into each course's Assignments folder
and records what is new or changed. It does not start an attempt, submit
work, or draft a marked report.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import urljoin

from playwright.async_api import async_playwright

from course_session import clear_proxy, course_code, get_config, launch_context, load_course_meta, now_sgt

TOOLS = Path(__file__).resolve().parent
OUT_FILE = TOOLS / "latest-assignments.json"
DIAG_FILE = TOOLS / "runs" / "diagnostics" / "assignment-scan" / "latest.json"
import blackboard_batch_download as dl


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def load_previous() -> dict:
    if not OUT_FILE.is_file():
        return {}
    try:
        data = json.loads(OUT_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Warning: ignoring unreadable previous assignment report {OUT_FILE}: {exc}", file=sys.stderr, flush=True)
        return {}
    return data if isinstance(data, dict) else {}


def previous_index(report: dict) -> dict:
    indexed = {}
    for course in report.get("courses", []):
        for assignment in course.get("assignments", []):
            files = {
                item.get("source_key"): item
                for item in assignment.get("files", [])
                if item.get("source_key")
            }
            indexed[(course.get("course_id"), assignment.get("content_id"))] = {
                "due": assignment.get("due"),
                "points": assignment.get("points"),
                "instructions_text": assignment.get("instructions_text"),
                "instructions_sha256": assignment.get("instructions_sha256"),
                "files": files,
            }
    return indexed


def previous_courses_by_id(report: dict) -> dict[str, dict]:
    indexed: dict[str, dict] = {}
    for course in report.get("courses", []):
        cid = course.get("course_id")
        if cid:
            indexed[cid] = course
    return indexed


def store_bytes(path: Path, body: bytes) -> str:
    """Save bytes. Keep a replaced copy under Archive and do not delete it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(body).hexdigest()
    if path.is_file() and dl.file_sha256(path) == digest:
        return "unchanged"
    if path.is_file():
        archive = path.parent / "Archive"
        archive.mkdir(exist_ok=True)
        archived = archive / f"{path.stem}.{dl.file_sha256(path)[:12]}{path.suffix}"
        if not archived.exists():
            archived.write_bytes(path.read_bytes())
        status = "changed"
    else:
        status = "new"
    temporary = path.with_name(path.name + ".part")
    temporary.write_bytes(body)
    temporary.replace(path)
    return status


def assignment_folder_name(title: str, content_id: str, used_folders: set[str]) -> str:
    base = dl.safe_name(title, "assignment")
    candidate = base
    if candidate.casefold() in used_folders:
        suffix = dl.safe_name(content_id, "")
        candidate = f"{base}__{suffix}" if suffix else base
        counter = 2
        while candidate.casefold() in used_folders:
            candidate = f"{base}__{counter}"
            counter += 1
    used_folders.add(candidate.casefold())
    return candidate


def unique_brief_filename(output_label: str, source_key: str, used_names: dict[str, str]) -> str:
    candidate = dl.safe_name(output_label, "attachment")
    lower = candidate.casefold()
    existing_key = used_names.get(lower)
    if existing_key is None or existing_key == source_key:
        used_names[lower] = source_key
        return candidate
    stem = Path(candidate).stem
    suffix = Path(candidate).suffix
    short_hash = hashlib.sha256((source_key or candidate).encode("utf-8")).hexdigest()[:8]
    candidate = dl.safe_name(f"{stem}__{short_hash}{suffix}", "attachment")
    counter = 2
    while candidate.casefold() in used_names and used_names[candidate.casefold()] != source_key:
        candidate = dl.safe_name(f"{stem}__{short_hash}_{counter}{suffix}", "attachment")
        counter += 1
    used_names[candidate.casefold()] = source_key
    return candidate


def _resolve_row_urls(row: dict) -> dict:
    origin = dl.HOST.rstrip("/") + "/"
    resolved = dict(row)
    for field in ("href", "resource_url", "viewer_url"):
        value = resolved.get(field)
        if value:
            resolved[field] = urljoin(origin, value)
    return resolved


async def download_brief(
    context,
    course_root: Path,
    assignment_folder: str,
    row: dict,
    timeout_ms: int = 60000,
    used_names: dict[str, str] | None = None,
) -> dict:
    label = dl.safe_name(row.get("label") or "attachment")
    request = _resolve_row_urls(row)
    request["label"] = label
    if Path(label).suffix.lower() in {".html", ".htm"}:
        request["keep_html"] = True
    response, body, output_label, kind = await dl.fetch_attachment(context, request, {}, timeout_ms)
    output_label = dl.safe_name(output_label or label)
    content_type = (getattr(response, "headers", None) or {}).get("content-type", "")
    response_url = getattr(response, "url", "") or request.get("href") or request.get("resource_url") or ""
    if not Path(output_label).suffix:
        inferred = dl.extension_from(response_url, output_label, content_type)
        if inferred:
            output_label = dl.safe_name(output_label + inferred)
            if not request.get("keep_html"):
                dl.validate_download_body(body, output_label, content_type)
    source_key = request.get("source_key") or dl.normalise_url(
        request.get("href") or request.get("resource_url") or request.get("viewer_url") or ""
    )
    if used_names is not None:
        output_label = unique_brief_filename(output_label, source_key, used_names)
    assignments_root = (course_root / "Assignments").resolve()
    destination = (assignments_root / dl.safe_name(assignment_folder, "assignment") / output_label).resolve()
    if not destination.is_relative_to(assignments_root):
        raise RuntimeError(f"Refusing to write attachment outside Assignments directory: {output_label}")
    status = store_bytes(destination, body)
    return {
        "label": output_label,
        "source_key": source_key,
        "relative_path": str(destination.relative_to(course_root.resolve())).replace("\\", "/"),
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "status": status,
        "kind": kind,
        "http_status": response.status,
    }


def assignment_status(
    previous: dict | None,
    due,
    points,
    instructions: str,
    files: list[dict],
    instructions_sha256: str | None = None,
) -> str:
    if previous is None:
        return "new"
    if previous.get("due") != due or previous.get("points") != points:
        return "changed"
    prev_sha = previous.get("instructions_sha256")
    if instructions_sha256 and prev_sha:
        if prev_sha != instructions_sha256:
            return "changed"
    elif (previous.get("instructions_text") or "") != instructions:
        return "changed"
    old_files = previous.get("files") or {}
    for item in files:
        old = old_files.get(item.get("source_key"))
        if old is None or old.get("sha256") != item.get("sha256"):
            return "changed"
    if set(old_files) != {item.get("source_key") for item in files}:
        return "changed"
    return "unchanged"


async def fetch_course(
    context,
    meta: dict,
    previous: dict,
    timeout_ms: int = 60000,
    max_depth: int = 8,
) -> dict:
    if not meta.get("course_id"):
        raise RuntimeError(f"Missing course_id in manifest for {meta.get('course') or meta.get('code')}")
    records = await dl.collect_assignments(context, meta["course_id"], timeout_ms, max_depth=max_depth)
    assignments = []
    used_folders: set[str] = set()
    for record in records:
        key = (meta["course_id"], record.get("content_id"))
        prev_record = previous.get(key)
        prev_files = (prev_record or {}).get("files") or {}
        folder_name = assignment_folder_name(record.get("title") or "assignment", record.get("content_id") or "", used_folders)
        files = []
        errors = []
        used_names: dict[str, str] = {}
        for row in record.get("files") or []:
            resolved = _resolve_row_urls(row)
            row_key = resolved.get("source_key") or dl.normalise_url(
                resolved.get("href") or resolved.get("resource_url") or resolved.get("viewer_url") or ""
            )
            try:
                files.append(
                    await download_brief(
                        context,
                        meta["folder"],
                        folder_name,
                        resolved,
                        timeout_ms=timeout_ms,
                        used_names=used_names,
                    )
                )
            except Exception as exc:
                errors.append({"label": row.get("label"), "source_key": row_key, "error": str(exc)})
                old_file = prev_files.get(row_key)
                if old_file and dl.local_copy_matches(meta["folder"], old_file):
                    files.append({**old_file, "status": "stale_error"})
        if errors:
            status = "partial"
        else:
            status = assignment_status(
                prev_record,
                record.get("due"),
                record.get("points"),
                record.get("instructions_text") or "",
                files,
                instructions_sha256=record.get("instructions_sha256"),
            )
            if any(item["status"] == "new" for item in files) and status == "unchanged":
                status = "changed"
        assignments.append({
            "title": record.get("title"),
            "content_id": record.get("content_id"),
            "folder": folder_name,
            "path": record.get("path") or [],
            "handler": record.get("handler"),
            "due": record.get("due"),
            "points": record.get("points"),
            "attempt_limit": record.get("attempt_limit"),
            "unlimited_attempts": record.get("unlimited_attempts"),
            "modified": record.get("modified"),
            "instructions_text": record.get("instructions_text") or "",
            "instructions_sha256": record.get("instructions_sha256"),
            "status": status,
            "files": files,
            "file_errors": errors,
        })
    return {
        "code": meta["code"],
        "course": meta["course"],
        "course_id": meta["course_id"],
        "checked_at_sgt": now_sgt(),
        "count": len(assignments),
        "assignments": assignments,
    }


def write_course_copy(meta: dict, course_report: dict) -> None:
    destination = meta["folder"] / "Assignments" / "assignment-manifest.json"
    atomic_write_text(destination, json.dumps(course_report, ensure_ascii=False, indent=2) + "\n")


async def check_open_session(context) -> int:
    """Record assignment briefs using a browser context that is already logged in."""
    cfg = get_config()
    dl.set_host(cfg["host"])
    timeout_ms = cfg["request_timeout"] * 1000
    max_depth = cfg["crawl_depth"] + 2
    metas = load_course_meta(include_folder=True)
    if not metas:
        raise RuntimeError(
            f"No course manifests in {cfg['output_root']}. Run refresh_sources.py once so each course has a folder."
        )
    found = {course_code(item.get("code", "")) for item in metas}
    missing = [code for code in cfg["course_codes"] if course_code(code) not in found]
    if missing:
        print("No local course folder yet for: " + ", ".join(missing), flush=True)
    previous_report = load_previous()
    previous = previous_index(previous_report)
    previous_courses = previous_courses_by_id(previous_report)
    courses = []
    had_errors = False
    for meta in metas:
        try:
            course_report = await fetch_course(
                context,
                meta,
                previous,
                timeout_ms=timeout_ms,
                max_depth=max_depth,
            )
            write_course_copy(meta, course_report)
            if any(item.get("file_errors") for item in course_report.get("assignments", [])):
                had_errors = True
        except Exception as exc:
            had_errors = True
            prior = previous_courses.get(meta.get("course_id")) or {}
            preserved = prior.get("assignments") or []
            course_report = {
                "code": meta["code"],
                "course": meta["course"],
                "course_id": meta["course_id"],
                "checked_at_sgt": now_sgt(),
                "count": len(preserved),
                "assignments": preserved,
                "stale": bool(preserved),
                "error": str(exc),
            }
            print(f"{meta['code']}: assignment scan error: {exc}", file=sys.stderr, flush=True)
        courses.append(course_report)
        titles = [item["title"] + ":" + item["status"] for item in course_report.get("assignments", [])]
        print(f"{meta['code']}: {course_report.get('count', 0)} assignments {titles}", flush=True)
    report = {
        "checked_at_sgt": now_sgt(),
        "mode": "read-only assignment briefs; no attempts or submissions",
        "courses": courses,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(DIAG_FILE, text)
    atomic_write_text(OUT_FILE, text)
    print(f"Saved: {OUT_FILE}", flush=True)
    return 1 if had_errors else 0


async def main() -> int:
    clear_proxy()
    cfg = get_config()
    dl.set_host(cfg["host"])
    async with async_playwright() as playwright:
        context = await launch_context(playwright, accept_downloads=True)
        page = context.pages[0] if context.pages else await context.new_page()
        try:
            await page.goto(cfg["course_list"], wait_until="domcontentloaded")
            await dl.wait_for_login(page, cfg["login_timeout"], require_course_links=True)
            return await check_open_session(context)
        finally:
            await context.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
