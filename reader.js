

const cards=[...document.querySelectorAll('.page-card')], search=document.querySelector('#search'), pageRange=document.querySelector('#pageRange'), status=document.querySelector('#status');

function selectedPages(){const q=pageRange.value.trim();if(!q)return null;const set=new Set();for(const chunk of q.split(/[,，]/)){const m=chunk.trim().match(/^(\d+)\s*(?:[-–]\s*(\d+))?$/);if(!m)return false;const a=+m[1],b=m[2]?+m[2]:a;if(a>b||a<1||b>cards.length)return false;for(let i=a;i<=b;i++)set.add(i)}return set}

function filter(){const q=search.value.trim().toLowerCase(), ps=selectedPages();if(ps===false){status.textContent='页码格式：1-5,8,12；请使用有效物理页码';return}let n=0;for(const c of cards){const show=(!q||c.dataset.search.includes(q))&&(!ps||ps.has(+c.dataset.page));c.classList.toggle('hidden',!show);if(show)n++}status.textContent=`显示 ${n} / ${cards.length} 页；打印使用当前筛选`}search.addEventListener('input',filter);pageRange.addEventListener('input',filter);

function mode(m){document.body.classList.remove('en-only','zh-only','stacked');if(m!=='both')document.body.classList.add(m);document.querySelectorAll('[data-mode]').forEach(b=>b.classList.toggle('active',b.dataset.mode===m))}document.querySelectorAll('[data-mode]').forEach(b=>b.addEventListener('click',()=>mode(b.dataset.mode)));

const size=document.querySelector('#fontSize');size.addEventListener('input',()=>{document.documentElement.style.setProperty('--size',size.value+'px');try{localStorage.setItem('ntu-bilingual-font',size.value)}catch{}});try{const n=localStorage.getItem('ntu-bilingual-font');if(['14','15','16','17','18','20'].includes(n)){size.value=n;document.documentElement.style.setProperty('--size',n+'px')}}catch{}

document.querySelector('#reset').addEventListener('click',()=>{search.value='';pageRange.value='';filter()});document.querySelector('#recall').addEventListener('click',e=>{document.body.classList.toggle('english-blind');e.target.classList.toggle('active')});

document.querySelectorAll('.term').forEach(b=>b.addEventListener('click',()=>{const card=b.closest('.page-card');const box=card.querySelector('.term-result');box.textContent=b.dataset.zh+' ↔ '+b.dataset.en+'\n英文原句：'+b.dataset.excerpt;const d=card.querySelector('.en-text');if(d)d.open=true}));

function revealHash(){if(!location.hash)return;const target=document.getElementById(decodeURIComponent(location.hash.slice(1)));if(!target)return;search.value='';pageRange.value='';filter();let p=target.parentElement;while(p){if(p.tagName==='DETAILS')p.open=true;p=p.parentElement}target.scrollIntoView()}window.addEventListener('hashchange',revealHash);setTimeout(revealHash,80);

async function preparePrint(){const visible=cards.filter(c=>!c.classList.contains('hidden'));if(!visible.length){status.textContent='没有可打印页面，请清空筛选';return}for(const c of visible)for(const im of c.querySelectorAll('img'))im.loading='eager';await Promise.all(visible.flatMap(c=>[...c.querySelectorAll('img')]).map(im=>im.decode().catch(()=>{})));window.print()}document.querySelector('#print').addEventListener('click',preparePrint);

let printDetails=[];window.addEventListener('beforeprint',()=>{printDetails=[...document.querySelectorAll('.translation details')].map(d=>[d,d.open]);printDetails.forEach(([d])=>d.open=true);document.querySelectorAll('.original img').forEach(im=>im.loading='eager')});window.addEventListener('afterprint',()=>printDetails.forEach(([d,state])=>d.open=state));

const toolbar=document.querySelector('.toolbar');
function updateToolbarHeight(){
  const height=toolbar&&getComputedStyle(toolbar).position==='sticky'?toolbar.getBoundingClientRect().height:0;
  document.documentElement.style.setProperty('--reader-toolbar-height',height+'px');
}
if(toolbar)new ResizeObserver(updateToolbarHeight).observe(toolbar);
window.addEventListener('resize',updateToolbarHeight);
updateToolbarHeight();

