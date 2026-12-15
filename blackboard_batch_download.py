#!/usr/bin/env python3
"""Download Blackboard Ultra course files with resumable deduplication.

The browser uses the persistent profile from config.json or --profile-dir.
Sign in yourself in that window. This script does not read or copy cookies,
start an assignment attempt, or submit work.

It reads visible course cards, follows the read-only content tree, and
records hashes plus HTTP validators in a JSON manifest.

Example:
    python blackboard_batch_download.py --all-courses

    python blackboard_batch_download.py \
      --course-url https://ntulearn.ntu.edu.sg/ultra/course \
      --course COURSE101 \
      --output-root courses \
      --profile-dir .blackboard-browser-profile

Copy config.example.json to config.json for the download folder, browser
profile, and optional course codes. An empty course code list downloads
every course visible after login. Use --browser-executable when the Chrome
channel is not available.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import io
import json
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit


VOLATILE_QUERY_KEYS = {
    "downloadtoken", "expires", "expiry", "signature", "sig", "token",
    "ks", "session", "sessionid", "nonce", "auth", "authorization",
    "locale", "isinlinerender", "xythos-download", "render",
}
SUPPORTED_EXTENSIONS = {
    ".pdf", ".ppt", ".pptx", ".doc", ".docx", ".xls", ".xlsx", ".csv",
    ".zip", ".ipynb", ".txt", ".md", ".html", ".htm", ".png", ".jpg",
    ".jpeg", ".gif", ".webp", ".py", ".r", ".java", ".c", ".cpp",
}
ASSESSMENT_HANDLERS = {
    "resource/x-bb-asmt-test-link",
    "resource/x-bb-assignment",
}
CONTAINER_HANDLERS = {
    "resource/x-bb-folder",
    "resource/x-bb-module",
}
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
SECTION_HINTS = (
    "tutorial", "exercise", "practice", "lecture", "slide", "note",
    "part", "week", "topic", "module", "unit", "chapter",
    "assignment", "project", "lab", "solution", "handout",
    "course content", "material", "reading", "exam", "midterm", "final", "test", "review", "quiz", "seminar",
)
COURSE_CODE = re.compile(r"\b([A-Za-z]{2,4})\s*-?\s*(\d{4})([A-Za-z]?)\b")
COURSE_ACTION_LABELS = {
    "open course", "view course", "view content", "open content", "open", "course",
    "course content", "view course content", "go to course", "enter course",
}
BLACKBOARD_API_ROOT = "/learn/api/v1"
HOST = "https://ntulearn.ntu.edu.sg"


def set_host(host: str) -> None:
    """Set the Blackboard origin used for content API calls."""
    global HOST
    value = (host or "").strip().rstrip("/")
    parts = urlsplit(value if "://" in value else "https://" + value)
    if not parts.scheme or not parts.netloc:
        raise ValueError(f"Not a usable Blackboard host: {host}")
    HOST = f"{parts.scheme}://{parts.netloc}"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalise_url(url: str) -> str:
    """Keep stable URL identity without persisting temporary signed parameters."""
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if key.lower() not in VOLATILE_QUERY_KEYS]
    query.sort()
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, urlencode(query), ""))


def safe_name(value: str, fallback: str = "attachment") -> str:
    value = unquote(value or "").strip()
    value = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    if not value:
        return fallback
    stem = value.split(".", 1)[0].strip()
    if stem.upper() in WINDOWS_RESERVED_NAMES:
        value = f"_{value}"
    return value[:180].rstrip(" .") or fallback


def extension_from(url: str, label: str, content_type: str = "") -> str:
    for source in (urlsplit(url).path, label):
        suffix = Path(unquote(source)).suffix.lower()
        if suffix in SUPPORTED_EXTENSIONS:
            return suffix
    mapping = {
        "application/pdf": ".pdf",
        "application/vnd.ms-powerpoint": ".ppt",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
        "application/zip": ".zip",
        "text/plain": ".txt",
    }
    return mapping.get(content_type.split(";", 1)[0].lower(), "")


class _VisibleHTMLText(HTMLParser):
    BLOCKED = {"script", "style", "noscript", "svg"}
    BREAKS = {"br", "hr", "p", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.blocked_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.BLOCKED:
            self.blocked_depth += 1
        elif not self.blocked_depth and tag in self.BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCKED and self.blocked_depth:
            self.blocked_depth -= 1
        elif not self.blocked_depth and tag in self.BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.blocked_depth:
            self.parts.append(data)


def extract_html_text(source: str) -> str:
    parser = _VisibleHTMLText()
    parser.feed(source)
    lines = [re.sub(r"\s+", " ", line).strip() for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)


def body_text_from_blackboard(body: dict) -> str:
    candidates = []
    for source in (body.get("displayText", ""), body.get("rawText", "")):
        text = extract_html_text(source or "")
        if text:
            candidates.append(text)
    return max(candidates, key=len, default="")


def validate_download_body(body: bytes, label: str, content_type: str) -> None:
    if not body:
        raise RuntimeError("empty response body")
    prefix = body[:512].lstrip(b"\xef\xbb\xbf\x00\t\r\n ").lower()
    if "text/html" in content_type.lower() or prefix.startswith((b"<!doctype html", b"<html")):
        raise RuntimeError("HTML response instead of a file attachment")
    suffix = Path(label).suffix.lower()
    if suffix == ".pdf" and not body.startswith(b"%PDF-"):
        raise RuntimeError("response is not a PDF file")
    if suffix in {".pptx", ".docx", ".xlsx", ".zip"} and not zipfile.is_zipfile(io.BytesIO(body)):
        raise RuntimeError(f"response is not a valid {suffix} archive")
    if suffix == ".ppt" and not body.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise RuntimeError("response is not a PowerPoint file")


def course_id_from_course_card_id(value: str) -> str:
    prefix = "course-link-"
    return value[len(prefix):] if value.startswith(prefix) else ""


def _bbfile_object_at(source: str, start: int) -> str | None:
    """Slice one data-bbfile JSON object, including values Blackboard leaves partly escaped."""
    if start >= len(source) or source[start] != "{":
        return None
    depth = 0
    in_string = False
    index = start
    while index < len(source):
        if source.startswith("&quot;", index):
            in_string = not in_string
            index += 6
            continue
        char = source[index]
        if char == '"':
            in_string = not in_string
            index += 1
            continue
        if not in_string:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return source[start:index + 1]
        index += 1
    return None


def iter_bbfile_objects(source: str):
    """Yield raw data-bbfile payloads. A quote-bounded regex drops objects that contain a raw quote."""
    needle = "data-bbfile="
    position = 0
    source = source or ""
    while True:
        found = source.lower().find(needle, position)
        if found < 0:
            return
        cursor = found + len(needle)
        if cursor < len(source) and source[cursor] in "\"'":
            cursor += 1
        brace = source.find("{", cursor)
        if brace < 0 or brace > cursor + 8:
            position = cursor + 1
            continue
        payload = _bbfile_object_at(source, brace)
        if not payload:
            position = brace + 1
            continue
        yield payload
        position = brace + len(payload)


def content_files_from_body(body: dict, base_url: str = "") -> list[dict[str, str]]:
    """Extract Blackboard document attachments embedded in Ultra document HTML."""
    if not isinstance(body, dict):
        return []
    files: list[dict[str, str]] = []
    seen: set[str] = set()
    sources = [body.get("rawText", ""), body.get("displayText", "")]
    for source in sources:
        for encoded in iter_bbfile_objects(source or ""):
            try:
                metadata = json.loads(html.unescape(encoded))
            except json.JSONDecodeError:
                continue
            if not isinstance(metadata, dict):
                continue
            raw_resource = metadata.get("resourceUrl") or ""
            raw_viewer = metadata.get("viewerUrl") or ""
            raw_href = raw_resource or raw_viewer
            if not raw_href:
                continue
            href = urljoin(base_url, raw_href) if base_url else raw_href
            resource_url = urljoin(base_url, raw_resource) if (base_url and raw_resource) else raw_resource
            viewer_url = urljoin(base_url, raw_viewer) if (base_url and raw_viewer) else raw_viewer
            key = normalise_url(href)
            if key in seen:
                continue
            seen.add(key)
            files.append({
                "href": href,
                "label": metadata.get("displayName") or metadata.get("fileName") or metadata.get("linkName") or "attachment",
                "download": "true",
                "resource_url": resource_url,
                "viewer_url": viewer_url,
            })
    return files


def assessment_record_from_item(item: dict, base_url: str = "") -> dict | None:
    """Read a visible Ultra assignment without its questions, attempts, or grades."""
    handler = item.get("contentHandler") or ""
    detail = (item.get("contentDetail") or {}).get(handler) or {}
    if not isinstance(detail, dict):
        detail = {}
    test = detail.get("test") or {}
    assessment = test.get("assessment") or {}
    instructions = assessment.get("instructions") or {}
    item_body = item.get("body") if isinstance(item.get("body"), dict) else {}
    if handler not in ASSESSMENT_HANDLERS and not instructions:
        return None
    column = test.get("gradingColumn") or detail.get("gradingColumn") or {}
    settings = test.get("deploymentSettings") or detail.get("deploymentSettings") or {}
    readonly = item.get("genericReadOnlyData") or {}
    attempts = settings.get("attemptCount")
    origin = base_url or (HOST.rstrip("/") + "/")
    files: list[dict[str, str]] = []
    seen_keys: set[str] = set()
    for source_body in (instructions, item_body):
        for attachment in content_files_from_body(source_body, base_url=origin):
            key = normalise_url(attachment["href"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            attachment["source_key"] = key
            files.append(attachment)
    text_parts = []
    for source_body in (instructions, item_body):
        extracted = body_text_from_blackboard(source_body)
        if extracted and extracted not in text_parts:
            text_parts.append(extracted)
    full_text = "\n\n".join(text_parts)
    return {
        "title": (item.get("title") or assessment.get("title") or "").strip(),
        "content_id": item.get("id") or "",
        "handler": handler,
        "due": readonly.get("dueDate") or column.get("dueDate"),
        "points": column.get("possible"),
        "attempt_limit": None if attempts in (-1, None) else attempts,
        "unlimited_attempts": attempts == -1,
        "modified": item.get("modifiedDate") or assessment.get("lastModifiedDate"),
        "instructions_text": full_text[:4000],
        "instructions_sha256": hashlib.sha256(full_text.encode("utf-8")).hexdigest(),
        "files": files,
    }


def content_file_from_item(item: dict, course_url: str, section: str) -> dict[str, str] | None:
    """Extract a direct Blackboard file item (resource/x-bb-file)."""
    detail = (item.get("contentDetail") or {}).get("resource/x-bb-file", {})
    file_data = detail.get("file", {}) if isinstance(detail, dict) else {}
    url = file_data.get("permanentUrl") or file_data.get("viewerUrl")
    if not url:
        return None
    title = file_data.get("fileName") or item.get("title") or "attachment"
    return {
        "href": urljoin(course_url, url),
        "label": title,
        "download": "true",
        "resource_url": urljoin(course_url, file_data.get("permanentUrl", "")) if file_data.get("permanentUrl") else "",
        "viewer_url": urljoin(course_url, file_data.get("viewerUrl", "")) if file_data.get("viewerUrl") else "",
        "section": section,
        "content_title": item.get("title", ""),
        "page_url": course_url,
        "source_key": f"blackboard-content://{item.get('courseId')}/{item.get('id')}",
        "source_modified": item.get("modifiedDate"),
    }


def load_manifest(path: Path, course: str) -> dict:
    if not path.is_file():
        return {"schema": "ntu-blackboard-manifest-v1", "platform": "blackboard-ultra",
                "course": course, "items": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("platform") != "blackboard-ultra":
        raise ValueError(f"Manifest is for another platform: {path}")
    data.setdefault("items", [])
    for item in data["items"]:
        source_key = item.get("source_key", "")
        if source_key.startswith(("http://", "https://")):
            item["source_key"] = normalise_url(source_key)
    return data


def course_folder_name(course: str, course_id: str = "") -> str:
    """Use a readable course title; IDs are only added for actual collisions."""
    return safe_name(course, "Blackboard course")


def readable_course_name(label: str, card_text: str, fallback: str) -> str:
    """Prefer a course code followed by its title over button or term text."""
    raw_lines = [label, *card_text.splitlines()]
    candidates: list[str] = []
    for raw in raw_lines:
        value = re.sub(r"\s+", " ", raw).strip(" \t\r\n|-")
        value = re.sub(r"\b(?:open|view) course\b.*$", "", value, flags=re.I).strip(" \t|-")
        value = re.sub(r"\bAY\s*\d{4}\s*[-/]\s*\d{2}\b.*$", "", value, flags=re.I).strip(" \t|,-")
        value = re.sub(r"\bTrimester\s*[123]\b.*$", "", value, flags=re.I).strip(" \t|,-")
        if value and value.casefold() not in COURSE_ACTION_LABELS:
            candidates.append(value)

    code_only: str | None = None
    for value in candidates:
        match = COURSE_CODE.search(value)
        if not match:
            continue
        code = f"{match.group(1).upper()}{match.group(2)}{match.group(3).upper()}"
        before = value[:match.start()].strip(" \t|:-")
        after = value[match.end():].strip(" \t|:-,")
        title = after or before
        if title and title.casefold() not in COURSE_ACTION_LABELS:
            if title.isupper():
                title = title.title()
            return safe_name(f"{code} {title}", fallback)
        code_only = code

    if code_only:
        for value in candidates:
            if COURSE_CODE.search(value) or value.casefold() in COURSE_ACTION_LABELS:
                continue
            if re.search(r"\b(?:AY\s*\d{4}|trimester\s*[123]|semester\s*[12])\b", value, re.I):
                continue
            if value.isupper():
                value = value.title()
            return safe_name(f"{code_only} {value}", fallback)
        return safe_name(code_only, fallback)

    return safe_name(candidates[0] if candidates else fallback, "Blackboard course")


def course_folder_path(output_root: Path, course: str, course_id: str = "") -> Path:
    if course_id and output_root.is_dir():
        for existing_manifest in sorted(output_root.glob("*/blackboard-manifest.json")):
            try:
                existing_id = json.loads(existing_manifest.read_text(encoding="utf-8")).get("course_id")
            except (OSError, json.JSONDecodeError):
                continue
            if existing_id == course_id:
                return existing_manifest.parent
    folder = output_root / course_folder_name(course)
    manifest_path = folder / "blackboard-manifest.json"
    if manifest_path.is_file() and course_id:
        try:
            current_id = json.loads(manifest_path.read_text(encoding="utf-8")).get("course_id")
        except (OSError, json.JSONDecodeError):
            current_id = None
        if current_id and current_id != course_id:
            folder = output_root / f"{course_folder_name(course)}__{safe_name(course_id)}"
    return folder


def course_id_from_url(url: str) -> str:
    match = re.search(r"/ultra/courses/([^/?#]+)", urlsplit(url).path, re.I)
    return unquote(match.group(1)) if match else ""


def filter_materials(found: list[dict[str, str]], include: list[str] | None) -> list[dict[str, str]]:
    if not include:
        return found
    needles = [value.casefold() for value in include]
    return [row for row in found
            if any(needle in (row["label"] + " " + row.get("section", "")).casefold()
                   for needle in needles)]


def record_empty_scan(manifest: dict, include: list[str] | None) -> dict:
    status = "no_matching_materials" if include else "no_visible_materials"
    manifest.update({
        "scan_status": status,
        "scan_message": "No attachments matched the requested filters; this course will be rescanned next run."
        if include else "No visible attachments found; this course will be rescanned next run.",
        "scanned_at": now_iso(),
        "matched_count": 0,
        "failed_count": 0,
    })
    return manifest


def course_entries_from_rows(rows: list[dict[str, str]], base_url: str) -> list[dict[str, str]]:
    """Extract distinct visible Blackboard course links in their page order."""
    base = urlsplit(base_url)
    entries: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for row in rows:
        raw_href = row.get("href", "")
        href = urljoin(base_url, raw_href)
        parts = urlsplit(href)
        match = re.search(r"/ultra/courses/([^/?#]+)", parts.path, re.I)
        course_id = (row.get("course_id") or "").strip() or (unquote(match.group(1)) if raw_href and match else "")
        if not course_id or (parts.netloc and parts.netloc.casefold() != base.netloc.casefold()):
            continue
        if course_id in seen_ids:
            continue
        seen_ids.add(course_id)
        if raw_href.startswith("javascript:") or not match:
            href = f"{base.scheme}://{base.netloc}/ultra/courses/{course_id}/outline"
        display_id = row.get("display_id", "")
        label = readable_course_name(row.get("label", ""), row.get("card_text", ""), display_id or course_id)
        entries.append({"name": label, "course_id": course_id, "display_id": display_id, "url": href})
    return entries


def save_manifest(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def material_category_dir(title: str, section: str = "") -> str:
    """Classify course materials into Lectures/, Notes/, Tutorials/, or Assignments/."""
    low_title = unquote(title or "").casefold()
    low_sec = unquote(section or "").casefold()

    # Graded assignment briefs stay out of the tutorial folder and its bilingual queue.
    if re.search(
        r"(?:^|[^a-z])(?:homework|assignment)s?(?![a-z]{2})",
        f"{low_title} {low_sec}",
    ):
        return "Assignments"

    # 1. Explicit tutorials, exercises, solutions, problem sets
    if re.search(
        r"(?:^|[^a-z])(tutorials?|exercises?|solutions?|problem[_\s-]*sets?)(?:[^a-z]|$|\d)",
        low_title,
    ):
        return "Tutorials"

    # 2. Comprehensive / reading / study notes (including common typo 'comrehensive')
    if re.search(
        r"(?:comprehensive|comrehensive|reading|study|detailed)[_\s-]*notes?",
        low_title,
    ):
        return "Notes"

    # 3. Lecture slides, lecture decks, course information, syllabus
    if re.search(
        r"(?:^|[^a-z])(lectures?[_\s-]*slides?|slides?|lectures?\d+|course[_\s-]*info(?:rmation)?|syllabus)(?:[^a-z]|$|\d)",
        low_title,
    ):
        return "Lectures"

    # 4. Secondary tutorial/practice indicators in filename
    if re.search(
        r"(?:^|[^a-z])(hw\d+|labs?\d*|quiz(?:zes)?|practice)(?:[^a-z]|$|\d)",
        low_title,
    ):
        return "Tutorials"

    # 5. Fallback to Blackboard section name when filename is generic
    if re.search(
        r"(?:^|[^a-z])(tutorials?|exercises?|solutions?|labs?|quiz(?:zes)?|practice)(?:[^a-z]|$|\d)",
        low_sec,
    ):
        return "Tutorials"
    if re.search(r"(?:comprehensive|reading|study)[_\s-]*notes?|^notes$", low_sec.strip()):
        return "Notes"
    return "Lectures"


def stable_file_path(root: Path, section: str, order: int, title: str, suffix: str) -> Path:
    section_dir = root / material_category_dir(title, section)
    readable_title = safe_name(title, "attachment")
    filename = f"{order:03d}_{readable_title}{'' if readable_title.casefold().endswith(suffix.casefold()) else suffix}"
    candidate = section_dir / filename
    counter = 2
    while candidate.exists():
        candidate = section_dir / f"{order:03d}_{readable_title}__{counter}{suffix}"
        counter += 1
    return candidate


def fix_duplicate_extension(root: Path, item: dict) -> None:
    """Rename files created by the previous name.ext.ext bug without discarding bytes."""
    relative = item.get("relative_path")
    if not relative:
        return
    current = root / relative
    if not current.is_file() or current.is_symlink():
        return
    try:
        current.resolve().relative_to(root.resolve())
    except ValueError:
        return
    suffix = current.suffix
    if not suffix or not current.stem.casefold().endswith(suffix.casefold()):
        return
    corrected = current.with_name(current.stem)
    if corrected.exists():
        return
    current.rename(corrected)
    item["relative_path"] = str(corrected.relative_to(root))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def local_copy_matches(root: Path, item: dict | None) -> bool:
    if not item or not item.get("relative_path") or not item.get("sha256"):
        return False
    relative = item["relative_path"]
    try:
        path = root / relative
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            return False
        return file_sha256(path) == item["sha256"]
    except (OSError, ValueError):
        return False


def source_file_is_unchanged(root: Path, old: dict | None, current: dict[str, str]) -> bool:
    return bool(old and current.get("source_modified")
                and old.get("source_modified") == current["source_modified"]
                and local_copy_matches(root, old))


async def fetch_attachment(context, row: dict[str, str], headers: dict[str, str], timeout_ms: int):
    """Fetch a Blackboard file, resolving Xythos document-viewer indirection."""
    candidates = []
    for value in (row.get("resource_url"), row.get("href"), row.get("viewer_url")):
        if value and value not in candidates:
            candidates.append(value)
    last_error = "no attachment URL"
    attempted: set[str] = set()
    while candidates:
        url = candidates.pop(0)
        if url in attempted:
            continue
        first_request = not attempted
        attempted.add(url)
        response = await context.request.get(url, headers=headers if first_request else {}, timeout=timeout_ms)
        if response.status == 304:
            return response, b"", row["label"], "file"
        if response.status < 200 or response.status >= 300:
            last_error = f"HTTP {response.status}"
            continue
        content_type = response.headers.get("content-type", "")
        body = await response.body()
        try:
            validate_download_body(body, row["label"], content_type)
            return response, body, row["label"], "file"
        except RuntimeError as exc:
            last_error = str(exc)

        # Blackboard's basic document viewer exposes the signed PDF URL in
        # its final redirect URL as ?pdfUrl=...; follow it without logging it.
        pdf_url = parse_qs(urlsplit(response.url).query).get("pdfUrl", [None])[0]
        if pdf_url and pdf_url not in attempted and pdf_url not in candidates:
            candidates.insert(0, pdf_url)

        label_suffix = Path(row["label"]).suffix.lower()
        if label_suffix in {".html", ".htm"}:
            preview = body.decode("utf-8", errors="replace")
            if re.search(r"\b(sign in|log in|session expired)\b", preview, re.I):
                last_error = "HTML login page instead of the requested file"
                continue
            # Interactive assignment workbooks must stay HTML. Extracted text drops their scripts.
            if row.get("keep_html"):
                return response, body, row["label"], "file"
            text = extract_html_text(preview)
            if len(text) >= 20:
                return response, text.encode("utf-8"), str(Path(row["label"]).with_suffix(".txt")), "html_text"
    raise RuntimeError(last_error)


async def visible_course_entries(page) -> list[dict[str, str]]:
    """Use the same visible course links for login readiness, selection and scanning."""
    rows = await page.evaluate(
        """() => [...document.querySelectorAll('a.course-title[id^="course-link-"], a[href*="/ultra/courses/"]')]
          .filter(a => a.getClientRects().length && getComputedStyle(a).visibility === 'visible')
          .map(a => {
            const card = a.closest('.element-card,li,article,[data-testid]') || a.parentElement;
            const displayId = card?.querySelector('.course-id');
            return {
              href: a.getAttribute('href') || '',
              label: (a.innerText || a.getAttribute('aria-label') || '').trim(),
              course_id: a.id.startsWith('course-link-') ? a.id.slice('course-link-'.length).trim() : '',
              display_id: (displayId?.innerText || '').trim(),
              card_text: (card?.innerText || '').trim()
            };
          })"""
    )
    return course_entries_from_rows(rows, page.url)


async def count_populated_course_links(page) -> int:
    return len(await visible_course_entries(page))


async def wait_for_login(page, timeout_seconds: int, require_course_links: bool = False) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        url = page.url.lower()
        login_url = any(token in url for token in ("login", "authenticate", "/idp/", "saml2"))
        try:
            password_fields = await page.locator('input[type="password"]').count()
            course_links = (
                await count_populated_course_links(page)
                if require_course_links and not login_url and not password_fields
                else 0
            )
        except Exception as exc:
            msg = str(exc)
            if "Execution context was destroyed" in msg or "Cannot find context" in msg or "navigation" in msg.lower():
                await asyncio.sleep(1)
                continue
            raise
        if not login_url and not password_fields and (not require_course_links or course_links > 0):
            return
        if require_course_links and not login_url and not password_fields:
            print("已离开登录页，但课程列表还没加载，脚本继续等待 Blackboard 课程链接。", flush=True)
        else:
            print("Blackboard 需要登录，请在打开的浏览器窗口中完成登录；脚本会继续等待。", flush=True)
        await asyncio.sleep(2)
    raise TimeoutError("Blackboard login did not complete before --login-timeout")


async def choose_course(page, course: str) -> str:
    needle = course.casefold()
    entries = await visible_course_entries(page)
    matches = [row for row in entries if needle in row["name"].casefold() or needle == row["display_id"].casefold()]
    if not matches:
        raise LookupError(f"Course was not found on the Blackboard page: {course}")
    exact = [row for row in matches if row["name"].casefold() == needle or row["display_id"].casefold() == needle]
    course_id = (exact or matches)[0]["course_id"]
    target = f"{urlsplit(page.url).scheme}://{urlsplit(page.url).netloc}/ultra/courses/{course_id}/outline"
    await page.goto(target, wait_until="domcontentloaded")
    return target


async def course_name_from_page(page, requested: str, course_id: str) -> str:
    headings = await page.evaluate(
        """() => [
          ...[...document.querySelectorAll('h1,h2,[role="heading"]')]
            .slice(0, 8).map(node => node.innerText || ''),
          document.title || ''
        ].filter(Boolean)"""
    )
    return readable_course_name(requested, "\n".join(headings), requested or course_id)


async def scan_visible_courses(page) -> list[dict[str, str]]:
    """Collect all course cards rendered by the current Blackboard course list."""
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    stable_rounds = 0
    for _ in range(30):
        newly_seen = 0
        for entry in await visible_course_entries(page):
            if entry["course_id"] not in seen:
                seen.add(entry["course_id"])
                entries.append(entry)
                newly_seen += 1
        stable_rounds = stable_rounds + 1 if newly_seen == 0 else 0
        # Wait longer when Angular course cards are still hydrating from empty skeletons.
        required_stable = 2 if entries else 12
        if stable_rounds >= required_stable:
            break
        await page.evaluate(
            """() => {
              window.scrollTo(0, document.body.scrollHeight);
              for (const el of document.querySelectorAll('main, [role="main"], .base-courses, .bb-course-list, div')) {
                const st = getComputedStyle(el);
                if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 40) {
                  el.scrollTop = Math.min(el.scrollHeight, el.scrollTop + Math.max(400, Math.floor(el.clientHeight * 0.85)));
                }
              }
            }"""
        )
        await page.wait_for_timeout(350 if entries else 500)
    return entries


async def wait_for_selected_courses(page, codes, known) -> list[dict[str, str]]:
    """Return visible courses selected by config, retrying while the list loads.

    An empty code list means every visible course. known maps a course id that
    is already downloaded to its module code, so a renamed card still matches.
    """
    from course_session import course_code, course_selected

    allowed = [str(code).strip() for code in (codes or []) if str(code).strip()]
    known_ids = {
        str(course_id): course_code(code)
        for course_id, code in (known or {}).items() if course_id
    }
    if not allowed and not known_ids:
        return await scan_visible_courses(page)
    missing_ids: set[str] = set(known_ids)
    missing_codes: set[str] = {code.upper() for code in allowed}
    found: list[dict[str, str]] = []
    for _ in range(15):
        rows = await scan_visible_courses(page)
        found = [
            row for row in rows
            if row.get("course_id") in known_ids or course_selected(row.get("name", ""), allowed)
        ]
        found_ids = {row.get("course_id") for row in found}
        found_codes: set[str] = set()
        allowed_upper = {code.upper() for code in allowed}
        for row in found:
            course_id = row.get("course_id")
            if course_id in known_ids and known_ids[course_id]:
                found_codes.add(known_ids[course_id])
            token = course_code(row.get("name", ""))
            head = token.split("-")[0].split("_")[0]
            if token in allowed_upper:
                found_codes.add(token)
            if head in allowed_upper:
                found_codes.add(head)
        missing_ids = set(known_ids) - found_ids
        missing_codes = allowed_upper - found_codes
        if not missing_ids and not missing_codes:
            return sorted(found, key=lambda row: row.get("name") or "")
        await page.wait_for_timeout(1000)
    details = []
    if missing_ids:
        details.append("course ids: " + ", ".join(sorted(str(item) for item in missing_ids)))
    if missing_codes:
        details.append("course codes: " + ", ".join(sorted(missing_codes)))
    raise RuntimeError("Current visible course list is missing configured " + "; ".join(details))


async def course_content_children(context, course_id: str, parent_id: str,
                                  timeout_ms: int) -> list[dict]:
    base = f"{HOST}{BLACKBOARD_API_ROOT}/courses/{course_id}/contents/{parent_id}/children"
    url = base
    results: list[dict] = []
    seen_urls: set[str] = set()
    for _ in range(100):
        if url in seen_urls:
            break
        seen_urls.add(url)
        response = await context.request.get(url, timeout=timeout_ms)
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"Blackboard content API returned HTTP {response.status} for {parent_id}")
        payload = await response.json()
        results.extend(payload.get("results", []))
        paging = payload.get("paging", {})
        next_url = paging.get("nextPage") or paging.get("nextPageUrl")
        if not next_url:
            break
        url = urljoin(base, next_url)
    return results


async def course_content_item(context, course_id: str, item_id: str, timeout_ms: int) -> dict:
    url = f"{HOST}{BLACKBOARD_API_ROOT}/courses/{course_id}/contents/{item_id}"
    response = await context.request.get(url, timeout=timeout_ms)
    if response.status < 200 or response.status >= 300:
        raise RuntimeError(f"Blackboard content API returned HTTP {response.status} for {item_id}")
    return await response.json()


async def collect_assignments(context, course_id: str, timeout_ms: int, max_depth: int = 8) -> list[dict]:
    """Walk visible content and return assignment records. Does not start attempts."""
    found: list[dict] = []
    seen: set[str] = set()

    async def walk(parent_id: str, path: list[str], depth: int) -> None:
        if depth > max_depth or parent_id in seen:
            return
        seen.add(parent_id)
        children = await course_content_children(context, course_id, parent_id, timeout_ms)
        for item in sorted(children, key=lambda value: value.get("position", 0)):
            if item.get("visibility") not in (None, "VISIBLE"):
                continue
            title = (item.get("title") or "").strip()
            handler = item.get("contentHandler") or ""
            item_id = item.get("id") or ""
            parts = path + ([title] if title else [])
            if handler in ASSESSMENT_HANDLERS:
                full = item
                instructions = (((item.get("contentDetail") or {}).get(handler) or {}).get("test") or {}).get("assessment", {})
                item_body = item.get("body") if isinstance(item.get("body"), dict) else {}
                has_inline = bool(
                    (instructions.get("instructions") or {}).get("rawText")
                    or item_body.get("rawText")
                )
                if item_id and not has_inline:
                    full = await course_content_item(context, course_id, item_id, timeout_ms)
                record = assessment_record_from_item(full, base_url=HOST.rstrip("/") + "/")
                if record:
                    record["path"] = parts
                    found.append(record)
                continue
            if handler in CONTAINER_HANDLERS and item_id:
                await walk(item_id, parts, depth + 1)

    await walk("ROOT", [], 0)
    return found


async def discover_course_materials(context, course_id: str, course_url: str,
                                    timeout_ms: int, max_depth: int = 8) -> list[dict[str, str]]:
    """Read visible lecture/tutorial content through Blackboard's course-content API."""
    visited: set[str] = set()
    results: list[dict[str, str]] = []

    async def walk(parent_id: str, section: str, title_path: tuple[str, ...], depth: int) -> None:
        if depth > max_depth or parent_id in visited:
            return
        visited.add(parent_id)
        children = await course_content_children(context, course_id, parent_id, timeout_ms)
        for item in sorted(children, key=lambda value: value.get("position", 0)):
            if item.get("visibility") not in (None, "VISIBLE"):
                continue
            title = item.get("title", "").strip()
            handler = item.get("contentHandler", "")
            item_id = item.get("id", "")
            path = (*title_path, title) if title else title_path
            if handler == "resource/x-bb-file":
                direct = content_file_from_item(item, course_url, section or "Course Content")
                if direct:
                    results.append(direct)
                continue
            if handler in CONTAINER_HANDLERS and item_id:
                if parent_id == "ROOT":
                    if not any(hint in title.casefold() for hint in SECTION_HINTS):
                        print(f"  [skip root folder] {title}", flush=True)
                        continue
                    child_section = title
                    child_path = ()
                else:
                    child_section = section
                    child_path = path
                await walk(item_id, child_section, child_path, depth + 1)
                continue

            attachments = content_files_from_body(item.get("body", {}), base_url=course_url)
            for attachment in attachments:
                attachment["section"] = section
                attachment["content_title"] = " / ".join(title_path)
                attachment["page_url"] = course_url
                attachment["source_modified"] = item.get("modifiedDate")
                results.append(attachment)
            if not attachments:
                text = body_text_from_blackboard(item.get("body", {}))
                if text and title_path:
                    results.append({
                        "href": urljoin(course_url, item.get("body", {}).get("webLocation", "")),
                        "label": f"{title_path[-1]}.txt",
                        "download": "true",
                        "section": section,
                        "content_title": " / ".join(title_path),
                        "page_url": course_url,
                        "content_text": text,
                        "source_key": f"blackboard-content://{course_id}/{item_id}?kind=html-text",
                        "source_modified": item.get("modifiedDate"),
                    })

    await walk("ROOT", "", (), 0)
    for order, item in enumerate(results, 1):
        item["order"] = order
    return results


