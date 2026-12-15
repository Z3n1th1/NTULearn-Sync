"""Publish human-reviewed page translations using the current offline reader template.
This script does not translate. Every source page must already have a complete
@@PAGE N translation. It refuses stale sources and partial inputs.
"""
from pathlib import Path
from urllib.parse import quote
from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
import argparse,hashlib,html,json,os,re,tempfile
from datetime import datetime,timezone,timedelta

TOOLS=Path(__file__).resolve().parent
ROOT=None
TERM_LABEL=''
MD=MarkdownIt('commonmark',{'html':True}).enable('table')
_CJK_PUNCT=r"""[（()）“”"「」『』《》〈〉【】\[\]：:；;，,。、？！?!·—–\-/\\~～%％]"""
_CJK_WORD=r'[\u4e00-\u9fffA-Za-z0-9]'
_BOLD_EDGE = re.compile(fr'(?P<opening>(?<={_CJK_WORD})(?=\*\*{_CJK_PUNCT}))|(?<={_CJK_PUNCT}\*\*)(?={_CJK_WORD})')

def normalize_cjk_bold(text):
    """Add spacing only where CommonMark recognizes a strong delimiter at a punctuation edge."""
    if not _BOLD_EDGE.search(text):
        return text
    marker = 'course-bold-edge-'
    while marker in text:
        marker += 'x'
    candidates = {}
    def probe(match):
        tag = f'<!--{marker}{match.start()}-->'
        candidates[tag] = (match.start(), match.lastgroup == 'opening')
        return tag

    # Comments create a punctuation boundary. Inside code, URLs or fenced blocks
    # the parser never emits a comment token adjacent to a strong delimiter.
    positions = []
    for block in MD.parse(_BOLD_EDGE.sub(probe, text)):
        tokens = [t for t in block.children or [] if t.type != 'text' or t.content]
        for i, token in enumerate(tokens):
            if token.type != 'html_inline' or token.content not in candidates:
                continue
            position, opening = candidates[token.content]
            neighbor = i + 1 if opening else i - 1
            if 0 <= neighbor < len(tokens) and tokens[neighbor].type == ('strong_open' if opening else 'strong_close'):
                positions.append(position)
    for position in sorted(positions, reverse=True):
        text = text[:position] + ' ' + text[position:]
    return text

def render_translation(text, source_id, page):
    normalized = normalize_cjk_bold(text)
    rendered = MD.render(normalized)
    if '**' in rendered:
        # Inspect prose only. The parser distinguishes escaped literal stars and code.
        check_md = MarkdownIt('commonmark', {'html': True}).enable('table').disable('text_join')
        for block in check_md.parse(normalized):
            for token in block.children or []:
                if token.type == 'text' and re.search(r'\*\*(?=\S)[^*\n]+?(?<=\S)\*\*', token.content):
                    raise ValueError(f'Unrendered ** bold markdown on {source_id} page {page}')
    return rendered

def esc(x):return html.escape(str(x),quote=True)
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def digest(t):return hashlib.sha256(t.encode()).hexdigest()
def href(p,base):return quote(Path(os.path.relpath(p,base)).as_posix(),safe='/')
def cell(body,ident,meta):return {'cell_type':'markdown','id':ident,'metadata':meta,'source':body.splitlines(keepends=True)}
def celltext(c):return ''.join(c['source']) if isinstance(c['source'],list) else c['source']
PAIR_FIELDS = {'pair_id', 'source_pdf', 'source_sha256', 'pdf_page_1based', 'position', 'image'}
CELL_FIELDS = PAIR_FIELDS | {'role', 'generated_sha256'}

