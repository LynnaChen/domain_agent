'use strict';

const byId = id => document.getElementById(id);
const form = byId('briefing-form');
const input = byId('keyword');
const report = byId('report');
const historyList = byId('history');
const endpoint = '/review/api/briefings';
const windows = {1: '近 24 小时', 7: '近 7 天', 30: '近 30 天', null: '全部'};
let keywords = [];
let selectedId;
let historyRevision = 0;
let loading = false;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function notify(text, error = false) {
  byId('notice').textContent = text;
  byId('notice').classList.toggle('error', error);
}

function showTags() {
  const tags = keywords.map((word, i) => {
    const tag = element('span', word, 'tag');
    const remove = element('button', '×');
    remove.type = 'button';
    remove.setAttribute('aria-label', '移除 ' + word);
    remove.onclick = () => {
      keywords.splice(i, 1);
      showTags();
      notify('');
      input.focus();
    };
    tag.append(remove);
    return tag;
  });
  byId('tags').replaceChildren(...tags);
  byId('count').textContent = keywords.length + ' / 5';
  input.placeholder = keywords.length === 5 ? '' : keywords.length ? '添加关键词' : '输入关键词，按回车或逗号分隔';
}

function acceptInput() {
  const next = [...keywords];
  for (const raw of input.value.split(/[,，、\n]/)) {
    const word = raw.trim().replace(/\s+/g, ' ');
    if (!word || next.some(item => item.toLowerCase() === word.toLowerCase())) continue;
    if (Array.from(word).length > 80 || !/[\p{L}\p{N}]/u.test(word)) {
      notify('每个关键词须含文字或数字，最多 80 个字符。', true);
      return false;
    }
    next.push(word);
  }
  if (next.length > 5) {
    notify('最多选择 5 个关键词，请先移除一个。', true);
    return false;
  }
  keywords = next;
  input.value = '';
  showTags();
  notify('');
  return true;
}

input.addEventListener('keydown', event => {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === 'Enter' && input.value.trim()) {
    event.preventDefault();
    acceptInput();
  } else if (event.key === 'Backspace' && !input.value && keywords.length) {
    keywords.pop();
    showTags();
  }
});
input.addEventListener('input', event => {
  if (!event.isComposing && /[,，、]/.test(input.value)) acceptInput();
});
input.addEventListener('compositionend', () => {
  if (/[,，、]/.test(input.value)) acceptInput();
});

async function request(path, body) {
  const response = await fetch(endpoint + path, body ? {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Graph-Review': '1'},
    body: JSON.stringify(body)
  } : {});
  const data = await response.json();
  if (response.status === 409) throw Error('相同条件的简报正在生成，请稍后刷新历史简报。');
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : '请检查关键词和时间范围。');
  return data;
}

function timestamp(value) {
  return new Date(value).toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false
  });
}

function sourceDate(ref) {
  const date = ref.date_basis;
  if (date?.source === 'raw_publish_date') {
    return '来源原始发布日期 ' + date.value + (date.approximate ? '（时区未知，近似筛选）' : '');
  }
  if (date?.source === 'raw_fetch_date') {
    return '抓取时间 ' + date.value.replace('T', ' ').replace(/\+00:00$/, ' UTC') + '（发布日期未知）';
  }
  if (date?.approximate) return '发布日期 ' + date.value + '（仅精确到日）';
  return ref.published_at ? '发布日期 ' + new Date(ref.published_at).toLocaleDateString('zh-CN') : '发布日期未知';
}

function openSource(ref, number) {
  const source = byId('source');
  byId('evidence-title').textContent = '原文依据 [' + number + ']';
  const kind = {full_text: '正文', excerpt: '来源摘要', stored_text_unverified: '收录文本'}[ref.body_kind];
  const date = sourceDate(ref);
  source.replaceChildren(element('h3', ref.title),
    element('p', [date, kind, '第 ' + (ref.paragraph + 1) + ' 段'].join(' · '), 'small'),
    element('blockquote', ref.quote));
  let url;
  try { url = new URL(ref.url); } catch { url = null; }
  if (url && ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password) {
    const link = element('a', '在新窗口打开原文 ↗');
    link.href = url.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    source.append(link);
  }
  byId('evidence').showModal();
}
byId('close').onclick = () => byId('evidence').close();