const solutions=[...document.querySelectorAll('details.solution')];
if(solutions.length){
  const dialog=document.createElement('dialog');
  dialog.className='question-dialog no-print';
  dialog.setAttribute('aria-labelledby','question-dialog-title');
  dialog.innerHTML='<div class="question-dialog-head"><h2 id="question-dialog-title"></h2><button type="button">返回解析</button></div><div class="question-dialog-content"></div>';
  document.body.append(dialog);
  let returnTo=null;
  dialog.querySelector('button').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>{
    document.body.classList.remove('question-open');
    returnTo?.focus({preventScroll:true});
  });
  function showQuestions(solution,button){
    const card=solution.closest('.page-card');
    const content=dialog.querySelector('.question-dialog-content');
    const figure=card.querySelector('.original figure').cloneNode(true);
    const questions=document.createElement('div');
    questions.className='translation';
    let node=solution.previousElementSibling;
    while(node&&!node.matches('details.solution')){
      questions.prepend(node.cloneNode(true));
      if(/^H[1-6]$/.test(node.tagName))break;
      node=node.previousElementSibling;
    }
    if(!questions.children.length)questions.innerHTML=card.querySelector('.translation').innerHTML;
    questions.querySelectorAll('details.solution,.solution-tools').forEach(el=>el.remove());
    for(const part of [figure,questions]){
      part.removeAttribute('id');
      part.querySelectorAll('[id]').forEach(el=>el.removeAttribute('id'));
    }
    figure.querySelectorAll('img').forEach(img=>img.loading='eager');
    content.replaceChildren(figure,questions);
    dialog.querySelector('h2').textContent='PDF 第 '+card.dataset.page+' 页 · 题目对照';
    returnTo=button;
    dialog.showModal();
    dialog.scrollTop=0;
    document.body.classList.add('question-open');
  }
  for(const solution of solutions){
    const tools=document.createElement('div');
    tools.className='solution-tools no-print';
    const questionButton=document.createElement('button');
    questionButton.type='button';
    questionButton.textContent='对照这题';
    questionButton.addEventListener('click',()=>showQuestions(solution,questionButton));
    const collapseButton=document.createElement('button');
    collapseButton.type='button';
    collapseButton.textContent='收起这题解析';
    collapseButton.addEventListener('click',()=>{
      const summary=solution.querySelector('summary');
      solution.open=false;
      summary.focus({preventScroll:true});
      summary.scrollIntoView({block:'nearest'});
    });
    tools.append(questionButton,collapseButton);
    solution.querySelector('summary').after(tools);
  }
}

