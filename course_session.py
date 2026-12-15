"""Locations and browser launch for the NTULearn sync tools.

Paths, the course list, and the browser profile come from config.json.
Copy config.example.json and edit it on each machine.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

TOOLS = Path(__file__).resolve().parent
DEFAULT_HOST = "https://ntulearn.ntu.edu.sg"
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_CONFIG: dict | None = None


def resolve_path(value: str, base: Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    return path.resolve()


def load_timezone(name: str):
    label = (name or "Asia/Singapore").strip()
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(label)
    except Exception:
        if label in {"Asia/Singapore", "Singapore", "SGT"}:
            return timezone(timedelta(hours=8))
        raise ValueError(f"Unknown timezone {label!r}. Install tzdata, or use Asia/Singapore.") from None


def _int_setting(data: dict, key: str, default: int, minimum: int = 0) -> int:
    raw = data.get(key)
    if raw is None or raw == "":
        return default
    value = int(raw)
    if value < minimum:
        raise ValueError(f"config {key} must be >= {minimum}, got {value}")
    return value


def load_config(path: Path | None = None) -> dict:
    """Read one machine's settings. Does not invent a semester or a course list."""
    config_path = Path(path) if path else TOOLS / "config.json"
    if not config_path.is_file():
        raise FileNotFoundError(
            f"Missing {config_path}. Copy config.example.json to config.json and set output_root and profile_dir."
        )
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{config_path} must contain a JSON object")
    host_value = (data.get("host") or DEFAULT_HOST).strip()
    parts = urlsplit(host_value if "://" in host_value else "https://" + host_value)
    if not parts.scheme or not parts.netloc:
        raise ValueError("config host must be a URL such as https://ntulearn.ntu.edu.sg")
    host = f"{parts.scheme}://{parts.netloc}"
    output_value = data.get("output_root")
    profile_value = data.get("profile_dir")
    if not output_value or not str(output_value).strip():
        raise ValueError("config.json needs output_root, the folder that will contain one directory per course")
    if not profile_value or not str(profile_value).strip():
        raise ValueError("config.json needs profile_dir, a browser profile used only for this sync")
    base = config_path.parent
    codes = data.get("course_codes") or []
    if isinstance(codes, str):
        codes = [codes]
    if not isinstance(codes, list):
        raise ValueError("course_codes must be a list of module codes, or an empty list for every visible course")
    return {
        "host": host,
        "course_list": (data.get("course_list") or f"{host}/ultra/course").strip(),
        "output_root": resolve_path(str(output_value).strip(), base),
        "profile_dir": str(resolve_path(str(profile_value).strip(), base)),
        "browser_executable": (data.get("browser_executable") or "").strip(),
        "browser_channel": (data.get("browser_channel") or "chrome").strip() or "chrome",
        "timezone": load_timezone(data.get("timezone") or "Asia/Singapore"),
        "course_codes": [str(code).strip() for code in codes if str(code).strip()],
        "login_timeout": _int_setting(data, "login_timeout", 600, minimum=1),
        "request_timeout": _int_setting(data, "request_timeout", 60, minimum=1),
        "settle_ms": _int_setting(data, "settle_ms", 1500, minimum=0),
        "crawl_depth": _int_setting(data, "crawl_depth", 6, minimum=0),
        "term_label": (data.get("term_label") or "").strip(),
    }


def get_config() -> dict:
    global _CONFIG
    if _CONFIG is None:
        _CONFIG = load_config()
    return _CONFIG


def course_code(name: str) -> str:
    parts = (name or "").strip().split()
    return parts[0].upper() if parts else ""


def course_selected(name: str, codes) -> bool:
    """Empty codes means every course. A code matches the first word of the course name."""
    allowed = {str(code).strip().upper() for code in (codes or []) if str(code).strip()}
    if not allowed:
        return True
    token = course_code(name)
    if token in allowed:
        return True
    head = token.split("-")[0].split("_")[0]
    return bool(head) and head in allowed


def load_course_meta(include_folder: bool = False, config: dict | None = None) -> list[dict]:
    """Courses that already have a download manifest and match course_codes."""
    cfg = config or get_config()
    root = Path(cfg["output_root"])
    if not root.is_dir():
        return []
    items = []
    for manifest_path in sorted(root.glob("*/blackboard-manifest.json")):
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        course = data.get("course") or manifest_path.parent.name
        if not course_selected(course, cfg["course_codes"]):
            continue
        item = {
            "code": course_code(course),
            "course": course,
            "course_id": data.get("course_id"),
            "course_url": data.get("course_url"),
        }
        if include_folder:
            item["folder"] = manifest_path.parent
        items.append(item)
    return items


def known_from_config(config: dict | None = None) -> dict[str, str]:
    """Course ids already downloaded, limited to the configured course codes."""
    known = {}
    for item in load_course_meta(config=config):
        if item.get("course_id"):
            known[item["course_id"]] = item["code"]
    return known


def now_sgt() -> str:
    """Timestamp in the configured timezone. The default is Asia/Singapore."""
    return datetime.now(get_config()["timezone"]).isoformat(timespec="seconds")


def clear_proxy() -> None:
    for key in PROXY_KEYS:
        os.environ.pop(key, None)


async def launch_context(playwright, accept_downloads: bool = False):
    cfg = get_config()
    launch = {"headless": False, "locale": "en-SG", "accept_downloads": accept_downloads}
    if cfg["browser_executable"]:
        launch["executable_path"] = cfg["browser_executable"]
    else:
        launch["channel"] = cfg["browser_channel"]
    return await playwright.chromium.launch_persistent_context(cfg["profile_dir"], **launch)
