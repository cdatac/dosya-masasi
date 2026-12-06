// Dosya Masası arayüzü — derleme adımı yok, saf ES modülü.
const TOKEN = document.querySelector('meta[name="desk-token"]').content;
const $main = document.getElementById('main');
const state = { meta: null, status: null, kanban: false, matterTab: 'kronoloji', calMonth: null, mfilter: { status: 'acik', q: '', type: '' } };

// ---------------------------------------------------------------- yardımcılar
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const trDate = (iso, withTime = false) => {
  if (!iso) return '';
  const d = new Date(iso.length === 10 ? iso + 'T12:00:00' : iso);
  const o = withTime ? { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' } : { day: 'numeric', month: 'short', year: 'numeric' };
  return d.toLocaleString('tr-TR', o);
};
const pct = (x) => (x == null ? '' : `%${Math.round(x * 100)}`);
const ico = (d) => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
const SPARK = 'M12 3l2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2z';

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { 'X-Desk-Token': TOKEN, 'Content-Type': 'application/json', ...(opts.headers || {}) } });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Hata ${r.status}`);
  return data;
}
const post = (path, body = {}) => api(path, { method: 'POST', body: JSON.stringify(body) });

function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('show');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove('show'), 3200);
}
function dueChip(days) {
  if (days == null) return '';
  if (days < 0) return { cls: 't-urg', big: `${-days}`, small: 'gün geçti' };
  if (days === 0) return { cls: 't-urg', big: 'Bugün', small: '' };
  if (days <= 3) return { cls: 't-soon', big: days, small: 'gün' };
  return { cls: 't-week', big: days, small: 'gün' };
}
function modal(html, onMount) {
  const m = document.getElementById('modal');
  m.innerHTML = `<div class="box" role="dialog" aria-modal="true">${html}</div>`;
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m || e.target.closest('[data-close]')) closeModal(); };
  onMount && onMount(m.firstElementChild);
}
function closeModal() { const m = document.getElementById('modal'); m.hidden = true; m.innerHTML = ''; }
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeModal();
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); location.hash = '#/bilgi'; setTimeout(() => document.getElementById('kq')?.focus(), 50); }
});
document.getElementById('searchbtn').onclick = () => { location.hash = '#/bilgi'; };

// ---------------------------------------------------------------- kabuk
const NAV = [
  ['brifing', 'Günlük brifing', 'M4 5h16M4 12h16M4 19h10'],
  ['portfoy', 'Portföy', 'M3 7h18v13H3zM8 7V4h8v3'],
  ['sure', 'Süre takvimi', 'M4 6h16v15H4zM4 10h16M9 3v5M15 3v5'],
  ['bilgi', 'Bilgi bankası', 'M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h11'],
  ['baglanti', 'Bağlantılar', 'M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1'],
];
async function renderShell(active) {
  let st = state.status, queueN = 0, pins = [];
  try {
    [st] = await Promise.all([api('/api/status')]);
    state.status = st;
    const [q, ms] = await Promise.all([api('/api/queue'), api('/api/matters?status=acik')]);
    queueN = q.length; pins = ms.slice(0, 4);
  } catch (e) { /* kabuk hataları sayfayı durdurmasın */ }
  document.getElementById('nav').innerHTML = NAV.map(([id, label, d]) =>
    `<a href="#/${id}" class="${active === id ? 'on' : ''}">${ico(d)}<span>${label}</span>${id === 'brifing' && queueN ? `<span class="n hot" title="Onay bekleyen">${queueN}</span>` : ''}</a>`).join('');
  const colors = ['#4C6FFF', '#F08C4A', '#3FB68B', '#B48CF2'];
  document.getElementById('pins').innerHTML = pins.map((m, i) =>
    `<a href="#/dosya/${m.id}" title="${esc(m.title)}"><span class="dot" style="background:${colors[i % 4]}"></span>${esc(m.title)}</a>`).join('') || '<div class="pins" style="padding:0 10px;font-size:12.5px;color:#8C99B0">Henüz dosya yok</div>';
  const c = (ok) => `<span class="dot" style="background:${ok ? '#3FB68B' : '#F08C4A'};width:7px;height:7px"></span>`;
  document.getElementById('conn').innerHTML = st ? `
    <div>${c(st.microsoft.connected)}<span>Microsoft 365</span><span class="s">${st.microsoft.connected ? 'bağlı' : 'bağlı değil'}</span></div>
    <div>${c(st.google.connected)}<span>Gemini Enterprise</span><span class="s">${st.google.connected ? 'bağlı' : 'bağlı değil'}</span></div>` : '';
}

// ---------------------------------------------------------------- 1 · Günlük brifing
async function viewBriefing() {
  const b = await api('/api/briefing');
  const h = new Date().getHours();
  const greet = h < 12 ? 'Günaydın' : h < 18 ? 'İyi günler' : 'İyi akşamlar';
  const urgent = b.deadlines.filter((d) => d.days_left <= 2).length;
  $main.innerHTML = `
  <header class="head">
    <div style="flex:1"><div class="sub">${new Date().toLocaleDateString('tr-TR', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</div>
      <h1 style="margin-top:4px">${greet}${urgent ? `, ${urgent} süre acil.` : '.'}</h1></div>
    <div class="sub">${b.last_sync ? `Son eşitleme ${trDate(b.last_sync, true)} · son 36 saatte ${b.email_count_36h} ileti` : 'Outlook henüz eşitlenmedi'}</div>
    <button class="btn" id="syncbtn" type="button">Şimdi eşitle</button>
    <button class="btn pri" id="newm" type="button">+ Yeni dosya</button>
  </header>
  ${state.status && (!state.status.microsoft.connected || !state.status.google.connected) ? `<a class="card" href="#/baglanti" style="display:flex;gap:14px;align-items:center;color:var(--ink);border-color:#F3C88B;background:#FFF8EC">
    <span class="tag t-soon">Kurulum</span><span style="flex:1">${!state.status.microsoft.configured || !state.status.google.configured ? 'Başlamak için Ayarlar\'ı doldurun, sonra Microsoft 365 ve Gemini Enterprise\'a bağlanın.' : 'Microsoft 365 ve Gemini Enterprise bağlantısını tamamlayın.'}</span><span>Bağlantılar →</span></a>` : ''}
  <form class="ask" id="askform">
    <span style="color:var(--accent2)">${ico(SPARK)}</span>
    <label class="sr" for="askq">Gemini'ye sor</label>
    <input id="askq" placeholder="Gemini'ye sor: “Kaya Çimento dosyasında karşı tarafın son talebi neydi?”" autocomplete="off">
    <button class="btn dark" type="submit">Sor</button>
  </form>
  <div class="cols">
    <div class="c3">
      <section class="card"><div class="cardhead"><h2>Bugün ve bu hafta dolan süreler</h2><a href="#/sure">Takvimi aç →</a></div>
        ${b.deadlines.length ? b.deadlines.map((d) => { const c = dueChip(d.days_left); return `
          <a class="row" href="${d.matter_id ? `#/dosya/${d.matter_id}` : '#/sure'}" style="color:inherit">
            <div class="due ${c.cls}"><b>${c.big}</b><small>${c.small}</small></div>
            <div style="flex:1;min-width:0"><div class="ttl">${esc(d.title)}</div><div class="meta">${esc(d.code || '')} ${esc(d.matter_title || 'Dosyasız')} · ${esc(d.basis)}</div></div>
            <div class="sub">${trDate(d.due_date)}</div></a>`; }).join('') : '<div class="empty">Önümüzdeki 7 günde onaylı süre yok.</div>'}
      </section>
      <section class="card"><div class="cardhead"><h2>Yeni gelen önemli e-postalar</h2><span class="sub">son 36 saat</span></div>
        ${b.emails.length ? b.emails.map((e) => `
          <div class="row" style="align-items:flex-start">
            <span class="tag t-${esc(e.email_type)}" style="width:108px;text-align:center">${esc(e.type_label || 'E-posta')}</span>
            <div style="flex:1;min-width:0">
              <div style="line-height:1.45"><a href="#" data-email="${e.id}" style="color:var(--ink)"><b style="font-weight:600">${esc(e.from_name || e.from_addr)}</b> — ${esc(e.summary || e.subject)}</a></div>
              <div class="meta chips">${e.matter_id ? `<a class="tag t-acc" href="#/dosya/${e.matter_id}">${esc(e.code)} ${esc(e.matter_title)}</a>` : '<span class="tag">dosyasız</span>'}
                <span>${trDate(e.sent_at, true)}</span><span>· ${esc(e.link_method || '')} ${pct(e.confidence)}</span></div>
            </div></div>`).join('') : '<div class="empty">Önemli yeni ileti yok.</div>'}
      </section>
    </div>
    <section class="card c2" id="queue"></section>
  </div>`;
  renderQueue(document.getElementById('queue'), b.queue);
  bindEmailLinks();
  document.getElementById('askform').onsubmit = (e) => { e.preventDefault(); const q = document.getElementById('askq').value.trim(); if (q) { state.pendingQ = q; location.hash = '#/bilgi'; } };
  document.getElementById('newm').onclick = () => newMatterModal();
  document.getElementById('syncbtn').onclick = async (ev) => {
    ev.target.disabled = true; ev.target.textContent = 'Eşitleniyor…';
    try { const r = await post('/api/sync'); toast(`${r.yeni} yeni ileti işlendi`); route(); } catch (e) { toast(e.message); ev.target.disabled = false; ev.target.textContent = 'Şimdi eşitle'; }
  };
}

let allMattersCache = null;
async function allMatters() { allMattersCache = allMattersCache || await api('/api/matters?status=tum'); return allMattersCache; }
const matterOptions = (list, sel) => list.map((m) => `<option value="${m.id}" ${m.id === sel ? 'selected' : ''}>${esc(m.code)} · ${esc(m.title)}</option>`).join('');

async function renderQueue(el, items) {
  const ms = await allMatters();
  el.innerHTML = `<div class="cardhead"><h2>Onay bekleyenler</h2><span class="tag t-acc">${items.length}</span></div>
    <p class="sub" style="margin:0 0 14px;line-height:1.5">Güven eşiğinin altındaki yapay zekâ kararları ve tüm süre önerileri siz onaylayana kadar uygulanmaz.</p>
    <div style="display:flex;flex-direction:column;gap:12px">${items.map((i) => queueItem(i, ms)).join('') || '<div class="empty">Bekleyen öneri yok.</div>'}</div>`;
  el.querySelectorAll('[data-act]').forEach((btn) => btn.onclick = () => queueAction(btn, el));
  bindEmailLinks(el);
}
function queueItem(i, ms) {
  if (i.type === 'suggestion' && i.kind === 'link') return `
    <div class="qitem" data-id="${i.id}"><div class="sub chips"><b style="color:var(--ink2)">Dosyaya bağlama</b><span style="margin-left:auto">güven ${pct(i.confidence)}</span></div>
      <div><a href="#" data-email="${i.email.id}">${esc(i.email.from)} — ${esc(i.email.summary || i.email.subject)}</a></div>
      <div class="sub">Önerilen: <b>${esc(i.matter?.code)} ${esc(i.matter?.title)}</b>${i.reason ? ` · ${esc(i.reason)}` : ''}</div>
      <div class="acts"><button class="btn sm pri" data-act="approve">Onayla</button>
        <select aria-label="Başka dosya seç"><option value="">Başka dosya…</option>${matterOptions(ms)}</select>
        <button class="btn sm" data-act="correct">Bu dosyaya bağla</button><button class="btn sm ghost" data-act="reject">Reddet</button></div></div>`;
  if (i.type === 'suggestion') return `
    <div class="qitem" data-id="${i.id}"><div class="sub chips"><b style="color:var(--ink2)">Yeni dosya önerisi</b><span style="margin-left:auto">güven ${pct(i.confidence)}</span></div>
      <div><a href="#" data-email="${i.email.id}">${esc(i.email.from)} — ${esc(i.email.summary || i.email.subject)}</a></div>
      <label class="field">Dosya adı<input type="text" value="${esc(i.new_matter?.title)}" data-f="title"></label>
      <div class="sub">Müvekkil: ${esc(i.new_matter?.client || '—')} · ${esc(state.meta.matter_types[i.new_matter?.matter_type] || 'Diğer')}</div>
      <div class="acts"><button class="btn sm pri" data-act="approve">Dosyayı aç</button>
        <select aria-label="Mevcut dosya seç"><option value="">Mevcut dosyaya bağla…</option>${matterOptions(ms)}</select>
        <button class="btn sm" data-act="correct">Bağla</button><button class="btn sm ghost" data-act="reject">Reddet</button></div></div>`;
  if (i.type === 'deadline') { const c = dueChip(i.days_left); return `
    <div class="qitem" data-did="${i.id}"><div class="sub chips"><b style="color:var(--ink2)">Süre önerisi</b><span class="tag ${c.cls}">${c.big} ${c.small}</span><span style="margin-left:auto">güven ${pct(i.confidence)}</span></div>
      <div class="ttl">${esc(i.title)}</div>
      <div class="sub">${esc(i.code || '')} ${esc(i.matter_title || 'Dosya henüz belli değil')}<br>Dayanak: ${esc(i.basis)} · ${esc(i.rule)}</div>
      ${i.warning ? `<div class="tag t-soon" style="white-space:normal">${esc(i.warning)}</div>` : ''}
      <div class="acts"><input type="date" value="${esc(i.due_date)}" aria-label="Son gün"><button class="btn sm pri" data-act="dl-approve">Onayla ve Outlook'a ekle</button>
        <button class="btn sm ghost" data-act="dl-reject">Reddet</button></div></div>`; }
  return `
    <div class="qitem"><div class="sub chips"><b style="color:var(--ink2)">Yapay zekânın açtığı dosya</b><span class="tag t-soon" style="margin-left:auto">doğrulanmadı</span></div>
      <div class="ttl">${esc(i.code)} · ${esc(i.title)}</div><div class="sub">${esc(i.client || '')} · ${esc(i.type_label)}</div>
      <div class="acts"><button class="btn sm pri" data-act="verify" data-mid="${i.id}">Doğrula</button><a class="btn sm" href="#/dosya/${i.id}">Aç ve düzenle</a></div></div>`;
}
async function queueAction(btn, el) {
  const box = btn.closest('.qitem'); const act = btn.dataset.act;
  btn.disabled = true;
  try {
    if (act === 'dl-approve' || act === 'dl-reject') {
      const due = box.querySelector('input[type=date]').value;
      const r = await post(`/api/deadlines/${box.dataset.did}`, act === 'dl-approve' ? { action: 'approve', edits: { due_date: due } } : { action: 'reject' });
      toast(act === 'dl-reject' ? 'Süre reddedildi' : r.outlook_event_id ? 'Onaylandı ve Outlook takvimine eklendi' : r.outlook_error ? `Onaylandı; Outlook'a yazılamadı: ${r.outlook_error}` : 'Onaylandı');
    } else if (act === 'verify') {
      await api(`/api/matters/${btn.dataset.mid}`, { method: 'PATCH', body: JSON.stringify({ verify: true }) }); toast('Dosya doğrulandı');
    } else {
      const body = { action: act };
      if (act === 'correct') { const v = box.querySelector('select').value; if (!v) { toast('Önce bir dosya seçin'); btn.disabled = false; return; } body.matter_id = +v; }
      const t = box.querySelector('[data-f=title]'); if (t && act === 'approve') body.new_matter = { title: t.value };
      await post(`/api/suggestions/${box.dataset.id}`, body);
      toast(act === 'reject' ? 'Reddedildi' : 'Kaydedildi — düzeltmeniz sonraki tahminlerde kullanılacak');
    }
    allMattersCache = null;
    const q = await api('/api/queue'); renderQueue(el, q); renderShell(currentRoute());
  } catch (e) { toast(e.message); btn.disabled = false; }
}

// ---------------------------------------------------------------- e-posta ve yeni dosya pencereleri
function bindEmailLinks(root = $main) {
  root.querySelectorAll('[data-email]').forEach((a) => a.onclick = async (ev) => {
    ev.preventDefault();
    const e = await api(`/api/emails/${a.dataset.email}`);
    const ms = await allMatters();
    modal(`<div class="chips"><span class="tag t-${esc(e.email_type)}">${esc(e.type_label || 'E-posta')}</span><span class="sub">${trDate(e.sent_at, true)}</span><button class="btn sm ghost" data-close style="margin-left:auto">Kapat</button></div>
      <h2 style="margin:0;font-size:20px">${esc(e.subject)}</h2>
      <div class="sub">Kimden: ${esc(e.from_name)} &lt;${esc(e.from_addr)}&gt;<br>Kime: ${esc(e.to_addrs)}${e.cc_addrs ? `<br>Bilgi: ${esc(e.cc_addrs)}` : ''}</div>
      ${e.summary ? `<div class="tag t-acc" style="white-space:normal;padding:8px 10px">${esc(e.summary)}</div>` : ''}
      <pre>${esc(e.body_text)}</pre>
      ${e.attachments.length ? `<div class="chips">${e.attachments.map((x) => `<a class="btn sm" href="/api/attachments/${x.id}" data-dl="${x.id}">${esc(x.filename)}</a>`).join('')}</div>` : ''}
      <div class="chips" style="border-top:1px solid var(--line2);padding-top:12px"><span class="sub">Bağlı dosya:</span>
        <select id="relink">${'<option value="">— dosyasız —</option>' + matterOptions(ms, e.matter_id)}</select>
        <button class="btn sm pri" id="relinkbtn">Kaydet</button><span class="sub">${esc(e.link_method || '')} ${pct(e.confidence)}</span></div>`, (box) => {
      box.querySelectorAll('[data-dl]').forEach((l) => l.onclick = (ev2) => { ev2.preventDefault(); download(l.dataset.dl, l.textContent); });
      box.querySelector('#relinkbtn').onclick = async () => {
        const v = box.querySelector('#relink').value; if (!v) return;
        await post(`/api/emails/${e.id}/relink`, { matter_id: +v }); toast('Düzeltme kaydedildi'); closeModal(); route();
      };
    });
  });
}
async function download(id, name) {
  const r = await fetch(`/api/attachments/${id}`, { headers: { 'X-Desk-Token': TOKEN } });
  if (!r.ok) return toast('Ek indirilemedi');
  const url = URL.createObjectURL(await r.blob());
  const a = Object.assign(document.createElement('a'), { href: url, download: name }); a.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
}
function newMatterModal() {
  const types = Object.entries(state.meta.matter_types).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
  modal(`<h2 style="margin:0">Yeni dosya</h2>
    <form id="nm" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px">
      <label class="field" style="grid-column:1/-1">Dosya adı<input name="title" required></label>
      <label class="field">Müvekkil<input name="client"></label>
      <label class="field">İş türü<select name="matter_type">${types}</select></label>
      <label class="field">Sorumlu avukat<input name="responsible"></label>
      <label class="field">Kurum dosya no<input name="kurum_no"></label>
      <label class="field" style="grid-column:1/-1">Taraflar (virgülle)<input name="parties"></label>
      <label class="field" style="grid-column:1/-1">Anahtar kelimeler (eşleştirmeye yardım eder)<input name="keywords"></label>
      <div class="chips" style="grid-column:1/-1"><button class="btn pri" type="submit">Oluştur</button><button class="btn" type="button" data-close>Vazgeç</button></div>
    </form>`, (box) => {
    box.querySelector('#nm').onsubmit = async (e) => {
      e.preventDefault();
      const f = Object.fromEntries(new FormData(e.target));
      f.parties = f.parties ? f.parties.split(',').map((s) => s.trim()).filter(Boolean) : [];
      const r = await post('/api/matters', f); allMattersCache = null; closeModal(); location.hash = `#/dosya/${r.id}`;
    };
  });
}

// ---------------------------------------------------------------- 4 · Portföy
async function viewPortfolio() {
  const f = state.mfilter;
  const rows = (await api(`/api/matters?status=${f.status}&q=${encodeURIComponent(f.q)}`)).filter((m) => !f.type || m.matter_type === f.type);
  const types = Object.entries(state.meta.matter_types).map(([k, v]) => `<option value="${k}" ${f.type === k ? 'selected' : ''}>${esc(v)}</option>`).join('');
  const kanbanType = f.type || 'birlesme_devralma';
  $main.innerHTML = `
  <header class="head"><h1>Portföy</h1>
    <div class="chips" role="group" aria-label="Görünüm" style="background:#E6E9F0;border-radius:10px;padding:3px">
      <button class="btn sm ${state.kanban ? 'ghost' : ''}" id="vt" style="${state.kanban ? '' : 'background:#fff'}">Tablo</button>
      <button class="btn sm ${state.kanban ? '' : 'ghost'}" id="vk" style="${state.kanban ? 'background:#fff' : ''}">Kanban</button></div>
    <button class="btn pri" id="newm">+ Yeni dosya</button></header>
  <div class="chips">
    <input id="mq" placeholder="Dosya, müvekkil ara" value="${esc(f.q)}" style="height:36px;border:1px solid #D5DAE5;border-radius:18px;padding:0 14px;min-width:240px">
    <select id="mt" style="height:36px;border:1px solid #D5DAE5;border-radius:18px;padding:0 10px"><option value="">Tüm iş türleri</option>${types}</select>
    <select id="ms" style="height:36px;border:1px solid #D5DAE5;border-radius:18px;padding:0 10px">
      ${[['acik', 'Açık'], ['arsiv', 'Arşiv'], ['kapali', 'Kapalı'], ['tum', 'Tümü']].map(([k, v]) => `<option value="${k}" ${f.status === k ? 'selected' : ''}>${v}</option>`).join('')}</select>
    <span class="sub" style="margin-left:auto">${rows.length} dosya · soluk satırlar 14 günden uzun süredir hareketsiz</span></div>
  ${state.kanban ? kanbanHtml(rows.filter((m) => m.matter_type === kanbanType), kanbanType) : tableHtml(rows)}`;
  document.getElementById('vt').onclick = () => { state.kanban = false; viewPortfolio(); };
  document.getElementById('vk').onclick = () => { state.kanban = true; viewPortfolio(); };
  document.getElementById('newm').onclick = () => newMatterModal();
  document.getElementById('mq').onchange = (e) => { f.q = e.target.value; viewPortfolio(); };
  document.getElementById('mt').onchange = (e) => { f.type = e.target.value; viewPortfolio(); };
  document.getElementById('ms').onchange = (e) => { f.status = e.target.value; viewPortfolio(); };
  if (state.kanban) bindKanban();
}
function nextDueTag(m) { const c = dueChip(m.next_due_days); return m.next_due ? `<span class="tag ${c.cls}">${c.big} ${c.small}</span>` : '<span class="sub">—</span>'; }
function tableHtml(rows) {
  return `<div class="card scroll" style="padding:0"><table class="grid"><thead><tr><th>Dosya</th><th>İş türü</th><th>Aşama</th><th>Sorumlu</th><th>Son hareket</th><th>Sıradaki süre</th><th>İleti</th></tr></thead><tbody>
    ${rows.map((m) => `<tr class="${m.idle_days > 14 ? 'stale' : ''}"><td><a href="#/dosya/${m.id}" style="color:var(--ink);font-weight:600">${esc(m.title)}</a>
      <div class="sub">${esc(m.code)} · ${esc(m.client)} ${m.verified ? '' : '<span class="tag t-soon">doğrulanmadı</span>'}</div></td>
      <td>${esc(m.type_label)}</td><td>${esc(m.stage)}</td><td>${esc(m.responsible || '—')}</td><td class="sub">${trDate(m.last_activity)}</td><td>${nextDueTag(m)}</td><td class="sub">${m.email_count}</td></tr>`).join('')
      || '<tr><td colspan="7" class="empty" style="padding:24px">Dosya yok. Arşivi içe aktarın ya da yeni dosya açın.</td></tr>'}</tbody></table></div>`;
}
function kanbanHtml(rows, type) {
  const stages = state.meta.stages[type];
  return `<div class="sub">Kanban: ${esc(state.meta.matter_types[type])} · kartları sürükleyerek aşamayı değiştirin</div><div class="scroll"><div class="kanban">
    ${stages.map((s) => { const cards = rows.filter((m) => (m.stage || stages[0]) === s); return `<section class="kcol" data-stage="${esc(s)}"><h3>${esc(s)}<span>${cards.length}</span></h3>
      ${cards.map((m) => `<a class="kcard ${m.idle_days > 14 ? 'stale' : ''}" draggable="true" data-mid="${m.id}" href="#/dosya/${m.id}">
        <div class="sub">${esc(m.code)}</div><div style="font-weight:600;line-height:1.35;margin-top:3px">${esc(m.title)}</div>
        <div class="chips" style="margin-top:10px">${nextDueTag(m)}<span class="sub" style="margin-left:auto">${esc(m.responsible || '')}</span></div></a>`).join('')}</section>`; }).join('')}
  </div></div>`;
}
function bindKanban() {
  document.querySelectorAll('.kcard').forEach((c) => c.ondragstart = (e) => e.dataTransfer.setData('text/plain', c.dataset.mid));
  document.querySelectorAll('.kcol').forEach((col) => {
    col.ondragover = (e) => { e.preventDefault(); col.classList.add('over'); };
    col.ondragleave = () => col.classList.remove('over');
    col.ondrop = async (e) => {
      e.preventDefault(); col.classList.remove('over');
      const mid = e.dataTransfer.getData('text/plain');
      await api(`/api/matters/${mid}`, { method: 'PATCH', body: JSON.stringify({ stage: col.dataset.stage }) });
      viewPortfolio();
    };
  });
}

// ---------------------------------------------------------------- 2 · Dosya sayfası
async function viewMatter(id) {
  const d = await api(`/api/matters/${id}`);
  const m = d.matter;
  const next = d.deadlines.find((x) => x.status === 'onayli' && x.days_left >= 0);
  const c = next ? dueChip(next.days_left) : null;
  const stages = m.stages.map((s) => `<option ${s === m.stage ? 'selected' : ''}>${esc(s)}</option>`).join('');
  $main.innerHTML = `
  <div class="sub"><a href="#/portfoy">Portföy</a> / ${esc(m.type_label)} / ${esc(m.code)}</div>
  <section class="card" style="display:flex;flex-direction:column;gap:18px">
    <div style="display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start">
      <div style="flex:1;min-width:280px"><div class="chips" style="margin-bottom:6px"><span class="tag t-acc">${esc(m.type_label)}</span>
        <select id="stage" aria-label="Aşama" style="height:28px;border:1px solid #D5DAE5;border-radius:6px;font-size:12px">${stages}</select>
        ${m.verified ? '' : '<span class="tag t-soon">yapay zekâ açtı · doğrulanmadı</span> <button class="btn sm" id="verify">Doğrula</button>'}
        ${m.status !== 'acik' ? `<span class="tag">${esc(m.status)}</span>` : ''}</div>
        <h1 style="margin:0;font-size:26px;font-weight:800;letter-spacing:-.02em">${esc(m.title)}</h1></div>
      ${next ? `<div class="${c.cls}" style="border-radius:12px;padding:10px 14px;min-width:210px"><div style="font-size:11.5px;font-weight:600;text-transform:uppercase;letter-spacing:.06em">Sıradaki süre</div>
        <div style="font-family:Manrope;font-size:17px;font-weight:800;margin-top:2px">${c.big} ${c.small} · ${trDate(next.due_date)}</div><div style="font-size:12.5px">${esc(next.title)}</div></div>` : ''}
      <button class="btn sm" id="edit">Düzenle</button>
    </div>
    <div class="kv">
      <div><div class="k">Müvekkil</div><div class="v">${esc(m.client || '—')}</div></div>
      <div><div class="k">Taraflar</div><div class="v">${esc(d.parties.map((p) => p.name).join(', ') || '—')}</div></div>
      <div><div class="k">Kurum dosya no</div><div class="v">${esc(m.kurum_no || '—')}</div></div>
      <div><div class="k">Sorumlu</div><div class="v">${esc(m.responsible || '—')}</div></div>
      <div><div class="k">Açılış</div><div class="v">${trDate(m.opened_at)}</div></div>
    </div></section>
  <div class="cols">
    <section class="card c3" style="padding:0;overflow:hidden;gap:0">
      <div class="tabs" role="tablist">${[['kronoloji', `Kronoloji (${d.emails.length})`], ['belgeler', `Belgeler (${d.attachments.length})`], ['sureler', `Süreler (${d.deadlines.length})`], ['bilgi', 'Yapılandırılmış bilgi']]
        .map(([k, v]) => `<button role="tab" data-tab="${k}" class="${state.matterTab === k ? 'on' : ''}">${v}</button>`).join('')}</div>
      <div id="tab" style="padding:4px 24px 20px"></div>
    </section>
    <aside class="darkpanel c2">
      <div class="chips"><span style="color:#8FA6FF">${ico(SPARK)}</span><h2 style="flex:1">Bu dosyaya sor</h2><span style="font-size:11px;color:var(--navmute)">yalnızca ${esc(m.code)}</span></div>
      <div id="chat" style="display:flex;flex-direction:column;gap:10px"></div>
      <form id="askm" style="display:flex;gap:8px"><label class="sr" for="mq2">Soru</label><input id="mq2" placeholder="Örn. Müvekkil son ciro rakamını ne zaman gönderdi?"><button class="btn pri" type="submit">Sor</button></form>
      <div style="font-size:11.5px;color:var(--navmute)">Kaynak gösteremediği soruya “bulamadım” der.</div>
    </aside>
  </div>`;
  const tabEl = document.getElementById('tab');
  const renderTab = () => {
    const t = state.matterTab;
    if (t === 'kronoloji') tabEl.innerHTML = d.emails.map((e) => `<div class="tl"><div class="d">${trDate(e.sent_at, true)}</div>
      <div style="flex:1;min-width:0"><div class="chips sub"><span class="tag t-${esc(e.email_type)}">${esc(e.type_label || 'E-posta')}</span><span>${esc(e.from_name || e.from_addr)}</span>${e.source === 'archive' ? '<span>· arşiv</span>' : ''}</div>
      <div class="txt" style="margin-top:4px"><b style="font-weight:600">${esc(e.subject)}</b><br>${esc(e.summary || e.preview.slice(0, 280))}</div>
      <a href="#" data-email="${e.id}" class="sub">Orijinali aç</a></div></div>`).join('') || '<div class="empty">Bu dosyaya bağlı ileti yok.</div>';
    if (t === 'belgeler') tabEl.innerHTML = d.attachments.map((a) => `<div class="row"><div class="tag" style="width:52px;text-align:center">${esc((a.filename.split('.').pop() || '').toUpperCase().slice(0, 4))}</div>
      <div style="flex:1;min-width:0"><a href="#" data-dl="${a.id}" style="font-weight:600;color:var(--ink)">${esc(a.filename)}</a><div class="meta">${esc(a.from_name || a.from_addr)} · ${trDate(a.sent_at)}</div></div>
      <span class="tag">${a.versions > 1 ? `${a.versions} sürüm` : 'tek sürüm'}</span></div>`).join('') || '<div class="empty">Ek yok.</div>';
    if (t === 'sureler') tabEl.innerHTML = d.deadlines.map((x) => { const cc = dueChip(x.days_left); return `<div class="row"><span class="tag ${x.status === 'oneri' ? 't-soon' : x.kind === 'watch' ? 't-watch' : cc.cls}">${x.status === 'oneri' ? 'öneri' : x.kind === 'watch' ? 'izleme' : `${cc.big} ${cc.small}`}</span>
      <div style="flex:1"><div class="ttl">${esc(x.title)}</div><div class="meta">${trDate(x.due_date)} · ${esc(x.basis)} · ${esc(x.rule)}</div></div><span class="sub">${esc(x.status)}</span></div>`; }).join('')
      + `<form id="addd" class="chips" style="margin-top:14px"><input name="title" placeholder="Süre adı" required style="height:36px;border:1px solid #D5DAE5;border-radius:8px;padding:0 10px;flex:1">
         <input name="due_date" type="date" required style="height:36px;border:1px solid #D5DAE5;border-radius:8px;padding:0 8px"><button class="btn pri sm" type="submit">Ekle</button></form>`;
    if (t === 'bilgi') {
      const ex = d.extraction;
      tabEl.innerHTML = `<div class="chips" style="padding:14px 0"><span class="sub" style="flex:1">${m.matter_type === 'birlesme_devralma' ? 'Birleşme-devralma şeması' : 'Bu şema birleşme-devralma dosyaları için tasarlandı'}${ex ? ` · güncelleme ${trDate(ex.updated_at, true)}` : ''}</span>
        <button class="btn sm pri" id="extract">${ex ? 'Yeniden çıkar' : 'Gemini ile çıkar'}</button></div>
        ${ex ? `<div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px">${Object.entries(ex.labels).map(([k, label]) => { const f = ex.data[k] || {}; return `
          <div style="border:1px solid var(--line);border-radius:10px;padding:12px 14px"><div class="sub chips"><span style="flex:1">${esc(label)}</span>${f.source ? `<a href="#" data-email="${f.source.email_id}">kaynak</a>` : ''}</div>
          <div style="font-weight:600;margin-top:4px">${esc(f.value || '—')}</div></div>`; }).join('')}</div>` : '<div class="empty">Henüz çıkarım yapılmadı.</div>'}`;
      document.getElementById('extract').onclick = async (e) => { e.target.disabled = true; e.target.textContent = 'Çıkarılıyor…'; try { await post(`/api/matters/${id}/extract`); viewMatter(id); } catch (er) { toast(er.message); e.target.disabled = false; } };
    }
    tabEl.querySelectorAll('[data-dl]').forEach((l) => l.onclick = (ev) => { ev.preventDefault(); download(l.dataset.dl, l.textContent); });
    const addd = document.getElementById('addd');
    if (addd) addd.onsubmit = async (e) => { e.preventDefault(); const f = Object.fromEntries(new FormData(e.target)); const r = await post('/api/deadlines', { ...f, matter_id: +id }); toast(r.outlook_event_id ? 'Süre eklendi ve Outlook takvimine yazıldı' : 'Süre eklendi'); viewMatter(id); };
    bindEmailLinks(tabEl);
  };
  document.querySelectorAll('[data-tab]').forEach((b) => b.onclick = () => { state.matterTab = b.dataset.tab; document.querySelectorAll('[data-tab]').forEach((x) => x.classList.toggle('on', x === b)); renderTab(); });
  renderTab();
  document.getElementById('stage').onchange = async (e) => { await api(`/api/matters/${id}`, { method: 'PATCH', body: JSON.stringify({ stage: e.target.value }) }); toast('Aşama güncellendi'); };
  const v = document.getElementById('verify'); if (v) v.onclick = async () => { await api(`/api/matters/${id}`, { method: 'PATCH', body: JSON.stringify({ verify: true }) }); viewMatter(id); };
  document.getElementById('edit').onclick = () => editMatterModal(m);
  const chat = document.getElementById('chat');
  document.getElementById('askm').onsubmit = async (e) => {
    e.preventDefault(); const inp = document.getElementById('mq2'); const q = inp.value.trim(); if (!q) return; inp.value = '';
    chat.insertAdjacentHTML('beforeend', `<div class="bubble q">${esc(q)}</div><div class="bubble" id="pending">Kaynaklar taranıyor…</div>`);
    try { const r = await post(`/api/matters/${id}/ask`, { q }); document.getElementById('pending').outerHTML = answerHtml(r); bindEmailLinks(chat); }
    catch (er) { document.getElementById('pending').outerHTML = `<div class="bubble">${esc(er.message)}</div>`; }
  };
}
function answerHtml(r) {
  const head = r.llm === false ? 'Gemini bağlı değil; en ilgili kaynaklar:' : esc(r.answer);
  return `<div class="bubble">${head}${r.sources?.length ? `<div class="srcs">${r.sources.map((s) => `<a href="#" data-email="${s.email_id}">[${s.n}] ${esc(s.title)} · ${esc(s.date)}</a>`).join('')}</div>` : ''}</div>`;
}
function editMatterModal(m) {
  const types = Object.entries(state.meta.matter_types).map(([k, v]) => `<option value="${k}" ${m.matter_type === k ? 'selected' : ''}>${esc(v)}</option>`).join('');
  const st = [['acik', 'Açık'], ['kapali', 'Kapalı'], ['arsiv', 'Arşiv']].map(([k, v]) => `<option value="${k}" ${m.status === k ? 'selected' : ''}>${v}</option>`).join('');
  modal(`<h2 style="margin:0">Dosyayı düzenle · ${esc(m.code)}</h2>
    <form id="em" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px">
      <label class="field" style="grid-column:1/-1">Dosya adı<input name="title" value="${esc(m.title)}"></label>
      <label class="field">Müvekkil<input name="client" value="${esc(m.client)}"></label>
      <label class="field">İş türü<select name="matter_type">${types}</select></label>
      <label class="field">Sorumlu<input name="responsible" value="${esc(m.responsible)}"></label>
      <label class="field">Kurum dosya no<input name="kurum_no" value="${esc(m.kurum_no)}"></label>
      <label class="field">Durum<select name="status">${st}</select></label>
      <label class="field">Anahtar kelimeler<input name="keywords" value="${esc(m.keywords)}"></label>
      <label class="field" style="grid-column:1/-1">Notlar<textarea name="notes" rows="3">${esc(m.notes)}</textarea></label>
      <div class="chips" style="grid-column:1/-1"><button class="btn pri" type="submit">Kaydet ve doğrula</button><button class="btn" type="button" data-close>Vazgeç</button></div></form>`, (box) => {
    box.querySelector('#em').onsubmit = async (e) => { e.preventDefault(); await api(`/api/matters/${m.id}`, { method: 'PATCH', body: JSON.stringify({ ...Object.fromEntries(new FormData(e.target)), verify: true }) }); allMattersCache = null; closeModal(); viewMatter(m.id); };
  });
}

// ---------------------------------------------------------------- 3 · Süre takvimi
async function viewCalendar() {
  const base = state.calMonth || new Date(new Date().getFullYear(), new Date().getMonth(), 1);
  state.calMonth = base;
  const first = new Date(base); const offset = (first.getDay() + 6) % 7;
  const start = new Date(first); start.setDate(1 - offset);
  const days = Array.from({ length: 42 }, (_, i) => { const x = new Date(start); x.setDate(start.getDate() + i); return x; });
  const iso = (x) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
  const evs = await api(`/api/deadlines?start=${iso(days[0])}&end=${iso(days[41])}`);
  const todayIso = iso(new Date());
  $main.innerHTML = `
  <header class="head"><h1>Süre takvimi <span style="color:var(--mute);font-weight:600">· ${base.toLocaleDateString('tr-TR', { month: 'long', year: 'numeric' })}</span></h1>
    <div class="chips sub"><span class="chips"><span class="tag" style="background:var(--accent);color:#fff">Büro süresi</span><span class="tag" style="background:#fff;border:1.5px dashed var(--accent);color:var(--accent)">Öneri (onaysız)</span><span class="tag t-watch">Kurum süresi · izleme</span></span></div>
    <button class="btn" id="prev">‹</button><button class="btn" id="today">Bugün</button><button class="btn" id="next">›</button></header>
  <div class="cols"><section class="card c3" style="padding:0;overflow:hidden"><div class="cal">
    ${['Pzt', 'Sal', 'Çar', 'Per', 'Cum', 'Cmt', 'Paz'].map((w) => `<div class="wd">${w}</div>`).join('')}
    ${days.map((x) => { const k = iso(x); const list = evs.filter((e) => e.due_date === k); return `<div class="day ${x.getMonth() !== base.getMonth() ? 'out' : ''} ${k === todayIso ? 'today' : ''}">
      <div style="font-size:12.5px;font-weight:600">${x.getDate()}</div>
      ${list.map((e) => `<button class="ev ${e.status === 'oneri' ? 'oneri' : e.status === 'tamamlandi' ? 'tamamlandi' : e.kind === 'watch' ? 'watch' : 'firm'}" data-ev="${e.id}">${esc(e.title)}${e.code ? ` · ${esc(e.code)}` : ''}</button>`).join('')}</div>`; }).join('')}
  </div></section><aside class="card c2" id="evd"><div class="empty">Ayrıntı için bir süreye tıklayın. Yapay zekânın çıkardığı süreler siz onaylayana kadar öneri olarak kalır ve mevcut süre takibinizin yanında çalışır.</div></aside></div>`;
  document.getElementById('prev').onclick = () => { state.calMonth = new Date(base.getFullYear(), base.getMonth() - 1, 1); viewCalendar(); };
  document.getElementById('next').onclick = () => { state.calMonth = new Date(base.getFullYear(), base.getMonth() + 1, 1); viewCalendar(); };
  document.getElementById('today').onclick = () => { state.calMonth = null; viewCalendar(); };
  document.querySelectorAll('[data-ev]').forEach((b) => b.onclick = () => {
    const e = evs.find((x) => x.id === +b.dataset.ev);
    const tag = e.status === 'oneri' ? '<span class="tag t-soon">Öneri — onay bekliyor</span>' : e.kind === 'watch' ? '<span class="tag t-watch">İzleme</span>' : `<span class="tag t-ok">${esc(e.status === 'tamamlandi' ? 'Tamamlandı' : 'Onaylı')}</span>`;
    document.getElementById('evd').innerHTML = `<div class="sub" style="text-transform:uppercase;letter-spacing:.06em;font-weight:600;font-size:12px">Seçili süre</div>
      <h2 style="margin:8px 0 4px;font-size:19px">${esc(e.title)}</h2><div class="sub">${e.matter_id ? `<a href="#/dosya/${e.matter_id}">${esc(e.code)} ${esc(e.matter_title)}</a>` : 'Dosyasız'}</div>
      <div style="margin:10px 0">${tag}</div>
      <dl style="display:grid;grid-template-columns:110px 1fr;gap:10px 12px;margin:0">
        <dt class="sub">Son gün</dt><dd style="margin:0;font-weight:600">${trDate(e.due_date)}</dd>
        <dt class="sub">Dayanak</dt><dd style="margin:0">${e.email_id ? `<a href="#" data-email="${e.email_id}">${esc(e.basis)}</a>` : esc(e.basis)}</dd>
        <dt class="sub">Hesaplama</dt><dd style="margin:0">${esc(e.rule)}</dd>
        ${e.warning ? `<dt class="sub">Uyarı</dt><dd style="margin:0">${esc(e.warning)}</dd>` : ''}
        <dt class="sub">Outlook</dt><dd style="margin:0">${e.outlook_event_id ? 'takvimde' : '—'}</dd></dl>
      <div class="chips" style="margin-top:14px">${e.status === 'oneri' ? `<button class="btn pri" data-a="approve">Onayla ve Outlook'a ekle</button><button class="btn ghost" data-a="reject">Reddet</button>`
        : e.status === 'onayli' ? '<button class="btn" data-a="done">Tamamlandı işaretle</button>' : ''}</div>`;
    document.querySelectorAll('#evd [data-a]').forEach((x) => x.onclick = async () => { await post(`/api/deadlines/${e.id}`, { action: x.dataset.a }); toast('Kaydedildi'); viewCalendar(); });
    bindEmailLinks(document.getElementById('evd'));
  });
}

// ---------------------------------------------------------------- 5 · Bilgi bankası
async function viewKnowledge() {
  $main.innerHTML = `
  <div><h1 style="margin:0;font-size:28px;font-weight:800;letter-spacing:-.02em">Bilgi bankası</h1>
    <p class="sub" style="margin:6px 0 0">Arşivlenmiş yazışmalar, ekler ve (bağlıysa) büronun Gemini Enterprise veri kaynakları üzerinde kaynak gösteren arama.</p></div>
  <form class="card" id="kf" style="display:flex;flex-direction:column;gap:12px">
    <label class="sub" for="kq" style="font-weight:600">Soru</label>
    <div class="chips"><input id="kq" style="flex:1;height:46px;border:1px solid #D5DAE5;border-radius:12px;padding:0 14px;font-size:15px" placeholder="Örn. Çimento sektöründe coğrafi pazarı daha önce nasıl tanımladık?">
      <button class="btn pri" type="submit" style="height:46px">Ara</button></div>
    <label class="chips sub"><input type="checkbox" id="kopen" checked> Açık dosyalar dahil</label></form>
  <div id="kres"></div>`;
  const run = async (q) => {
    const res = document.getElementById('kres');
    res.innerHTML = '<div class="card empty">Kaynaklar taranıyor…</div>';
    try {
      const r = await post('/api/knowledge', { q, include_open: document.getElementById('kopen').checked });
      res.innerHTML = `<div class="cols"><section class="card c3"><div class="sub chips" style="margin-bottom:10px"><span style="color:var(--accent2)">${ico(SPARK)}</span>${r.llm === false ? 'Gemini bağlı değil — yalnızca arama sonuçları' : `Gemini yanıtı · ${r.sources.length} kaynaktan`}</div>
        ${r.llm === false ? '<div class="empty">Yanıt üretmek için Bağlantılar ekranından Gemini Enterprise\'a bağlanın.</div>' : `<div style="font-size:14.5px;line-height:1.7;white-space:pre-wrap">${esc(r.answer)}</div>`}
        ${r.enterprise?.text ? `<div style="margin-top:18px;border-top:1px solid var(--line2);padding-top:14px"><div class="sub" style="font-weight:600">Gemini Enterprise (büro veri kaynakları)</div><div style="white-space:pre-wrap;line-height:1.6;margin-top:6px">${esc(r.enterprise.text)}</div>
          ${(r.enterprise.references || []).map((x) => `<div class="sub">• ${esc(x.title)} ${x.uri ? `<span>${esc(x.uri)}</span>` : ''}</div>`).join('')}</div>` : ''}
        ${r.enterprise_error ? `<div class="sub" style="margin-top:10px">Gemini Enterprise araması: ${esc(r.enterprise_error)}</div>` : ''}</section>
        <aside class="c2" style="display:flex;flex-direction:column;gap:10px"><h2 style="margin:0;font-size:13px;color:var(--ink2)">Kaynaklar</h2>
        ${r.sources.map((s) => `<a href="#" data-email="${s.email_id}" class="card" style="padding:12px 14px;color:var(--ink);display:block"><div class="sub chips"><b style="color:var(--accent)">[${s.n}]</b><span class="tag">${s.kind === 'ek' ? 'Ek' : 'Yazışma'}</span><span style="margin-left:auto">${esc(s.date)}</span></div>
          <div style="font-weight:600;margin-top:6px">${esc(s.title)}</div><div class="sub" style="margin-top:3px;line-height:1.45">${esc(s.excerpt.slice(0, 220))}</div></a>`).join('') || '<div class="empty">Kaynak yok.</div>'}</aside></div>`;
      bindEmailLinks(res);
    } catch (e) { res.innerHTML = `<div class="card">${esc(e.message)}</div>`; }
  };
  document.getElementById('kf').onsubmit = (e) => { e.preventDefault(); const q = document.getElementById('kq').value.trim(); if (q) run(q); };
  if (state.pendingQ) { document.getElementById('kq').value = state.pendingQ; run(state.pendingQ); state.pendingQ = null; }
}

// ---------------------------------------------------------------- 0 · Bağlantılar
async function viewConnections() {
  const st = await api('/api/status');
  const ar = st.archive;
  const pctDone = ar && ar.zincir ? Math.round((ar.islenen_zincir / ar.zincir) * 100) : 0;
  const card = (n, title, sub, s, which, extra = '') => `<section class="card" style="display:flex;flex-direction:column;gap:12px">
    <div class="chips"><div style="flex:1"><div style="font-size:15.5px;font-weight:700">${n} · ${title}</div><div class="sub">${sub}</div></div>
      ${s.connected ? `<span class="tag t-ok">Bağlı${s.account ? ' · ' + esc(s.account) : ''}</span><button class="btn sm ghost" data-out="${which}">Çıkış</button>`
        : s.configured ? `<button class="btn pri" data-login="${which}">${which === 'microsoft' ? 'Microsoft ile giriş yap' : 'Gemini Enterprise ile bağlan'}</button>`
        : '<a class="tag t-soon" href="#" onclick="document.querySelector(\'#settings details\').open=true;document.getElementById(\'settings\').scrollIntoView();return false">Ayarlar eksik ↓</a>'}</div>${extra}</section>`;
  $main.innerHTML = `
  <div><h1 style="margin:0;font-size:28px;font-weight:800;letter-spacing:-.02em">Bağlantılar ve içe aktarma</h1>
    <p class="sub" style="margin:6px 0 0">Giriş sistem tarayıcınızda açılır; parolanız uygulamaya girmez. Ayar dosyası: ${esc(st.config_file || 'bulunamadı (varsayılanlar kullanılıyor)')}</p></div>
  ${card(1, 'Microsoft 365', 'Outlook postası ve takvimi · Entra ID', st.microsoft, 'microsoft',
    st.microsoft.connected ? `<div class="chips sub">Son eşitleme: ${st.last_sync ? trDate(st.last_sync, true) : 'henüz yok'} <button class="btn sm" id="sync">Şimdi eşitle</button></div>` : '')}
  ${card(2, 'Gemini Enterprise', `Proje ${esc(st.google.project || '—')} · ${esc(st.google.location)} · ${st.google.mode === 'wif' ? 'Microsoft hesabıyla tek giriş (Workforce Identity Federation)' : 'Google hesabıyla OAuth'}`, st.google, 'google',
    `<div class="sub">Modeller: ${esc(st.google.models.join(' (toplu işler) · '))} (muhakeme)${st.google.enterprise_app ? ' · Gemini Enterprise uygulaması bağlı' : ''}</div>`)}
  <section class="card" style="display:flex;flex-direction:column;gap:12px">
    <div style="font-size:15.5px;font-weight:700">3 · Geçmiş e-posta arşivini içe aktar</div>
    <div class="sub" style="line-height:1.5">İndirilmiş arşivin bulunduğu klasörü yazın (.eml, .mbox, .msg, .pst; alt klasörler taranır). Yinelenen iletiler atlanır; aynı klasörü yeniden içe aktarmak güvenlidir.
      Gemini bağlıysa her yazışma zinciri bir kez değerlendirilir ve dosyalara dağıtılır; eski işler <b>arşiv</b> durumunda açılır.</div>
    <form id="arch" class="chips"><input name="path" placeholder="Örn. C:\\Users\\Ad\\Desktop\\eposta-arsivi" style="flex:1;min-width:280px;height:40px;border:1px solid #D5DAE5;border-radius:10px;padding:0 12px" value="${esc(ar?.path || '')}">
      <label class="chips sub"><input type="checkbox" name="use_llm" ${st.google.connected ? 'checked' : ''}> Gemini ile dosyalara dağıt</label>
      <button class="btn pri" type="submit" ${st.jobs?.archive?.running ? 'disabled' : ''}>İçe aktar</button></form>
    ${ar ? `<div><div class="chips sub" style="margin-bottom:6px"><b style="color:var(--ink)">${esc(ar.faz)}</b><span>okunan ${ar.okunan} · yeni ${ar.yeni} · zincir ${ar.islenen_zincir}/${ar.zincir} · bağlanan ${ar.bagli} · yeni dosya ${ar.yeni_dosya} · dosyasız ${ar.dosyasiz}</span></div>
      <div class="progress"><div style="width:${ar.faz === 'tamamlandı' ? 100 : pctDone}%"></div></div>
      ${ar.atlanan && Object.keys(ar.atlanan).length ? `<div class="sub" style="margin-top:6px">Atlanan: ${esc(Object.entries(ar.atlanan).map(([k, v]) => `${k}: ${v}`).join(', '))}</div>` : ''}
      ${ar.hata ? `<div class="tag t-urg" style="margin-top:6px">${esc(ar.hata)}</div>` : ''}</div>` : ''}
  </section>`;
  $main.insertAdjacentHTML('beforeend', '<section class="card" id="settings"></section>');
  renderSettings(document.getElementById('settings'), !st.microsoft.configured || !st.google.configured);
  document.querySelectorAll('[data-login]').forEach((b) => b.onclick = async () => {
    b.disabled = true; b.textContent = 'Tarayıcıda giriş bekleniyor…';
    try { await post(`/api/auth/${b.dataset.login}/login`); toast('Bağlandı'); } catch (e) { toast(e.message); }
    viewConnections(); renderShell('baglanti');
  });
  document.querySelectorAll('[data-out]').forEach((b) => b.onclick = async () => { await post(`/api/auth/${b.dataset.out}/logout`); viewConnections(); renderShell('baglanti'); });
  const s = document.getElementById('sync'); if (s) s.onclick = async () => { s.disabled = true; try { const r = await post('/api/sync'); toast(`${r.yeni} yeni ileti işlendi`); } catch (e) { toast(e.message); } viewConnections(); };
  document.getElementById('arch').onsubmit = async (e) => {
    e.preventDefault(); const f = new FormData(e.target);
    try { await post('/api/archive', { path: f.get('path'), use_llm: !!f.get('use_llm') }); toast('İçe aktarma başladı'); pollArchive(); } catch (er) { toast(er.message); }
  };
  if (st.jobs?.archive?.running) pollArchive();
}
const SETTINGS_FORM = [
  ['Büro', [
    ['app', 'firm_domains', 'Büronun e-posta alan adları (virgülle)', 'buro.av.tr'],
    ['app', 'matter_code_pattern', 'Büro dosya kodu biçimi (düzenli ifade)'],
    ['app', 'kurum_no_pattern', 'Kurum dosya no biçimi (düzenli ifade)'],
  ]],
  ['Microsoft 365 (Entra ID uygulama kaydı)', [
    ['microsoft', 'tenant_id', 'Kiracı kimliği (Tenant ID)', '00000000-0000-…'],
    ['microsoft', 'client_id', 'Uygulama (istemci) kimliği', '00000000-0000-…'],
  ]],
  ['Gemini Enterprise', [
    ['google', 'project_id', 'Google Cloud proje kimliği', 'buro-ai'],
    ['google', 'mode', 'Giriş yöntemi', '', [['oauth', 'Google hesabıyla (OAuth)'], ['wif', 'Microsoft hesabıyla tek giriş (WIF)']]],
    ['google', 'client_id', 'OAuth istemci kimliği (Masaüstü uygulaması)', '…apps.googleusercontent.com'],
    ['google', 'client_secret', 'OAuth istemci gizli anahtarı', '', null, 'password'],
    ['google', 'workforce_pool', 'Workforce havuzu (yalnızca WIF)'],
    ['google', 'workforce_provider', 'Workforce sağlayıcısı (yalnızca WIF)'],
    ['google', 'location', 'Konum', 'global'],
    ['google', 'fast_model', 'Hızlı model (toplu işler)'],
    ['google', 'strong_model', 'Güçlü model (soru-cevap)'],
    ['google', 'enterprise_app_id', 'Gemini Enterprise uygulama kimliği (isteğe bağlı)'],
  ]],
  ['Yapay zekâ eşikleri', [
    ['app', 'auto_link_threshold', 'Dosyaya kendiliğinden bağlama eşiği (0–1)'],
    ['app', 'auto_create_matters', 'Yeni dosyaları kendiliğinden aç', '', [['true', 'Evet (doğrulanmadı etiketiyle)'], ['false', 'Hayır, hep onaya düşsün']]],
    ['app', 'auto_create_threshold', 'Yeni dosya açma eşiği (0–1)'],
  ]],
  ['Gelişmiş', [
    ['app', 'database_url', 'Ortak veritabanı (PostgreSQL; boşsa bu bilgisayarda)', 'postgresql://…'],
    ['app', 'initial_sync_days', 'İlk eşitlemede geriye kaç gün'],
    ['app', 'sync_interval_minutes', 'Eşitleme aralığı (dakika)'],
  ]],
];
async function renderSettings(el, open) {
  const s = await api('/api/settings');
  const val = (sec, k) => { const v = s.values[sec][k]; return Array.isArray(v) ? v.join(', ') : String(v ?? ''); };
  el.innerHTML = `<details ${open ? 'open' : ''}><summary style="cursor:pointer;font-size:15.5px;font-weight:700">Ayarlar</summary>
    <p class="sub" style="line-height:1.5">Bu bilgileri büronun BT sorumlusu ya da Microsoft/Google yöneticisi verir. Kurulum rehberi uygulama klasöründeki README dosyasındadır. Ayar dosyası: ${esc(s.path)}</p>
    <form id="setf" style="display:flex;flex-direction:column;gap:18px">
    ${SETTINGS_FORM.map(([title, fields]) => `<fieldset style="border:1px solid var(--line);border-radius:12px;padding:14px 16px 16px;display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px">
      <legend style="font-weight:600;padding:0 6px">${esc(title)}</legend>
      ${fields.map(([sec, k, label, ph, opts, type]) => `<label class="field">${esc(label)}${opts
        ? `<select name="${sec}.${k}">${opts.map(([ov, ol]) => `<option value="${ov}" ${val(sec, k) === ov ? 'selected' : ''}>${esc(ol)}</option>`).join('')}</select>`
        : `<input name="${sec}.${k}" type="${type || 'text'}" value="${esc(val(sec, k))}" placeholder="${esc(ph || '')}" autocomplete="off" spellcheck="false">`}</label>`).join('')}
    </fieldset>`).join('')}
    <div class="chips"><button class="btn pri" type="submit">Kaydet</button><span class="sub" id="setmsg"></span></div></form></details>`;
  el.querySelector('#setf').onsubmit = async (e) => {
    e.preventDefault();
    const body = {};
    for (const [name, v] of new FormData(e.target)) { const [sec, k] = name.split('.'); (body[sec] = body[sec] || {})[k] = v; }
    try {
      const r = await post('/api/settings', body);
      toast(r.restart_required ? 'Kaydedildi. Veritabanı değişikliği için uygulamayı kapatıp açın.' : 'Kaydedildi');
      state.status = null; await viewConnections(); renderShell('baglanti');
    } catch (er) { document.getElementById('setmsg').textContent = er.message; }
  };
}
function pollArchive() {
  clearTimeout(pollArchive._t);
  pollArchive._t = setTimeout(async () => { if (currentRoute() === 'baglanti') { await viewConnections(); } }, 2000);
}

// ---------------------------------------------------------------- yönlendirici
const currentRoute = () => (location.hash.replace(/^#\//, '').split('/')[0] || 'brifing');
async function route() {
  const [r, id] = location.hash.replace(/^#\//, '').split('/');
  const name = r || 'brifing';
  await renderShell(name === 'dosya' ? 'portfoy' : name);
  try {
    if (!state.meta) state.meta = await api('/api/meta');
    if (name === 'portfoy') await viewPortfolio();
    else if (name === 'dosya' && id) await viewMatter(id);
    else if (name === 'sure') await viewCalendar();
    else if (name === 'bilgi') await viewKnowledge();
    else if (name === 'baglanti') await viewConnections();
    else await viewBriefing();
  } catch (e) { $main.innerHTML = `<div class="card">Bir hata oluştu: ${esc(e.message)}</div>`; }
  $main.focus({ preventScroll: true });
}
window.addEventListener('hashchange', route);
route();
// Kurulu uygulamada pencere kapanınca sunucunun da kapanabilmesi için canlılık sinyali
const ping = () => post('/api/ping').catch(() => {});
ping(); setInterval(ping, 20000);