(()=>{
  if(!cards.length)return;
  const BM_KEY='ntu-bilingual-bookmarks-v1';
  const SESSION_UNIT_KEY='ntu-active-unit-v1';
  let ident={};
  try{ident=JSON.parse(document.getElementById('course-delivery-identity')?.textContent||'{}')||{};}catch{}
  const readerId=String(ident.subject_id||decodeURIComponent(location.pathname.split('/').pop()||document.title));
  const readerCourse=String(ident.course||'').trim();
  const readerTitle=String(ident.subject_label||document.querySelector('.sidebar h2')?.textContent||document.title).trim();
  const totalPages=cards.length;
  function getRelHref(){
    const href=location.href.split('#')[0].split('?')[0];
    const marker='/Bilingual/';
    const at=href.lastIndexOf(marker);
    if(at<0) return href;
    const courseStart=href.lastIndexOf('/', at-1);
    return href.slice(courseStart+1);
  }
  const readerHref=getRelHref();
  function emptyStore(){return {version:1,readers:{},units:{},guides:{}};}
  function readStore(){
    try{
      const raw=localStorage.getItem(BM_KEY);
      if(!raw)return emptyStore();
      const d=JSON.parse(raw);
      if(!d||typeof d!=='object')return emptyStore();
      return {
        version:1,
        readers:d.readers&&typeof d.readers==='object'&&!Array.isArray(d.readers)?d.readers:{},
        units:d.units&&typeof d.units==='object'&&!Array.isArray(d.units)?d.units:{},
        guides:d.guides&&typeof d.guides==='object'&&!Array.isArray(d.guides)?d.guides:{}
      };
    }catch{return emptyStore();}
  }
  function writeStore(store){
    try{localStorage.setItem(BM_KEY,JSON.stringify(store));}catch{}
  }
  function todayStr(){
    try{return new Date().toLocaleDateString('en-CA');}catch{return '';}
  }
  function getActiveUnit(){
    try{
      const raw=sessionStorage.getItem(SESSION_UNIT_KEY);
      if(!raw)return null;
      const u=JSON.parse(raw);
      if(!u||u.readerId!==readerId||!u.course||!u.unitId)return null;
      return u;
    }catch{return null;}
  }
  function isValidPage(p){
    return Number.isInteger(p)&&p>=1&&p<=totalPages;
  }
  function getCurrentPage(){
    const visible=cards.filter(c=>!c.classList.contains('hidden'));
    const list=visible.length?visible:cards;
    const topEdge=(toolbar&&getComputedStyle(toolbar).position==='sticky'?toolbar.getBoundingClientRect().bottom:0);
    const botEdge=window.innerHeight;
    let best=list[0],bestOverlap=-1,bestDist=Infinity;
    for(const c of list){
      const r=c.getBoundingClientRect();
      const overlap=Math.max(0,Math.min(r.bottom,botEdge)-Math.max(r.top,topEdge));
      if(overlap>bestOverlap){
        bestOverlap=overlap;
        best=c;
      }else if(bestOverlap<=0){
        const dist=Math.abs(r.top-topEdge);
        if(dist<bestDist){bestDist=dist;best=c;}
      }
    }
    return +(best?.dataset.page||1);
  }
  function jumpToPage(p){
    if(!isValidPage(p))return;
    search.value='';
    pageRange.value='';
    filter();
    const target=document.getElementById('chapter-1-page-'+p)||cards.find(c=>+c.dataset.page===p);
    if(!target)return;
    let el=target.parentElement;
    while(el){if(el.tagName==='DETAILS')el.open=true;el=el.parentElement;}
    target.scrollIntoView({behavior:'smooth',block:'start'});
    target.classList.remove('bm-flash');
    void target.offsetWidth;
    target.classList.add('bm-flash');
  }
  function setBookmark(page,syncUnit=true){
    const store=readStore();
    const prev=store.readers[readerId]||{};
    if(page===null){
      if(isValidPage(prev.autoPage)){
        store.readers[readerId]={autoPage:prev.autoPage,total:totalPages,title:readerTitle,course:readerCourse,href:readerHref,updated:todayStr()};
      }else{
        delete store.readers[readerId];
      }
    }else if(isValidPage(page)){
      store.readers[readerId]={...prev,page,total:totalPages,title:readerTitle,course:readerCourse,href:readerHref,updated:todayStr()};
      if(syncUnit){
        const au=getActiveUnit();
        if(au){
          store.units[au.course+':'+au.unitId]={
            page,
            readerId,
            unitTitle:au.unitTitle||'',
            href:readerHref,
            course:au.course,
            updated:todayStr()
          };
        }
      }
    }
    writeStore(store);
    renderBookmarks();
  }
  function setAutoPage(page){
    if(!isValidPage(page))return;
    const store=readStore();
    const prev=store.readers[readerId]||{};
    if(prev.autoPage===page&&prev.href===readerHref)return;
    store.readers[readerId]={...prev,autoPage:page,total:totalPages,title:readerTitle,course:readerCourse,href:readerHref,autoUpdated:todayStr()};
    writeStore(store);
    renderBookmarks();
  }

  // Build toolbar controls
  let setBtn=null,jumpBtn=null;
  if(toolbar){
    const group=document.createElement('span');
    group.className='bm-toolbar-group no-print';
    setBtn=document.createElement('button');
    setBtn.type='button';
    setBtn.id='bm-set-current';
    setBtn.textContent='🔖 记当前页';
    setBtn.title='将当前正在阅读的页面记为书签';
    setBtn.addEventListener('click',()=>{
      const p=getCurrentPage();
      setBookmark(p,true);
      setBtn.textContent='✓ 已记 P'+p;
      clearTimeout(setBtn._t);
      setBtn._t=setTimeout(()=>{setBtn.textContent='🔖 记当前页';},1400);
    });
    jumpBtn=document.createElement('button');
    jumpBtn.type='button';
    jumpBtn.id='bm-jump';
    jumpBtn.className='bm-jump-btn';
    jumpBtn.hidden=true;
    jumpBtn.addEventListener('click',()=>{
      const p=+(jumpBtn.dataset.targetPage||0);
      if(isValidPage(p))jumpToPage(p);
    });
    group.append(setBtn,jumpBtn);
    const spacer=toolbar.querySelector('.spacer');
    if(spacer)toolbar.insertBefore(group,spacer);
    else toolbar.append(group);
    updateToolbarHeight();
  }

  // Build per-page bookmark toggle buttons
  const pageBtnMap=new Map();
  for(const card of cards){
    const p=+(card.dataset.page||0);
    const head=card.querySelector('.page-head');
    if(!head||!isValidPage(p))continue;
    const btn=document.createElement('button');
    btn.type='button';
    btn.className='page-bm-btn no-print';
    btn.dataset.bmPage=String(p);
    btn.setAttribute('aria-pressed','false');
    btn.textContent='🔖 书签';
    btn.title='将第 '+p+' 页设为上次看到书签（再次点击可取消）';
    btn.addEventListener('click',()=>{
      const cur=readStore().readers[readerId]?.page;
      setBookmark(cur===p?null:p,true);
    });
    const actions=document.createElement('span');
    actions.className='page-head-actions';
    const pdfLink=head.querySelector('a');
    actions.append(btn);
    if(pdfLink)actions.append(pdfLink);
    head.append(actions);
    pageBtnMap.set(p,btn);
  }

  // Cache TOC links by page number
  const tocLinkMap=new Map();
  document.querySelectorAll('.page-nav a[href^="#"]').forEach(a=>{
    const m=a.getAttribute('href').match(/page-(\d+)$/);
    if(m){
      const p=+m[1];
      a.dataset.origLabel=a.textContent;
      tocLinkMap.set(p,a);
      a.addEventListener('click',()=>setAutoPage(p));
    }
  });

  // Build sidebar bookmark panel
  let panel=null;
  const sidebar=document.querySelector('.sidebar');
  if(sidebar){
    panel=document.createElement('div');
    panel.className='bookmark-panel no-print';
    panel.id='bookmark-panel';
    const tocDetails=sidebar.querySelector('details');
    if(tocDetails)sidebar.insertBefore(panel,tocDetails);
    else sidebar.append(panel);
  }

  function renderBookmarks(){
    const store=readStore();
    const rec=store.readers[readerId]||{};
    const manual=isValidPage(rec.page)?rec.page:null;
    const auto=isValidPage(rec.autoPage)?rec.autoPage:null;
    const unitEntries=Object.entries(store.units)
      .filter(([,u])=>u&&u.readerId===readerId&&isValidPage(u.page))
      .sort((a,b)=>a[1].page-b[1].page);

    if(jumpBtn){
      if(manual){
        jumpBtn.hidden=false;
        jumpBtn.classList.remove('is-auto');
        jumpBtn.dataset.targetPage=String(manual);
        jumpBtn.textContent='🔖 书签 P'+manual;
        jumpBtn.title='跳回上次标记的第 '+manual+' 页';
      }else if(auto&&auto>1){
        jumpBtn.hidden=false;
        jumpBtn.classList.add('is-auto');
        jumpBtn.dataset.targetPage=String(auto);
        jumpBtn.textContent='↩ 上次 P'+auto;
        jumpBtn.title='跳回上次停留的第 '+auto+' 页';
      }else{
        jumpBtn.hidden=true;
        delete jumpBtn.dataset.targetPage;
      }
    }

    for(const card of cards){
      const p=+(card.dataset.page||0);
      const active=manual===p;
      card.classList.toggle('is-bookmarked',active);
      const btn=pageBtnMap.get(p);
      if(btn){
        btn.classList.toggle('active',active);
        btn.setAttribute('aria-pressed',String(active));
        btn.textContent=active?'🔖 已签 P'+p:'🔖 书签';
      }
      const tocA=tocLinkMap.get(p);
      if(tocA){
        tocA.classList.toggle('is-bookmarked',active);
        tocA.textContent=(active?'🔖 ':'')+(tocA.dataset.origLabel||tocA.textContent);
      }
    }

    if(panel){
      panel.replaceChildren();
      const title=document.createElement('div');
      title.className='bookmark-panel-title';
      title.textContent='🔖 阅读书签';
      const au=getActiveUnit();
      if(au&&au.unitTitle){
        const tag=document.createElement('span');
        tag.className='bookmark-panel-muted';
        tag.textContent='联动章节';
        tag.title='当前联动导读章节：'+au.unitTitle;
        title.append(tag);
      }
      panel.append(title);

      if(manual){
        const row=document.createElement('div');
        row.className='bookmark-panel-row';
        const txt=document.createElement('span');
        txt.innerHTML='<strong>第 '+manual+' 页</strong> / '+totalPages;
        const btns=document.createElement('span');
        btns.style.display='inline-flex';
        btns.style.gap='4px';
        const go=document.createElement('button');
        go.type='button';
        go.textContent='跳转';
        go.addEventListener('click',()=>jumpToPage(manual));
        const clr=document.createElement('button');
        clr.type='button';
        clr.textContent='清除';
        clr.addEventListener('click',()=>setBookmark(null,false));
        btns.append(go,clr);
        row.append(txt,btns);
        panel.append(row);
      }else{
        const hint=document.createElement('div');
        hint.className='bookmark-panel-muted';
        hint.textContent='未设书签：点顶部“记当前页”或页右上角“书签”';
        panel.append(hint);
      }

      if(auto&&auto!==manual&&auto>1){
        const row=document.createElement('div');
        row.className='bookmark-panel-row';
        const txt=document.createElement('span');
        txt.className='bookmark-panel-muted';
        txt.textContent='上次停留：第 '+auto+' 页';
        const go=document.createElement('button');
        go.type='button';
        go.textContent='续读';
        go.addEventListener('click',()=>jumpToPage(auto));
        row.append(txt,go);
        panel.append(row);
      }

      if(unitEntries.length){
        const ulist=document.createElement('div');
        ulist.className='bookmark-unit-list';
        for(const [ukey,u] of unitEntries){
          const chip=document.createElement('button');
          chip.type='button';
          chip.className='bookmark-unit-chip';
          const shortTitle=(u.unitTitle||ukey.split(':')[1]||'章节').slice(0,18);
          chip.textContent='📌 '+shortTitle+' · P'+u.page;
          chip.title='跳到该章节书签：第 '+u.page+' 页';
          chip.addEventListener('click',()=>jumpToPage(u.page));
          ulist.append(chip);
        }
        panel.append(ulist);
      }
    }
    updateToolbarHeight();
  }

  let userInteracted=false;
  let scrollTimer=null;
  const markInteracted=()=>{userInteracted=true;};
  setTimeout(()=>{
    window.addEventListener('wheel',markInteracted,{passive:true,once:true});
    window.addEventListener('touchmove',markInteracted,{passive:true,once:true});
    window.addEventListener('keydown',e=>{
      if(['ArrowDown','ArrowUp','PageDown','PageUp','Space','End','Home',' '].includes(e.key))userInteracted=true;
    },{passive:true});
  },500);
  window.addEventListener('scroll',()=>{
    if(!userInteracted)return;
    clearTimeout(scrollTimer);
    scrollTimer=setTimeout(()=>{setAutoPage(getCurrentPage());},400);
  },{passive:true});
  window.addEventListener('storage',e=>{if(e.key===BM_KEY||e.key===null)renderBookmarks();});
  window.addEventListener('focus',renderBookmarks);
  window.addEventListener('pageshow',renderBookmarks);
  renderBookmarks();
})();

