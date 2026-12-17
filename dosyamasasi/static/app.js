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
    <div>${c(st.mail.connected)}<span>${esc(st.mail.label)}</span><span class="s">${st.mail.connected ? 'bağlı' : 'bağlı değil'}</span></div>
    <div>${c(st.ai.connected)}<span>Yapay zekâ</span><span class="s">${aiShort(st.ai)}</span></div>` : '';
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
  ${state.status && (!state.status.mail.connected || !state.status.ai.connected) ? `<a class="card" href="#/baglanti" style="display:flex;gap:14px;align-items:center;color:var(--ink);border-color:#F3C88B;background:#FFF8EC">
    <span class="tag t-soon">Kurulum</span><span style="flex:1">${!state.status.mail.configured ? `Başlamak için Ayarlar'ı doldurun, sonra ${esc(state.status.mail.label)} ve yapay zekâ bağlantısını kurun.` : !state.status.mail.connected ? `${esc(state.status.mail.label)} bağlantısını tamamlayın.` : 'Yapay zekâ bağlı değil: Bağlantılar → Yapay zekâ ve gizlilik.'}</span><span>Bağlantılar →</span></a>` : ''}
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
  const [d, pr] = await Promise.all([api(`/api/matters/${id}`), api('/api/profiles').catch(() => ({ profiles: [] }))]);
  const myProfiles = pr.profiles.filter((p) => p.matter_id === +id);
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
      <div class="chips"><a class="btn sm ${m.matter_type === 'birlesme_devralma' ? 'pri' : ''}" href="#/bildirim/${m.id}">Bildirim çalışma alanı →</a>
        <button class="btn sm ${m.ai_blocked ? 'pri' : 'ghost'}" id="aiblk" title="Bu dosyanın içeriği hiçbir yapay zekâya gönderilmez">${m.ai_blocked ? 'Yapay zekâ kapalı · aç' : 'Yapay zekâyı kapat'}</button>
        ${state.status?.export_dir ? '<button class="btn sm" id="mdexp" title="Yazışmaları NotebookLM için Markdown olarak dışa aktar">Markdown\'a aktar</button>' : ''}<button class="btn sm" id="edit">Düzenle</button></div>
    </div>
    <div class="kv">
      <div><div class="k">Müvekkil</div><div class="v">${esc(m.client || '—')}</div></div>
      <div><div class="k">Taraflar</div><div class="v">${esc(d.parties.map((p) => p.name).join(', ') || '—')}</div></div>
      <div><div class="k">Kurum dosya no</div><div class="v">${esc(m.kurum_no || '—')}</div></div>
      <div><div class="k">Sorumlu</div><div class="v">${esc(m.responsible || '—')}</div></div>
      <div><div class="k">Açılış</div><div class="v">${trDate(m.opened_at)}</div></div>
      ${myProfiles.length ? `<div><div class="k">Outlook profili</div><div class="v">${myProfiles.map((p) => `${esc(p.name)}${p.enabled ? '' : ' (kapalı)'} <span class="sub">· ${esc(p.folders.join(', ') || 'filtre')}</span>`).join('<br>')}</div></div>` : ''}
    </div></section>
  <div class="cols">
    <section class="card c3" style="padding:0;overflow:hidden;gap:0">
      <div class="tabs" role="tablist">${[['kronoloji', `Kronoloji (${d.emails.length})`], ['belgeler', `Belgeler (${d.attachments.length})`], ['sureler', `Süreler (${d.deadlines.length})`], ['bilgi', 'Yapılandırılmış bilgi'], ['yanit', 'Yanıt taslağı']]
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
      <div class="chips sub"><a href="#" data-email="${e.id}">Orijinali aç</a>${e.direction !== 'out' ? ` · <a href="#" data-reply="${e.id}">Yanıt taslağı</a>` : ''}</div></div></div>`).join('') || '<div class="empty">Bu dosyaya bağlı ileti yok.</div>';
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
    if (t === 'yanit') renderReply(tabEl, id, d);
    tabEl.querySelectorAll('[data-reply]').forEach((l) => l.onclick = (ev) => { ev.preventDefault(); state.replyEmail = +l.dataset.reply; state.replyOut = null; state.matterTab = 'yanit'; document.querySelectorAll('[data-tab]').forEach((x) => x.classList.toggle('on', x.dataset.tab === 'yanit')); renderTab(); });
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
  document.getElementById('aiblk').onclick = async () => {
    if (!m.ai_blocked && !confirm('Bu dosyanın yazışmaları ve belgeleri hiçbir yapay zekâya gönderilmeyecek (özet, soru-cevap, yanıt taslağı, bildirim formu dahil). Devam edilsin mi?')) return;
    await post(`/api/matters/${id}/ai`, { blocked: !m.ai_blocked }); toast(m.ai_blocked ? 'Yapay zekâ bu dosya için açıldı' : 'Yapay zekâ bu dosya için kapatıldı'); viewMatter(id);
  };
  const mx = document.getElementById('mdexp');
  if (mx) mx.onclick = () => busy(mx, 'Aktarılıyor…', async () => { const r = await post(`/api/matters/${id}/export`); toast(`${r.threads} yazışma zinciri aktarıldı → ${r.folder}`); });
  const chat = document.getElementById('chat');
  document.getElementById('askm').onsubmit = async (e) => {
    e.preventDefault(); const inp = document.getElementById('mq2'); const q = inp.value.trim(); if (!q) return; inp.value = '';
    chat.insertAdjacentHTML('beforeend', `<div class="bubble q">${esc(q)}</div><div class="bubble" id="pending">Kaynaklar taranıyor…</div>`);
    try { const r = await post(`/api/matters/${id}/ask`, { q }); document.getElementById('pending').outerHTML = answerHtml(r); bindEmailLinks(chat); }
    catch (er) { document.getElementById('pending').outerHTML = `<div class="bubble">${esc(er.message)}</div>`; }
  };
}
const CONS = { uyumlu: ['t-ok', 'Uyumlu'], celiski_riski: ['t-urg', 'Çelişki riski'], eksik_vakia: ['t-soon', 'Eksik vakıa'] };
function lintHtml(items) {
  if (!items.length) return '<div class="tag t-ok">Üslup denetiminde sorun bulunmadı</div>';
  return items.map((x) => `<div class="row" style="padding:6px 0"><span class="tag ${x.level === 'hata' ? 't-urg' : 't-soon'}">${x.level === 'hata' ? 'kural' : 'dikkat'}</span>
    <div style="flex:1">${esc(x.message)}${x.match ? ` <span class="sub">· “${esc(x.match)}”</span>` : ''}</div></div>`).join('');
}
function renderReply(el, mid, d) {
  const em = state.replyEmail ? d.emails.find((e) => e.id === state.replyEmail) : null;
  const r = state.replyOut && state.replyOut.mid === +mid ? state.replyOut : null;
  el.innerHTML = `<div style="display:flex;flex-direction:column;gap:12px;padding-top:14px">
    <div class="sub" style="line-height:1.5">Taslak, büronun yazışma kurallarına (Bağlantılar → Büro yazışma kuralları), bu dosyanın önceki yazışmalarına ve ofis standartları dosyasına dayanır. Gönderilmez; kopyalayıp Outlook'ta kullanırsınız.</div>
    ${em ? `<div class="card" style="padding:12px 14px;gap:4px;background:#F7F8FB"><div class="chips sub"><span style="flex:1">Yanıtlanacak ileti · ${trDate(em.sent_at, true)} · ${esc(em.from_name || em.from_addr)}</span><a href="#" id="rclr">kaldır</a></div><b style="font-weight:600">${esc(em.subject)}</b></div>`
      : `<label class="field">Müvekkil sorusu<textarea id="rq" rows="5" placeholder="Soruyu buraya yapıştırın ya da Kronoloji'de bir iletinin altındaki “Yanıt taslağı” bağlantısını kullanın.">${esc(state.replyQ || '')}</textarea></label>`}
    <label class="field">Yanıtın içeriği için notlarınız (isteğe bağlı)<textarea id="rn" rows="3" placeholder="Örn. bildirim gerekmediği görüşündeyiz; ek bilgi için 10 iş günü öneriyoruz.">${esc(state.replyNotes || '')}</textarea></label>
    <div class="chips"><button class="btn pri" id="rgo">${r ? 'Yeniden hazırla' : 'Gemini ile taslak hazırla'}</button></div>
    ${r ? `
    <h3 style="margin:10px 0 0">1 · Tutarlılık ve risk özeti</h3>
    ${r.consistency.map((c) => `<div class="row" style="padding:6px 0"><span class="tag ${CONS[c.kind]?.[0] || ''}">${CONS[c.kind]?.[1] || esc(c.kind)}</span><div style="flex:1">${esc(c.point)}
      ${c.source ? `<a href="#" data-email="${c.source.email_id}" class="sub"> · ${esc(c.source.kaynak)}, ${esc(c.source.date)}</a>` : '<span class="sub"> · kaynak yok</span>'}</div></div>`).join('') || '<div class="sub">Madde yok.</div>'}
    <h3 style="margin:10px 0 0">2 · Taslak <span class="sub" style="font-weight:400">· ${r.language === 'en' ? 'İngilizce' : 'Türkçe'}${r.custom_rules ? '' : ' · <b>büro kuralları yüklenmedi, varsayılan kurallar kullanıldı</b>'}</span></h3>
    <label class="field">Konu<input id="rsub" value="${esc(r.subject)}"></label>
    <textarea id="rbody" rows="16" style="font:inherit;font-size:13.5px;line-height:1.55;border:1px solid #D5DAE5;border-radius:10px;padding:12px">${esc(r.body)}</textarea>
    <div class="chips"><button class="btn sm" id="rcopy">Kopyala</button><button class="btn sm" id="rlint">Üslubu yeniden denetle</button></div>
    <div id="rlintbox">${lintHtml(r.lint)}</div>
    <h3 style="margin:10px 0 0">3 · Doğrulama uyarısı</h3>
    <div class="tag t-soon" style="white-space:normal;line-height:1.5;padding:8px 12px">${esc(r.verify_note)}</div>
    ${r.to_verify.length ? `<div class="sub">Doğrulanacak atıflar:</div><ul style="margin:0">${r.to_verify.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
    <div class="sub">Kaynaklar: ${r.sources.map((s) => `<a href="#" data-email="${s.email_id}">[${s.n}] ${esc(s.date)} ${esc(s.subject)}</a>`).join(' · ')}</div>` : ''}
  </div>`;
  const rclr = document.getElementById('rclr'); if (rclr) rclr.onclick = (e) => { e.preventDefault(); state.replyEmail = null; renderReply(el, mid, d); };
  document.getElementById('rgo').onclick = (ev) => busy(ev.target, 'Hazırlanıyor…', async () => {
    const q = document.getElementById('rq')?.value || ''; const notes = document.getElementById('rn').value;
    state.replyQ = q; state.replyNotes = notes;
    const out = await post(`/api/matters/${mid}/reply-draft`, { question: q, email_id: em ? em.id : null, notes });
    state.replyOut = { ...out, mid: +mid }; renderReply(el, mid, d);
  });
  if (r) {
    document.getElementById('rcopy').onclick = async () => { await navigator.clipboard.writeText(document.getElementById('rbody').value); toast('Taslak kopyalandı'); };
    document.getElementById('rlint').onclick = async () => { const t = document.getElementById('rbody').value; state.replyOut.body = t;
      const c = await post('/api/reply-check', { text: t, language: r.language, recipient_kind: r.recipient_kind }); document.getElementById('rlintbox').innerHTML = lintHtml(c.lint); };
  }
  bindEmailLinks(el);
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

// ---------------------------------------------------------------- Bildirim çalışma alanı (birleşme-devralma)
const ST_TAG = { documented: 't-ok', derived: 't-ok', extracted_unreviewed: 't-soon', user_statement: 't-acc', estimate: 't-watch', open: 't-urg' };
const ANS_TAG = { draft: ['t-ok', 'taslak'], conditional: ['t-soon', 'koşullu'], open: ['t-urg', 'eksik'], na: ['', 'uygulanmaz'] };
const SEV_TAG = { hata: 't-urg', 'uyarı': 't-soon', bilgi: '' };
const fmtN = (v) => (typeof v === 'number' ? v.toLocaleString('tr-TR') : esc(v ?? ''));
async function downloadUrl(url) {
  const r = await fetch(url, { headers: { 'X-Desk-Token': TOKEN } });
  if (!r.ok) { const e = await r.json().catch(() => ({})); return toast(e.error || 'İndirilemedi'); }
  const cd = r.headers.get('Content-Disposition') || '';
  const name = decodeURIComponent((cd.match(/filename\*=UTF-8''([^;]+)/) || [])[1] || 'belge.docx');
  const href = URL.createObjectURL(await r.blob());
  Object.assign(document.createElement('a'), { href, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(href), 3000);
}
async function uploadRaw(url, file) {
  const r = await fetch(url, { method: 'POST', body: file, headers: { 'X-Desk-Token': TOKEN, 'Content-Type': 'application/octet-stream' } });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `Hata ${r.status}`);
  return d;
}
async function busy(btn, label, fn) {
  const old = btn.textContent; btn.disabled = true; btn.textContent = label;
  try { return await fn(); } catch (e) { toast(e.message); } finally { btn.disabled = false; btn.textContent = old; }
}

async function viewFiling(mid, sub = 'genel') {
  const m = (await api(`/api/matters/${mid}`)).matter;
  const o = await api(`/api/matters/${mid}/bildirim`);
  const tabs = [['genel', 'Genel bakış'], ['belgeler', `Belgeler (${o.documents.length})`], ['olgular', 'Olgular'], ['yapi', 'Ciro ve kontrol'], ['form', 'Form'], ['kontrol', 'Kontrol']];
  $main.innerHTML = `
  <div class="sub"><a href="#/dosya/${mid}">${esc(m.code)} · ${esc(m.title)}</a> / Bildirim çalışma alanı</div>
  <header class="head"><h1>Birleşme-devralma bildirimi</h1>
    <button class="btn" id="exReq">Müvekkile bilgi talep listesi (.docx)</button>
    <button class="btn" id="exWork">Form — çalışma sürümü</button><button class="btn pri" id="exClean">Form — temiz sürüm</button></header>
  <div class="card" style="padding:0"><div class="tabs">${tabs.map(([k, v]) => `<button data-sub="${k}" class="${sub === k ? 'on' : ''}">${v}</button>`).join('')}</div>
  <div id="fsub" style="padding:18px 22px 22px"></div></div>`;
  document.querySelectorAll('[data-sub]').forEach((b) => b.onclick = () => { location.hash = `#/bildirim/${mid}/${b.dataset.sub}`; });
  document.getElementById('exReq').onclick = () => downloadUrl(`/api/matters/${mid}/bildirim/export/requests`);
  document.getElementById('exWork').onclick = () => downloadUrl(`/api/matters/${mid}/bildirim/export/form?mode=calisma`);
  document.getElementById('exClean').onclick = () => downloadUrl(`/api/matters/${mid}/bildirim/export/form?mode=temiz`);
  const el = document.getElementById('fsub');
  const views = { genel: fGeneral, belgeler: fDocs, olgular: fFacts, yapi: fStructure, form: fForm, kontrol: fCheck };
  await (views[sub] || fGeneral)(el, mid, o);
}

