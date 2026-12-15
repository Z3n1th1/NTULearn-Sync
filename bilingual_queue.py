"""Track required new/replaced PDFs separately from source download success."""
from pathlib import Path
from urllib.parse import unquote, urlsplit
import argparse
import hashlib
import json
import re
import shutil
import subprocess
from collections import defaultdict
from bs4 import BeautifulSoup
from PIL import Image
from publish_bilingual import MD, normalize_cjk_bold
from source_registry import atomic_json_write, queue_lock, reconcile_pdf_registry
from datetime import datetime, timezone, timedelta

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def enqueue_pdf_updates(report,tools_dir):
 return refresh_queue(tools_dir, report)

def physical_page_count(source):
    pdfinfo = shutil.which('pdfinfo')
    if pdfinfo:
        result = subprocess.run([pdfinfo, str(source)], capture_output=True, timeout=30, check=True)
        match = re.search(rb'^Pages:\s*(\d+)\s*$', result.stdout, re.MULTILINE)
        if match and int(match[1]) > 0:
            return int(match[1])
        raise ValueError('Missing PDF page count')
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        pages = len(PdfReader(source).pages)
    except PdfReadError as error:
        raise ValueError('Cannot read PDF page count') from error
    if not pages:
        raise ValueError('Source PDF has no pages')
    return pages


def local_target(base, href):
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or not parts.path:
        return None
    return (base / unquote(parts.path)).resolve()


def entry_links(path):
    try:
        document = BeautifulSoup(path.read_text(encoding='utf8'), 'html.parser')
    except (OSError, UnicodeError):
        return {}
    targets = defaultdict(set)
    for anchor in document.select('a[href]'):
        href = anchor['href']
        try:
            target = local_target(path.parent, href)
        except (OSError, ValueError):
            continue
        if target:
            targets[target].add(unquote(urlsplit(href).fragment))
    return targets


def notebook_text(cell):
    source = cell.get('source', '')
    if isinstance(source, list) and all(isinstance(line, str) for line in source):
        return ''.join(source)
    return source if isinstance(source, str) else ''


def compact_text(element):
    return ' '.join(element.get_text(' ', strip=True).split())


def verify_publication(notebook, data, source, digest, physical_count, entry_points):
    metadata = data['metadata']
    pairs = metadata['courseware_pairs']
    issues = defaultdict(set)

    def flag(issue, page=0):
        issues[issue].add(page)

    excerpted = metadata.get('excerpted_pages') or []
    if isinstance(excerpted, list) and all(type(p) is int and 1 <= p <= len(pairs) for p in excerpted):
        for page in excerpted:
            flag('defensive_excerpt_only', page)
    else:
        flag('invalid_excerpted_pages')
        excerpted = []
    if physical_count and (len(pairs) != physical_count or metadata.get('source_page_count', physical_count) != physical_count):
        flag('physical_page_count_mismatch')

    cells = data.get('cells', [])
    roles = {'original_image', 'translation'}
    by_pair = defaultdict(dict)
    cell_ids = set()
    for cell in cells if isinstance(cells, list) else []:
        if not isinstance(cell, dict):
            flag('invalid_notebook_cell')
            continue
        ident = cell.get('id')
        # IDs became mandatory in nbformat 4.5. Preserve valid older notebooks.
        if ident is not None or data.get('nbformat_minor', 0) >= 5:
            if not isinstance(ident, str) or not ident or ident in cell_ids:
                flag('invalid_or_duplicate_cell_id')
            else:
                cell_ids.add(ident)
        cell_metadata = cell.get('metadata', {})
        fields = cell_metadata.get('courseware') if isinstance(cell_metadata, dict) else None
        if not isinstance(fields, dict) or fields.get('role') not in roles:
            continue  # Personal annotation cells are allowed alongside published pairs.
        pair_id, role = fields.get('pair_id'), fields['role']
        if not isinstance(pair_id, str) or not pair_id:
            flag('invalid_pair_id')
            continue
        if role in by_pair[pair_id]:
            flag('duplicate_notebook_role')
        by_pair[pair_id][role] = cell

    reader = notebook.with_name(notebook.name.replace('_Bilingual_Notes.ipynb', '_Bilingual_Reader.html'))
    document = None
    cards = []
    anchors = set()
    if reader.is_file():
        document = BeautifulSoup(reader.read_text(encoding='utf8'), 'html.parser')
        cards = document.select('.page-card')
        anchors = {element['id'] for element in document.select('[id]')}
        source_note = document.select_one('.source-note')
        if not source_note or digest not in source_note.get_text() or len(cards) != len(pairs):
            flag('reader_coverage_or_source_mismatch')
    else:
        flag('missing_reader')

    pair_ids = set()
    images = set()
    for page, pair in enumerate(pairs, 1):
        if not isinstance(pair, dict):
            flag('invalid_page_pair', page)
            continue
        pair_id = pair.get('pair_id')
        if not isinstance(pair_id, str) or not pair_id or pair_id in pair_ids:
            flag('invalid_pair_id', page)
            continue
        pair_ids.add(pair_id)
        if type(pair.get('pdf_page_1based')) is not int or pair['pdf_page_1based'] != page:
            flag('noncontinuous_page_pairs', page)
        if pair.get('source_sha256') != digest:
            flag('stale_source_or_missing_page_image', page)
        img = pair.get('image')
        image = local_target(notebook.parent, img) if isinstance(img, str) else None
        if not image or not image.is_relative_to(notebook.parent.resolve()) or image in images:
            flag('invalid_or_duplicate_page_image', page)
        else:
            images.add(image)
            try:
                with Image.open(image) as opened:
                    opened.load()
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                flag('unreadable_page_image', page)

        translation = ''
        matching = by_pair.get(pair_id, {})
        if matching.keys() != roles:
            flag('incomplete_notebook_cells', page)
        for role, cell in matching.items():
            fields = cell['metadata']['courseware']
            if cell.get('cell_type') != 'markdown' or any(fields.get(k) != pair.get(k) for k in ('pdf_page_1based', 'image', 'source_sha256')):
                flag('notebook_pair_mismatch', page)
            body = notebook_text(cell)
            if role == 'original_image':
                image_targets = [local_target(notebook.parent, token.attrGet('src')) for block in MD.parse(body)
                                 for token in (block.children or []) if token.type == 'image' and token.attrGet('src')]
                if not image or image not in image_targets:
                    flag('original_cell_image_mismatch', page)
            else:
                rendered = BeautifulSoup(MD.render(normalize_cjk_bold(body)), 'html.parser')
                translation = compact_text(rendered)
                for heading in rendered.select('h1,h2,h3,h4,h5,h6,script,style'):
                    heading.decompose()
                prose = compact_text(rendered)
                if not prose or re.fullmatch(r'(?:TODO|TBD|待翻译|待补充|待译|占位)[。.!…\s]*', prose, re.I):
                    flag('empty_translation', page)

        if page <= len(cards):
            card = cards[page - 1]
            anchor = f'chapter-1-page-{page}'
            if card.get('id') != anchor or card.get('data-page') != str(page):
                flag('reader_page_id_mismatch', page)
            pictures = card.select('.original img[src]')
            if len(pictures) != 1 or local_target(reader.parent, pictures[0]['src']) != image:
                flag('reader_original_image_mismatch', page)
            sections = card.select('.translation')
            if len(sections) != 1 or not translation or translation != compact_text(sections[0]):
                flag('reader_translation_mismatch', page)
            if page not in excerpted:
                link = card.select_one('.page-head a[href]')
                if not link or local_target(reader.parent, link['href']) != source or urlsplit(link['href']).fragment != f'page={page}':
                    flag('reader_pdf_page_link_mismatch', page)

    if by_pair.keys() - pair_ids:
        flag('unmatched_notebook_cells')
    for label, targets in entry_points.items():
        fragments = targets.get(reader.resolve(), set())
        if not fragments or any(f and f not in anchors for f in fragments):
            flag(label + '_not_linked')
    result = {'notebook': str(notebook), 'reader': str(reader), 'page_count': len(pairs)}
    if excerpted:
        result['excerpted_pages'] = excerpted
    result['issue_pages'] = {name: sorted(p for p in pages if p) for name, pages in issues.items() if any(pages)}
    return result, set(issues)