(()=>{
  // Visual verdict colorizing & Core-Takeaway Skim Mode (pure DOM enhancement, zero text mutation)
  const okRe=/^(?:[A-E][\.\)）:：]?\s+)?(?:正确|对|True|Correct)(?:[（(][^）)]*[）)])?[.。:：!！]?$/i;
  const noRe=/^(?:[A-E][\.\)）:：]?\s+)?(?:错误|错|False|Incorrect)(?:[（(][^）)]*[）)])?[.。:：!！]?$/i;
  document.querySelectorAll('.translation li > strong:first-child, .translation li > p:first-child > strong:first-child, .translation td').forEach(el=>{
    if(el.closest('.core-summary'))return;
    const t=el.textContent.trim();
    if(okRe.test(t))el.classList.add('verdict-ok');
    else if(noRe.test(t))el.classList.add('verdict-no');
  });
  document.querySelectorAll('.translation blockquote').forEach(bq=>{
    const t=bq.textContent.trim();
    if(/^(?:正确答案|官方答案|参考答案|Correct\s+answers?)/i.test(t))bq.classList.add('ans-banner');
  });
  const summaries=[...document.querySelectorAll('.translation .core-summary')];
  if(summaries.length&&toolbar){
    for(const box of summaries){
      const siblings=[];
      let cur=box.nextElementSibling;
      while(cur&&!cur.classList.contains('core-summary')&&!/^H[1-4]$|^HR$/.test(cur.tagName)&&!cur.classList.contains('terms')&&!cur.classList.contains('ans-banner')&&!(cur.tagName==='P'&&/^(?:第\s*\d+\s*题|Question\s+\d+|Q\d+|Exercise\s+\d+|Problem\s+\d+|Task\s+[A-Z]|Part\s+[A-Z])/i.test(cur.textContent.trim()))){
        siblings.push(cur);
        cur=cur.nextElementSibling;
      }
      if(!siblings.length)continue;
      const wrap=document.createElement('div');
      wrap.className='detail-prose';
      box.after(wrap);
      for(const s of siblings)wrap.append(s);
      const btn=document.createElement('button');
      btn.type='button';
      btn.className='detail-expand-btn no-print';
      btn.textContent='▸ 展开完整官方详析';
      btn.addEventListener('click',()=>{
        const shown=wrap.classList.toggle('detail-shown');
        btn.textContent=shown?'▾ 收起官方详析':'▸ 展开完整官方详析';
      });
      box.after(btn);
    }
    const skimBtn=document.createElement('button');
    skimBtn.type='button';
    skimBtn.id='core-skim-toggle';
    skimBtn.className='skim-toggle-btn no-print';
    skimBtn.textContent='⚡ 速览核心';
    skimBtn.title='隐藏冗长背景详析，仅保留题干、答案与高亮核心速记（可逐题展开详析）';
    skimBtn.addEventListener('click',()=>{
      const on=document.body.classList.toggle('core-skim');
      skimBtn.classList.toggle('active',on);
      skimBtn.textContent=on?'📖 显示完整详析':'⚡ 速览核心';
    });
    const bmGrp=toolbar.querySelector('.bm-toolbar-group');
    if(bmGrp)bmGrp.after(skimBtn);
    else toolbar.append(skimBtn);
    updateToolbarHeight();
  }
})();

