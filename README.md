# Slate

English | [简体中文](README.zh-CN.md)

Local-first CLI toolkit for syncing course materials from **Blackboard Learn Ultra** (default: NTULearn) and compiling offline bilingual PDF readers and interactive Markdown study digests.

> **Privacy by design:** Every user keeps their own courses, download directory, and Chrome profile in a local `config.json`. This repository contains only reusable tooling—no course files, personal notes, or browser sessions.

## Features

- **Incremental course sync (`refresh_sources.py`, `blackboard_batch_download.py`)** — Downloads lectures, notes, tutorials, and exam materials via Blackboard Ultra (`/ultra/course`, `/learn/api/v1`, `bbcswebdav`) with SHA-256 manifests (`blackboard-manifest.json`) to detect new, replaced, or unchanged files.
- **Read-only announcements & assignments (`check_announcements.py`, `check_assignments.py`)** — Exports announcements to `latest-announcements.json` and saves teacher assignment briefs under `Assignments/` without ever starting an attempt or submitting work.
- **Offline bilingual PDF reader (`publish_bilingual.py`, `bilingual_queue.py`, `reader.css`, `reader.js`)** — Pairs original PDF pages with human-reviewed translations in a self-contained HTML reader + editable `.ipynb` notebook, featuring a collapsible/draggable sidebar, resizable split-screen ratio, keyword search, reading bookmarks, question-vs-solution comparison, and print CSS.
- **Interactive study digest builder (`build_exam_digest.py`)** — Compiles structured Markdown course digests into offline HTML with hierarchical TOC/search filtering, reading-position resume, exact `#chapter-1-page-XX` slide links, and clean print layout (defaults to all-content mode; `--enable-scope-filter` is optional for ad hoc builds).

## Compatibility & Scope

- Works with **Blackboard Learn Ultra** sites exposing `/ultra/course` (default host: `https://ntulearn.ntu.edu.sg`). Any school SSO login works because authentication happens directly in Chrome.
- Does **not** support Canvas, Moodle, Brightspace, Google Classroom, or legacy Blackboard Original (`/webapps/blackboard/`).
- Strictly **read-only**: never starts assignment attempts, submits work, or reads/copies everyday browser cookies.

## Quick Start

Requires **Python 3.10+**.

```bash
pip install -r requirements.txt
playwright install chrome
cp config.example.json config.json
```

Edit `config.json` with your local paths and module codes:

| Key | Description |
| :--- | :--- |
| `host` | Blackboard Ultra origin (default: `https://ntulearn.ntu.edu.sg`). |
| `output_root` | Target folder for synced course directories (relative paths resolve beside `config.json`). |
| `profile_dir` | Dedicated Chrome profile directory used only by Slate. Do **not** point at your daily browser profile. |
| `browser_executable` | Optional explicit path to Chrome; leave empty to use Playwright's `chrome` channel. |
| `course_codes` | List of course codes to sync (matched against the first token on each course card). Empty list syncs all visible courses. |

## Commands

Run browser-based commands **sequentially** (they share `profile_dir`):

```bash
# Sync course materials + check assignment briefs in one browser session
python refresh_sources.py

# Check assignments or announcements standalone
python check_assignments.py
python check_announcements.py

# Standalone course downloader (by config or explicit --course)
python blackboard_batch_download.py --all-courses
python blackboard_batch_download.py --course-url https://ntulearn.ntu.edu.sg/ultra/course --course COURSE101 --output-root courses --profile-dir .blackboard-browser-profile
```

Offline reader & digest commands (no browser required):

```bash
# Reconcile downloaded manifests against bilingual readers/notebooks
python bilingual_queue.py

# Compile a Markdown digest into an offline interactive HTML page
python build_exam_digest.py path/to/Digest.md path/to/Digest.html --course "COURSE101" --title "Course Digest"
```

## Testing

```bash
pytest
```

All unit tests run completely offline without a browser or network connection, including a guard (`tests/test_config.py`) ensuring no term-specific or machine-specific paths leak into tracked files.

## What Stays Local

`config.json`, `profile_dir`, downloaded course files, `runs/`, generated JSON reports, and any personal digest data are gitignored and never committed to this repository.