function display(row) {
  selectedId = row.id;
  const refs = row.references;
  const numbers = new Map();
  function addCitations(node, ids) {
    for (const id of new Set(ids)) {
      const ref = refs[id];
      if (!ref) continue;
      if (!numbers.has(id)) numbers.set(id, numbers.size + 1);
      const n = numbers.get(id);
      const button = element('button', '[' + n + ']', 'cite');
      button.title = ref.title;
      button.setAttribute('aria-label', '查看引文 ' + n + ' ' + ref.title);
      button.onclick = () => openSource(ref, n);
      node.append(button);
    }
    return node;
  }
  function section(title) {
    const node = element('section');
    node.append(element('h3', title));
    report.append(node);
    return node;
  }
  const meta = element('div', undefined, 'meta');
  meta.append(element('span', windows[row.days]), element('span', row.source_count + ' 篇来源'),
    element('span', '生成于 ' + timestamp(row.generated_at)));
  if (row.cached) meta.append(element('span', '复用 1 小时内的结果'));
  report.replaceChildren(element('h2', row.keywords.join(' · ')), meta);
  report.hidden = false;
  for (const item of historyList.querySelectorAll('button')) {
    if (item.dataset.id === row.id) item.setAttribute('aria-current', 'true');
    else item.removeAttribute('aria-current');
  }
  if (row.status === 'no_hits') {
    report.append(element('p', '所选时间范围内没有检索到可核验的相关文章。可以扩大时间范围或调整关键词。', 'summary'));
    return;
  }
  const data = row.briefing;
  const dates = Object.values(refs).map(ref => ref.date_basis);
  if (row.days && dates.some(date => date?.approximate)) {
    report.append(element('p', '部分来源的发布时间不精确，按可能的日期范围筛选，时间边界附近的文章可能跨日。', 'small'));
  }
  if (dates.some(date => date?.source === 'raw_fetch_date')) {
    report.append(element('p', '部分文章只知道抓取时间，无法确定新闻发布或事件发生时间。', 'small'));
  }
  report.append(addCitations(element('p', data.summary.statement, 'summary'), data.summary.citations));
  const signals = section('关键信号');
  for (const item of data.highlights) {
    const line = element('div', undefined, 'signal');
    const fact = item.kind === 'fact';
    const text = element('p');
    text.append(element('strong', item.topic + '　'), item.statement);
    line.append(element('span', fact ? '事实' : '研判', fact ? 'kind' : 'kind inference'),
      addCitations(text, item.citations));
    signals.append(line);
  }
  const topics = section('分主题动态');
  for (const item of data.topic_sections) {
    const node = element('div', undefined, 'topic');
    node.append(element('strong', item.topic));
    if (item.findings) node.append(addCitations(element('p', item.findings), item.citations));
    if (item.gap) node.append(element('p', '信息缺口 · ' + item.gap, 'gap'));
    topics.append(node);
  }
  if (data.cross_article_synthesis.length) {
    const synthesis = section('跨文章研判');
    for (const item of data.cross_article_synthesis) {
      synthesis.append(addCitations(element('p', item.statement), item.citations));
    }
  }
  if (data.recommended_articles.length) {
    const recommendations = section('推荐原文');
    for (const item of data.recommended_articles) {
      const ref = refs[item.citation_id];
      const node = element('div', undefined, 'recommendation');
      const title = element('button', ref.title, 'source-title');
      node.append(title, element('p', sourceDate(ref), 'small'),
        addCitations(element('p', item.reason, 'small'), [item.citation_id]));
      title.onclick = () => openSource(ref, numbers.get(item.citation_id));
      recommendations.append(node);
    }
  }
  if (data.open_questions.length) {
    const list = element('ul');
    for (const question of data.open_questions) list.append(element('li', question));
    section('待验证问题').append(list);
  }
}

async function refreshHistory() {
  const revision = ++historyRevision;
  try {
    const {items} = await request('');
    if (revision !== historyRevision) return;
    historyList.replaceChildren();
    if (!items.length) historyList.append(element('p', '还没有简报，生成后可在这里回看。', 'small'));
    for (const item of items) {
      const link = element('button', item.keywords.join(' · '), 'history-item');
      link.dataset.id = item.id;
      link.append(element('small', windows[item.days] + '　' + timestamp(item.generated_at)));
      if (item.id === selectedId) link.setAttribute('aria-current', 'true');
      link.onclick = () => loadBriefing(item.id);
      historyList.append(link);
    }
  } catch {
    if (revision === historyRevision) historyList.replaceChildren(element('p', '历史简报加载失败，请刷新。', 'error'));
  }
}

async function loadBriefing(id) {
  if (loading) return;
  const submit = !id;
  if (submit && (!acceptInput() || !keywords.length)) {
    if (!byId('notice').textContent) notify('请先输入至少一个关注关键词。', true);
    input.focus();
    return;
  }
  const body = submit ? {keywords, window: form.elements.namedItem('window').value, force: byId('force').checked} : null;
  loading = true;
  byId('controls').disabled = true;
  historyList.inert = true;
  byId('generate').textContent = submit ? '生成中…' : '生成简报';
  notify(submit ? '正在检索文章并核验引文，请稍候。' : '正在读取历史简报…');
  try {
    const row = await request(id ? '/' + encodeURIComponent(id) : '', body);
    if (id) {
      keywords = row.keywords;
      input.value = '';
      showTags();
      form.elements.namedItem('window').value = row.days ? row.days + 'd' : 'all';
    }
    byId('force').checked = false;
    display(row);
    notify('');
    if (submit) refreshHistory();
    if (id || matchMedia('(max-width: 760px)').matches) report.scrollIntoView({block: 'start'});
  } catch (error) {
    notify(error instanceof TypeError ? '连接失败，请稍后刷新历史简报。' : error.message, true);
  } finally {
    byId('controls').disabled = false;
    byId('generate').textContent = '生成简报';
    historyList.inert = false;
    loading = false;
  }
}

form.onsubmit = event => {
  event.preventDefault();
  loadBriefing();
};
byId('refresh').onclick = refreshHistory;
refreshHistory();
