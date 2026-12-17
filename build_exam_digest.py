"""Build an offline, print-friendly Course Complete Digest HTML page.

Default mode renders every slide note in full with no exam-scope filter, which is
the standard for all courses: students choose their own focus while reading.

For backwards compatibility, an optional scope filter can still be enabled via
``--enable-scope-filter`` and Markdown comments such as:
    <!-- scope: midterm -->
    <!-- scope: post-midterm -->
    <!-- scope: all -->

Usage:
    python build_exam_digest.py <input.md> <output.html> \
        --course "CS101 · COURSE NAME" \
        --title "CS101 Course Complete Digest" \
        --quick-guide "Midterm_Review_Guide.html"
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup, Comment, Tag
from markdown_it import MarkdownIt

MD = MarkdownIt("commonmark", {"html": True}).enable("table")

_CJK_PUNCT = r"""[（()）“”"「」『』《》〈〉【】\[\]：:；;，,。、？！?!·—–\-/\\~～%％]"""
_CJK_WORD = r"[\u4e00-\u9fffA-Za-z0-9]"
_BOLD_EDGE = re.compile(
    rf"(?P<opening>(?<={_CJK_WORD})(?=\*\*{_CJK_PUNCT}))|(?<={_CJK_PUNCT}\*\*)(?={_CJK_WORD})"
)
_SCOPE_COMMENT = re.compile(r"^\s*scope\s*:\s*([A-Za-z0-9_-]+)\s*$", re.I)

DEFAULT_SCOPE_LABELS = {
    "all": "📚 全部范围",
    "midterm": "🎯 只看期中范围",
    "post-midterm": "🆕 只看期中后新增",
}
SCOPE_BADGES = {
    "midterm": "期中",
    "post-midterm": "期中后",
}


def normalize_cjk_bold(text: str) -> str:
    """Insert a space only where CommonMark parses a strong delimiter touching CJK punctuation.

    Never mutates inline code, URLs, or fenced code blocks.
    """
    if not _BOLD_EDGE.search(text):
        return text
    marker = "digest-bold-edge-"
    while marker in text:
        marker += "x"
    candidates: dict[str, tuple[int, bool]] = {}

    def probe(match: re.Match) -> str:
        tag = f"<!--{marker}{match.start()}-->"
        candidates[tag] = (match.start(), match.lastgroup == "opening")
        return tag

    positions: list[int] = []
    for block in MD.parse(_BOLD_EDGE.sub(probe, text)):
        tokens = [t for t in (block.children or []) if t.type != "text" or t.content]
        for i, token in enumerate(tokens):
            if token.type != "html_inline" or token.content not in candidates:
                continue
            position, opening = candidates[token.content]
            neighbor = i + 1 if opening else i - 1
            expected = "strong_open" if opening else "strong_close"
            if 0 <= neighbor < len(tokens) and tokens[neighbor].type == expected:
                positions.append(position)
    for position in sorted(positions, reverse=True):
        text = text[:position] + " " + text[position:]
    return text


_MATH_DISPLAY = re.compile(r"\$\$(.+?)\$\$", re.S)
_MATH_INLINE = re.compile(r"(?<!\\)(?<!\$)\$(?!\$)(?=\S)(.+?)(?<=\S)(?<!\\)\$(?!\$)")
_FENCE_OR_CODE = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")


def _protect_math(text: str) -> tuple[str, dict[str, str]]:
    """Protect $...$ and $$...$$ outside code blocks from CommonMark _/* mangling."""
    store: dict[str, str] = {}
    counter = 0

    def stash(m: re.Match) -> str:
        nonlocal counter
        key = f"DIGESTMATHTOKEN{counter}END"
        counter += 1
        store[key] = html.escape(m.group(0), quote=False)
        return key

    parts = _FENCE_OR_CODE.split(text)
    for idx in range(0, len(parts), 2):
        seg = _MATH_DISPLAY.sub(stash, parts[idx])
        seg = _MATH_INLINE.sub(stash, seg)
        parts[idx] = seg
    return "".join(parts), store


def render_markdown(text: str) -> str:
    protected, math_store = _protect_math(text)
    normalized = normalize_cjk_bold(protected)
    rendered = MD.render(normalized)
    if "**" in rendered:
        check_md = MarkdownIt("commonmark", {"html": True}).enable("table").disable("text_join")
        for block in check_md.parse(normalized):
            for token in block.children or []:
                if token.type == "text" and re.search(r"\*\*(?=\S)[^*\n]+?(?<=\S)\*\*", token.content):
                    raise ValueError(f"Unrendered ** bold markdown near: {token.content[:80]!r}")
    for key, val in math_store.items():
        rendered = rendered.replace(key, val)
    return rendered


CSS = """
:root{
  --size:16px;--sidebar-w:255px;
  --ink:#1f2f37;--muted:#5c6c74;--accent:#157365;--accent-dark:#0e554a;
  --line:#d8e3dc;--paper:#fffefb;--canvas:#f0f4ef;--soft:#ebf6f0;
  --warn-bg:#fff8ee;--warn-line:#d98a2b;--warn-ink:#7a4708;
  --pill-bg:#e8f4ee;--pill-border:#b9d8ca;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth;scroll-padding-top:70px}
body{margin:0;color:var(--ink);background:var(--canvas);font:var(--size)/1.82 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}
a{color:#116962;text-decoration-thickness:1px;text-underline-offset:3px}
a:hover{color:#083f39}
button,select{font:inherit;font-size:13px;border:1px solid #c5d6cd;border-radius:6px;padding:5px 10px;background:#fff;color:var(--ink);cursor:pointer}
button:hover,select:hover{background:var(--soft);border-color:var(--accent)}
button.active{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:650}
.progress{position:fixed;top:0;left:0;height:4px;background:var(--accent);z-index:60;width:0}
.sticky-bar{
  position:sticky;top:0;z-index:40;display:flex;align-items:center;gap:7px;flex-wrap:wrap;
  padding:8px 16px;background:#fffffff7;border-bottom:1px solid var(--line);font-size:13px;
}
.sticky-bar .course{color:var(--accent);font-size:11.5px;font-weight:750;letter-spacing:.08em;margin-right:4px}
.sticky-bar .spacer{flex:1;min-width:8px}
.sticky-bar a{font-size:12.5px;padding:4px 9px;border-radius:6px;background:var(--soft);text-decoration:none;font-weight:600;white-space:nowrap}
.sticky-bar a:hover{background:#d7eee2}
.sidebar-toggle-btn{background:#f2f8f5;border-color:#9fc0b1;color:#115747;font-weight:650}
.scope-bar{display:inline-flex;align-items:center;gap:5px;flex-wrap:wrap}
.scope-btn{font-size:12.5px;padding:4px 10px;border-radius:999px;background:#f7fbf8;border-color:#bfd6ca;color:#214e41}
.scope-btn.active{background:var(--accent);border-color:var(--accent);color:#fff}
.resume-btn{background:#eaf5ef;border-color:#7fb397;color:#0f5647;font-weight:600}
.shell{max-width:1520px;margin:0 auto;display:grid;grid-template-columns:var(--sidebar-w) minmax(0,1fr);gap:22px;padding:20px 22px 72px}
body.sidebar-hidden .shell{grid-template-columns:minmax(0,1fr)!important}
body.sidebar-hidden aside{display:none!important}
body.is-resizing{user-select:none!important;cursor:col-resize!important}
aside{
  position:sticky;top:60px;align-self:start;max-height:calc(100vh - 76px);overflow:auto;
  font-size:13px;padding:12px 14px 14px 12px;background:#fff;border:1px solid var(--line);
  border-radius:12px;
}
.sidebar-resizer{position:absolute;top:0;right:0;width:7px;height:100%;cursor:col-resize;z-index:12;transition:background .15s}
.sidebar-resizer:hover,.sidebar-resizer.dragging{background:#15736544}
.brand{letter-spacing:.14em;color:var(--accent);font-weight:750;font-size:11px;margin-bottom:8px}
.toc-label{font-weight:700;margin:8px 0 6px;font-size:13.5px}
.search-box{width:100%;padding:7px 10px;border:1px solid #c6d7ce;border-radius:7px;font:inherit;font-size:13px;background:#fff;margin-bottom:6px}
.search-box:focus{outline:2px solid #8ec2b0;border-color:var(--accent)}
.search-status{font-size:12px;color:var(--muted);margin-bottom:8px;min-height:18px}
nav ol{padding:0;list-style:none;margin:0}
nav li{margin:0 0 5px;line-height:1.48}
nav li.sub{padding-left:12px;font-size:12px}
nav a{color:#4d5f57;text-decoration:none;display:block;border-left:2px solid transparent;padding:2px 4px 2px 8px;border-radius:0 5px 5px 0}
nav a:hover,nav a.active{color:var(--accent-dark);border-left-color:var(--accent);background:#e8f4ee;font-weight:650}
main{min-width:0;background:var(--paper);border:1px solid var(--line);border-radius:14px;padding:28px 38px 44px;box-shadow:0 10px 38px #263b2b08}
h1,h2,h3,h4{line-height:1.45;overflow-wrap:anywhere}
h1{font-size:1.7em;margin:0 0 14px;font-weight:750;color:#12342c}
h2{font-size:1.35em;margin:34px 0 12px;padding:9px 14px;background:var(--soft);border-left:4px solid var(--accent);border-radius:0 8px 8px 0;color:#123b31}
h3{font-size:1.12em;margin:24px 0 10px;padding-top:8px;border-top:1px dashed var(--line);color:#18453a}
h4{font-size:1em;margin:16px 0 8px;color:#245246}
.scope-pill{float:right;margin:3px 0 0 10px;font-size:11.5px;font-weight:700;padding:1px 8px;border-radius:999px;background:#e4f3ec;color:#0f5a49;border:1px solid #b5d8c8;white-space:nowrap}
.scope-pill.post-midterm{background:#fff4e2;color:#8c4f0a;border-color:#e8c488}
p{margin:10px 0}
strong{font-weight:750;color:#143a30}
blockquote{margin:14px 0;background:var(--soft);border-left:4px solid #459674;padding:10px 16px;border-radius:0 8px 8px 0}
blockquote.trap{background:var(--warn-bg);border-left-color:var(--warn-line)}
blockquote.trap strong{color:var(--warn-ink)}
blockquote p{margin:6px 0}
blockquote ul{margin:6px 0;padding-left:1.35em}
ul,ol{padding-left:1.45em}
li{margin:5px 0}
.slide-ref{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:8px 0 14px;padding:7px 11px;background:#f5faf7;border:1px solid #d5e6dc;border-radius:8px;font-size:13px}
.slide-ref a{display:inline-flex;align-items:center;gap:4px;padding:2px 9px;border-radius:999px;background:var(--pill-bg);border:1px solid var(--pill-border);color:#0f584a;text-decoration:none;font-weight:600;font-size:12.5px}
.slide-ref a:hover{background:#d4ecdf;border-color:var(--accent)}
.table-wrap{overflow-x:auto;margin:16px 0}
table{border-collapse:collapse;width:100%;font-size:.9em;line-height:1.7}
th,td{padding:9px 11px;vertical-align:top;border-bottom:1px solid var(--line);text-align:left}
th{background:#edf3ee;color:#21463a;font-weight:700}
tr:nth-child(even) td{background:#fafbf8}
code{font:0.9em/1.6 Consolas,"Microsoft YaHei",monospace;background:#edf3ee;color:#1f4a3c;border-radius:4px;padding:1px 5px;overflow-wrap:anywhere}
pre{background:#eff4ef;border:1px solid #d7e3d8;border-radius:8px;padding:12px 15px;overflow-x:auto;line-height:1.68;font-size:.86em}
pre code{background:none;padding:0;white-space:pre;overflow-wrap:normal}
details{background:#fafcf9;border:1px solid #d6e4da;border-radius:8px;padding:10px 14px;margin:12px 0;font-size:.95em}
details[open]{border-color:#7fb099}
summary{cursor:pointer;color:#1a5946;font-weight:650}
hr{border:0;border-top:1px solid var(--line);margin:22px 0}
.mobile-toc{display:none}
.sec-hidden,.toc-hidden{display:none!important}
.footer{margin-top:34px;padding-top:14px;border-top:1px solid var(--line);font-size:12.5px;color:var(--muted)}
@media(max-width:1020px){
  .shell{grid-template-columns:1fr;padding:14px}
  aside{display:none}
  .mobile-toc{display:block;margin:12px 0}
  main{padding:20px 22px}
  .sidebar-toggle-btn,.sidebar-resizer{display:none!important}
}
@media(max-width:640px){
  .sticky-bar{position:static;padding:8px 10px;gap:5px}
  .sticky-bar .spacer{display:none}
  main{padding:16px 13px;border-radius:10px}
  h1{font-size:1.45em}h2{font-size:1.2em}h3{font-size:1.05em}
  th,td{padding:7px 8px}
}
@media print{
  body{background:#fff;font-size:10pt}
  .shell{display:block;padding:0;max-width:none}
  aside,.sticky-bar,.progress,.mobile-toc,.sidebar-resizer{display:none!important}
  main{padding:0;border:0;box-shadow:none}
  h1{font-size:17pt}h2{font-size:13pt;break-after:avoid;background:#f2f6f3}h3{font-size:11.5pt;break-after:avoid}
  blockquote,table,pre,details{break-inside:avoid}
  a{color:#000;text-decoration:none}
}
"""

JS = """
(() => {
  const cfg = JSON.parse(document.getElementById('digest-config')?.textContent || '{}');
  const slug = cfg.slug || 'course-digest';
  const SB_HIDE_KEY = 'ntu-digest-sidebar-hidden';
  const SB_W_KEY = 'ntu-digest-sidebar-w';
  const SCOPE_KEY = 'ntu-digest-scope:' + slug;
  const POS_KEY = 'ntu-digest-last-sec:' + slug;
  const FONT_KEY = 'ntu-bilingual-font';
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const rootEl = document.documentElement;

  // Reading progress bar
  const bar = document.querySelector('.progress');
  const onScroll = () => {
    const h = document.documentElement;
    const max = h.scrollHeight - h.clientHeight;
    if (bar && max > 0) bar.style.width = Math.min(100, (h.scrollTop / max) * 100) + '%';
  };
  window.addEventListener('scroll', onScroll, {passive: true});
  onScroll();

  // Font size (synced with bilingual readers)
  const fontSel = document.getElementById('fontSize');
  if (fontSel) {
    fontSel.addEventListener('input', () => {
      rootEl.style.setProperty('--size', fontSel.value + 'px');
      try { localStorage.setItem(FONT_KEY, fontSel.value); } catch {}
    });
    try {
      const n = localStorage.getItem(FONT_KEY);
      if (['14','15','16','17','18','20'].includes(n)) {
        fontSel.value = n;
        rootEl.style.setProperty('--size', n + 'px');
      }
    } catch {}
  }

  // Collapsible & draggable sidebar (AI side-panel friendly)
  const sbBtn = document.getElementById('toggle-sidebar');
  const aside = document.querySelector('aside');
  function applySidebarHidden(hidden) {
    document.body.classList.toggle('sidebar-hidden', hidden);
    if (sbBtn) {
      sbBtn.classList.toggle('active', hidden);
      sbBtn.textContent = hidden ? '☰ 展开目录' : '☰ 隐藏目录';
      sbBtn.setAttribute('aria-pressed', String(hidden));
    }
    try { localStorage.setItem(SB_HIDE_KEY, hidden ? '1' : '0'); } catch {}
  }
  function applySidebarWidth(px) {
    const w = clamp(Math.round(px), 165, 380);
    rootEl.style.setProperty('--sidebar-w', w + 'px');
    try { localStorage.setItem(SB_W_KEY, String(w)); } catch {}
  }
  if (sbBtn) {
    sbBtn.addEventListener('click', () => applySidebarHidden(!document.body.classList.contains('sidebar-hidden')));
  }
  if (aside) {
    const handle = document.createElement('div');
    handle.className = 'sidebar-resizer';
    handle.title = '左右拖动调节目录宽度（双击恢复默认）';
    aside.append(handle);
    handle.addEventListener('dblclick', () => applySidebarWidth(255));
    handle.addEventListener('pointerdown', e => {
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      handle.classList.add('dragging');
      document.body.classList.add('is-resizing');
      const startX = e.clientX;
      const startW = aside.getBoundingClientRect().width;
      const onMove = ev => applySidebarWidth(startW + (ev.clientX - startX));
      const onUp = () => {
        handle.classList.remove('dragging');
        document.body.classList.remove('is-resizing');
        handle.removeEventListener('pointermove', onMove);
        handle.removeEventListener('pointerup', onUp);
        handle.removeEventListener('pointercancel', onUp);
      };
      handle.addEventListener('pointermove', onMove);
      handle.addEventListener('pointerup', onUp);
      handle.addEventListener('pointercancel', onUp);
    });
  }
  try {
    const savedW = +(localStorage.getItem(SB_W_KEY) || 0);
    if (savedW >= 165 && savedW <= 380) applySidebarWidth(savedW);
    applySidebarHidden(localStorage.getItem(SB_HIDE_KEY) === '1');
  } catch { applySidebarHidden(false); }

  // Toggle all details
  const toggleBtn = document.getElementById('toggle-details');
  if (toggleBtn) {
    let open = false;
    toggleBtn.addEventListener('click', () => {
      open = !open;
      document.querySelectorAll('article details').forEach(d => { d.open = open; });
      toggleBtn.textContent = open ? '收起全部例题' : '展开全部例题';
    });
  }

  // Group article into structured chapters (H2) and subsections (H3)
  const article = document.querySelector('article');
  const chapters = [];
  let curChapter = null;
  let curSub = null;
  Array.from(article.children).forEach(el => {
    if (el.tagName === 'H2') {
      curChapter = {heading: el, scope: el.dataset.scope || 'all', introNodes: [el], subs: []};
      chapters.push(curChapter);
      curSub = null;
    } else if (el.tagName === 'H3') {
      if (!curChapter) {
        curChapter = {heading: null, scope: 'all', introNodes: [], subs: []};
        chapters.push(curChapter);
      }
      curSub = {heading: el, scope: el.dataset.scope || curChapter.scope || 'all', nodes: [el]};
      curChapter.subs.push(curSub);
    } else if (curSub) {
      curSub.nodes.push(el);
    } else if (curChapter) {
      curChapter.introNodes.push(el);
    }
  });

  const tocLisById = new Map();
  document.querySelectorAll('nav a[href^="#"]').forEach(a => {
    const id = a.getAttribute('href').slice(1);
    if (!tocLisById.has(id)) tocLisById.set(id, []);
    tocLisById.get(id).push(a.closest('li'));
  });

  const input = document.getElementById('digest-search');
  const status = document.getElementById('search-status');
  const scopeBtns = Array.from(document.querySelectorAll('.scope-btn'));
  let activeScope = cfg.defaultScope || 'all';

  function scopeMatches(itemScope, selected) {
    if (!selected || selected === 'all') return true;
    if (!itemScope || itemScope === 'all') return true;
    return itemScope === selected;
  }

  function applyFilters() {
    const q = (input?.value || '').trim().toLowerCase();
    let visibleSubs = 0;
    let totalInScope = 0;

    chapters.forEach(ch => {
      const chIntroText = ch.introNodes.map(n => n.textContent).join(' ').toLowerCase();
      let anySubVisible = false;

      ch.subs.forEach(sub => {
        const inScope = scopeMatches(sub.scope, activeScope);
        if (inScope) totalInScope++;
        const subText = sub.nodes.map(n => n.textContent).join(' ').toLowerCase();
        const matchQ = !q || subText.includes(q) || chIntroText.includes(q);
        const show = inScope && matchQ;
        sub.nodes.forEach(n => n.classList.toggle('sec-hidden', !show));
        (tocLisById.get(sub.heading.id) || []).forEach(li => li?.classList.toggle('toc-hidden', !show));
        if (show) {
          anySubVisible = true;
          visibleSubs++;
        }
      });

      const chInScope = ch.subs.length ? anySubVisible : (scopeMatches(ch.scope, activeScope) && (!q || chIntroText.includes(q)));
      if (!ch.subs.length && scopeMatches(ch.scope, activeScope)) totalInScope++;
      if (!ch.subs.length && chInScope) visibleSubs++;
      ch.introNodes.forEach(n => n.classList.toggle('sec-hidden', !chInScope));
      if (ch.heading) {
        (tocLisById.get(ch.heading.id) || []).forEach(li => li?.classList.toggle('toc-hidden', !chInScope));
      }
    });

    if (status) {
      if (q) status.textContent = visibleSubs ? `当前范围匹配 ${visibleSubs} / ${totalInScope} 节` : '当前范围未找到匹配内容';
      else if (activeScope !== 'all') status.textContent = `已聚焦：${cfg.scopeLabels?.[activeScope] || activeScope}（${totalInScope} 节）`;
      else status.textContent = `显示全部 ${totalInScope} 节`;
    }
  }

  function setScope(scope, persist = true) {
    activeScope = scope;
    scopeBtns.forEach(b => b.classList.toggle('active', b.dataset.scope === scope));
    if (persist) {
      try { localStorage.setItem(SCOPE_KEY, scope); } catch {}
    }
    applyFilters();
  }

  scopeBtns.forEach(btn => btn.addEventListener('click', () => setScope(btn.dataset.scope, true)));
  if (input) input.addEventListener('input', applyFilters);

  const urlScope = new URLSearchParams(location.search).get('scope');
  if (urlScope && (urlScope === 'all' || cfg.scopes?.includes(urlScope))) {
    setScope(urlScope, false);
  } else {
    try {
      const savedScope = localStorage.getItem(SCOPE_KEY);
      if (savedScope && (savedScope === 'all' || cfg.scopes?.includes(savedScope))) setScope(savedScope, false);
      else setScope(activeScope, false);
    } catch { setScope(activeScope, false); }
  }

  // Active TOC highlight + auto last-read section bookmark
  const headings = Array.from(document.querySelectorAll('article h2[id], article h3[id]'));
  const tocLinks = new Map();
  document.querySelectorAll('aside nav a[href^="#"]').forEach(a => tocLinks.set(a.getAttribute('href').slice(1), a));
  const resumeBtn = document.getElementById('resume-pos');
  let userScrolled = false;
  setTimeout(() => {
    window.addEventListener('wheel', () => { userScrolled = true; }, {passive: true, once: true});
    window.addEventListener('touchmove', () => { userScrolled = true; }, {passive: true, once: true});
  }, 400);
  if (resumeBtn) {
    try {
      const savedId = localStorage.getItem(POS_KEY);
      const target = savedId && document.getElementById(savedId);
      if (target) {
        resumeBtn.hidden = false;
        resumeBtn.textContent = '🔖 续读：' + target.textContent.replace(/期中后|期中/g, '').trim().slice(0, 14);
        resumeBtn.addEventListener('click', () => {
          if (target.classList.contains('sec-hidden')) setScope('all', false);
          target.scrollIntoView({behavior: 'smooth', block: 'start'});
        });
      }
    } catch {}
  }
  if ('IntersectionObserver' in window && headings.length) {
    const io = new IntersectionObserver(entries => {
      entries.forEach(e => {
        if (e.isIntersecting && !e.target.classList.contains('sec-hidden')) {
          tocLinks.forEach(a => a.classList.remove('active'));
          const active = tocLinks.get(e.target.id);
          if (active) active.classList.add('active');
          if (userScrolled) {
            try { localStorage.setItem(POS_KEY, e.target.id); } catch {}
          }
        }
      });
    }, {rootMargin: '-10% 0px -75% 0px'});
    headings.forEach(h => io.observe(h));
  }
})();
"""


def _parse_scope_labels(raw: str | None) -> dict[str, str]:
    labels = dict(DEFAULT_SCOPE_LABELS)
    if not raw:
        return labels
    for pair in raw.split(","):
        if "=" in pair:
            key, value = pair.split("=", 1)
            key, value = key.strip(), value.strip()
            if key and value:
                labels[key] = value
    return labels


def build_html(
    md_path: Path,
    out_path: Path,
    course: str,
    title: str,
    quick_guide: str | None = None,
    other_label: str | None = None,
    other_href: str | None = None,
    default_scope: str = "all",
    scope_labels_raw: str | None = None,
    enable_scope_filter: bool = False,
) -> dict:
    raw = md_path.read_text(encoding="utf-8")
    body_html = render_markdown(raw)
    soup = BeautifulSoup(body_html, "html.parser")

    # Parse <!-- scope: NAME --> comments; strip them cleanly, and only show scope pills/bars when explicitly enabled
    pending_scope: str | None = None
    active_h2_scope = "all"
    discovered_scopes: list[str] = []

    for node in list(soup.children):
        if isinstance(node, Comment):
            match = _SCOPE_COMMENT.match(str(node))
            if match:
                pending_scope = match.group(1).lower()
                node.extract()
            continue
        if isinstance(node, Tag) and node.name in ("h2", "h3"):
            if node.name == "h2":
                active_h2_scope = pending_scope or "all"
                sec_scope = active_h2_scope
            else:
                sec_scope = pending_scope or active_h2_scope
            pending_scope = None
            if enable_scope_filter:
                node["data-scope"] = sec_scope
                if sec_scope != "all" and sec_scope not in discovered_scopes:
                    discovered_scopes.append(sec_scope)
                if sec_scope in SCOPE_BADGES:
                    pill = soup.new_tag("span", **{"class": f"scope-pill {sec_scope}"})
                    pill.string = SCOPE_BADGES[sec_scope]
                    node.append(pill)
            else:
                node["data-scope"] = "all"

    # Wrap tables for horizontal scrolling
    for tbl in soup.find_all("table"):
        wrap = soup.new_tag("div", **{"class": "table-wrap"})
        tbl.wrap(wrap)

    # Highlight trap blockquotes automatically
    for bq in soup.find_all("blockquote"):
        txt = bq.get_text(" ", strip=True)
        if any(k in txt for k in ("易错", "陷阱", "⚠️", "避坑", "必考坑")):
            bq["class"] = bq.get("class", []) + ["trap"]

    # Style slide-ref paragraphs automatically
    for p in soup.find_all("p"):
        txt = p.get_text(" ", strip=True)
        if txt.startswith(("📖", "双语原页", "原页定位")):
            p["class"] = p.get("class", []) + ["slide-ref"]

    # Build TOC from h2 and h3
    toc_items: list[tuple[str, str, str, str]] = []
    sec_idx = 0
    for tag in soup.find_all(["h2", "h3"]):
        sec_idx += 1
        anchor = f"sec-{sec_idx}"
        tag["id"] = anchor
        clean_label = "".join(
            child.get_text(" ", strip=True) if isinstance(child, Tag) and "scope-pill" not in (child.get("class") or [])
            else (str(child) if not isinstance(child, Tag) else "")
            for child in tag.children
        ).strip()
        toc_items.append((tag.name, anchor, clean_label, tag.get("data-scope", "all")))

    toc_html_parts = ["<ol>"]
    for level, anchor, label, sc in toc_items:
        cls = "sub" if level == "h3" else "chapter"
        toc_html_parts.append(
            f'<li class="{cls}" data-scope="{html.escape(sc)}"><a href="#{anchor}">{html.escape(label)}</a></li>'
        )
    toc_html_parts.append("</ol>")
    toc_html = "".join(toc_html_parts)

    scope_labels = _parse_scope_labels(scope_labels_raw)
    effective_default = default_scope.lower() if default_scope.lower() in discovered_scopes else "all"
    scope_bar_html = ""
    if discovered_scopes:
        buttons = []
        order = [s for s in ("midterm", "post-midterm") if s in discovered_scopes] + [
            s for s in discovered_scopes if s not in ("midterm", "post-midterm")
        ]
        for s in order:
            lbl = scope_labels.get(s, s)
            buttons.append(f'<button type="button" class="scope-btn" data-scope="{html.escape(s)}">{html.escape(lbl)}</button>')
        buttons.append(f'<button type="button" class="scope-btn" data-scope="all">{html.escape(scope_labels.get("all", "📚 全部范围"))}</button>')
        scope_bar_html = f'<div class="scope-bar" role="group" aria-label="学习范围筛选">{"".join(buttons)}</div>'

    slug = re.sub(r"[^a-z0-9]+", "-", f"{course}-{out_path.stem}".lower()).strip("-") or hashlib.sha1(str(out_path).encode()).hexdigest()[:10]
    digest_cfg = {
        "slug": slug,
        "defaultScope": effective_default,
        "scopes": discovered_scopes,
        "scopeLabels": scope_labels if discovered_scopes else {"all": scope_labels.get("all", "📚 全部范围")},
    }

    right_links = [
        '<a href="../Study_Guide.html">本课学习板</a>',
        '<a href="../../00_Study_Dashboard.html">五门课总览</a>',
    ]
    if quick_guide:
        right_links.append(f'<a href="{html.escape(quick_guide)}">速览攻略</a>')
    if other_label and other_href:
        right_links.append(f'<a href="{html.escape(other_href)}">{html.escape(other_label)}</a>')

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{html.escape(title)}</title>
<link rel="icon" type="image/svg+xml" sizes="any" href="../../study-book.svg"/>
<script id="digest-config" type="application/json">{json.dumps(digest_cfg, ensure_ascii=False)}</script>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" crossorigin="anonymous"/>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js" crossorigin="anonymous"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js" crossorigin="anonymous" onload="renderMathInElement(document.body,{{delimiters:[{{left:'$$',right:'$$',display:true}},{{left:'$',right:'$',display:false}}],throwOnError:false,ignoredTags:['script','noscript','style','textarea','pre','code']}});"></script>
<style>{CSS}
article h4{{margin:1.15em 0 .45em;padding:4px 10px;border-left:3.5px solid var(--accent);background:#f3faf6;border-radius:0 6px 6px 0;font-size:1.03em;color:#114e44}}
.katex-display{{overflow-x:auto;overflow-y:hidden;padding:4px 0}}</style>
</head>
<body>
<div class="progress" aria-hidden="true"></div>
<header class="sticky-bar">
  <button id="toggle-sidebar" class="sidebar-toggle-btn" type="button">☰ 隐藏目录</button>
  <span class="course">{html.escape(course)}</span>
  {scope_bar_html}
  <label>字号 <select id="fontSize"><option value="14">14px</option><option value="15">15px</option><option value="16" selected>16px</option><option value="17">17px</option><option value="18">18px</option><option value="20">20px</option></select></label>
  <button id="resume-pos" class="resume-btn" type="button" hidden></button>
  <button id="toggle-details" type="button">展开全部例题</button>
  <span class="spacer"></span>
  {"".join(right_links)}
  <button type="button" onclick="window.print()">打印 / PDF</button>
</header>
<div class="shell">
  <aside>
    <div class="brand">COURSE COMPLETE DIGEST</div>
    <input id="digest-search" class="search-box" type="search" placeholder="筛选英文术语 / 中文关键词…"/>
    <div id="search-status" class="search-status"></div>
    <div class="toc-label">考点目录</div>
    <nav aria-label="目录">{toc_html}</nav>
  </aside>
  <main>
    <details class="mobile-toc">
      <summary>展开考点目录</summary>
      <nav aria-label="目录">{toc_html}</nav>
    </details>
    <article>{str(soup)}</article>
    <footer class="footer">
      本精讲由 <code>.course-tools/build_exam_digest.py</code> 生成（离线单文件，支持分屏折叠目录、关键词检索与打印）。每个小节均附直达双语 Slides 原页锚点，抽象图示一键核对。
    </footer>
  </main>
</div>
<script>{JS}</script>
</body>
</html>
"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".part")
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(out_path)
    print(f"Wrote {out_path} ({len(page)} chars, {len(toc_items)} TOC entries, scopes={discovered_scopes or ['all']})")
    return {"output": str(out_path), "toc_count": len(toc_items), "scopes": discovered_scopes}


def main() -> int:
    parser = argparse.ArgumentParser(description="Build offline Course Complete Digest HTML from Markdown (all content shown by default).")
    parser.add_argument("input_md", type=Path)
    parser.add_argument("output_html", type=Path)
    parser.add_argument("--course", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--default-scope", default="all", help="Default active scope filter when --enable-scope-filter is set")
    parser.add_argument("--enable-scope-filter", action="store_true", help="Show interactive scope filter buttons/pills")
    parser.add_argument("--scope-labels", default=None, help="Comma-separated key=label overrides")
    parser.add_argument("--quick-guide", default=None)
    parser.add_argument("--other-course-label", default=None)
    parser.add_argument("--other-course-href", default=None)
    args = parser.parse_args()
    build_html(
        args.input_md,
        args.output_html,
        course=args.course,
        title=args.title,
        quick_guide=args.quick_guide,
        other_label=args.other_course_label,
        other_href=args.other_course_href,
        default_scope=args.default_scope,
        scope_labels_raw=args.scope_labels,
        enable_scope_filter=args.enable_scope_filter,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
