/* All source strings are rendered as text, never HTML. */
const $=id=>document.getElementById(id), labels={pending:'待审阅',approved:'已批准',excluded:'已排除',stale:'版本失效',revoked:'已撤销'};
let data={relations:[],articles:[],batches:[]}, selected=new Set(), network=null;
function el(tag,text,cls){const x=document.createElement(tag);if(text!==undefined)x.textContent=text;if(cls)x.className=cls;return x}
async function api(path,body){const r=await fetch('/review/api/'+path,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json','X-Graph-Review':'1'}:{},body:body?JSON.stringify(body):undefined});const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'请求失败');return d}
function message(e){$('message').textContent=e?String(e.message||e):''}
function url(a,label){try{const u=new URL(a);if(!['http:','https:'].includes(u.protocol)||u.username||u.password)return el('span','无有效原文链接');const n=el('a',label);n.href=u.href;n.target='_blank';n.rel='noopener noreferrer';return n}catch{return el('span','无有效原文链接')}}
function options(id,values,first){const node=$(id), old=node.value;node.replaceChildren();if(first)node.append(new Option(first,''));for(const [v,t] of values)node.append(new Option(t,v));if([...node.options].some(o=>o.value===old))node.value=old}
function filtered(){return data.relations.filter(r=>(!$('batch').value||r.batch_id===$('batch').value)&&(!$('company').value||r.body.item.owner===$('company').value)&&(!$('article').value||r.content_id===$('article').value)&&(!$('status').value||r.status===$('status').value))}
function selection(){ $('selected').textContent=`已选 ${selected.size} 条`;$('approve').disabled=$('exclude').disabled=!selected.size}
function detail(r){const d=$('detail'),b=r.body,i=b.item;d.replaceChildren(el('h2',`${i.subject} → ${i.other}`),el('p',`${i.owner} · ${i.relation}`),el('span',labels[r.status]||r.status,'badge '+r.status),el('blockquote',i.quote),url(b.url,b.title),el('p',`日期：${b.date.display}（${b.date.precision}）`),el('p',`日期依据：${b.date.evidence}`),el('p',`片段：${i.offset+1}`),el('small',`版本：${r.version}`));if(!['revoked','stale'].includes(r.status)){for(const [action,label] of [['approve','批准此关系'],['exclude','排除此关系']]){const bt=el('button',label);bt.onclick=()=>decide([r.id],action);d.append(bt)}}}
function render(){const rows=filtered();selected.clear();selection();$('counts').textContent=`关系 ${rows.length} 条 · 待审阅 ${rows.filter(r=>r.status==='pending').length} · 已批准 ${rows.filter(r=>r.status==='approved').length} · 本批文章 ${data.articles.filter(a=>!$('batch').value||a.batch_id===$('batch').value).length}`;
$('rows').replaceChildren();for(const r of rows){const tr=el('tr'), check=el('input');check.type='checkbox';check.setAttribute('aria-label','选择关系 '+r.body.item.subject);check.disabled=['revoked','stale'].includes(r.status);check.onchange=()=>{check.checked?selected.add(r.id):selected.delete(r.id);selection()};const td=el('td');td.append(check);tr.append(td);const relation=el('td',`${r.body.item.subject} → ${r.body.item.other}`);relation.append(el('div',r.body.item.relation));relation.onclick=()=>detail(r);tr.append(relation);const src=el('td');src.append(url(r.body.url,r.body.title),el('div',r.body.date.display));tr.append(src,el('td',r.body.item.quote));const status=el('td');status.append(el('span',labels[r.status]||r.status,'badge '+r.status));tr.append(status);$('rows').append(tr)}
const nodes=new Map(),edges=[];for(const r of rows){const i=r.body.item;for(const name of [i.subject,i.other])if(!nodes.has(name))nodes.set(name,{id:name,label:name,shape:'box',color:name===i.owner?'#d8eee5':'#e5eef8',margin:9,font:{size:14}});edges.push({id:r.id,from:i.subject,to:i.other,label:i.relation,arrows:'to',dashes:r.status!=='approved',color:r.status==='approved'?'#18816b':'#a8b2b5',font:{size:11,align:'middle'}})}
if(network)network.destroy();network=new vis.Network($('graph'),{nodes:[...nodes.values()],edges},{interaction:{hover:true},physics:{stabilization:{iterations:150}},edges:{smooth:{type:'dynamic'},arrows:{to:{scaleFactor:.6}}}});network.on('selectEdge',e=>{const r=rows.find(r=>r.id===e.edges[0]);if(r)detail(r)});$('article-results').replaceChildren();for(const a of data.articles.filter(a=>!$('batch').value||a.batch_id===$('batch').value)){$('article-results').append(el('div',`${a.details.title||a.content_id} · ${a.state} · 调用 ${a.calls||0} 次${a.details.error?' · '+a.details.error:''}`,'article-row'))}}
async function refresh(){try{message('');data=await api('data');options('batch',data.batches.map(b=>[b.id,b.id+' · '+b.state]),'全部批次');options('company',[...new Set(data.relations.map(r=>r.body.item.owner))].sort().map(v=>[v,v]),'全部公司');options('article',[...new Map(data.relations.map(r=>[r.content_id,r.body.title])).entries()],'全部文章');render(); if (!data.relations.length) $('detail').replaceChildren(el('h2','关系证据'),el('p','暂无图谱关系。'))}catch(e){message(e)}}
new ResizeObserver(()=>requestAnimationFrame(()=>network?.fit({animation:false}))).observe($('graph'));
async function decide(ids,action){try{message('');const d=await api('decisions',{ids,action});await refresh();const failed=d.results.filter(r=>r.error||r.status==='stale');message(failed.length?`${failed.length} 条未批准：原文版本变化或校验失败`:'已保存审阅结果')}catch(e){message(e)}}
for(const id of ['batch','company','article','status'])$(id).onchange=render;
$('refresh').onclick=refresh;$('fit').onclick=()=>network?.fit();$('approve').onclick=()=>decide([...selected],'approve');$('exclude').onclick=()=>decide([...selected],'exclude');
$('revoke').onclick=async()=>{const b=$('batch').value;if(!b)return message('请先选择一个批次');if(!confirm('撤销本批已批准关系？原文章和其他研究记忆保持不变。'))return;try{await api('batches/'+encodeURIComponent(b)+'/revoke',{});await refresh();message('本批关系已撤销')}catch(e){message(e)}};
refresh();

async function indexStatus() {
  try {
    const s = await api('index/status');
    const sync = s.streams.find(x => x.name === 'incremental');
    const history = s.streams.find(x => x.name === 'backfill');
    const last = sync?.last_sync ? new Date(sync.last_sync).toLocaleString() : '等待首次同步';
    $('index-status').textContent = [
      '已索引 ' + s.articles + ' 篇', '活跃段落 ' + s.active_passages, '待处理 ' + s.pending,
      '待重试 ' + s.retry, '增量 ' + s.incremental, '回填 ' + s.backfill,
      '最近同步 ' + last, sync?.error, history && ('历史扫描' + (history.finished ? '完成' : '进行中')),
      history?.error, s.model + ' · ' + s.dimension + ' 维', 'pgvector ' + (s.pgvector ? '已启用' : '未启用'),
      '索引与研究向量调用 ' + s.embedding_calls
    ].filter(Boolean).join(' ｜ ');
  } catch (e) { $('index-status').textContent = e.message; }
}
function selectView(search) {
  $('workspace').hidden = search;
  $('search-panel').hidden = !search;
  $('search-tab').setAttribute('aria-pressed', String(search));
  $('graph-tab').setAttribute('aria-pressed', String(!search));
  if (search) indexStatus(); else network?.fit();
}
$('graph-tab').onclick = () => selectView(false);
$('search-tab').onclick = () => selectView(true);
$('index-refresh').onclick = indexStatus;
let searchSequence = 0;
$('search-form').onsubmit = async event => {
  event.preventDefault();
  const sequence = ++searchSequence;
  const output = $('index-results');
  output.textContent = '正在检索…';
  try {
    const result = await api('index/search?q=' + encodeURIComponent($('index-query').value.trim()));
    if (sequence !== searchSequence) return;
    output.replaceChildren();
    if (!result.hits.length) output.textContent = '没有可读取的命中段落。';
    for (const hit of result.hits) {
      const row = el('article');
      row.append(url(hit.url, hit.title), el('p', hit.snippet), el('small', [
        '文章 ' + hit.content_id, 'offset ' + hit.offset, Object.keys(hit.routes).join(' + '),
        hit.body_kind === 'excerpt' ? '摘要' : '原文', '版本 ' + hit.version
      ].join(' ｜ ')));
      output.append(row);
    }
  } catch (e) { if (sequence === searchSequence) output.textContent = e.message; }
};