async def download_course(page, context, course: str, output_root: Path, args,
                          course_url: str | None = None, course_id: str = "") -> dict:
    if course_url:
        await page.goto(course_url, wait_until="domcontentloaded")
        target_url = course_url
    else:
        await page.goto(args.course_url, wait_until="domcontentloaded")
        target_url = None
    await wait_for_login(page, args.login_timeout, require_course_links=not course_url)
    if not course_url and args.course:
        target_url = await choose_course(page, course)
    elif not target_url:
        target_url = page.url
    course_id = course_id or course_id_from_url(target_url)
    if not course_url and args.course:
        course = await course_name_from_page(page, course, course_id)
    course_root = course_folder_path(output_root, course, course_id)
    course_root.mkdir(parents=True, exist_ok=True)
    manifest_path = course_root / "blackboard-manifest.json"
    manifest = load_manifest(manifest_path, course)
    manifest.update({"course": course, "course_id": course_id or None,
                     "course_url": normalise_url(target_url), "updated_at": now_iso()})
    existing = {}
    by_hash = {}
    for item in manifest["items"]:
        if item.get("status") == "failed" or not item.get("sha256") or not item.get("relative_path"):
            continue
        by_hash[item["sha256"]] = item
        if item.get("source_key") and item.get("status") != "superseded":
            key = item["source_key"]
            # Older duplicate-content replacements left two rows marked current.
            if key in existing:
                existing[key]["status"] = "superseded"
            existing[key] = item
    await page.wait_for_timeout(args.settle_ms)
    try:
        found = await discover_course_materials(context, course_id, target_url,
                                                args.request_timeout * 1000,
                                                args.crawl_depth + 2)
    except Exception as exc:
        manifest.update({"scan_status": "failed", "scan_error": str(exc), "scanned_at": now_iso()})
        save_manifest(manifest_path, manifest)
        raise
    found = filter_materials(found, args.include)
    if not found:
        record_empty_scan(manifest, args.include)
        save_manifest(manifest_path, manifest)
        print(f"{course}: no matching materials yet; recorded and will rescan next run", flush=True)
        return manifest

    print(f"{course}: detected {len(found)} possible attachments", flush=True)
    failed_count = 0
    for order, row in enumerate(found, 1):
        key = row.get("source_key") or normalise_url(row["href"])
        if row.get("content_text") is not None and not row.get("source_key"):
            key += "#content:" + row.get("content_title", row["label"])
        old = existing.get(key)
        if source_file_is_unchanged(course_root, old, row):
            fix_duplicate_extension(course_root, old)
            old.update({"order": order, "section": row.get("section", ""),
                        "source_modified": row.get("source_modified"), "status": "skipped_source_unchanged"})
            print(f"  skip unchanged: {row['label']}", flush=True)
            continue
        headers = {}
        valid_local = local_copy_matches(course_root, old)
        if valid_local and old.get("etag"):
            headers["If-None-Match"] = old["etag"]
        if valid_local and old.get("last_modified"):
            headers["If-Modified-Since"] = old["last_modified"]
        try:
            if row.get("content_text") is not None:
                response = None
                body = row["content_text"].encode("utf-8")
                output_label = row["label"]
                content_type = "text/plain; charset=utf-8"
            else:
                response, body, output_label, _ = await fetch_attachment(
                    context, row, headers, args.request_timeout * 1000)
                content_type = response.headers.get("content-type", "")
            if response is not None and response.status == 304:
                if not valid_local:
                    raise RuntimeError("Received HTTP 304 without a verified local copy")
                fix_duplicate_extension(course_root, old)
                old.update({"order": order, "section": row.get("section", ""),
                            "source_modified": row.get("source_modified"), "status": "skipped_unchanged"})
                print(f"  skip unchanged: {row['label']}", flush=True)
                continue
            digest = hashlib.sha256(body).hexdigest()
            if valid_local and old["sha256"] == digest:
                fix_duplicate_extension(course_root, old)
                old.update({"order": order, "section": row.get("section", ""), "status": "skipped_duplicate",
                            "size": len(body),
                            "source_modified": row.get("source_modified"),
                            "etag": response.headers.get("etag", old.get("etag")) if response is not None else old.get("etag"),
                            "last_modified": response.headers.get("last-modified", old.get("last_modified")) if response is not None else old.get("last_modified")})
                print(f"  skip duplicate: {row['label']}", flush=True)
                continue
            duplicate = by_hash.get(digest)
            if local_copy_matches(course_root, duplicate):
                relative_path = duplicate["relative_path"]
                status = "duplicate"
            else:
                suffix = extension_from(row["href"], output_label, content_type)
                if not suffix:
                    suffix = ".bin"
                target = stable_file_path(course_root, row.get("section", ""), order, output_label, suffix)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(body)
                relative_path = str(target.relative_to(course_root))
                status = "updated" if old else "downloaded"
            entry = {"order": order, "section": row.get("section", ""), "title": output_label,
                     "source_key": key, "page_url": row.get("page_url", target_url), "relative_path": relative_path,
                     "size": len(body), "sha256": digest,
                     "source_modified": row.get("source_modified"),
                     "etag": response.headers.get("etag") if response is not None else None,
                     "last_modified": response.headers.get("last-modified") if response is not None else None,
                     "downloaded_at": now_iso(), "status": status,
                     "source_kind": "blackboard_html_text" if row.get("content_text") is not None else "file_attachment"}
            if status == "duplicate":
                entry["duplicate_of"] = relative_path
            if old:
                old["status"] = "superseded"
            manifest["items"].append(entry)
            existing[key] = entry
            by_hash[digest] = entry
            print(f"  {entry['status']}: {entry['relative_path']}", flush=True)
        except Exception as exc:  # keep the batch resumable when one item fails
            failed_count += 1
            manifest["items"].append({"order": order, "section": row.get("section", ""),
                "title": row["label"], "source_key": key, "page_url": row.get("page_url", target_url),
                "status": "failed", "error": str(exc), "attempted_at": now_iso()})
            print(f"  failed: {row['label']} ({exc})", file=sys.stderr, flush=True)
    manifest.update({"scan_status": "partial" if failed_count else "materials_found",
                     "scanned_at": now_iso(), "matched_count": len(found), "failed_count": failed_count})
    save_manifest(manifest_path, manifest)
    return manifest


