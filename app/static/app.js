// Plain JavaScript, no build step. Sections: helpers, tabs, library, ask, viewer, usage.
const API = '/api/v1';
const $ = (selector) => document.querySelector(selector);

// ---------------------------------------------------------------- helpers

// Everything that comes from the server or from Gemini is escaped before it is put into HTML.
const esc = (text) =>
  String(text ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (n) => Number(n || 0).toLocaleString();

async function api(path, options) {
  const response = await fetch(API + path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || response.statusText);
  }
  return response.json();
}

// ---------------------------------------------------------------- tabs

function showTab(name) {
  for (const section of document.querySelectorAll('main > section')) section.hidden = section.id !== 'tab-' + name;
  for (const button of document.querySelectorAll('#tabs button')) button.classList.toggle('active', button.dataset.tab === name);
  if (name === 'ask') renderPicker();
  if (name === 'usage') loadUsage();
}
$('#tabs').addEventListener('click', (e) => e.target.dataset.tab && showTab(e.target.dataset.tab));

async function refreshQuota() {
  const { quota } = await api('/stats');
  const used = quota.calls_last_24h / quota.daily_limit;
  const pill = $('#quota');
  pill.textContent = `${quota.calls_last_24h} of ${quota.daily_limit} Gemini calls in 24h (${quota.model})`;
  pill.className = 'pill' + (used >= 0.9 ? ' bad' : used >= 0.7 ? ' warn' : ''); // amber at 70%, red at 90%
}

// ---------------------------------------------------------------- library

let docs = [];
const openDocs = new Set(); // documents whose detail row is expanded

async function refreshLibrary() {
  docs = await api('/documents');
  renderLibrary();
  refreshQuota().catch(() => {});
}

function statusCell(d) {
  const percent = d.page_count ? Math.round((100 * d.pages_done) / d.page_count) : 0;
  let stage = '';
  if (d.status === 'processing') stage = `Reading ${esc(d.stage)}`;
  if (d.status === 'queued' && d.attempts > 0) stage = `Retry ${d.attempts} scheduled`;
  if (d.status === 'queued' && d.attempts === 0) stage = 'Waiting for a worker';
  return `<span class="badge ${d.status}">${d.status}</span>
    ${stage ? `<div class="stage">${stage}</div>` : ''}
    <div class="bar"><i style="width:${percent}%"></i></div>
    <div class="stage">${d.pages_done}/${d.page_count} pages saved</div>`;
}

