# Slate

[English](README.md) | 简体中文

面向 **Blackboard Learn Ultra**（默认站点：NTULearn）的本地优先命令行工具集，用于增量同步课程资料，并编译离线双语 PDF 读本与交互式 Markdown 课程精讲。

> **隐私边界设计：** 每位用户均在本地 `config.json` 中独立配置课程代码、下载目录与 Chrome 配置文件。本仓库仅包含可复用工具代码，不含任何课件文件、个人笔记或浏览器会话。

## 核心功能

- **课程资料增量同步（`refresh_sources.py`、`blackboard_batch_download.py`）** — 通过 Blackboard Ultra（`/ultra/course`、`/learn/api/v1`、`bbcswebdav`）下载讲义、笔记、习题与考前资料，并生成带 SHA-256 校验的 `blackboard-manifest.json`，自动区分新增、替换与未变更文件。
- **只读公告与作业说明抓取（`check_announcements.py`、`check_assignments.py`）** — 将课程公告导出至 `latest-announcements.json`，并在各课程 `Assignments/` 下保存教师发布的作业说明，全程只读，绝不点击开始作答或提交作业。
- **离线双语 PDF 读本（`publish_bilingual.py`、`bilingual_queue.py`、`reader.css`、`reader.js`）** — 将英文原页与校对后的中文翻译打包为自包含离线 HTML 读本及可编辑 `.ipynb` 笔记本，支持可折叠/拖拽侧边栏、可调分屏比例、关键词检索、阅读书签、题解对照与打印样式。
- **交互式课程精讲构建（`build_exam_digest.py`）** — 将结构化 Markdown 精讲编译为离线 HTML，支持多级目录与关键词实时过滤、阅读位置自动恢复、精确 `#chapter-1-page-XX` 课件页跳转及清晰打印排版（默认全量展示所有章节，可选 `--enable-scope-filter` 仅用于临时按需构建）。

## 适用范围与安全边界

- 适用于启用 `/ultra/course` 课程列表的 **Blackboard Learn Ultra** 站点（默认 `https://ntulearn.ntu.edu.sg`）；登录过程直接在 Chrome 中完成，因此兼容各类高校单点登录（SSO）。
- **不支持** Canvas、Moodle、Brightspace、Google Classroom，以及旧版 Blackboard Original（`/webapps/blackboard/`）。
- 严格**只读**：不会开启作业作答、不会提交任何内容，也不读取或复制日常浏览器的 Cookie。

## 快速开始

需要 **Python 3.10+**。

```bash
pip install -r requirements.txt
playwright install chrome
cp config.example.json config.json
```

编辑本地 `config.json`：

| 配置项 | 说明 |
| :--- | :--- |
| `host` | Blackboard Ultra 站点域名（默认 `https://ntulearn.ntu.edu.sg`）。 |
| `output_root` | 同步课程目录的根目录（相对路径以 `config.json` 所在目录为基准）。 |
| `profile_dir` | 专供 Slate 使用的独立 Chrome 配置目录，**切勿**指向日常使用的浏览器配置。 |
| `browser_executable` | 可选的 Chrome 可执行文件路径；留空则使用 Playwright 的 `chrome` 通道。 |
| `course_codes` | 需要同步的课程代码列表（按课程卡片首词匹配）；留空则同步登录后可见的全部课程。 |

## 常用命令

涉及浏览器的命令共享同一个 `profile_dir`，请**串行**执行：

```bash
# 一次登录会话内完成课程资料同步与作业说明检查
python refresh_sources.py

# 单独检查作业说明或课程公告
python check_assignments.py
python check_announcements.py

# 独立下载器（按 config.json 或手动指定 --course）
python blackboard_batch_download.py --all-courses
python blackboard_batch_download.py --course-url https://ntulearn.ntu.edu.sg/ultra/course --course COURSE101 --output-root courses --profile-dir .blackboard-browser-profile
```

离线读本与精讲命令（无需启动浏览器）：

```bash
# 核对本地下载清单与双语读本/笔记本覆盖率
python bilingual_queue.py

# 将 Markdown 精讲编译为离线交互式 HTML
python build_exam_digest.py path/to/Digest.md path/to/Digest.html --course "COURSE101" --title "Course Digest"
```

## 离线测试

```bash
pytest
```

全部单元测试均可离线运行，无需浏览器或网络连接；其中 `tests/test_config.py` 会自动校验仓库文件不含特定学期、课程代码或本机绝对路径。

## 仅留存在本机的内容

`config.json`、`profile_dir`、下载的课程文件、`runs/`、生成的 JSON 报告及个人精讲数据均已加入 `.gitignore`，不会被提交至本仓库。