async def run(args, before_close=None) -> int:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("Playwright is required: install it in the Python environment used to run this script.", file=sys.stderr)
        return 2
    parts = urlsplit(getattr(args, "course_url", "") or "")
    if parts.scheme and parts.netloc:
        set_host(f"{parts.scheme}://{parts.netloc}")
    output_root = Path(args.output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    profile_dir = Path(args.profile_dir).resolve() if args.profile_dir else output_root.parent / ".blackboard-browser-profile"
    failures = 0
    async with async_playwright() as playwright:
        launch = {"headless": False, "accept_downloads": True, "locale": "en-SG"}
        if args.browser_executable:
            launch["executable_path"] = args.browser_executable
        else:
            launch["channel"] = args.browser_channel
        context = await playwright.chromium.launch_persistent_context(str(profile_dir), **launch)
        page = context.pages[0] if context.pages else await context.new_page()
        try:
            if args.all_courses:
                await page.goto(args.course_url, wait_until="domcontentloaded")
                await wait_for_login(page, args.login_timeout, require_course_links=True)
                codes = list(getattr(args, "course_codes", None) or [])
                known = dict(getattr(args, "known_courses", None) or {})
                if codes or known:
                    course_entries = await wait_for_selected_courses(page, codes, known)
                else:
                    course_entries = await scan_visible_courses(page)
                if not course_entries:
                    raise LookupError("No visible Blackboard course cards found on the course list page")
                print(f"Found {len(course_entries)} visible courses", flush=True)
            else:
                course_entries = [{"name": course, "course_id": "", "url": ""} for course in args.course]
            for course_entry in course_entries:
                course = course_entry["name"]
                try:
                    await download_course(page, context, course, output_root, args,
                                          course_entry.get("url") or None,
                                          course_entry.get("course_id", ""))
                except Exception as exc:
                    failures += 1
                    print(f"{course}: {exc}", file=sys.stderr, flush=True)
            if before_close is not None:
                await before_close(context, page)
        finally:
            await context.close()
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="Path to config.json. Defaults to config.json beside this script")
    parser.add_argument("--course-url", help="Blackboard course list URL. Defaults to course_list in config.json")
    course_mode = parser.add_mutually_exclusive_group(required=True)
    course_mode.add_argument("--course", action="append", help="Course code or title; repeat for selected courses")
    course_mode.add_argument("--all-courses", action="store_true",
                             help="Use course_codes from config.json, or every visible course when that list is empty")
    parser.add_argument("--output-root", help="Folder that will contain one directory per course. Defaults to config.json")
    parser.add_argument("--profile-dir", help="Persistent browser profile used only for this sync")
    parser.add_argument("--browser-channel", default="chrome", help="Playwright browser channel, default: chrome")
    parser.add_argument("--browser-executable", help="Explicit Chrome/Chromium executable path")
    parser.add_argument("--login-timeout", type=int, default=300)
    parser.add_argument("--request-timeout", type=int, default=60)
    parser.add_argument("--settle-ms", type=int, default=1500)
    parser.add_argument("--crawl-depth", type=int, default=1,
                        help="Nested Blackboard content pages to inspect, default: 1")
    parser.add_argument("--include", action="append",
                        help="Only keep attachments whose title or section contains this text; repeatable")
    args = parser.parse_args()
    config_path = Path(args.config) if args.config else Path(__file__).resolve().parent / "config.json"
    cfg = None
    if args.config and not config_path.is_file():
        parser.error(f"Config file not found: {config_path}")
    if config_path.is_file():
        from course_session import known_from_config, load_config
        cfg = load_config(config_path)
        set_host(cfg["host"])
    if not args.course_url:
        if not cfg:
            parser.error("Pass --course-url, or copy config.example.json to config.json")
        args.course_url = cfg["course_list"]
    if not args.output_root:
        if not cfg:
            parser.error("Pass --output-root, or set output_root in config.json")
        args.output_root = str(cfg["output_root"])
    if not args.profile_dir and cfg:
        args.profile_dir = cfg["profile_dir"]
    if not args.browser_executable and cfg and cfg["browser_executable"]:
        args.browser_executable = cfg["browser_executable"]
    if cfg and args.browser_channel == "chrome":
        args.browser_channel = cfg["browser_channel"]
    if args.all_courses and cfg and cfg["course_codes"]:
        args.course_codes = cfg["course_codes"]
        args.known_courses = known_from_config(cfg)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