const svg = (paths) => `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
const ICONS = {
  details: svg('<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>'),
  view: svg('<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),
  del: svg('<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v5M14 11v5"/>'),
};
const iconBtn = (action, id, label, icon, extra = '') =>
  `<button class="btn icon ${extra}" data-action="${action}" data-id="${id}" title="${label}" aria-label="${label}">${icon}</button>`;

function rowHtml(d) {
  const tags = (d.entities || []).slice(0, 4).map((e) => `<span class="tag">${esc(e)}</span>`).join('');
  const failures = d.llm_failures ? ` <span class="muted">(${d.llm_failures} failed)</span>` : '';
  const retry = d.status === 'failed' || (d.status === 'queued' && d.attempts > 0)
    ? `<button class="btn primary" data-action="retry" data-id="${d.id}">Retry now</button>` : '';
  let html = `<tr class="${d.status}">
    <td class="doc-name"><b>${esc(d.title || d.filename)}</b><span class="muted small">${esc(d.filename)}</span>
      <div class="entities">${tags}</div></td>
    <td>${statusCell(d)}</td>
    <td>${d.page_count}</td>
    <td>${d.table_count}</td>
    <td>${d.figure_count}</td>
    <td>${d.issue_count ? `<button class="link" data-action="toggle" data-id="${d.id}">${d.issue_count} flagged</button>` : '0'}</td>
    <td>${d.llm_calls} ${d.llm_calls === 1 ? 'call' : 'calls'}${failures}<div class="muted small">${fmt(d.tokens)} tokens</div></td>
    <td>${d.processing_seconds ? d.processing_seconds + 's' : '-'}</td>
    <td class="actions">${retry}${iconBtn('toggle', d.id, 'Details', ICONS.details)}${iconBtn('view', d.id, 'View', ICONS.view)}${iconBtn('delete', d.id, 'Delete', ICONS.del, 'danger')}</td></tr>`;
  if (d.error) html += `<tr class="error-row"><td colspan="9">${esc(d.error)} ${d.status !== 'ready' ? '— finished pages are kept; retry resumes at the page that failed.' : ''}</td></tr>`;
  if (openDocs.has(d.id)) html += `<tr class="detail"><td colspan="9" id="detail-${d.id}">Loading…</td></tr>`;
  return html;
}

function renderLibrary() {
  $('#docs-body').innerHTML = docs.map(rowHtml).join('');
  $('#docs-empty').hidden = docs.length > 0;
  for (const id of openDocs) loadDetail(id);
}

async function loadDetail(id) {
  const target = document.getElementById('detail-' + id);
  if (!target) return;
  const { document: doc, pages, tables, issues } = await api('/documents/' + id);
  const flagged = new Set(issues.map((i) => i.page_no));

  const pageChips = pages.map((p) => {
    const tip = `Page ${p.page_no}: ${p.status}${p.kind ? ' (' + p.kind + ')' : ''}${p.error ? ' - ' + p.error : ''}`;
    return `<span class="page-chip ${p.status} ${flagged.has(p.page_no) ? 'flag' : ''}" title="${esc(tip)}">${p.page_no}</span>`;
  }).join('');

  const tableList = tables.map((t) => `<li>Page ${t.page_no}: ${esc(t.title || 'Untitled table')} (${t.n_rows}×${t.n_cols}, ${t.source})
      ${t.continued_from ? ' <span class="tag">continues from previous page</span>' : ''}
      <button class="link" data-action="table" data-doc="${id}" data-table="${t.id}">view</button></li>`).join('');

  const issueList = issues.map((i) => `<li><span class="issue-code">${esc(i.code)}</span> ${i.page_no ? 'page ' + i.page_no + ': ' : ''}${esc(i.message)}</li>`).join('');

  target.innerHTML = `<div class="detail">
    ${doc.summary ? `<h4>Summary</h4><div>${esc(doc.summary)}</div>` : ''}
    <h4>Pages (green = saved checkpoint, red = failed, orange outline = has flagged issues)</h4><div class="chips">${pageChips}</div>
    <h4>Extracted tables (${tables.length})</h4>${tables.length ? `<ul class="issue-list">${tableList}</ul>` : '<span class="muted">none</span>'}
    <h4>Flagged issues (${issues.length})</h4>${issues.length ? `<ul class="issue-list">${issueList}</ul>` : '<span class="muted">none: nothing was dropped or approximated</span>'}
  </div>`;
}

async function showTable(docId, tableId) {
  const table = await api(`/documents/${docId}/tables/${tableId}`);
  const header = table.header.map((h) => `<th>${esc(h)}</th>`).join('');
  const rows = table.rows.map((row) => `<tr>${row.map((c) => `<td>${esc(c)}</td>`).join('')}</tr>`).join('');
  $('#table-modal-body').innerHTML = `<h3 style="margin-top:0">${esc(table.title || 'Table')} <span class="muted small">page ${table.page_no}</span></h3>
    <table><thead><tr>${header}</tr></thead><tbody>${rows}</tbody></table>`;
  $('#table-modal').hidden = false;
}

const ALLOWED = /\.(pdf|png|jpe?g|bmp|tiff?|webp)$/i;
const size = (bytes) => (bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(bytes / 1024)) + ' KB');

// One request per file so each gets its own progress bar and its own error message.
function uploadOne(file, item) {
  const state = item.querySelector('.u-state');
  const bar = item.querySelector('.bar i');
  const finish = (cls, text) => { item.className = cls; state.textContent = text; };
  if (!ALLOWED.test(file.name)) return finish('error', 'Unsupported type. Use PDF or an image.');
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', API + '/documents');
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      bar.style.width = (100 * e.loaded) / e.total + '%';
      state.textContent = e.loaded === e.total ? 'Saving…' : Math.round((100 * e.loaded) / e.total) + '%';
    };
    xhr.onerror = () => { finish('error', 'Network error. Is the server running?'); resolve(); };
    xhr.onload = () => {
      let body = {};
      try { body = JSON.parse(xhr.responseText); } catch {}
      const r = Array.isArray(body) ? body[0] : null;
      if (xhr.status >= 400 || !r) finish('error', body.detail || 'Upload failed.');
      else if (r.error) finish('error', r.error);
      else finish('done', r.is_new ? 'Uploaded. Processing has started.' : 'Already in the library, not processed again.');
      resolve();
    };
    const form = new FormData();
    form.append('files', file);
    xhr.send(form);
  });
}

async function upload(files) {
  const list = $('#upload-messages');
  const queue = [...files];
  if (!queue.length) return;
  list.innerHTML = '';
  const jobs = queue.map((file) => {
    const item = document.createElement('li');
    item.innerHTML = `<span class="u-name" title="${esc(file.name)}">${esc(file.name)} <span class="muted small">${size(file.size)}</span></span>
      <span class="u-state">Waiting…</span><div class="bar"><i></i></div>`;
    list.append(item);
    return [file, item];
  });
  for (const [file, item] of jobs) { await uploadOne(file, item); refreshLibrary().catch(() => {}); }
}

$('#file-input').addEventListener('change', (e) => { upload(e.target.files).then(() => { e.target.value = ''; }); });
const dropzone = $('#dropzone');
dropzone.addEventListener('dragover', (e) => { e.preventDefault(); dropzone.classList.add('drag'); });
dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag'));
dropzone.addEventListener('drop', (e) => { e.preventDefault(); dropzone.classList.remove('drag'); upload(e.dataTransfer.files); });

// One click handler for every button that has a data-action.
document.addEventListener('click', async (e) => {
  const button = e.target.closest('[data-action]');
  if (!button) return;
  const { action, id } = button.dataset;
  try {
    if (action === 'toggle') { openDocs.has(id) ? openDocs.delete(id) : openDocs.add(id); renderLibrary(); }
    if (action === 'retry') { await api(`/documents/${id}/retry`, { method: 'POST' }); refreshLibrary(); }
    if (action === 'delete' && confirm('Delete this document and everything extracted from it?')) {
      await api('/documents/' + id, { method: 'DELETE' });
      openDocs.delete(id);
      refreshLibrary();
    }
    if (action === 'view') { showTab('ask'); showPage(id, 1, null, []); }
    if (action === 'table') showTable(button.dataset.doc, button.dataset.table);
    if (action === 'close-modal') $('#table-modal').hidden = true;
    if (action === 'cite') citeClicked(button);
  } catch (err) {
    alert(err.message);
  }
});

// ---------------------------------------------------------------- ask

const askDocs = new Set(); // selected documents (empty = all ready ones)
let currentSources = {};   // source_id -> source, for the answer being shown

function renderPicker() {
  const ready = docs.filter((d) => d.status === 'ready');
  $('#doc-picker').innerHTML = ready.length
    ? ready.map((d) => `<label class="${askDocs.has(d.id) ? 'on' : ''}"><input type="checkbox" value="${d.id}" ${askDocs.has(d.id) ? 'checked' : ''}>${esc(d.title || d.filename)}</label>`).join('')
    : '<span class="muted small">No ready documents yet. Upload some in the Library.</span>';
}
$('#doc-picker').addEventListener('change', (e) => {
  e.target.checked ? askDocs.add(e.target.value) : askDocs.delete(e.target.value);
  renderPicker();
});

// Read a Server-Sent Events response and call onEvent(name, data) for each event.
async function readEvents(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
    let end;
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const frame = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let name = 'message';
      const data = [];
      for (const line of frame.split('\n')) {
        if (line.startsWith('event:')) name = line.slice(6).trim();
        if (line.startsWith('data:')) data.push(line.slice(5).trimStart());
      }
      if (data.length) onEvent(name, JSON.parse(data.join('\n')));
    }
  }
}

const STATUS_LABEL = {
  verified: 'Verified against the cited source',
  number_not_found: 'A number in this sentence was not found in the cited source',
  uncited: 'No citation',
  invalid_citation: 'Cites a source that does not exist',
  calculated: 'Calculated by the model from cited numbers',
  note: 'Information missing from the documents',
};

function claimHtml(claim, index) {
  const text = esc(claim.text).replace(/\[S(\d+)\]/g, (match, n) => {
    const source = currentSources[n];
    if (!source) return `<span class="muted">${match}</span>`;
    const name = source.doc_name.replace(/\.pdf$/i, '');
    return `<button class="cite" data-action="cite" data-claim="${index}" data-source="${n}" title="${esc(source.label || source.kind)}">${esc(name)}, p.${source.page_no}</button>`;
  });
  const note = claim.status !== 'verified' && claim.note ? `<span class="claim-note">${esc(claim.note)}</span>` : '';
  return `<li class="claim ${claim.status}" title="${esc(STATUS_LABEL[claim.status])}">${text}${note}</li>`;
}

let currentClaims = [];

function showResult(card, result) {
  currentSources = Object.fromEntries(result.sources.map((s) => [s.source_id, s]));
  currentClaims = result.claims;
  const u = result.usage;
  const meta = `<div class="meta">${u.cached ? 'Answered from cache (no Gemini call)' : `${u.calls} Gemini call · ${fmt(u.prompt_tokens + u.output_tokens)} tokens`} · ${u.seconds}s`
    + (result.verified_ratio !== null ? ` · ${Math.round(result.verified_ratio * 100)}% of statements verified` : '') + '</div>';

  if (result.status === 'refused') {
    card.querySelector('.answer').innerHTML = `<div class="refusal"><b>Cannot answer from the documents.</b><div>${esc(result.reason)}</div></div>${meta}`;
  } else {
    card.querySelector('.answer').innerHTML = `<ul class="claims">${result.claims.map(claimHtml).join('')}</ul>${meta}`;
    const first = card.querySelector('.cite');
    if (first) first.click(); // open the first citation in the viewer right away
  }
}

$('#ask-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const question = $('#question').value.trim();
  if (!question) return;
  $('#question').value = '';
  $('#ask-button').disabled = true;

  const chat = $('#chat');
  const card = document.createElement('div');
  card.className = 'turn';
  card.innerHTML = `<div class="question">${esc(question)}</div><div class="answer"><span class="muted">Searching the documents…</span></div>`;
  chat.appendChild(card);
  chat.scrollTop = chat.scrollHeight;

  const answerBox = card.querySelector('.answer');
  let streamed = '';
  try {
    const response = await fetch(API + '/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, document_ids: askDocs.size ? [...askDocs] : null }),
    });
    if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || response.statusText);

    await readEvents(response, (name, data) => {
      if (name === 'sources') answerBox.innerHTML = `<span class="muted">Found ${data.length} passages, writing the answer…</span>`;
      if (name === 'token') {
        streamed += data;
        answerBox.innerHTML = `<div class="streaming">${esc(streamed)}</div>`;
        chat.scrollTop = chat.scrollHeight;
      }
      if (name === 'result') showResult(card, data);
      if (name === 'error') answerBox.innerHTML = `<div class="error-box">${esc(data)}</div>`;
    });
  } catch (err) {
    answerBox.innerHTML = `<div class="error-box">${esc(err.message)}</div>`;
  }
  $('#ask-button').disabled = false;
  chat.scrollTop = chat.scrollHeight;
  refreshQuota().catch(() => {});
});

$('#question').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#ask-form').requestSubmit(); }
});

// ---------------------------------------------------------------- viewer

const viewer = { docId: null, page: 1, region: null, cells: [] };

function citeClicked(button) {
  for (const other of document.querySelectorAll('.cite.active')) other.classList.remove('active');
  button.classList.add('active');
  const source = currentSources[button.dataset.source];
  const claim = currentClaims[button.dataset.claim];
  showPage(source.doc_id, source.page_no, source, (claim.cells || {})[source.source_id] || []);
}

function box(rect, kind) {
  const [x0, y0, x1, y1] = rect;
  return `<div class="box ${kind}" style="left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%"></div>`;
}

function showPage(docId, page, source, cells) {
  viewer.docId = docId;
  viewer.page = page;
  viewer.region = source ? source.bbox : null;
  viewer.cells = cells;
  drawViewer();
}

function drawViewer() {
  const doc = docs.find((d) => d.id === viewer.docId);
  if (!doc) return;
  $('#viewer-hint').hidden = true;
  $('#page-wrap').hidden = false;
  $('#viewer-title').textContent = `${doc.filename} · page ${viewer.page} of ${doc.page_count}`;

  const image = $('#page-img');
  const wanted = `${API}/documents/${viewer.docId}/pages/${viewer.page}/image`;
  const draw = () => {
    $('#overlay').innerHTML = (viewer.region ? box(viewer.region, 'region') : '') + viewer.cells.map((c) => box(c, 'cell')).join('');
    const target = $('#overlay').firstElementChild;
    if (target) target.scrollIntoView({ block: 'center', behavior: 'smooth' });
  };
  $('#overlay').innerHTML = '';
  if (image.getAttribute('src') === wanted && image.complete) draw();
  else { image.onload = draw; image.src = wanted; }
}

function turnPage(step) {
  const doc = docs.find((d) => d.id === viewer.docId);
  if (!doc) return;
  const next = viewer.page + step;
  if (next < 1 || next > doc.page_count) return;
  showPage(viewer.docId, next, null, []); // other pages have no highlight
}
$('#prev-page').addEventListener('click', () => turnPage(-1));
$('#next-page').addEventListener('click', () => turnPage(1));

// ---------------------------------------------------------------- usage

async function loadUsage() {
  const [s, documents] = await Promise.all([api('/stats'), api('/documents')]);
  const q = s.quota;
  const dayPercent = Math.min(100, Math.round((100 * q.calls_last_24h) / q.daily_limit));
  const t = s.queries;
  const docRows = documents.map((d) => `<tr><td>${esc(d.filename)}</td><td>${d.status}</td><td>${d.llm_calls}</td>
      <td>${d.llm_calls ? Math.round((100 * d.llm_failures) / d.llm_calls) : 0}%</td><td>${fmt(d.tokens)}</td><td>${d.processing_seconds || 0}s</td></tr>`).join('');
  const queryRows = s.recent_queries.map((r) => `<tr><td>${esc(r.question)}</td><td>${r.status}</td>
      <td>${r.verified_ratio === null ? '-' : Math.round(r.verified_ratio * 100) + '%'}</td><td>${r.llm_calls}</td><td>${fmt(r.tokens)}</td><td>${r.seconds ?? '-'}s</td></tr>`).join('');

  $('#usage-body').innerHTML = `
    <div class="cards">
      <div class="card"><div class="muted small">Gemini calls, last 24h</div><div class="num">${q.calls_last_24h} / ${q.daily_limit}</div><div class="bar"><i style="width:${dayPercent}%"></i></div></div>
      <div class="card"><div class="muted small">Calls in the last minute</div><div class="num">${q.calls_last_minute} / ${q.rpm_limit}</div></div>
      <div class="card"><div class="muted small">Questions</div><div class="num">${t.total}</div><div class="muted small">${t.answered} answered · ${t.refused} refused · ${t.errors} errors</div></div>
      <div class="card"><div class="muted small">Avg. answer time</div><div class="num">${t.avg_seconds}s</div><div class="muted small">${fmt(t.tokens)} tokens in total</div></div>
    </div>
    <h3>Per document (ingestion)</h3>
    <table class="plain"><thead><tr><th>Document</th><th>Status</th><th>Gemini calls</th><th>Failure rate</th><th>Tokens</th><th>Processing time</th></tr></thead><tbody>${docRows}</tbody></table>
    <h3>Recent questions</h3>
    <table class="plain"><thead><tr><th>Question</th><th>Result</th><th>Verified</th><th>Gemini calls</th><th>Tokens</th><th>Time</th></tr></thead><tbody>${queryRows || '<tr><td colspan="6" class="muted">No questions yet</td></tr>'}</tbody></table>`;
}

// ---------------------------------------------------------------- start

refreshLibrary();
setInterval(() => { if (!$('#tab-library').hidden) refreshLibrary().catch(() => {}); }, 2500);