def refresh_queue(tools_dir, report=None):
    tools = Path(tools_dir)
    with queue_lock(tools):
        return _refresh_queue_locked(tools, report)


def _refresh_queue_locked(tools, report):
    from course_session import load_config
    root = load_config(Path(tools) / 'config.json')['output_root']
    registry = reconcile_pdf_registry(tools, report)
    publications = defaultdict(list)
    for notebook in root.glob('*/Bilingual/*_Bilingual_Notes.ipynb'):
        try:
            data = json.loads(notebook.read_text(encoding='utf8'))
            pairs = data['metadata']['courseware_pairs']
            if isinstance(pairs, list) and pairs:
                publications[(notebook.parent.parent.name, pairs[0]['source_sha256'])].append((notebook, data))
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            continue  # A missing match stays pending in the registry.

    items = []
    guides = {}
    dashboard = entry_links(root / '00_Study_Dashboard.html')
    for item in registry['required'].values():
        state = dict(item)
        issues = set()
        physical_count = None
        source, digest = Path(item['source']).resolve(), item['source_sha256']
        try:
            if not source.is_file() or sha(source) != digest:
                issues.add('source_missing_or_hash_mismatch')
            else:
                physical_count = physical_page_count(source)
                state['physical_page_count'] = physical_count
        except (OSError, ValueError, ImportError, subprocess.SubprocessError):
            issues.add('unreadable_source_pdf')

        course = item['course']
        found = publications.get((course, digest), [])
        if len(found) != 1:
            issues.add('missing_or_ambiguous_current_notebook')
        else:
            if course not in guides:
                guides[course] = entry_links(root / course / 'Study_Guide.html')
            notebook, data = found[0]
            try:
                fields, problems = verify_publication(notebook, data, source, digest, physical_count,
                                                     {'guide': guides[course], 'dashboard': dashboard})
                state.update(fields)
                issues.update(problems)
            except (OSError, ValueError, TypeError, UnicodeError):
                issues.add('unreadable_publication')

        state.update(status='pending' if issues else 'complete', issues=sorted(issues))
        items.append(state)
    pending = sum(item['status'] == 'pending' for item in items)
    out = {
        'schema': 'ntu-bilingual-queue-v1',
        'checked_at': datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),
        'download_success_is_not_delivery_success': True,
        'required_pdf_count': len(items), 'complete_pdf_count': len(items) - pending,
        'pending_pdf_count': pending, 'status': 'pending_bilingual_delivery' if pending else 'complete',
        'items': items,
        'note': 'Covers newly added/replaced PDFs since user policy. Untouched legacy PDFs without translations are not claimed complete. ZIP-contained PDFs require explicit registration after extraction.'
    }
    atomic_json_write(tools / 'pending-bilingual.json', out)
    return out


if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--report',type=Path);a=p.parse_args();tools=Path(__file__).resolve().parent
 result=enqueue_pdf_updates(json.loads(a.report.read_text(encoding='utf8')),tools) if a.report else refresh_queue(tools)
 print(json.dumps({k:v for k,v in result.items() if k!='items'},ensure_ascii=False))
