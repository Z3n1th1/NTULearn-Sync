"""Read-only Blackboard Ultra announcements checker for the courses in config.json."""
from __future__ import annotations
import asyncio
import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright

from course_session import clear_proxy, course_code, course_selected, get_config, launch_context, load_course_meta, now_sgt

TOOLS = Path(__file__).resolve().parent
DIAG_FILE = TOOLS / "runs" / "diagnostics" / "blackboard-scan" / "announcements-latest.json"
OUT_FILE = TOOLS / "latest-announcements.json"
import blackboard_batch_download as dl


def clean_url(u: str) -> str:
    p = urlsplit(u)
    return f"{p.scheme}://{p.netloc}{p.path}" if p.scheme else p.path


def scrub(x):
    if isinstance(x, dict):
        return {
            k: scrub(v)
            for k, v in x.items()
            if not re.search(r"token|cookie|authorization|signature|signedurl", k, re.I)
        }
    if isinstance(x, list):
        return [scrub(v) for v in x]
    if isinstance(x, str):
        return re.sub(r"https?://[^\s<>\"']+", lambda m: clean_url(m.group(0)), x)
    return x


async def fetch_announcements_for_course(ctx, page, meta: dict) -> dict:
    cid = meta["course_id"]
    origin = dl.HOST.rstrip("/")
    netloc = urlsplit(origin).netloc
    timeout_ms = get_config()["request_timeout"] * 1000
    base_api = f"{origin}/learn/api/v1/courses/{cid}/announcements"
    records = []
    observed_url = None
    method = "direct_api"

    url = base_api + "?limit=100"
    seen = set()
    res = await ctx.request.get(url, timeout=timeout_ms)
    if 200 <= res.status < 300:
        observed_url = clean_url(url)
        payload = await res.json()
        while True:
            seen.add(url)
            records.extend(payload.get("results", []))
            paging = payload.get("paging") or {}
            nxt = paging.get("nextPage") or paging.get("nextPageUrl")
            if not nxt:
                break
            nxt_url = urljoin(url, nxt)
            if nxt_url in seen or urlsplit(nxt_url).netloc != netloc:
                break
            r2 = await ctx.request.get(nxt_url, timeout=timeout_ms)
            if not (200 <= r2.status < 300):
                break
            url = nxt_url
            payload = await r2.json()
    else:
        method = f"ui_fallback(api_http_{res.status})"
        captured = []
        tasks = []

        async def on_res(r):
            if r.request.method == "GET" and cid in r.url and "announcement" in r.url.lower():
                try:
                    captured.append((r.url, r.status, await r.json()))
                except Exception:
                    pass

        def listener(r):
            tasks.append(asyncio.create_task(on_res(r)))

        page.on("response", listener)
        await page.goto(
            f"{origin}/ultra/courses/{cid}/announcements",
            wait_until="domcontentloaded",
        )
        for _ in range(15):
            if any(isinstance(x[2], dict) and isinstance(x[2].get("results"), list) for x in captured):
                break
            await page.wait_for_timeout(800)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        page.remove_listener("response", listener)
        for u, _, data in captured:
            if isinstance(data, dict) and isinstance(data.get("results"), list):
                observed_url = clean_url(u)
                records.extend(data["results"])
                break

    cleaned = []
    seen_ids = set()
    for r in records:
        rid = r.get("id")
        if rid and rid in seen_ids:
            continue
        if rid:
            seen_ids.add(rid)
        body_raw = r.get("body")
        if isinstance(body_raw, dict):
            body_text = dl.body_text_from_blackboard(body_raw)
        elif isinstance(body_raw, str):
            body_text = dl.extract_html_text(body_raw)
        else:
            body_text = ""
        cleaned.append(scrub({
            "id": rid,
            "title": r.get("title", ""),
            "created": r.get("created") or r.get("createdDate"),
            "modified": r.get("modified") or r.get("modifiedDate"),
            "availability": r.get("availability"),
            "position": r.get("position"),
            "body_text": body_text,
        }))

    cleaned.sort(key=lambda x: str(x.get("created") or x.get("modified") or ""), reverse=True)
    return {
        "code": meta["code"],
        "course": meta["course"],
        "course_id": cid,
        "checked_at_sgt": now_sgt(),
        "method": method,
        "endpoint": observed_url,
        "count": len(cleaned),
        "announcements": cleaned,
    }


async def main() -> int:
    clear_proxy()
    cfg = get_config()
    dl.set_host(cfg["host"])
    async with async_playwright() as playwright:
        ctx = await launch_context(playwright)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        try:
            await page.goto(cfg["course_list"], wait_until="domcontentloaded")
            await dl.wait_for_login(page, cfg["login_timeout"], require_course_links=True)
            metas = load_course_meta()
            found = {course_code(item.get("code", "")) for item in metas}
            missing = [code for code in cfg["course_codes"] if course_code(code) not in found]
            if not cfg["course_codes"] or not metas or missing:
                for row in await dl.scan_visible_courses(page):
                    if not course_selected(row.get("name", ""), cfg["course_codes"]):
                        continue
                    code = course_code(row.get("name", ""))
                    if code in found:
                        continue
                    metas.append({
                        "code": code or row.get("course_id"),
                        "course": row["name"],
                        "course_id": row["course_id"],
                        "course_url": row.get("url"),
                    })
                    found.add(code)
            if not metas:
                raise RuntimeError("No courses to check. Set course_codes in config.json, or sign in where courses are visible.")
            still_missing = [code for code in cfg["course_codes"] if course_code(code) not in found]
            if still_missing:
                print("Configured courses not visible in this session: " + ", ".join(still_missing), flush=True)
            results = []
            for m in metas:
                if not m.get("course_id"):
                    continue
                res = await fetch_announcements_for_course(ctx, page, m)
                results.append(res)
                print(f"{m['code']}: {res['count']} announcements ({res['method']})", flush=True)
            report = {"checked_at_sgt": now_sgt(), "courses": results}
            text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
            for target in (DIAG_FILE, OUT_FILE):
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + ".part")
                temporary.write_text(text, encoding="utf-8")
                temporary.replace(target)
            print(f"Saved: {OUT_FILE}", flush=True)
        finally:
            await ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