(()=>{
  // Collapsible & resizable left sidebar + adjustable original/translation split (ideal for split-screen AI side panel)
  const SB_HIDE_KEY='ntu-bilingual-sidebar-hidden';
  const SB_W_KEY='ntu-bilingual-sidebar-w';
  const SPLIT_KEY='ntu-bilingual-orig-ratio';
  const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
  const rootEl=document.documentElement;
  const sidebarEl=document.querySelector('.sidebar');

  function applySidebarHidden(hidden){
    document.body.classList.toggle('sidebar-hidden',hidden);
    if(sbBtn){
      sbBtn.classList.toggle('active',hidden);
      sbBtn.textContent=hidden?'☰ 展开目录':'☰ 隐藏目录';
      sbBtn.setAttribute('aria-pressed',String(hidden));
    }
    try{localStorage.setItem(SB_HIDE_KEY,hidden?'1':'0');}catch{}
    updateToolbarHeight();
  }
  function applySidebarWidth(px){
    const w=clamp(Math.round(px),145,380);
    rootEl.style.setProperty('--sidebar-w',w+'px');
    try{localStorage.setItem(SB_W_KEY,String(w));}catch{}
  }
  function applySplitRatio(pct){
    const p=clamp(Math.round(pct),22,72);
    rootEl.style.setProperty('--orig-ratio',p+'%');
    if(splitRange){
      splitRange.value=String(p);
      if(splitVal)splitVal.textContent=p+'%';
    }
    try{localStorage.setItem(SPLIT_KEY,String(p));}catch{}
  }

  let sbBtn=null,splitRange=null,splitVal=null;
  if(toolbar){
    if(sidebarEl){
      sbBtn=document.createElement('button');
      sbBtn.type='button';
      sbBtn.id='toggle-sidebar';
      sbBtn.className='sidebar-toggle-btn no-print';
      sbBtn.title='隐藏或展开左侧目录栏（分屏配合 AI 侧栏时推荐隐藏）';
      sbBtn.addEventListener('click',()=>applySidebarHidden(!document.body.classList.contains('sidebar-hidden')));
      toolbar.prepend(sbBtn);
    }
    const splitWrap=document.createElement('label');
    splitWrap.className='layout-ctrl split-ctrl no-print';
    splitWrap.title='拖动或滑动调节英文原图与中文译文的左右比例（也可直接拖动原图与译文之间的竖条，双击重置 50%）';
    splitWrap.append(document.createTextNode('原图 '));
    splitRange=document.createElement('input');
    splitRange.type='range';
    splitRange.id='split-ratio';
    splitRange.min='22';
    splitRange.max='72';
    splitRange.step='1';
    splitRange.value='50';
    splitRange.style.width='68px';
    splitRange.style.verticalAlign='middle';
    splitRange.addEventListener('input',()=>applySplitRatio(+splitRange.value));
    splitRange.addEventListener('dblclick',()=>applySplitRatio(50));
    splitVal=document.createElement('span');
    splitVal.id='split-ratio-val';
    splitVal.textContent='50%';
    splitVal.style.minWidth='30px';
    splitWrap.append(splitRange,splitVal);
    const fontLabel=document.querySelector('#fontSize')?.closest('label');
    if(fontLabel)fontLabel.after(splitWrap);
    else toolbar.append(splitWrap);
  }

  // Draggable right edge on left sidebar
  if(sidebarEl){
    const sbHandle=document.createElement('div');
    sbHandle.className='sidebar-resizer no-print';
    sbHandle.title='左右拖动调节左侧目录宽度（双击恢复默认）';
    sidebarEl.append(sbHandle);
    sbHandle.addEventListener('dblclick',()=>applySidebarWidth(225));
    sbHandle.addEventListener('pointerdown',e=>{
      e.preventDefault();
      sbHandle.setPointerCapture(e.pointerId);
      sbHandle.classList.add('dragging');
      document.body.classList.add('is-resizing');
      const onMove=ev=>applySidebarWidth(ev.clientX);
      const onUp=()=>{
        sbHandle.classList.remove('dragging');
        document.body.classList.remove('is-resizing');
        sbHandle.removeEventListener('pointermove',onMove);
        sbHandle.removeEventListener('pointerup',onUp);
        sbHandle.removeEventListener('pointercancel',onUp);
      };
      sbHandle.addEventListener('pointermove',onMove);
      sbHandle.addEventListener('pointerup',onUp);
      sbHandle.addEventListener('pointercancel',onUp);
    });
  }

  // Draggable splitter between original and translation on every page card
  document.querySelectorAll('.pair-grid').forEach(grid=>{
    const orig=grid.querySelector(':scope > .original');
    const tr=grid.querySelector(':scope > .translation');
    if(!orig||!tr)return;
    const handle=document.createElement('div');
    handle.className='pair-resizer no-print';
    handle.title='左右拖动调节原图与译文宽度比例（双击恢复 50%）';
    orig.after(handle);
    handle.addEventListener('dblclick',()=>applySplitRatio(50));
    handle.addEventListener('pointerdown',e=>{
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      handle.classList.add('dragging');
      document.body.classList.add('is-resizing');
      const onMove=ev=>{
        const rect=grid.getBoundingClientRect();
        if(rect.width>200)applySplitRatio(((ev.clientX-rect.left)/rect.width)*100);
      };
      const onUp=()=>{
        handle.classList.remove('dragging');
        document.body.classList.remove('is-resizing');
        handle.removeEventListener('pointermove',onMove);
        handle.removeEventListener('pointerup',onUp);
        handle.removeEventListener('pointercancel',onUp);
      };
      handle.addEventListener('pointermove',onMove);
      handle.addEventListener('pointerup',onUp);
      handle.addEventListener('pointercancel',onUp);
    });
  });

  // Restore saved preferences
  try{
    const savedW=+(localStorage.getItem(SB_W_KEY)||0);
    if(savedW>=145&&savedW<=380)applySidebarWidth(savedW);
    const savedSplit=+(localStorage.getItem(SPLIT_KEY)||0);
    if(savedSplit>=22&&savedSplit<=72)applySplitRatio(savedSplit);
    applySidebarHidden(localStorage.getItem(SB_HIDE_KEY)==='1');
  }catch{
    applySidebarHidden(false);
  }
})();



