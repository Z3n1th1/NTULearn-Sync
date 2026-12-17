# Slate

Save lectures, tutorials, announcements, and assignment briefs from a Blackboard Learn Ultra course site. The default site is NTULearn.

Each person sets their own courses, download folder, and browser profile in `config.json`. This repository does not contain course files or a browser session.

## Background

Slate is the board a course is written on. The tool takes that name because it copies what is already on the board after you sign in.

NTULearn is the name Nanyang Technological University uses for its learning site. The software behind that site is Blackboard Learn Ultra, made by Anthology. Slate opens NTULearn unless `host` is changed. The pages and APIs it calls belong to Blackboard Ultra.

After you sign in, it uses the Ultra course list at `/ultra/course`, each course outline, the Learn content API at `/learn/api/v1`, announcement and assessment-instruction payloads, and file bytes from Blackboard's content store (`bbcswebdav`). It does not read a private NTU file format.

`host` is the Blackboard origin. Leave it at `https://ntulearn.ntu.edu.sg` for NTU. Point it at another school when that school's course list opens as `https://<school>/ultra/course`. The login page can be that school's own single sign-on. Chrome just has to reach the course list. This repository is used against NTULearn. Another Ultra site can disable the content API or change the course cards, and the scan then stops.

It does not apply to Canvas, Moodle, Brightspace, or Google Classroom. It also does not apply to Blackboard's older Original course menu at `/webapps/blackboard/` when that school has not opened the Ultra course list. It does not start an assignment attempt, submit work, or open a gradebook you cannot already see.

## What it does

- Downloads the course files you can already see after you sign in.
- Writes one folder per course and a `blackboard-manifest.json` with file hashes, so the next run can tell new files from unchanged ones.
- Saves assignment briefs under `Assignments/`. It does not start an attempt or submit work.
- Reads announcements into `latest-announcements.json`.

## Setup

Use Python 3.10 or newer.

```
pip install -r requirements.txt
playwright install chrome
```

Copy `config.example.json` to `config.json` in this directory.

- `output_root`: folder that will contain one directory per course. A relative path is resolved from this directory.
- `profile_dir`: a Chrome profile used only by these scripts. Do not point it at the profile you use for everyday browsing. The scripts do not read or copy cookies. When the session expires, sign in in the Chrome window they open.
- `browser_executable`: full path to Chrome. Leave it empty to use Playwright's Chrome channel.
- `course_codes`: your own module codes. A code matches the first word of the course name on the course card. An empty list syncs every course visible after login. There is no built-in course list.
- `host`: Blackboard origin. The default is NTULearn, `https://ntulearn.ntu.edu.sg`. Set another origin only for a Blackboard Ultra site whose course list is `/ultra/course`.

The first run can start from an empty `output_root`. Later runs reuse the manifests already there.

## Commands

Run these one at a time. They share one browser profile and cannot use it together.

```
python refresh_sources.py
python check_assignments.py
python check_announcements.py
python blackboard_batch_download.py --all-courses
```

`refresh_sources.py` logs in once, downloads course files, then checks assignment briefs in that same browser session.

`blackboard_batch_download.py` is the downloader by itself. Pass `--course CODE` to name courses on the command line, or `--all-courses` to use `course_codes` from `config.json`.

```
python blackboard_batch_download.py --course-url https://ntulearn.ntu.edu.sg/ultra/course --course COURSE101 --output-root courses --profile-dir .blackboard-browser-profile
```

Offline bilingual reader and review utilities (`publish_bilingual.py`, `bilingual_queue.py`, `build_exam_digest.py`, `templates/reader.html`, `reader.css`, `reader.js`) pair downloaded PDFs with human-reviewed translations, track pending PDFs separately from downloads, and compile offline Markdown course digests into interactive HTML with collapsible/resizable sidebar navigation, search, reading-position resume, and exact `#chapter-1-page-XX` slide links.

`build_exam_digest.py` defaults to all-content mode: all sections are shown expanded with no midterm/final scope buttons or hidden sections (the optional `--enable-scope-filter` flag exists only for backwards-compatible ad hoc builds).

## Tests

```
pytest
```

All tests run offline without a browser or network connection.

## What stays on your machine

`config.json`, the browser profile, downloaded files, and generated reports are not part of this repository.

Assignment checking only downloads the brief the teacher posted. It does not open Start attempt, and it does not submit.