async function fGeneral(el, mid, o) {
  const ev = o.evaluation;
  const rules = o.registry.rules;
  const ver = o.thresholds_verified;
  const matrix = (ev.matrix || []).map((r) => `<tr><td>${esc(r.scenario)} · ${r.kind === 'joint' ? 'ortak kontrol' : 'tek kontrol'}<div class="sub">${esc((r.conditions || []).join(' '))}</div></td>
    <td class="sub">${esc(r.group_variant_ids.join(', '))}</td><td>${r.tr_total != null ? fmtN(r.tr_total) + ' TL' : '<span class="sub">bilinmiyor</span>'}</td>
    <td>${r.a === true ? 'aşıyor' : r.a === false ? 'aşmıyor' : '—'}</td><td>${r.b === true ? 'aşıyor' : r.b === false ? 'aşmıyor' : '—'}</td>
    <td><span class="tag ${r.notifiable_under_assumptions === true ? 't-soon' : r.notifiable_under_assumptions === false ? 't-ok' : ''}">${r.notifiable_under_assumptions === true ? 'eşik aşılıyor (koşullu)' : r.notifiable_under_assumptions === false ? 'eşik aşılmıyor (koşullu)' : 'sonuç yok'}</span></td></tr>`).join('');
  el.innerHTML = `
  <div class="cols"><div class="c3">
    <section><h2 style="margin:0 0 10px;font-size:16px">Süreç</h2>
      ${o.steps.map((s, i) => `<div class="row"><span class="tag ${s.done ? 't-ok' : ''}" style="width:28px;text-align:center">${s.done ? '✓' : i + 1}</span><span style="flex:1">${esc(s.label)}</span></div>`).join('')}</section>
    <section><h2 style="margin:18px 0 10px;font-size:16px">Eşik hesabı <span class="tag t-soon">koşullu · insan incelemesi gerekir</span></h2>
      <p class="sub" style="line-height:1.5;margin:0 0 8px">Hesap, Birleşme ve Devralma Bildirim Asistanı çekirdeğinin kontrol ve ciro alternatifleri üzerinden yapılır; açık bilgi varken kesin sonuç verilmez.
      Kayıtlı eşikler (geçerlilik ${esc(o.registry.valid_from)}): Türkiye toplamı ${fmtN(rules.tr_total)} TL, en az iki taraf ayrı ayrı ${fmtN(rules.tr_each)} TL; ya da devre konu Türkiye ${fmtN(rules.target_tr)} TL ve diğer taraf dünya ${fmtN(rules.other_world)} TL.
      Teknoloji teşebbüsü istisnası bu hesapta uygulanmaz.</p>
      <div class="chips sub" style="margin-bottom:10px">Eşik kaydı son doğrulama: <b>${esc(ver ? `${ver.on} (${ver.by})` : o.registry.verified_on)}</b>
        <input id="vby" placeholder="Adınız" style="height:32px;border:1px solid #D5DAE5;border-radius:8px;padding:0 8px"><button class="btn sm" id="vbtn">Eşikleri bugün itibarıyla doğruladım</button></div>
      ${ev.ok ? (matrix ? `<div class="scroll"><table class="grid" style="min-width:720px"><thead><tr><th>Senaryo</th><th>Ciro alternatifi</th><th>TR toplam</th><th>(a)</th><th>(b)</th><th>Sonuç</th></tr></thead><tbody>${matrix}</tbody></table></div>`
        : '<div class="empty">Taraflar ve roller belirlenince senaryolar oluşur.</div>') : `<div class="tag t-urg" style="white-space:normal">${esc(ev.error)}</div>`}
      ${(ev.warnings || []).map((w) => `<div class="sub" style="margin-top:6px">• ${esc(w)}</div>`).join('')}
    </section></div>
    <aside class="c2" style="display:flex;flex-direction:column;gap:14px">
      <section class="card" style="padding:14px 16px"><h2 style="margin:0 0 8px;font-size:15px">İşlem</h2>
        <form id="meta" style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <label class="field">Bildirim tarihi (varsayılan)<input type="date" name="as_of" value="${esc(o.meta.as_of)}"></label>
          <label class="field">Ciro yılı<input type="number" name="turnover_year" value="${esc(o.meta.turnover_year)}"></label>
          <label class="field">İşlem türü<select name="transaction_type">${[['acquisition', 'Devralma'], ['merger', 'Birleşme'], ['joint_venture', 'Ortak girişim']].map(([k, v]) => `<option value="${k}" ${o.meta.transaction_type === k ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
          <label class="field">Teknoloji teşebbüsü<select name="technology_status">${[['not_applicable', 'Söz konusu değil'], ['applicable', 'Söz konusu'], ['unknown', 'Belirsiz']].map(([k, v]) => `<option value="${k}" ${o.meta.technology_status === k ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
          <label class="field" style="grid-column:1/-1">Eşik hesabı<select name="scope"><option value="conditional_notifiability_included" ${o.scope !== 'form_and_attachments_only' ? 'selected' : ''}>Koşullu eşik hesabını göster</option><option value="form_and_attachments_only" ${o.scope === 'form_and_attachments_only' ? 'selected' : ''}>Gösterme (yalnız form ve ekler)</option></select></label>
          <button class="btn pri sm" type="submit" style="grid-column:1/-1">Kaydet</button></form></section>
      <section class="card" style="padding:14px 16px"><h2 style="margin:0 0 8px;font-size:15px">Taraflar</h2>
        ${o.parties.map((p) => `<div class="row" style="padding:8px 0"><span style="flex:1">${esc(p.name)}</span>
          <select data-role="${esc(p.id)}" style="height:30px;border:1px solid #D5DAE5;border-radius:8px">${Object.entries(o.role_options).map(([k, v]) => `<option value="${k}" ${p.role === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></div>`).join('') || '<div class="empty">Belgelerden olgu çıkarılınca taraflar burada görünür.</div>'}
      </section>
      <section class="card" style="padding:14px 16px"><h2 style="margin:0 0 8px;font-size:15px">Müvekkilden istenecekler (${o.questions.length})</h2>
        ${o.questions.slice(0, 8).map((q) => `<div class="sub" style="padding:5px 0;line-height:1.45"><b>${esc(q.id)}</b> ${esc(q.text)}</div>`).join('') || '<div class="empty">Açık soru yok.</div>'}
      </section></aside></div>`;
  el.querySelector('#meta').onsubmit = async (e) => { e.preventDefault(); try { await post(`/api/matters/${mid}/bildirim/meta`, Object.fromEntries(new FormData(e.target))); toast('Kaydedildi'); viewFiling(mid, 'genel'); } catch (er) { toast(er.message); } };
  el.querySelectorAll('[data-role]').forEach((s) => s.onchange = async () => { await post(`/api/matters/${mid}/bildirim/role`, { subject: s.dataset.role, role: s.value }); viewFiling(mid, 'genel'); });
  el.querySelector('#vbtn').onclick = async () => { const by = el.querySelector('#vby').value.trim(); if (!by) return toast('Adınızı yazın'); await post(`/api/matters/${mid}/bildirim/thresholds/verify`, { by }); viewFiling(mid, 'genel'); };
}

async function fDocs(el, mid, o) {
  el.innerHTML = `
  <div class="chips" style="margin-bottom:14px">
    <label class="btn pri" style="cursor:pointer">Belge yükle (PDF, Word, Excel, e-posta)<input type="file" id="up" multiple accept=".pdf,.docx,.xlsx,.xlsm,.txt,.eml,.htm,.html" style="display:none"></label>
    <button class="btn" id="att">Dosyadaki e-posta eklerini ekle</button>
    <button class="btn" id="exAll">Tümünden olgu çıkar</button>
    <span class="sub">Yapay zekâ olguları sayfa ve birebir alıntıyla çıkarır; alıntı belgede bulunamazsa işaretlenir. Belgeyi okuyup “İnceledim” dediğinizde olgular “belgeli” olur.</span></div>
  ${o.documents.map((d) => `<div class="row" style="align-items:flex-start">
    <span class="tag ${d.reviewed ? 't-ok' : 't-soon'}" style="width:92px;text-align:center">${d.reviewed ? 'incelendi' : 'incelenmedi'}</span>
    <div style="flex:1;min-width:0"><div class="ttl">${esc(d.filename)}</div>
      <div class="meta">${d.method === 'scan' ? 'taranmış belge (Gemini doğrudan okur; alıntı otomatik doğrulanamaz)' : esc(d.method)} · ${d.fact_count} olgu · çıkarım: ${esc(d.extract_status)}${d.extract_error ? ' — ' + esc(d.extract_error) : ''}</div>
      ${d.summary ? `<div class="sub" style="margin-top:4px">${esc(d.summary)}</div>` : ''}</div>
    <div class="chips"><button class="btn sm" data-ex="${d.id}">${d.extract_status === 'tamam' ? 'Yeniden çıkar' : 'Olgu çıkar'}</button>
      <button class="btn sm ${d.reviewed ? '' : 'pri'}" data-rv="${d.id}" data-state="${d.reviewed ? 0 : 1}">${d.reviewed ? 'İncelemeyi geri al' : 'İnceledim'}</button>
      <button class="btn sm ghost" data-del="${d.id}">Sil</button></div></div>`).join('') || '<div class="empty">Henüz belge yok.</div>'}`;
  const base = `/api/matters/${mid}/bildirim`;
  el.querySelector('#up').onchange = async (e) => {
    for (const f of e.target.files) {
      try { const r = await uploadRaw(`${base}/docs?name=${encodeURIComponent(f.name)}`, f); toast(`${f.name}: ${r.pages} sayfa okundu`); } catch (er) { toast(er.message); }
    }
    viewFiling(mid, 'belgeler');
  };
  el.querySelector('#att').onclick = (e) => busy(e.target, 'Ekleniyor…', async () => { const r = await post(`${base}/docs/attachments`); toast(`${r.length} ek eklendi`); viewFiling(mid, 'belgeler'); });
  el.querySelector('#exAll').onclick = (e) => busy(e.target, 'Çıkarılıyor…', async () => {
    for (const d of o.documents.filter((x) => x.extract_status !== 'tamam')) { e.target.textContent = `${d.filename}…`; await post(`${base}/docs/${d.id}/extract`); }
    viewFiling(mid, 'olgular');
  });
  el.querySelectorAll('[data-ex]').forEach((b) => b.onclick = () => busy(b, 'Çıkarılıyor…', async () => { const r = await post(`${base}/docs/${b.dataset.ex}/extract`); toast(`${r.facts} olgu çıkarıldı`); viewFiling(mid, 'belgeler'); }));
  el.querySelectorAll('[data-rv]').forEach((b) => b.onclick = async () => { await post(`${base}/docs/${b.dataset.rv}/review`, { reviewed: b.dataset.state === '1' }); viewFiling(mid, 'belgeler'); });
  el.querySelectorAll('[data-del]').forEach((b) => b.onclick = async () => { try { await post(`${base}/docs/${b.dataset.del}/delete`); viewFiling(mid, 'belgeler'); } catch (er) { toast(er.message); } });
}

async function fFacts(el, mid, o) {
  const facts = await api(`/api/matters/${mid}/bildirim/facts`);
  const groups = {};
  facts.forEach((f) => { (groups[f.subject_name || f.subject] = groups[f.subject_name || f.subject] || []).push(f); });
  el.innerHTML = `
  ${o.conflicts.filter((c) => c.state === 'open').map((c) => `<div class="qitem" style="border-color:#F3B49B;margin-bottom:10px"><div class="chips"><span class="tag t-urg">Çelişki</span><b>${esc(c.label)}</b></div>
    <div class="chips">${c.facts.map((f) => `<label class="chips"><input type="radio" name="c-${c.id}" value="${esc(f.id)}"> ${esc(f.id)} = <b>${f.value}</b> <span class="sub">(${esc(f.source)})</span></label>`).join('')}</div>
    <div class="chips"><input placeholder="Gerekçe (ör. güncel imzalı sözleşme)" data-reason="${c.id}" style="flex:1;height:32px;border:1px solid #D5DAE5;border-radius:8px;padding:0 8px"><button class="btn sm pri" data-resolve="${c.id}">Bu değeri esas al</button></div></div>`).join('')}
  <details style="margin-bottom:14px"><summary class="btn sm" style="display:inline-flex">+ Müvekkil / avukat beyanı ekle</summary>
    <form id="stf" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:10px">
      <label class="field">Şirket (ya da “İşlem”)<input name="subject_name" required></label>
      <label class="field">Alan<select name="field">${Object.entries(o.fields).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></label>
      <label class="field">Değer<input name="value" required></label>
      <label class="field">Yıl<input name="year" type="number"></label>
      <label class="field">Coğrafya<select name="geography"><option value="">—</option><option value="TR">Türkiye</option><option value="world">Dünya</option></select></label>
      <label class="field">Kaynak / not<input name="note" placeholder="ör. CFO e-postası 3.12.2026"></label>
      <label class="chips sub"><input type="checkbox" name="estimate"> Tahmin</label>
      <button class="btn pri sm" type="submit">Ekle</button></form></details>
  ${Object.entries(groups).map(([name, fs]) => `<h3 style="margin:16px 0 6px;font-size:14px">${esc(name)}</h3>
    <div class="scroll"><table class="grid" style="min-width:860px"><thead><tr><th>Kimlik</th><th>Alan</th><th>Değer</th><th>Statü</th><th>Kaynak</th><th></th></tr></thead><tbody>
    ${fs.map((f) => `<tr style="${f.superseded_by ? 'opacity:.5' : ''}"><td class="sub">${esc(f.id)}</td><td>${esc(f.label)}${f.year ? ` <span class="sub">${f.year}</span>` : ''}${f.geography ? ` <span class="sub">${f.geography === 'TR' ? 'Türkiye' : 'dünya'}</span>` : ''}</td>
      <td><b>${fmtN(f.value)}</b>${f.unit ? ' ' + esc(f.unit) : ''}${f.quote_verified === false ? ' <span class="tag t-urg">alıntı belgede yok</span>' : ''}${f.amount_verified === false ? ' <span class="tag t-urg">tutar alıntıyla uyuşmuyor</span>' : ''}${f.superseded_by ? ` <span class="tag">yerine ${esc(f.superseded_by)}</span>` : ''}</td>
      <td><span class="tag ${ST_TAG[f.status] || ''}">${esc(f.status_label)}</span></td>
      <td class="sub" style="max-width:360px">${f.status === 'open' ? 'müvekkilden istenecek' : `${esc(f.source_name)}${f.page ? `, s.${f.page}` : ''} — “${esc((f.quote || '').slice(0, 160))}”`}</td>
      <td style="white-space:nowrap">${f.status === 'open' ? '' : `<button class="btn sm ghost" data-edit="${esc(f.id)}">Düzelt</button><button class="btn sm ghost" data-rej="${esc(f.id)}">Sil</button>`}</td></tr>`).join('')}</tbody></table></div>`).join('') || '<div class="empty">Henüz olgu yok. Belgeler sekmesinden olgu çıkarın.</div>'}`;
  const base = `/api/matters/${mid}/bildirim`;
  el.querySelectorAll('[data-resolve]').forEach((b) => b.onclick = async () => {
    const id = b.dataset.resolve; const sel = el.querySelector(`input[name="c-${id}"]:checked`);
    if (!sel) return toast('Önce bir değer seçin');
    await post(`${base}/conflicts/${id}`, { fact_id: sel.value, reason: el.querySelector(`[data-reason="${id}"]`).value }); viewFiling(mid, 'olgular');
  });
  el.querySelector('#stf').onsubmit = async (e) => {
    e.preventDefault(); const f = Object.fromEntries(new FormData(e.target)); f.estimate = !!f.estimate;
    try { await post(`${base}/statements`, f); viewFiling(mid, 'olgular'); } catch (er) { toast(er.message); }
  };
  el.querySelectorAll('[data-edit]').forEach((b) => b.onclick = async () => {
    const v = prompt('Yeni değer (tutarlar TL, ör. 1300000000):'); if (v == null) return;
    try { await post(`${base}/facts/${encodeURIComponent(b.dataset.edit)}`, { value: v }); viewFiling(mid, 'olgular'); } catch (er) { toast(er.message); }
  });
  el.querySelectorAll('[data-rej]').forEach((b) => b.onclick = async () => { await post(`${base}/facts/${encodeURIComponent(b.dataset.rej)}`, { reject: true }); viewFiling(mid, 'olgular'); });
}

async function fStructure(el, mid, o) {
  const facts = await api(`/api/matters/${mid}/bildirim/facts`);
  const fx = Object.fromEntries(facts.map((f) => [f.id, f]));
  const val = (id) => fx[id] ? (fx[id].status === 'open' ? '<span class="tag t-urg">açık</span>' : `${fmtN(fx[id].value)} TL <span class="tag ${ST_TAG[fx[id].status]}">${esc(fx[id].status_label)}</span>`) : esc(id);
  const vars = o.evaluation.group_variants || {};
  el.innerHTML = `
  <p class="sub" style="line-height:1.5;margin:0 0 12px">Ekonomik bütünlükler ve kontrol senaryoları olgulardan önerilir. Ciro hesabında grup içi satış eliminasyonu ve ortak yönetim gibi alternatifler ayrı ayrı gösterilir; pay yüzdesi ciro çarpanı değildir.
    ${o.structure_locked ? '<b>Yapı avukat tarafından kilitlendi.</b> <button class="btn sm" id="unlock">Olgulardan yeniden öner</button>' : ''}</p>
  <div class="cols"><section class="c3"><h2 style="margin:0 0 8px;font-size:16px">Ekonomik bütünlükler</h2>
    ${o.economic_units.map((u) => `<div class="qitem" style="margin-bottom:10px"><div class="ttl">${esc((o.parties.find((p) => p.id === u.party_id) || {}).name || u.party_id)} <span class="sub">${esc((o.parties.find((p) => p.id === u.party_id) || {}).role_label || '')}</span></div>
      ${u.components.map((c) => `<div class="sub">Türkiye: ${val(c.tr_fact)} · Dünya: ${val(c.world_fact)}<br>${esc(c.rationale)}</div>`).join('')}
      ${(u.elimination_options || []).map((e) => `<div class="sub">Eliminasyon ${esc(e.id)}: ${esc(e.rationale)}</div>`).join('')}
      ${(vars[u.id] || []).length > 1 ? `<div class="sub" style="margin-top:4px">${vars[u.id].length} ciro alternatifi: ${vars[u.id].map((v) => `${esc(v.id.split('|').slice(1).join(' / '))} → TR ${v.tr != null ? fmtN(v.tr) : '?'}`).join(' · ')}</div>` : ''}</div>`).join('') || '<div class="empty">Devralan ve devralınan roller belirlenince oluşur (Genel bakış → Taraflar).</div>'}
  </section><section class="c2"><h2 style="margin:0 0 8px;font-size:16px">Kontrol senaryoları</h2>
    ${o.control_scenarios.map((s) => `<div class="qitem" style="margin-bottom:10px"><div class="chips"><b>${esc(s.id)}</b><span class="tag">${s.kind === 'joint' ? 'ortak kontrol' : 'tek kontrol'}</span></div>
      <div class="sub">${esc(s.conditions.join(' '))}</div><div class="sub">Dayanak olgular: ${s.right_fact_ids.map((i) => fx[i] ? (fx[i].status === 'open' ? `<span class="tag t-urg">${esc(i)} açık</span>` : esc(i)) : esc(i)).join(', ')}</div></div>`).join('') || '<div class="empty">Senaryo yok.</div>'}
  </section></div>`;
  const u = el.querySelector('#unlock'); if (u) u.onclick = async () => { await post(`/api/matters/${mid}/bildirim/structure/unlock`); viewFiling(mid, 'yapi'); };
}

async function fForm(el, mid) {
  const fv = await api(`/api/matters/${mid}/bildirim/form`);
  const base = `/api/matters/${mid}/bildirim`;
  const tplSel = `<select id="tpl" style="height:34px;border:1px solid #D5DAE5;border-radius:8px;max-width:420px">${fv.templates.map((t) => `<option value="${t.id}" ${fv.template && fv.template.id === t.id ? 'selected' : ''}>${esc(t.name)} · ${t.questions} alan${t.verified ? '' : ' (teyitsiz)'}</option>`).join('')}</select>`;
  if (!fv.template) { el.innerHTML = `<div class="empty">${esc(fv.error)}</div>${tplImport()}`; bindTplImport(el, mid); return; }
  const c = fv.counts;
  el.innerHTML = `
  <div class="chips" style="margin-bottom:10px">${tplSel}
    <select id="fscope" style="height:34px;border:1px solid #D5DAE5;border-radius:8px">${Object.entries(fv.form_scopes).map(([k, v]) => `<option value="${k}" ${fv.form_scope === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>
    <button class="btn pri" id="draft">Gemini ile boş soruları doldur</button>
    <span class="sub">${c.draft || 0} taslak · ${c.conditional || 0} koşullu · ${c.open || 0} eksik${c.exempt ? ` · ${c.exempt} kapsam dışı` : ''}${c.na ? ` · ${c.na} uygulanmaz` : ''}</span></div>
  <details style="margin-bottom:12px"><summary class="sub" style="cursor:pointer">Başka form şablonu içe aktar</summary>${tplImport()}</details>
  ${fv.questions.map((q) => { const a = q.answer; const [cls, lbl] = a ? ANS_TAG[a.status] : (q.exempt ? ['', 'kapsam dışı'] : ['t-urg', 'eksik']); return `
    <div class="tl" id="q-${esc(q.id)}" style="${q.exempt && !a ? 'opacity:.55' : ''}"><div class="d"><b style="font-size:14px;color:var(--ink)">${esc(q.id)}</b><br><span class="tag ${cls}">${lbl}</span></div>
    <div style="flex:1;min-width:0"><div class="sub" style="white-space:pre-wrap;line-height:1.45">${esc(q.text.slice(0, 600))}</div>
      <textarea data-ans="${esc(q.id)}" rows="${Math.min(10, Math.max(2, ((a && a.text) || '').split('\n').length + 1))}" style="width:100%;margin-top:8px;border:1px solid #D5DAE5;border-radius:9px;padding:8px 10px;font:inherit">${esc((a && a.text) || '')}</textarea>
      ${a && a.note ? `<div class="sub" style="color:#9A2F0E;margin-top:4px">${esc(a.note)}</div>` : ''}
      ${a && a.citations && a.citations.length ? `<div class="sub" style="margin-top:4px">Dayanak: ${esc(a.citations.join('; '))}</div>` : ''}
      <div class="chips" style="margin-top:6px"><button class="btn sm" data-save="${esc(q.id)}">Kaydet</button><button class="btn sm ghost" data-na="${esc(q.id)}">Uygulanmaz</button><button class="btn sm ghost" data-redo="${esc(q.id)}">Gemini ile yeniden yaz</button></div></div></div>`; }).join('')}`;
  bindTplImport(el, mid);
  el.querySelector('#tpl').onchange = async (e) => { await post(`${base}/meta`, { template_id: +e.target.value }); viewFiling(mid, 'form'); };
  el.querySelector('#fscope').onchange = async (e) => { await post(`${base}/meta`, { form_scope: e.target.value }); viewFiling(mid, 'form'); };
  el.querySelector('#draft').onclick = (e) => busy(e.target, 'Yazılıyor… (birkaç dakika sürebilir)', async () => { const r = await post(`${base}/form/draft`, {}); toast(`${r.drafted} soru yanıtlandı`); viewFiling(mid, 'form'); });
  el.querySelectorAll('[data-save]').forEach((b) => b.onclick = async () => { const id = b.dataset.save; await post(`${base}/form/answer`, { qid: id, text: el.querySelector(`[data-ans="${id}"]`).value }); toast(`${id} kaydedildi`); viewFiling(mid, 'form'); });
  el.querySelectorAll('[data-na]').forEach((b) => b.onclick = async () => { const why = prompt('Neden uygulanmaz?', 'İşlem bakımından söz konusu değildir.'); if (why == null) return; await post(`${base}/form/answer`, { qid: b.dataset.na, text: `Uygulanmaz. ${why}`, na: true }); viewFiling(mid, 'form'); });
  el.querySelectorAll('[data-redo]').forEach((b) => b.onclick = () => busy(b, 'Yazılıyor…', async () => { await post(`${base}/form/draft`, { qids: [b.dataset.redo], overwrite: true }); viewFiling(mid, 'form'); }));
}
function tplImport() {
  return `<div class="chips" style="margin-top:8px"><label class="btn sm" style="cursor:pointer">Resmî form (.docx) seç<input type="file" id="tplfile" accept=".docx" style="display:none"></label>
    <label class="chips sub"><input type="checkbox" id="tplver"> Kurum'un güncel resmî formu olduğunu teyit ettim</label></div>`;
}
function bindTplImport(el, mid) {
  const inp = el.querySelector('#tplfile'); if (!inp) return;
  inp.onchange = async () => {
    const f = inp.files[0]; if (!f) return;
    try {
      const r = await uploadRaw(`/api/bildirim/templates?name=${encodeURIComponent(f.name)}&verified=${el.querySelector('#tplver').checked ? 1 : 0}`, f);
      await post(`/api/matters/${mid}/bildirim/meta`, { template_id: r.id });
      toast(`${r.questions} alan okundu`); viewFiling(mid, 'form');
    } catch (er) { toast(er.message); }
  };
}

async function fCheck(el, mid, o) {
  const render = (res, title) => `<div class="chips" style="margin:6px 0 12px"><b>${title}</b>
      <span class="tag t-urg">${res.summary.hata} hata</span><span class="tag t-soon">${res.summary['uyarı']} uyarı</span><span class="tag">${res.summary.bilgi} bilgi</span>
      ${res.filled_questions != null ? `<span class="sub">${res.filled_questions} soru dolu okundu</span>` : ''}<span class="sub">${trDate(res.checked_at, true)}</span></div>
    ${res.findings.filter((x) => x.code !== 'BOS').map((x) => `<div class="row" style="align-items:flex-start;padding:9px 0"><span class="tag ${SEV_TAG[x.severity]}" style="width:64px;text-align:center">${esc(x.severity)}</span>
      <span class="sub" style="width:70px">${x.qid ? `<a href="#/bildirim/${mid}/form">${esc(x.qid)}</a>` : esc(x.code)}</span><span style="flex:1;line-height:1.45">${esc(x.message)}</span></div>`).join('')}
    ${(() => { const empty = res.findings.filter((x) => x.code === 'BOS'); if (!empty.length) return ''; const by = {};
      empty.forEach((x) => { (by[x.qid.split('.')[0]] = by[x.qid.split('.')[0]] || []).push(x); });
      return `<details style="margin-top:10px"><summary style="cursor:pointer"><span class="tag t-urg">hata</span> ${empty.length} soru yanıtsız — bölümlere göre</summary>
        ${Object.entries(by).map(([sec, xs]) => `<div class="row" style="align-items:flex-start"><span class="sub" style="width:80px">Bölüm ${esc(sec)}</span><span style="flex:1;line-height:1.6">${xs.map((x) => `<a href="#/bildirim/${mid}/form" title="${esc(x.message)}">${esc(x.qid)}</a>`).join(', ')}</span></div>`).join('')}</details>`; })()}`;
  el.innerHTML = `
  <div class="chips" style="margin-bottom:8px"><button class="btn pri" id="chk">Formu kontrol et</button><button class="btn" id="chkllm">Gemini tutarlılık denetimiyle kontrol et</button>
    <label class="btn" style="cursor:pointer">Başkasının doldurduğu formu kontrol et (.docx)<input type="file" id="ext" accept=".docx" style="display:none"></label>
    <label class="chips sub"><input type="checkbox" id="extllm"> Gemini ile de denetle</label></div>
  <p class="sub" style="margin:0 0 10px;line-height:1.5">Kural tabanlı kontrol: boş/koşullu yanıtlar, kaynakta bulunmayan rakamlar, belgede bulunamayan alıntılar, çelişkiler, ciro yılı, dünya &lt; Türkiye cirosu, pay oranları, incelenmemiş belgeler ve çekirdek doğrulaması. Hukuki değerlendirme avukattadır.</p>
  <div id="res">${o.check ? render(o.check, 'Son kontrol') : '<div class="empty">Henüz kontrol yapılmadı.</div>'}</div>`;
  const base = `/api/matters/${mid}/bildirim`;
  const res = el.querySelector('#res');
  el.querySelector('#chk').onclick = (e) => busy(e.target, 'Kontrol ediliyor…', async () => { res.innerHTML = render(await post(`${base}/check`, {}), 'Kontrol sonucu'); });
  el.querySelector('#chkllm').onclick = (e) => busy(e.target, 'Gemini denetliyor…', async () => { res.innerHTML = render(await post(`${base}/check`, { use_llm: true }), 'Kontrol sonucu (Gemini dahil)'); });
  el.querySelector('#ext').onchange = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    res.innerHTML = '<div class="empty">Form okunuyor…</div>';
    try { res.innerHTML = render(await uploadRaw(`${base}/check/external?llm=${el.querySelector('#extllm').checked ? 1 : 0}`, f), `${esc(f.name)} kontrolü`); } catch (er) { res.innerHTML = `<div class="empty">${esc(er.message)}</div>`; }
  };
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
const SOURCES = [['outlook', 'Bu bilgisayardaki Outlook (API izni gerekmez)'], ['microsoft365', 'Microsoft 365 (Graph API, Entra uygulama kaydı)'], ['yok', 'Yalnızca izlenen klasör']];
function mailCard(st) {
  const m = st.mail;
  const syncRow = `<div class="chips sub">Son eşitleme: ${st.last_sync ? trDate(st.last_sync, true) : 'henüz yok'} <button class="btn sm" id="sync">Şimdi eşitle</button></div>`;
  let body = '';
  if (m.source === 'microsoft365') {
    const s = st.microsoft;
    body = `<div class="chips"><div style="flex:1" class="sub">Outlook postası ve takvimi Microsoft Graph API ile okunur. Büronun Entra ID'de uygulama kaydı açması gerekir.</div>
      ${s.connected ? `<span class="tag t-ok">Bağlı${s.account ? ' · ' + esc(s.account) : ''}</span><button class="btn sm ghost" data-out="microsoft">Çıkış</button>`
        : s.configured ? '<button class="btn pri" data-login="microsoft">Microsoft ile giriş yap</button>' : '<span class="tag t-soon">Ayarlar eksik ↓</span>'}</div>
      ${s.connected ? syncRow : ''}`;
  } else if (m.source === 'outlook') {
    body = `<div class="chips"><div class="sub" style="flex:1;line-height:1.5">Bu bilgisayarda açık olan <b>klasik Outlook</b> programından okunur; yönetici izni ya da ayrı giriş gerekmez.
        Uygulama açıkken yeni iletiler her ${esc(String(st.sync_interval || 5))} dakikada bir arka planda çekilir, onaylanan süreler Outlook takvimine yazılır. <i>Yeni Outlook</i> bu bağlantıyı desteklemez.</div>
      ${m.connected ? `<span class="tag t-ok">Bağlı${m.account ? ' · ' + esc(m.account) : ''}</span>` : m.error ? '<span class="tag t-urg">Bağlanamadı</span>' : '<span class="tag t-soon">Denenmedi</span>'}
      <button class="btn ${m.connected ? 'sm' : 'pri'}" id="olcheck">Bağlantıyı dene</button></div>
      ${m.error ? `<div class="tag t-urg" style="white-space:normal;line-height:1.45">${esc(m.error)}</div>` : ''}
      <div class="chips sub">Okunan posta kutusu: <b style="color:var(--ink)">${esc(m.outlook_store || 'Outlook\'taki varsayılan')}</b><button class="btn sm" id="olstore">Posta kutusunu seç</button></div>
      ${syncRow}`;
  } else {
    body = `<div class="sub">Outlook'a doğrudan bağlanılmıyor; yalnızca aşağıdaki izlenen klasöre bırakılan iletiler alınır. Onaylanan süreler takvime yazılmaz.</div>${m.watch_folder ? syncRow : ''}`;
  }
  const w = m.watch_last || {};
  return `<section class="card" style="display:flex;flex-direction:column;gap:12px">
    <div class="chips"><div style="flex:1"><div style="font-size:15.5px;font-weight:700">1 · E-posta</div><div class="sub">${esc(m.label)}</div></div>
      <label class="sub chips">Kaynak <select id="msrc" style="height:36px;border:1px solid #D5DAE5;border-radius:10px;padding:0 8px">${SOURCES.map(([v, l]) => `<option value="${v}" ${m.source === v ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></label></div>
    ${body}
    <form id="watchf" style="border-top:1px solid var(--line);padding-top:12px;display:flex;flex-direction:column;gap:8px">
      <div style="font-weight:600">İzlenen klasör <span class="sub" style="font-weight:400">· isteğe bağlı</span></div>
      <div class="sub" style="line-height:1.5">Başka bir aracın (ör. büronun kendi indirme scripti) .eml ya da .msg olarak e-posta bıraktığı klasör. Yeni dosyalar her eşitlemede alınır ve dosyalara dağıtılır; daha önce alınan dosya yeniden okunmaz.</div>
      <div class="chips"><input name="watch" value="${esc(m.watch_folder || '')}" placeholder="Örn. C:\\Users\\Ad\\Documents\\gelen-postalar" style="flex:1;min-width:280px;height:40px;border:1px solid #D5DAE5;border-radius:10px;padding:0 12px">
        ${pickBtn('#watchf [name=watch]', 'İzlenecek klasörü seçin', true)}<button class="btn" type="submit">Kaydet</button>${m.watch_folder ? '<button class="btn ghost" type="button" id="watchoff">Kapat</button>' : ''}
        ${m.watch_folder ? (m.watch_ok ? '<span class="tag t-ok">Klasör bulundu</span>' : '<span class="tag t-urg">Klasör bulunamadı</span>') : ''}</div>
      ${w.at ? `<div class="sub">Son tarama ${trDate(w.at, true)}${w.hata_mesaji ? ` · <span style="color:var(--urg)">${esc(w.hata_mesaji)}</span>` : ` · okunan ${w.okunan} · yeni ${w.yeni}${w.bekleyen ? ` · yazılmakta olan ${w.bekleyen}` : ''}${w.hata ? ` · okunamayan ${w.hata}` : ''}`}</div>` : ''}
    </form></section>`;
}
function bindMailCard(st) {
  document.getElementById('msrc').onchange = async (e) => {
    try { await post('/api/settings', { app: { mail_source: e.target.value } }); toast('E-posta kaynağı değişti'); } catch (er) { toast(er.message); }
    state.status = null; await viewConnections(); renderShell('baglanti');
  };
  document.getElementById('watchf').onsubmit = async (e) => {
    e.preventDefault();
    try { await post('/api/settings', { app: { watch_folder: new FormData(e.target).get('watch') } }); toast('Kaydedildi'); } catch (er) { toast(er.message); }
    viewConnections(); renderShell('baglanti');
  };
  const wo = document.getElementById('watchoff');
  if (wo) wo.onclick = async () => { await post('/api/settings', { app: { watch_folder: '' } }); viewConnections(); renderShell('baglanti'); };
  const ss = document.getElementById('olstore');
  if (ss) ss.onclick = async () => {
    ss.disabled = true; ss.textContent = 'Outlook okunuyor…';
    try {
      const r = await api('/api/outlook/stores');
      ss.outerHTML = `<select id="olstoresel" style="${INP}"><option value="">Varsayılan posta kutusu</option>${r.stores.map((x) => `<option ${x === st.mail.outlook_store ? 'selected' : ''}>${esc(x)}</option>`).join('')}</select>`;
      document.getElementById('olstoresel').onchange = async (e) => { await post('/api/settings', { app: { outlook_store: e.target.value } }); toast('Posta kutusu kaydedildi'); viewConnections(); };
    } catch (e) { toast(e.message); ss.disabled = false; ss.textContent = 'Posta kutusunu seç'; }
  };
  const oc = document.getElementById('olcheck');
  if (oc) oc.onclick = async () => {
    oc.disabled = true; oc.textContent = 'Outlook deneniyor…';
    try { const r = await post('/api/outlook/check'); toast(r.connected ? `Outlook bağlı · Gelen Kutusu'nda ${r.inbox_count} ileti` : r.error); } catch (er) { toast(er.message); }
    viewConnections(); renderShell('baglanti');
  };
}
const INP = 'height:38px;border:1px solid #D5DAE5;border-radius:10px;padding:0 10px';
const PROVIDERS = [['yerel', 'Yerel model (Ollama) — veri ofisten çıkmaz'], ['claude', 'Anthropic Claude (ZDR / EFS)'], ['vertex', 'Google Vertex AI (Gemini)'], ['openai', 'OpenAI uyumlu uç (Bedrock, Azure, OpenAI…)'], ['kapali', 'Kapalı']];
function aiShort(a) {
  const n = { yerel: 'yerel', claude: 'Claude', vertex: 'Vertex', openai: 'bulut', kapali: '—' };
  if (!a.connected) return 'bağlı değil';
  return a.bulk.provider === a.interactive.provider ? n[a.bulk.provider] : `${n[a.bulk.provider]} + ${n[a.interactive.provider]}`;
}
function aiCard(st, d) {
  const cfg = state.settings?.ai || {};
  const tier = (key, title, sub) => { const t = d[key]; return `<div style="flex:1;min-width:260px;border:1px solid var(--line);border-radius:12px;padding:12px;display:flex;flex-direction:column;gap:8px">
      <div style="font-weight:600">${title}</div><div class="sub" style="line-height:1.45">${sub}</div>
      <select data-tier="${key === 'bulk' ? 'bulk_provider' : 'interactive_provider'}" style="${INP}">${PROVIDERS.map(([v, l]) => `<option value="${v}" ${t.provider === v ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>
      ${t.ready ? `<span class="tag ${t.local ? 't-ok' : 't-acc'}" style="align-self:flex-start">${t.local ? 'Hazır · veri ofiste kalır' : 'Hazır · bulut' + (d.mask_cloud ? ', maskeli' : '')} · ${esc(t.label)}</span>`
        : t.provider === 'kapali' ? '<span class="tag" style="align-self:flex-start">Kapalı</span>' : `<span class="tag t-soon" style="align-self:flex-start;white-space:normal">Hazır değil: ${esc(t.reason)}</span>`}
    </div>`; };
  const sec = (name) => d.secrets[name] ? '<span class="tag t-ok">anahtar kayıtlı</span>' : '<span class="sub">anahtar yok</span>';
  const logRows = d.log.map((l) => `<tr><td class="sub" style="white-space:nowrap">${trDate(l.at, true)}</td><td>${esc(l.task || '—')}</td><td class="sub">${esc(l.matter_code || '—')}</td>
      <td class="sub">${esc(l.provider)}</td><td>${l.local ? '<span class="tag t-ok">ofiste</span>' : '<span class="tag t-acc">bulut</span>'}</td><td class="sub">${l.chars_in.toLocaleString('tr-TR')} kr${l.masked ? ` · ${l.masked} maskeli` : ''}</td><td>${l.ok ? '' : `<span class="tag t-urg" title="${esc(l.error)}">hata</span>`}</td></tr>`).join('');
  return `<section class="card" style="display:flex;flex-direction:column;gap:14px">
    <div><div style="font-size:15.5px;font-weight:700">Yapay zekâ ve gizlilik</div>
      <div class="sub" style="line-height:1.5">İki iş grubu ayrı sağlayıcıya gönderilebilir. Önerilen: arka plandaki toplu işler <b>yerel modelde</b> (müvekkil verisinin büyük kısmı hiç dışarı çıkmaz), avukatın başlattığı işler sıfır veri saklama (ZDR) güvenceli bir bulut modelinde. Bir dosya için yapay zekâ, dosya sayfasından tamamen kapatılabilir.</div></div>
    <div class="chips" style="align-items:stretch">
      ${tier('bulk', 'Arka plandaki toplu işler', 'E-postayı dosyaya bağlama, özet, süre tespiti, arşiv içe aktarma — kendiliğinden çalışır.')}
      ${tier('interactive', 'Avukatın başlattığı işler', 'Dosyaya soru, yanıt taslağı, belgeden olgu çıkarma, bildirim formu — yalnızca düğmeye basınca.')}
    </div>
    <details ${d.bulk.provider === 'yerel' || d.interactive.provider === 'yerel' ? 'open' : ''}><summary style="cursor:pointer;font-weight:600">Yerel model (Ollama)</summary>
      <form id="ailoc" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:10px">
        <label class="field">Sunucu adresi<input name="local_url" value="${esc(cfg.local_url || '')}" placeholder="http://macmini.local:11434"></label>
        <label class="field">Bağlam uzunluğu (token)<input name="local_context" type="number" value="${esc(String(cfg.local_context || 32768))}"></label>
        <label class="field">Toplu işler modeli<input name="local_fast_model" value="${esc(cfg.local_fast_model || '')}" placeholder="gemma4:12b"></label>
        <label class="field">Avukatın işleri modeli<input name="local_strong_model" value="${esc(cfg.local_strong_model || '')}" placeholder="gemma4:31b"></label>
        <div class="chips" style="grid-column:1/-1"><button class="btn" type="submit">Kaydet</button><button class="btn" type="button" data-aitest="yerel">Bağlantıyı test et</button>
          <span class="sub">Erişim anahtarı (sunucu korunuyorsa):</span>${sec('local_api_key')}<button class="btn sm ghost" type="button" data-secret="local_api_key">Anahtar gir</button></div>
      </form></details>
    <details ${d.bulk.provider === 'claude' || d.interactive.provider === 'claude' ? 'open' : ''}><summary style="cursor:pointer;font-weight:600">Anthropic Claude (sıfır veri saklama / Enterprise Frontier Safeguards)</summary>
      <form id="aicl" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:10px">
        <label class="field">Platform<select name="claude_platform" style="${INP}">${[['google', 'Google Cloud (Google ile giriş)'], ['anthropic', 'Claude API (api.anthropic.com)'], ['bedrock', 'Amazon Bedrock']].map(([v, l]) => `<option value="${v}" ${(cfg.claude_platform || 'google') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="field">Bölge<input name="claude_region" value="${esc(cfg.claude_region || '')}" placeholder="global · europe-west1 · eu-central-1"></label>
        <label class="field">Toplu işler modeli<input name="claude_fast_model" value="${esc(cfg.claude_fast_model || '')}" placeholder="claude-haiku-5-5"></label>
        <label class="field">Avukatın işleri modeli<input name="claude_strong_model" value="${esc(cfg.claude_strong_model || '')}" placeholder="claude-opus-5-5 · claude-fable-5-2"></label>
        <label class="field" style="grid-column:1/-1">Kullanıcı profili kimliği (yalnızca yazılım sağlayıcısının hesabı kullanılıyorsa)<input name="claude_user_profile_id" value="${esc(cfg.claude_user_profile_id || '')}" placeholder="uprof_…"></label>
        <div class="chips" style="grid-column:1/-1"><button class="btn" type="submit">Kaydet</button><button class="btn" type="button" data-aitest="claude">Bağlantıyı test et</button>
          <span class="sub">API anahtarı (Claude API ya da Bedrock):</span>${sec('claude_api_key')}<button class="btn sm ghost" type="button" data-secret="claude_api_key">Anahtar gir</button></div>
        <div class="sub" style="grid-column:1/-1;line-height:1.45">Google Cloud'da proje, Vertex AI kartındaki projedir; giriş Google hesabıyla yapılır. Sıfır veri saklama ve EFS hesap düzeyinde açılır (Google Cloud ve Bedrock'ta bulut sağlayıcı, Claude API'de Anthropic üzerinden). EFS'de kötüye kullanım izleme kayıtları büronun kendi bulut deposunda, büronun anahtarıyla şifreli tutulur.</div>
      </form></details>
    <details ${d.bulk.provider === 'openai' || d.interactive.provider === 'openai' ? 'open' : ''}><summary style="cursor:pointer;font-weight:600">OpenAI uyumlu uç (Amazon Bedrock, Azure OpenAI, OpenAI, LM Studio…)</summary>
      <form id="aioai" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:10px">
        <label class="field" style="grid-column:1/-1">Adres (…/v1)<input name="openai_url" value="${esc(cfg.openai_url || '')}" placeholder="https://bedrock-mantle.eu-central-1.api.aws/v1 · https://KAYNAK.openai.azure.com/openai/v1"></label>
        <label class="field">Toplu işler modeli<input name="openai_fast_model" value="${esc(cfg.openai_fast_model || '')}" placeholder="google.gemma-4-31b"></label>
        <label class="field">Avukatın işleri modeli<input name="openai_strong_model" value="${esc(cfg.openai_strong_model || '')}"></label>
        <div class="chips" style="grid-column:1/-1"><button class="btn" type="submit">Kaydet</button><button class="btn" type="button" data-aitest="openai">Bağlantıyı test et</button>
          <span class="sub">API anahtarı:</span>${sec('openai_api_key')}<button class="btn sm ghost" type="button" data-secret="openai_api_key">Anahtar gir</button></div>
        <div class="sub" style="grid-column:1/-1;line-height:1.45">Sıfır veri saklama sağlayıcı tarafında açılır: Bedrock'ta veri saklama modu <code>none</code>; Azure ve OpenAI'da ZDR / değiştirilmiş kötüye kullanım denetimi onayı.</div>
      </form></details>
    <details ${d.bulk.provider === 'vertex' || d.interactive.provider === 'vertex' ? 'open' : ''}><summary style="cursor:pointer;font-weight:600">Google Vertex AI (Gemini)</summary>
      <div class="chips" style="margin-top:10px"><span class="sub">Proje, modeller ve Google ile giriş aşağıdaki Vertex AI kartında. Giriş yerine Vertex AI API anahtarı da kullanılabilir:</span>${sec('vertex_api_key')}
        <button class="btn sm ghost" type="button" data-secret="vertex_api_key">Anahtar gir</button><button class="btn sm" type="button" data-aitest="vertex">Bağlantıyı test et</button></div>
      <div class="sub" style="line-height:1.45;margin-top:6px">Sıfır veri saklama için Google Cloud'da Vertex AI önbelleğini kapatın; faturalı hesapta kötüye kullanım kaydı tutulmaz.</div></details>
    <form id="aimask" style="border-top:1px solid var(--line);padding-top:12px;display:flex;flex-direction:column;gap:8px">
      <label class="chips"><input type="checkbox" name="mask_cloud" ${d.mask_cloud ? 'checked' : ''}> <b style="font-weight:600">Buluta giden metinde kişisel verileri maskele</b></label>
      <div class="sub" style="line-height:1.45">Kişi adları (yazışmalardaki gönderen adlarından), e-posta adresleri, telefon, T.C. kimlik no, IBAN ve vergi numarası yer tutucuyla değiştirilir ve yanıtta geri konur. Şirket adları ve rakamlar dosyanın özü olduğu için maskelenmez; aşağıya ekledikleriniz her zaman maskelenir. Yerel modele giden metin maskelenmez.</div>
      <label class="field">Her zaman maskelenecek ifadeler (virgülle; ör. proje kod adları, müvekkil adları)<input name="mask_terms" value="${esc((cfg.mask_terms || []).join(', '))}"></label>
      <div><button class="btn" type="submit">Kaydet</button></div></form>
    <div style="border-top:1px solid var(--line);padding-top:12px"><div class="chips"><b style="font-weight:600;flex:1">Gönderim kaydı</b><span class="sub">Her yapay zekâ çağrısı: ne zaman, hangi iş, hangi dosya, nereye, ne kadar metin</span></div>
      ${d.log.length ? `<div style="overflow:auto"><table style="width:100%;border-collapse:collapse;font-size:12.5px;margin-top:6px"><tbody>${logRows}</tbody></table></div>` : '<div class="sub">Henüz gönderim yok.</div>'}</div>
  </section>`;
}
function bindAi(st, d) {
  document.querySelectorAll('[data-tier]').forEach((sel) => sel.onchange = async () => {
    try { await post('/api/settings', { ai: { [sel.dataset.tier]: sel.value } }); toast('Kaydedildi'); } catch (e) { toast(e.message); }
    state.settings = null; viewConnections(); renderShell('baglanti');
  });
  const save = (id, conv = (f) => Object.fromEntries(f)) => { const f = document.getElementById(id); if (f) f.onsubmit = async (e) => {
    e.preventDefault(); try { await post('/api/settings', { ai: conv(new FormData(e.target)) }); toast('Kaydedildi'); } catch (er) { toast(er.message); }
    state.settings = null; viewConnections(); renderShell('baglanti'); }; };
  save('ailoc'); save('aioai'); save('aicl');
  save('aimask', (f) => ({ mask_cloud: !!f.get('mask_cloud'), mask_terms: f.get('mask_terms') }));
  document.querySelectorAll('[data-aitest]').forEach((b) => b.onclick = () => busy(b, 'Deneniyor…', async () => {
    try { const r = await post('/api/ai/test', { provider: b.dataset.aitest });
      toast(r.missing?.length ? `Sunucu çalışıyor ama model eksik. Sunucuda çalıştırın: ${r.hint}` : `Bağlantı çalışıyor${r.reply ? ' · yanıt: ' + r.reply : ''}`);
    } catch (e) { toast(e.message); } }));
  document.querySelectorAll('[data-secret]').forEach((b) => b.onclick = () => modal(`<h2 style="margin:0">API anahtarı</h2>
    <div class="sub">Anahtar ayar dosyasına yazılmaz; Windows'un şifreli deposunda (DPAPI) saklanır. Silmek için boş bırakıp kaydedin.</div>
    <input id="secv" type="password" autocomplete="off" style="${INP}" placeholder="Anahtarı yapıştırın">
    <div class="chips" style="justify-content:flex-end"><button class="btn" data-close>Vazgeç</button><button class="btn pri" id="secs">Kaydet</button></div>`, (box) => {
    box.querySelector('#secs').onclick = async () => { try { await post('/api/ai/secret', { name: b.dataset.secret, value: box.querySelector('#secv').value }); closeModal(); toast('Kaydedildi'); viewConnections(); renderShell('baglanti'); } catch (e) { toast(e.message); } };
  }));
}
const pickBtn = (target, title, submit = false) => `<button class="btn" type="button" data-pick="${target}" data-title="${esc(title)}" ${submit ? 'data-submit="1"' : ''}>Gözat…</button>`;
function bindPickers(root = document) {
  root.querySelectorAll('[data-pick]').forEach((b) => b.onclick = async () => {
    const inp = root.querySelector(b.dataset.pick); const label = b.textContent;
    b.disabled = true; b.textContent = 'Pencere açıldı…';
    try {
      const r = await post('/api/pick-folder', { title: b.dataset.title, initial: inp.value });
      if (r.path) { inp.value = r.path; if (b.dataset.submit) inp.form.requestSubmit(); }
    } catch (e) { toast(e.message); }
    b.disabled = false; b.textContent = label;
  });
}
function profilesCard(pr, st) {
  const rows = pr.profiles.map((p) => `<tr>
      <td><b style="font-weight:600">${esc(p.name)}</b>${p.role === 'standart' ? '<div class="tag t-acc" style="margin-top:3px">ofis standartları</div>' : ''}</td>
      <td>${p.matter_id ? `<a href="#/dosya/${p.matter_id}">${esc(p.matter_code || '')} ${esc(p.matter_title || '')}</a>` : '<span class="sub">dosya yok</span>'}</td>
      <td class="sub">${p.folders.filter((f) => !p.broad_folders.includes(f)).map(esc).join(' · ')}${p.include_subfolders && p.folders.length > p.broad_folders.length ? ' <i>(+ alt klasörler)</i>' : ''}
        ${p.broad_folders.length ? (p.has_filter ? `<div>${esc(p.broad_folders.join(' · '))} <i>— filtreyle</i></div>` : `<div class="tag t-urg" style="white-space:normal">${esc(p.broad_folders.join(' · '))}: filtresiz genel klasör yok sayılır</div>`) : ''}</td>
      <td class="sub">${esc([...p.email_domains, ...p.emails].join(', ') || '—')}${p.keywords.length ? `<br>“${esc(p.keywords.join('”, “'))}”` : ''}${(p.email_domains.length || p.emails.length) && p.keywords.length ? `<br>${p.match_mode === 'all' ? 'ikisi birden' : 'biri yeterli'}` : ''}</td>
      <td class="sub" style="white-space:nowrap">${p.days_back} gün</td>
      <td style="white-space:nowrap"><label class="sub"><input type="checkbox" data-pen="${p.id}" ${p.enabled ? 'checked' : ''}> etkin</label></td>
      <td style="white-space:nowrap"><button class="btn sm ghost" data-ped="${p.id}">Düzenle</button><button class="btn sm ghost" data-pdel="${p.id}">Sil</button></td></tr>`).join('');
  return `<section class="card" style="display:flex;flex-direction:column;gap:12px">
    <div class="chips"><div style="flex:1"><div style="font-size:15.5px;font-weight:700">Müvekkil profilleri · Outlook klasörleri</div>
      <div class="sub">Her profil bir dosyaya bağlanır. Profilin Outlook klasörlerindeki (ve alt klasörlerindeki) iletiler doğrudan o dosyaya gider; Gelen Kutusu ve Gönderilmiş Öğeler'deki iletiler alan adı, e-posta ve anahtar kelime filtreleriyle eşleştirilir.${st.mail.source !== 'outlook' ? ' <b>Klasör okuma yalnızca masaüstü Outlook kaynağında çalışır.</b>' : ''}</div></div>
      <label class="btn sm" style="cursor:pointer">Outlook-Sync config.json içe aktar<input type="file" id="pimp" accept=".json" hidden></label>
      <button class="btn sm pri" id="padd">+ Profil ekle</button></div>
    ${pr.profiles.length ? `<div style="overflow:auto"><table class="tbl" style="width:100%;border-collapse:collapse;font-size:13px"><thead><tr class="sub" style="text-align:left"><th>Profil</th><th>Dosya</th><th>Outlook klasörleri</th><th>Filtre</th><th>Geçmiş</th><th></th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
      : '<div class="empty">Henüz profil yok. Büronun Outlook-Sync aracını kullandıysanız config.json dosyasını içe aktarın.</div>'}
  </section>`;
}
function profileModal(p, matters, folders) {
  const opts = matters.map((m) => `<option value="${m.id}" ${p.matter_id === m.id ? 'selected' : ''}>${esc(m.code)} · ${esc(m.title)}</option>`).join('');
  modal(`<h2 style="margin:0">${p.id ? 'Profili düzenle' : 'Yeni profil'}</h2>
    <form id="pf" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px">
      <label class="field">Profil adı<input name="name" value="${esc(p.name || '')}" required></label>
      <label class="field">Dosya<select name="matter_id"><option value="">— seçin —</option>${opts}</select></label>
      <label class="field" style="grid-column:1/-1">Outlook klasörleri (her satıra bir tane; ör. Inbox\\Michelin-SR)<textarea name="folders" rows="3" list="olf">${esc((p.folders || []).join('\n'))}</textarea></label>
      ${folders.length ? `<label class="field" style="grid-column:1/-1">Outlook'taki klasörlerden ekle<select id="olpick"><option value="">— klasör seçin —</option>${folders.map((f) => `<option>${esc(f)}</option>`).join('')}</select></label>` : ''}
      <label class="field">Müvekkil alan adları (virgülle)<input name="email_domains" value="${esc((p.email_domains || []).join(', '))}" placeholder="firma.com, firma.com.tr"></label>
      <label class="field">E-posta adresleri (virgülle)<input name="emails" value="${esc((p.emails || []).join(', '))}"></label>
      <label class="field">Anahtar kelimeler (virgülle)<input name="keywords" value="${esc((p.keywords || []).join(', '))}"></label>
      <label class="field">Eşleşme<select name="match_mode"><option value="all" ${p.match_mode !== 'any' ? 'selected' : ''}>Adres ve anahtar kelime birlikte</option><option value="any" ${p.match_mode === 'any' ? 'selected' : ''}>Biri yeterli</option></select></label>
      <label class="field">Geçmiş (gün)<input name="days_back" type="number" min="1" value="${p.days_back || 180}"></label>
      <label class="field">Rol<select name="role"><option value="dosya">Müvekkil / dosya</option><option value="standart" ${p.role === 'standart' ? 'selected' : ''}>Ofis talimatları ve emsal yazışmalar</option></select></label>
      <label class="chips sub"><input type="checkbox" name="include_subfolders" ${p.include_subfolders !== false ? 'checked' : ''}> Alt klasörler dahil</label>
      <label class="chips sub"><input type="checkbox" name="include_attachments" ${p.include_attachments !== false ? 'checked' : ''}> Ekleri al</label>
      <label class="chips sub"><input type="checkbox" name="enabled" ${p.enabled !== false ? 'checked' : ''}> Etkin</label>
      <div class="chips" style="grid-column:1/-1;justify-content:flex-end"><button class="btn" type="button" data-close>Vazgeç</button><button class="btn pri" type="submit">Kaydet</button></div>
    </form>`, (box) => {
    const pick = box.querySelector('#olpick');
    if (pick) pick.onchange = () => { const ta = box.querySelector('[name=folders]'); if (pick.value) ta.value = (ta.value.trim() ? ta.value.trim() + '\n' : '') + pick.value; pick.value = ''; };
    box.querySelector('#pf').onsubmit = async (e) => {
      e.preventDefault(); const f = new FormData(e.target);
      const body = { name: f.get('name'), matter_id: f.get('matter_id') ? +f.get('matter_id') : null, folders: f.get('folders'),
        email_domains: f.get('email_domains'), emails: f.get('emails'), keywords: f.get('keywords'), match_mode: f.get('match_mode'),
        days_back: +f.get('days_back'), role: f.get('role'), include_subfolders: !!f.get('include_subfolders'),
        include_attachments: !!f.get('include_attachments'), enabled: !!f.get('enabled'), export_name: p.export_name || f.get('name') };
      try { await post(p.id ? `/api/profiles/${p.id}` : '/api/profiles', body); closeModal(); toast('Profil kaydedildi'); viewConnections(); } catch (er) { toast(er.message); }
    };
  });
}
function bindProfiles(pr) {
  const byId = Object.fromEntries(pr.profiles.map((p) => [p.id, p]));
  const open = async (p) => {
    const [ms, fo] = await Promise.all([api('/api/matters?status=tum').catch(() => ({ matters: [] })), api('/api/outlook/folders').catch(() => ({ folders: [] }))]);
    profileModal(p, ms.matters || ms, fo.folders || []);
  };
  document.getElementById('padd').onclick = () => open({});
  document.querySelectorAll('[data-ped]').forEach((b) => b.onclick = () => open(byId[b.dataset.ped]));
  document.querySelectorAll('[data-pdel]').forEach((b) => b.onclick = async () => { if (!confirm(`“${byId[b.dataset.pdel].name}” profili silinsin mi? Dosya ve iletiler silinmez.`)) return; await post(`/api/profiles/${b.dataset.pdel}/delete`); viewConnections(); });
  document.querySelectorAll('[data-pen]').forEach((c) => c.onchange = async () => { try { await post(`/api/profiles/${c.dataset.pen}`, { enabled: c.checked }); } catch (er) { toast(er.message); c.checked = !c.checked; } });
  document.getElementById('pimp').onchange = async (e) => {
    const file = e.target.files[0]; if (!file) return;
    try {
      const r = await uploadRaw('/api/profiles/import', file);
      modal(`<h2 style="margin:0">Outlook-Sync profilleri içe aktarıldı</h2>
        <div>Eklenen: ${r.eklenen.length} · güncellenen: ${r.guncellenen.length}${r.atlanan.length ? ` · atlanan: ${esc(r.atlanan.join(', '))}` : ''}</div>
        ${r.yeni_dosyalar.length ? `<div>Açılan dosyalar (doğrulanmadı): ${esc(r.yeni_dosyalar.join(', '))}</div>` : ''}
        ${r.ayar_degisiklikleri ? `<div class="sub">Ayarlar: ${esc(Object.entries(r.ayar_degisiklikleri).map(([k, v]) => `${k} = ${v}`).join(' · '))}</div>` : ''}
        ${r.uyarilar.length ? `<ul>${r.uyarilar.map((u) => `<li>${esc(u)}</li>`).join('')}</ul>` : ''}
        <div class="sub">İletiler bir sonraki eşitlemede (ya da “Şimdi eşitle” ile) profil klasörlerinden okunur.</div>
        <div class="chips" style="justify-content:flex-end"><button class="btn pri" data-close>Tamam</button></div>`);
      viewConnections();
    } catch (er) { toast(er.message); }
  };
}
function exportCard(st) {
  const ex = st.export_last;
  return `<section class="card" style="display:flex;flex-direction:column;gap:10px">
    <div style="font-size:15.5px;font-weight:700">Markdown dışa aktarım · NotebookLM</div>
    <div class="sub" style="line-height:1.5">Her eşitlemeden sonra yeni iletisi olan dosyaların yazışmaları seçilen klasöre yazılır: <code>INDEX.md</code>, <code>ALL_THREADS.md</code>, <code>threads\</code>, <code>attachments\</code> — Outlook-Sync aracıyla aynı düzen. Google Drive klasörü seçilirse NotebookLM kaynakları kendiliğinden güncellenir. Klasördeki başka dosyalara dokunulmaz.</div>
    <form id="expf" class="chips"><input name="dir" value="${esc(st.export_dir || '')}" placeholder="Örn. G:\\Drive'ım\\Outlook-Sync" style="flex:1;min-width:280px;${INP}">
      <label class="chips sub"><input type="checkbox" name="all" ${st.export_all_matters ? 'checked' : ''}> Tüm dosyalar (yalnızca profilliler değil)</label>
      ${pickBtn('#expf [name=dir]', 'Markdown çıktısının yazılacağı klasörü seçin (ör. Google Drive)', true)}<button class="btn" type="submit">Kaydet</button>${st.export_dir && st.export_ok ? '<button class="btn" type="button" id="expall">Şimdi tümünü aktar</button>' : ''}</form>
    ${st.export_dir && !st.export_ok ? '<div class="tag t-urg" style="white-space:normal">Bu klasör bu bilgisayarda bulunamadı; Gözat… ile seçin.</div>' : ''}
    ${ex ? `<div class="sub">Son aktarım ${trDate(ex.at, true)} · ${ex.n} dosya${ex.errors?.length ? ` · <span style="color:var(--urg)">${esc(ex.errors.join('; '))}</span>` : ''}</div>` : ''}
  </section>`;
}
function rulesCard(sr) {
  return `<section class="card" style="display:flex;flex-direction:column;gap:10px">
    <div class="chips"><div style="flex:1"><div style="font-size:15.5px;font-weight:700">Büro yazışma kuralları</div>
      <div class="sub">Müvekkil yanıt taslakları bu kurallara göre yazılır (dosya sayfası → Yanıt taslağı). Antigravity / Gemini için hazırlanmış <code>AGENTS.md</code> dosyası doğrudan içe aktarılabilir.</div></div>
      ${sr.custom ? '<span class="tag t-ok">Büro kuralları yüklü</span>' : '<span class="tag t-soon">Varsayılan kurallar</span>'}</div>
    <div class="chips"><label class="btn sm" style="cursor:pointer">AGENTS.md içe aktar<input type="file" id="rimp" accept=".md,.txt" hidden></label>
      <button class="btn sm" id="redit">Görüntüle / düzenle</button>${sr.custom ? '<button class="btn sm ghost" id="rreset">Varsayılana dön</button>' : ''}</div>
  </section>`;
}
function bindExportRules(st, sr) {
  document.getElementById('expf').onsubmit = async (e) => { e.preventDefault(); const f = new FormData(e.target);
    try { await post('/api/settings', { app: { export_dir: f.get('dir').trim(), export_all_matters: !!f.get('all') } }); toast('Kaydedildi'); } catch (er) { toast(er.message); } viewConnections(); };
  const ea = document.getElementById('expall'); if (ea) ea.onclick = () => busy(ea, 'Aktarılıyor…', async () => { const r = await post('/api/export/all'); toast(`${r.exported.length} dosya aktarıldı${r.errors.length ? ' · ' + r.errors.join('; ') : ''}`); viewConnections(); });
  document.getElementById('rimp').onchange = async (e) => { const file = e.target.files[0]; if (!file) return; try { await uploadRaw('/api/style-rules', file); toast('Yazışma kuralları yüklendi'); } catch (er) { toast(er.message); } viewConnections(); };
  const rr = document.getElementById('rreset'); if (rr) rr.onclick = async () => { if (!confirm('Büro kuralları silinip varsayılana dönülsün mü?')) return; await post('/api/style-rules/reset'); viewConnections(); };
  document.getElementById('redit').onclick = () => modal(`<h2 style="margin:0">Büro yazışma kuralları</h2>
    <textarea id="rtxt" rows="22" style="width:100%;font:13px/1.5 ui-monospace,Consolas,monospace;border:1px solid #D5DAE5;border-radius:10px;padding:12px">${esc(sr.rules)}</textarea>
    <div class="chips" style="justify-content:flex-end"><button class="btn" data-close>Vazgeç</button><button class="btn pri" id="rsave">Kaydet</button></div>`, (box) => {
    box.querySelector('#rsave').onclick = async () => { await uploadRaw('/api/style-rules', new Blob([box.querySelector('#rtxt').value], { type: 'text/plain' })); closeModal(); toast('Kaydedildi'); viewConnections(); };
  });
}
async function viewConnections() {
  const [st, pr, sr, aiData, setv] = await Promise.all([api('/api/status'), api('/api/profiles'), api('/api/style-rules'), api('/api/ai?limit=12'), api('/api/settings')]);
  state.settings = setv.values;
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
  ${mailCard(st)}
  ${profilesCard(pr, st)}
  ${aiCard(st, aiData)}
  ${card(2, 'Google Cloud · Vertex AI (Gemini)', `Proje ${esc(st.google.project || '—')} · ${esc(st.google.location)} · ${st.google.mode === 'wif' ? 'Microsoft hesabıyla tek giriş (Workforce Identity Federation)' : 'Google hesabıyla OAuth'}`, st.google, 'google',
    `<div class="sub">Modeller: ${esc(st.google.models.join(' (toplu işler) · '))} (muhakeme)${st.google.enterprise_app ? ' · Gemini Enterprise uygulaması bağlı' : ''}</div>`)}
  <section class="card" style="display:flex;flex-direction:column;gap:12px">
    <div style="font-size:15.5px;font-weight:700">3 · Geçmiş e-posta arşivini içe aktar</div>
    <div class="sub" style="line-height:1.5">İndirilmiş arşivin bulunduğu klasörü yazın (.eml, .mbox, .msg, .pst; alt klasörler taranır). Yinelenen iletiler atlanır; aynı klasörü yeniden içe aktarmak güvenlidir.
      Gemini bağlıysa her yazışma zinciri bir kez değerlendirilir ve dosyalara dağıtılır; eski işler <b>arşiv</b> durumunda açılır.</div>
    <form id="arch" class="chips"><input name="path" placeholder="Örn. C:\\Users\\Ad\\Desktop\\eposta-arsivi" style="flex:1;min-width:280px;height:40px;border:1px solid #D5DAE5;border-radius:10px;padding:0 12px" value="${esc(ar?.path || '')}">
      ${pickBtn('#arch [name=path]', 'E-posta arşivinin bulunduğu klasörü seçin')}
      <label class="chips sub"><input type="checkbox" name="use_llm" ${st.ai.bulk.ready ? 'checked' : ''}> Yapay zekâ ile dosyalara dağıt</label>
      <button class="btn pri" type="submit" ${st.jobs?.archive?.running ? 'disabled' : ''}>İçe aktar</button></form>
    ${ar ? `<div><div class="chips sub" style="margin-bottom:6px"><b style="color:var(--ink)">${esc(ar.faz)}</b><span>okunan ${ar.okunan} · yeni ${ar.yeni} · zincir ${ar.islenen_zincir}/${ar.zincir} · bağlanan ${ar.bagli} · yeni dosya ${ar.yeni_dosya} · dosyasız ${ar.dosyasiz}</span></div>
      <div class="progress"><div style="width:${ar.faz === 'tamamlandı' ? 100 : pctDone}%"></div></div>
      ${ar.atlanan && Object.keys(ar.atlanan).length ? `<div class="sub" style="margin-top:6px">Atlanan: ${esc(Object.entries(ar.atlanan).map(([k, v]) => `${k}: ${v}`).join(', '))}</div>` : ''}
      ${ar.hata ? `<div class="tag t-urg" style="margin-top:6px">${esc(ar.hata)}</div>` : ''}</div>` : ''}
  </section>
  ${exportCard(st)}
  ${rulesCard(sr)}`;
  $main.insertAdjacentHTML('beforeend', '<section class="card" id="settings"></section>');
  renderSettings(document.getElementById('settings'), (st.mail.source === 'microsoft365' && !st.microsoft.configured) || !st.google.configured);
  bindMailCard(st);
  bindProfiles(pr);
  bindExportRules(st, sr);
  bindAi(st, aiData);
  bindPickers();
  document.querySelectorAll('[data-login]').forEach((b) => b.onclick = async () => {
    b.disabled = true; b.textContent = 'Tarayıcıda giriş bekleniyor…';
    try { await post(`/api/auth/${b.dataset.login}/login`); toast('Bağlandı'); } catch (e) { toast(e.message); }
    viewConnections(); renderShell('baglanti');
  });
  document.querySelectorAll('[data-out]').forEach((b) => b.onclick = async () => { await post(`/api/auth/${b.dataset.out}/logout`); viewConnections(); renderShell('baglanti'); });
  const s = document.getElementById('sync'); if (s) s.onclick = async () => { s.disabled = true; s.textContent = 'Eşitleniyor…'; try { const r = await post('/api/sync'); toast(`${r.yeni} yeni ileti işlendi${r.hatalar?.length ? ' · ' + r.hatalar.join(' · ') : ''}`); } catch (e) { toast(e.message); } viewConnections(); };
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
  ['E-posta kaynağı', [
    ['app', 'mail_source', 'Kaynak', '', SOURCES],
    ['app', 'outlook_store', 'Outlook posta kutusu (boşsa varsayılan; ör. ad@buro.av.tr)'],
    ['app', 'sync_folders', 'Okunacak klasörler (inbox, sentitems ya da “Gelen Kutusu/Müvekkiller”)'],
    ['app', 'watch_folder', 'İzlenen klasör (.eml/.msg; boşsa kapalı)'],
    ['app', 'export_dir', 'Markdown dışa aktarım klasörü (boşsa kapalı)'],
  ]],
  ['Microsoft 365 (yalnızca Graph API kaynağı için)', [
    ['microsoft', 'tenant_id', 'Kiracı kimliği (Tenant ID)', '00000000-0000-…'],
    ['microsoft', 'client_id', 'Uygulama (istemci) kimliği', '00000000-0000-…'],
  ]],
  ['Gemini (Google Cloud projesi — Vertex AI; Workspace Gemini aboneliği yetmez)', [
    ['google', 'project_id', 'Google Cloud proje kimliği (e-posta değil; ör. elig-dosya-masasi)', 'elig-dosya-masasi'],
    ['google', 'mode', 'Giriş yöntemi', '', [['oauth', 'Google hesabıyla (OAuth)'], ['wif', 'Microsoft hesabıyla tek giriş (WIF)']]],
    ['google', 'client_id', 'OAuth istemci kimliği (Desktop app; …apps.googleusercontent.com)', '123456789012-abc….apps.googleusercontent.com'],
    ['google', 'client_secret', 'OAuth istemci gizli anahtarı (GOCSPX-…; parolanız değil)', 'GOCSPX-…', null, 'password'],
    ['google', 'workforce_pool', 'Workforce havuzu (yalnızca WIF)'],
    ['google', 'workforce_provider', 'Workforce sağlayıcısı (yalnızca WIF)'],
    ['google', 'location', 'Konum', 'global'],
    ['google', 'fast_model', 'Hızlı model (toplu işler)'],
    ['google', 'strong_model', 'Güçlü model (soru-cevap)'],
    ['google', 'enterprise_app_id', 'Gemini Enterprise uygulama kimliği (isteğe bağlı)'],
  ]],
  ['Yapay zekâ sağlayıcıları (ayrıntı: Yapay zekâ ve gizlilik kartı)', [
    ['ai', 'bulk_provider', 'Arka plandaki toplu işler', '', PROVIDERS],
    ['ai', 'interactive_provider', 'Avukatın başlattığı işler', '', PROVIDERS],
    ['ai', 'local_url', 'Yerel model sunucusu', 'http://macmini.local:11434'],
    ['ai', 'local_fast_model', 'Yerel toplu işler modeli', 'gemma4:12b'],
    ['ai', 'local_strong_model', 'Yerel avukat işleri modeli', 'gemma4:31b'],
    ['ai', 'claude_platform', 'Claude platformu', '', [['google', 'Google Cloud'], ['anthropic', 'Claude API'], ['bedrock', 'Amazon Bedrock']]],
    ['ai', 'claude_region', 'Claude bölgesi'],
    ['ai', 'claude_fast_model', 'Claude toplu işler modeli'],
    ['ai', 'claude_strong_model', 'Claude avukat işleri modeli'],
    ['ai', 'claude_user_profile_id', 'Claude kullanıcı profili kimliği (uprof_…)'],
    ['ai', 'openai_url', 'OpenAI uyumlu uç adresi (…/v1)'],
    ['ai', 'openai_fast_model', 'OpenAI uyumlu toplu işler modeli'],
    ['ai', 'openai_strong_model', 'OpenAI uyumlu avukat işleri modeli'],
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
const FOLDER_KEYS = ['watch_folder', 'export_dir', 'data_dir'];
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
        : FOLDER_KEYS.includes(k) ? `<span class="chips" style="flex-wrap:nowrap"><input name="${sec}.${k}" value="${esc(val(sec, k))}" placeholder="${esc(ph || '')}" autocomplete="off" spellcheck="false" style="flex:1;min-width:0">${pickBtn(`[name="${sec}.${k}"]`, label)}</span>`
        : `<input name="${sec}.${k}" type="${type || 'text'}" value="${esc(val(sec, k))}" placeholder="${esc(ph || '')}" autocomplete="off" spellcheck="false">`}</label>`).join('')}
    </fieldset>`).join('')}
    <div class="chips"><button class="btn pri" type="submit">Kaydet</button><span class="sub" id="setmsg"></span></div></form></details>`;
  bindPickers(el);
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
  await renderShell(['dosya', 'bildirim'].includes(name) ? 'portfoy' : name);
  try {
    if (!state.meta) state.meta = await api('/api/meta');
    if (name === 'portfoy') await viewPortfolio();
    else if (name === 'dosya' && id) await viewMatter(id);
    else if (name === 'bildirim' && id) await viewFiling(+id, location.hash.split('/')[3] || 'genel');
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