def intro_text(topic, count, source, folder, verification):
    return f'# {topic} · 逐页中英对照\n\n全部{count}个PDF物理页，按教师原件顺序；来源：[{source.name}]({href(source,folder)})。英文原页与中文全文配对，关键词保留English，公式/代码/数值按原文。logo、教师名、学校名、邮箱和书目保留原文。\n\n{verification}。讲义观点按原文翻译，不额外视为新闻核验；译注与原文分开。\n\n[本课学习导读](../Study_Guide.html) · [学期总览](../../00_Study_Dashboard.html)\n'

def merge_intro(previous, body, ident, source_changed, legacy_prefix):
    if not previous:
        return cell(body, ident, {'courseware': {'generated_sha256': digest(body)}})
    if previous.get('cell_type') != 'markdown':
        raise RuntimeError('Expected Markdown intro, preserve/merge manually: ' + ident)
    old_body = celltext(previous)
    metadata = previous.get('metadata', {})
    courseware = metadata.get('courseware', {})
    baseline = courseware.get('generated_sha256')
    offset = 0
    if baseline:
        # Check exact line prefixes against the saved generated hash, never a fuzzy match.
        prefix_hash = hashlib.sha256()
        prefix_length = 0
        for line in old_body.splitlines(keepends=True):
            prefix_hash.update(line.encode())
            prefix_length += len(line)
            if prefix_hash.hexdigest() == baseline:
                offset = prefix_length
                break
    elif legacy_prefix and old_body.startswith(legacy_prefix):
        offset = len(legacy_prefix)
    elif old_body.startswith(body):
        offset = len(body)
    if not offset:
        if source_changed:
            raise RuntimeError('Edited or unrecognized intro on changed source needs manual merge: ' + ident)
        return previous
    updated = body + old_body[offset:]
    fields = {**metadata, 'courseware': {**courseware, 'generated_sha256': digest(body)}}
    if updated == old_body:
        return {**previous, 'metadata': fields}
    return {**previous, **cell(updated, ident, fields)}

def staged_text(path, text):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                     dir=path.parent, prefix=path.name+'.', suffix='.part',
                                     delete=False) as file:
        file.write(text)
    return Path(file.name)

def merge_generated_cell(previous, body, ident, fields):
    metadata = previous.get('metadata', {}) if previous else {}
    courseware = metadata.get('courseware', {})
    merged = {**courseware, **fields}
    if previous:
        if previous.get('cell_type') != 'markdown':
            raise RuntimeError('Expected Markdown cell, preserve/merge manually: ' + ident)
        old_body = celltext(previous)
        baseline = courseware.get('generated_sha256')
        if old_body != body and digest(old_body) != baseline:
            if courseware.get('source_sha256') != fields['source_sha256']:
                raise RuntimeError('User-edited source page needs manual merge: ' + ident)
            return {**previous, 'metadata': {**metadata, 'courseware': merged}}
    merged['generated_sha256'] = digest(body)
    return {**(previous or {}), **cell(body, ident, {**metadata, 'courseware': merged})}

def unique_index(items, field):
    indexed = {}
    for item in items:
        key = item[field]
        if key in indexed:
            raise RuntimeError(f'Duplicate {field} requires manual merge: {key}')
        indexed[key] = item
    return indexed

def removable_generated_cell(entry):
    metadata = entry.get('metadata', {})
    fields = metadata.get('courseware', {})
    return (entry.get('cell_type') == 'markdown' and not entry.get('attachments')
            and not (entry.keys() - {'cell_type', 'id', 'metadata', 'source', 'attachments'})
            and not (metadata.keys() - {'courseware'}) and not (fields.keys() - CELL_FIELDS)
            and fields.get('role') in ('translation', 'original_image')
            and digest(celltext(entry)) == fields.get('generated_sha256'))

def translations(path):
 parts=re.split(r'^@@PAGE\s+(\d+)\s*$',Path(path).read_text(encoding='utf-8-sig'),flags=re.M);data={}
 for i in range(1,len(parts),2):
  n=int(parts[i]);body=normalize_cjk_bold(parts[i+1].strip());assert n not in data,f'Duplicate page {n}';assert body.startswith('### '),f'Missing title {n}';assert len(body)>15,f'Empty page {n}';data[n]=body
 return data
def terms(en):
 terms_path=TOOLS/'terms.tsv'
 if not terms_path.exists():return []
 clean=' '.join(line.strip() for line in en.splitlines() if line.strip() and not re.search(r'[A-Z]{2,4}\d{4}|CRYPTOGRAPHY /|LECTURE 0\d /|Trimester|Copyright',line,re.I))
 result=[];seen=set();excluded={'capability','knowledge','challenge','switch','origin','subject','object','process','frame','segment','MAC','possession'}
 for line in terms_path.read_text(encoding='utf8').splitlines():
  if '\t' not in line:continue
  word,zh=line.split('\t',1)
  if word in excluded or word.lower() in seen:continue
  variant='(?:'+re.escape(word)+'|'+re.escape(word[:-1])+'ies)' if word.endswith('y') else re.escape(word)+'s?'
  m=re.search(r'(?<![A-Za-z0-9])'+variant+r'(?![A-Za-z0-9])',clean,re.I)
  if m:
   seen.add(word.lower());result.append({'en':m.group(),'zh':zh,'canonical':word,'excerpt':clean[max(0,m.start()-50):m.end()+110]})
 return result

def publish(spec,work,template):
 source=Path(spec['source']);source_data=json.loads((work/(spec['key']+'.source.json')).read_text(encoding='utf8'));hashvalue=sha(source)
 assert source_data['sha256']==hashvalue,'Source changed since extraction';n=spec['pages'];assert source_data['page_count']==n
 now=datetime.now(timezone(timedelta(hours=8)));publication_date=now.strftime('%Y%m%d')
 verification='原文件SHA-256已与当前本地来源核对'
 report_path=TOOLS/'latest-source-report.json'
 if report_path.exists():
  latest=json.loads(report_path.read_text(encoding='utf8'))
  for c in latest.get('courses',[]):
   for item in c.get('items',[]):
    if item.get('new_sha256')==hashvalue and item.get('remote_byte_check'):
     verification='平台字节核查：'+item['remote_byte_check']['checked_at_sgt'].replace('T',' ')+'（新加坡时间）'
 tr=translations(spec['translation']);assert sorted(tr)==list(range(1,n+1)),f'Incomplete translations {spec["key"]}: {len(tr)}/{n}'
 folder=ROOT/spec['course']/'Bilingual';stem=spec['seq']+'_'+spec['topic_en'];nbpath=folder/(stem+'_Bilingual_Notes.ipynb');out=folder/(stem+'_Bilingual_Reader.html');images=folder/spec.get('image_directory','Page_Images_'+spec['topic_en'])
 assert all((images/f'page-{p:03}.png').exists() for p in range(1,n+1))
 identity={'collection_id':spec['key'].replace('_','-')+'-bilingual','subject_id':spec['key'],'scope_revision':'scope1','artifact_id':spec['key']+'-notebook-v1','course':spec['course'].split()[0],'subject_label':spec['topic_zh'],'purpose':'逐页中英对照','variant':'总册','scope_label':f'全部{n}个PDF物理页','date':publication_date,'revision':'v1','review_state':'审阅版','presentation':{'sequence':spec['seq'],'topic':spec['topic_zh'],'filename_override':nbpath.name}}
 intro = intro_text(spec["topic_zh"], n, source, folder, verification)
 old_bytes = nbpath.read_bytes() if nbpath.exists() else None
 old = json.loads(old_bytes) if old_bytes is not None else {}
 old_meta = old.get('metadata', {})
 previous = old_meta.get('course_delivery', {})
 revision = spec.get('source_revision') or previous.get('revision', identity['revision'])
 identity = {**previous, **identity, 'artifact_id':spec['key']+'-notebook-'+revision,
             'revision':revision, 'scope_revision':spec.get('scope_revision',previous.get('scope_revision','scope1')),
             'presentation':{**previous.get('presentation',{}), **identity['presentation']}}
 if revision != 'v1':
  identity['scope_label'] = f'当前修订原件全部{n}个PDF物理页'
 excerpted = spec.get('defensive_pages', [])
 if excerpted:
  page_numbers = '、'.join(map(str, excerpted))
  identity['scope_label'] = f'{n}个物理页，第{page_numbers}页仅收录防护要点'
  intro_note = f'\n第{page_numbers}页的部分题干、图文与解答以防护要点呈现，省略可用于仿冒或绕过认证的操作步骤。\n'
  intro += intro_note
 old_cells = unique_index(old.get('cells', []), 'id')
 old_pairs = unique_index(old_meta.get('courseware_pairs', []), 'pair_id')
 old_by_page = unique_index(old_pairs.values(), 'pdf_page_1based')
 current_source = bool(old_pairs) and all(pair.get('source_sha256') == hashvalue for pair in old_pairs.values())
 page_cells = {}
 for entry in old_cells.values():
  fields = entry.get('metadata', {}).get('courseware', {})
  if fields.get('pair_id') and fields.get('role') in ('original_image', 'translation'):
   slot = (fields['pair_id'], fields['role'])
   if slot in page_cells:
    raise RuntimeError('Ambiguous page cells; preserve/merge manually: '+str(slot))
   page_cells[slot] = entry
 first = old['cells'][0] if old else None
 intro_id = first['id'] if first else spec['key']+'-intro'
 legacy_prefix = None
 if first and old_pairs and not first.get('metadata', {}).get('courseware', {}).get('generated_sha256'):
  # Old releases had no checksum on the intro. Reconstruct only the known template
  # using the recorded old source, count and label. Edited prose can't match it.
  first_pair = next(iter(old_pairs.values()))
  old_check = re.search(r'^((?:原文件SHA-256已与当前本地来源核对|平台字节核查：[\dT :.+-]+（新加坡时间）|本次源文件核查：[\d :.-]+SGT))。讲义观点', celltext(first), re.M)
  if old_check and first_pair.get('source_pdf') and previous.get('subject_label'):
   legacy_prefix = intro_text(previous['subject_label'], len(old_pairs), Path(first_pair['source_pdf']), folder, old_check[1])
   if old_meta.get('excerpted_pages'):
    old_pages = '、'.join(map(str, old_meta['excerpted_pages']))
    legacy_prefix += f'\n第{old_pages}页的部分题干、图文与解答以防护要点呈现，省略可用于仿冒或绕过认证的操作步骤。\n'
 cells = [merge_intro(first, intro, intro_id, bool(old) and not current_source, legacy_prefix)]
 pairs = []
 for p in range(1,n+1):
  img=images.name+f'/page-{p:03}.png';body=tr[p];head=body.splitlines()[0][4:];en=source_data['pages'][p-1]
  original=f'## PDF {p:03} · {head}\n\n![PDF {p} 英文原页]({img})\n\n<details><summary>English text · 可搜索英文转录</summary>\n\n~~~text\n{en.strip()}\n~~~\n\n</details>\n'
  old_page = p if current_source else spec.get('old_page_for_new', {}).get(str(p), p)
  if old_page in old_by_page:
   pair_id = old_by_page[old_page]['pair_id']
  elif old_page is None:
   pair_id = spec['key']+'-'+spec.get('source_revision','v1')+f'-p{p:03}'
  else:
   pair_id = spec['key']+f'-p{old_page:03}'
  common={'pair_id':pair_id,'source_pdf':str(source),'source_sha256':hashvalue,'pdf_page_1based':p,'position':'full-page','image':img}
  pairs.append({**old_pairs.get(pair_id, {}), **common})
  for role,txt in [('original_image',original),('translation',body)]:
   expected_id = pair_id+'-'+role
   previous_cell = page_cells.get((pair_id, role), old_cells.get(expected_id))
   ident = previous_cell['id'] if previous_cell else expected_id
   cells.append(merge_generated_cell(previous_cell, txt, ident, {**common,'role':role}))
 new_cells = unique_index(cells, 'id')
 new_pairs = unique_index(pairs, 'pair_id')
 for ident in old_cells.keys() - new_cells.keys():
  if not spec.get('source_revision') or not removable_generated_cell(old_cells[ident]):
   raise RuntimeError('Notebook contains user content; preserve/merge manually: '+ident)
 for pair_id in old_pairs.keys() - new_pairs.keys():
  if old_pairs[pair_id].keys() - PAIR_FIELDS:
   raise RuntimeError('Removed page has custom metadata; preserve/merge manually: '+pair_id)
 metadata = {**old_meta, 'course_delivery':identity, 'courseware_pairs':pairs, 'source_page_count':n}
 metadata.setdefault('language_info',{'name':'python'})
 if excerpted:
  metadata['excerpted_pages'] = excerpted
 else:
  metadata.pop('excerpted_pages', None)
 nb = {**old, 'nbformat':4, 'nbformat_minor':max(5, old.get('nbformat_minor', 5)), 'metadata':metadata, 'cells':cells}
 s=BeautifulSoup(template,'html.parser');title=spec['topic_zh']+' · 逐页中英对照';s.title.string=title
 dimensions=source_data.get('dimensions', [])
 if spec.get('kind') in ('tutorial','solutions') and dimensions and all(height>width for width,height in dimensions):
  s.body['class']=[*s.body.get('class', []),'portrait-reader']
 ident=dict(identity);ident['artifact_id']=spec['key']+'-reader-'+identity['revision'];ident['presentation']={**identity['presentation'],'filename_override':out.name}
 s.find('script',id='course-delivery-identity').string=json.dumps(ident,ensure_ascii=False)
 main=s.select_one('.layout > main');main.clear();aside=s.select_one('.sidebar');aside.h2.string=spec['topic_zh'];aside.find(id='status').string=f'显示全部 {n} 页';nav=aside.select_one('.page-nav');nav.clear()
 term=(f' · {TERM_LABEL}' if TERM_LABEL else '')
 intro_html=f'<header class="intro"><p class="source-label">{identity["course"]}{term} · {n} 个 PDF 物理页</p><h1>{esc(title)}</h1><p>英文原页与中文全文并排。用中文理解，再用原词复述；公式、代码与数值以原页为准。</p><p class="notice">默认16px、可调字号、可搜索术语和筛选页码；手机上下阅读，打印可保存PDF。学校logo、人名、机构与书目保留原文。</p><details class="source-note"><summary>来源、笔记与学习入口</summary><p><a href="{href(source,folder)}">教师原PDF</a> · <a href="{nbpath.name}">可编辑Notebook</a> · <a href="../Study_Guide.html#{spec["unit_id"]}">本讲学习顺序</a></p><p>来源SHA-256：{hashvalue}。来源核查：__VERIFICATION__；译文为本地审阅版。</p></details></header>'
 main.append(BeautifulSoup(intro_html,'html.parser'));occurrences=[]
 for p in range(1,n+1):
  zh=celltext(cells[2*p]);en=source_data['pages'][p-1];head=zh.splitlines()[0][4:];pid=f'chapter-1-page-{p}';image=images.name+f'/page-{p:03}.png';ts=terms(en)
  chips=''.join(f'<button class="term" data-en="{esc(t["en"])}" data-zh="{esc(t["zh"])}" data-excerpt="{esc(t["excerpt"])}"><span>{esc(t["zh"])}</span><b>{esc(t["en"])}</b></button>' for t in ts)
  search=re.sub(r'\s+',' ',en+' '+zh+' '+' '.join(x['zh']+' '+x['en'] for x in ts)).lower();zh_html=render_translation(zh,spec['key'],p);long=len(zh)>1000 or len(re.findall(r'<tr>',zh_html))>10
  article=f'<article class="page-card'+(' long-page' if long else '')+f'" id="{pid}" data-page="{p}" data-search="{esc(search)}"><div class="print-title">{identity["course"]} · {esc(spec["topic_zh"])} · PDF {p}/{n}</div><div class="page-head"><h2>PDF {p:03} · {esc(head)}</h2><a href="{href(source,folder)}#page={p}">打开原PDF第{p}页</a></div><div class="pair-grid"><div class="original"><figure><a class="image-link" href="{image}" target="_blank"><img src="{image}" loading="lazy" alt="{esc(spec["topic_zh"])} PDF {p} 英文原页"></a><figcaption>英文原页 · 点击放大</figcaption></figure><details class="en-text"><summary>可选择的英文转录（公式以原图为准）</summary><pre>{esc(en.strip())}</pre></details></div><div class="translation">{zh_html}</div></div>'+ (f'<div class="terms"><div class="terms-title">本页术语 · 中文 ↔ English · 点击查看原句</div><div class="term-list">{chips}</div><div class="term-result" aria-live="polite"></div></div>' if ts else '')+'</article>'
  main.append(BeautifulSoup(article,'html.parser'));nav.append(BeautifulSoup(f'<a href="#{pid}">{p:03} · {esc(head)}</a>','html.parser'))
  occurrences.extend([{**x,'page':p,'reader':str(out),'course':identity['course'],'topic':spec['topic_zh'],'anchor':pid} for x in ts])
 for style in s.select('style'):style.decompose()
 style=s.new_tag('style');style.string=(TOOLS/'reader.css').read_text(encoding='utf8');s.head.append(style)
 for script in list(s.select('script')):
  if script.get('type')!='application/json':script.decompose()
 script=s.new_tag('script');script.string=(TOOLS/'reader.js').read_text(encoding='utf8');s.body.append(script)
 final=str(s).replace('来源核查：__VERIFICATION__','来源核查：'+esc(verification))
 if excerpted:
  document = BeautifulSoup(final, 'html.parser')
  document.select_one('.intro > p:not(.source-label)').string = intro_note.strip()
  for number in excerpted:
   page = document.find(id=f'chapter-1-page-{number}')
   page.select_one('figcaption').string = '英文节选与防护说明'
   page.select_one('.page-head a').decompose()
   page.select_one('.en-text summary').string = '可选择的英文节选'
   page.select_one('img')['alt'] = f'第{number}页防护要点'
  final = str(document)
 notebook_stage = staged_text(nbpath, json.dumps(nb,ensure_ascii=False,indent=1))
 reader_stage = staged_text(out, final)
 if (nbpath.read_bytes() if nbpath.exists() else None) != old_bytes:
  raise RuntimeError('Notebook changed during publication; retry after saving: '+str(nbpath))
 notebook_stage.replace(nbpath)
 reader_stage.replace(out)
 return {**spec,'reader':str(out),'notebook':str(nbpath),'source_sha256':hashvalue,'terms':occurrences}

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--specs',type=Path,required=True);p.add_argument('--only',nargs='*');a=p.parse_args();work=a.specs.parent
 from course_session import get_config
 cfg=get_config();ROOT=cfg['output_root'];TERM_LABEL=cfg.get('term_label') or ''
 specs=json.loads(a.specs.read_text(encoding='utf8'));template=(TOOLS/'templates'/'reader.html').read_text(encoding='utf8')
 reports=[]
 for s in specs:
  if a.only and s['key'] not in a.only:continue
  r=publish(s,work,template);reports.append(r);print(json.dumps({k:v for k,v in r.items() if k!='terms'},ensure_ascii=False),flush=True)
 (work/'publication-report.json').write_text(json.dumps(reports,ensure_ascii=False,indent=1),encoding='utf8')
