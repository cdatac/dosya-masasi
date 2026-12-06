import json
import mailbox
from datetime import date, timedelta
from email.message import EmailMessage

import pytest

from dosyamasasi.app import App
from dosyamasasi.config import Config
from dosyamasasi.gemini import FakeLLM
from dosyamasasi.mailparse import clean_body, normalize_subject, parse_rfc822


def make_eml(subject, frm, to, body, mid, date_str="Mon, 07 Dec 2026 09:00:00 +0300", irt=None, refs=None,
             attach=None, headers=None):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"], m["Date"], m["Message-ID"] = subject, frm, to, date_str, mid
    if irt:
        m["In-Reply-To"] = irt
    if refs:
        m["References"] = refs
    for k, v in (headers or {}).items():
        m[k] = v
    m.set_content(body)
    if attach:
        m.add_attachment(attach[1].encode("utf-8"), maintype="text", subtype="plain", filename=attach[0])
    return bytes(m)


@pytest.fixture
def core(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.app.firm_domains = ["buro.av.tr"]
    return App(cfg, llm_override=None)


def with_llm(core, fn):
    llm = FakeLLM(fn)
    core._llm_override = llm
    return llm


# ------------------------------------------------------------------ ayrıştırma
def test_clean_body_strips_quotes_and_turkish_reply_header():
    t = ("Merhaba, ekteki ciro tablosunu gönderiyorum.\n\nSaygılarımla\n\n"
         "7 Ara 2026 Pzt 08:12 tarihinde Elif Demir <elif@buro.av.tr> şunu yazdı:\n> eski metin\n> daha eski")
    out = clean_body(t)
    assert "ciro tablosunu" in out and "eski metin" not in out and "yazdı" not in out


def test_normalize_subject_turkish_prefixes():
    assert normalize_subject("YNT: İLT: RE: Atlas / Norden bildirimi") == "atlas / norden bildirimi"


def test_parse_windows_1254_and_attachment():
    raw = make_eml("Ek bilgi", "Ali <ali@norden.com>", "elif@buro.av.tr", "Şirket cirosu ektedir.", "<a1@x>",
                   attach=("ciro.txt", "Türkiye cirosu 120 milyon TL"))
    m = parse_rfc822(raw)
    assert m["from_addr"] == "ali@norden.com" and m["attachments"][0]["filename"] == "ciro.txt"
    assert m["sent_at"].startswith("2026-12-07T06:00")


# ------------------------------------------------------------------ kurallar
def test_rule_matter_code_in_subject(core):
    mid = core.desk.create_matter({"code": "2026/041", "title": "Atlas / Norden devralma", "client": "Norden"})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("2026/041 eksiklik yazısı", "kurum@rekabet.gov.tr",
                                                    "elif@buro.av.tr", "Ek bilgi talebi.", "<k1@x>")))
    r = core.desk.route(eid)
    assert r["matter_id"] == mid and "dosya kodu" in r["method"]


def test_thread_reply_follows_parent(core):
    mid = core.desk.create_matter({"code": "2026/050", "title": "Kaya Çimento soruşturması"})
    e1, _ = core.desk.ingest(parse_rfc822(make_eml("Savunma taslağı", "can@buro.av.tr", "x@kaya.com.tr", "Taslak ekte",
                                                   "<t1@x>")))
    core.desk.link(e1, mid, "avukat", 1.0)
    e2, _ = core.desk.ingest(parse_rfc822(make_eml("RE: Savunma taslağı", "x@kaya.com.tr", "can@buro.av.tr",
                                                   "Yorumlarımız ektedir", "<t2@x>", irt="<t1@x>", refs="<t1@x>")))
    r = core.desk.route(e2)
    assert r["matter_id"] == mid and "zincir" in r["method"]


def test_learned_address_after_correction(core):
    a = core.desk.create_matter({"title": "Pera Telekom uyum", "client": "Pera Telekom"})
    core.desk.create_matter({"title": "Başka dosya", "client": "Başka"})
    e1, _ = core.desk.ingest(parse_rfc822(make_eml("Soru", "hukuk@peratelekom.com", "elif@buro.av.tr",
                                                   "Bayilik sözleşmesi hakkında görüş", "<p1@x>")))
    core.desk.relink_email(e1, a)
    e2, _ = core.desk.ingest(parse_rfc822(make_eml("Yeni soru", "hukuk@peratelekom.com", "elif@buro.av.tr",
                                                   "Münhasırlık şartı", "<p2@x>")))
    r = core.desk.route(e2)
    assert r["matter_id"] == a and "adres" in r["method"]


def test_bulk_is_not_routed(core):
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("Bülten", "noreply@hukukhaber.com", "elif@buro.av.tr", "Haberler",
                                                    "<b1@x>", headers={"List-Unsubscribe": "<mailto:x@y>"})))
    assert core.desk.route(eid)["decision"] == "none"


def test_duplicate_ingest(core):
    raw = make_eml("Konu", "a@b.com", "elif@buro.av.tr", "Metin", "<d1@x>")
    e1, n1 = core.desk.ingest(parse_rfc822(raw))
    e2, n2 = core.desk.ingest(parse_rfc822(raw))
    assert e1 == e2 and n1 and not n2


# ------------------------------------------------------------------ Gemini kararları
def test_llm_links_existing_with_high_confidence_and_proposes_deadline(core):
    mid = core.desk.create_matter({"title": "Atlas Gıda / Norden Holding devralma", "client": "Norden Holding",
                                   "parties": ["Atlas Gıda", "Norden Holding"]})
    code = core.db.one("SELECT code FROM matters WHERE id=?", [mid])["code"]
    due = (date.today() + timedelta(days=15)).isoformat()
    llm = with_llm(core, lambda p, s, m: {
        "email_type": "kurum_yazisi", "important": True, "summary": "Kurum ek bilgi istedi; 15 gün süre.",
        "decision": "existing", "matter_ref": code, "confidence": 0.93, "reason": "Taraflar aynı",
        "deadlines": [{"title": "Ek bilgi talebine cevap", "due_date": due, "kind": "firm", "confidence": 0.9}]})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("Ek bilgi talebi", "birlesme@rekabet.gov.tr", "elif@buro.av.tr",
                                                    "Atlas Gıda ve Norden Holding işlemine ilişkin ek bilgi...", "<g1@x>")))
    r = core.desk.route(eid)
    assert r["applied"] and r["matter_id"] == mid
    d = core.db.one("SELECT * FROM deadlines WHERE email_id=?", [eid])
    assert d["status"] == "oneri" and d["matter_id"] == mid and d["due_date"] == due
    assert "Aday dosyalar" in llm.calls[0][1] and code in llm.calls[0][1]


def test_llm_low_confidence_goes_to_queue(core):
    mid = core.desk.create_matter({"title": "Ege Enerji alımı", "client": "Ege Enerji"})
    code = core.db.one("SELECT code FROM matters WHERE id=?", [mid])["code"]
    with_llm(core, lambda p, s, m: {"email_type": "muvekkil_talimati", "summary": "s", "decision": "existing",
                                    "matter_ref": code, "confidence": 0.6, "reason": "belki"})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("Enerji", "a@ege.com", "elif@buro.av.tr", "Ege Enerji", "<q1@x>")))
    r = core.desk.route(eid)
    assert not r["applied"]
    q = core.views.queue()
    assert q[0]["type"] == "suggestion" and q[0]["kind"] == "link" and q[0]["matter"]["id"] == mid
    res = core.desk.resolve_suggestion(q[0]["id"], "approve")
    assert res["matter_id"] == mid
    assert core.db.one("SELECT matter_id FROM emails WHERE id=?", [eid])["matter_id"] == mid
    assert core.db.one("SELECT id FROM hints WHERE matter_id=? AND value='a@ege.com'", [mid])


def test_llm_new_matter_auto_created(core):
    with_llm(core, lambda p, s, m: {
        "email_type": "muvekkil_talimati", "important": True, "summary": "Yeni devralma için bildirim analizi istendi",
        "decision": "new", "confidence": 0.95, "reason": "yeni işlem",
        "new_matter": {"title": "Lina Kozmetik / Mavi Ortak Girişim", "client": "Lina Kozmetik",
                       "matter_type": "birlesme_devralma", "parties": ["Lina Kozmetik", "Mavi"]}})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("Yeni işlem", "gc@lina.com", "elif@buro.av.tr",
                                                    "Ortak girişim kuruyoruz, bildirim gerekir mi?", "<n1@x>")))
    r = core.desk.route(eid)
    m = core.db.one("SELECT * FROM matters WHERE id=?", [r["matter_id"]])
    assert r["created"] and m["verified"] == 0 and m["stage"] == "Ön değerlendirme" and m["code"].endswith("/001")
    assert any(i["type"] == "unverified_matter" for i in core.views.queue())


def test_llm_new_matter_low_conf_suggestion_then_approve(core):
    with_llm(core, lambda p, s, m: {"email_type": "diger", "summary": "s", "decision": "new", "confidence": 0.7,
                                    "reason": "r", "new_matter": {"title": "Danışmanlık sorusu", "client": "X"}})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("Soru", "a@x.com", "elif@buro.av.tr", "Soru", "<n2@x>")))
    core.desk.route(eid)
    s = [i for i in core.views.queue() if i["type"] == "suggestion"][0]
    assert s["kind"] == "new_matter"
    res = core.desk.resolve_suggestion(s["id"], "approve", new_matter={"title": "Düzeltilmiş başlık"})
    assert core.db.one("SELECT title FROM matters WHERE id=?", [res["matter_id"]])["title"] == "Düzeltilmiş başlık"


def test_relative_deadline_and_weekend_warning(core):
    mid = core.desk.create_matter({"code": "2026/041", "title": "Dosya"})
    llm_due = {"title": "Cevap", "relative_days": 15, "from_date": "", "confidence": 0.8}
    with_llm(core, lambda p, s, m: {"email_type": "kurum_yazisi", "summary": "s", "decision": "existing",
                                    "matter_ref": "2026/041", "confidence": 0.99, "reason": "", "deadlines": [llm_due]})
    today = date.today()
    raw = make_eml("2026/041 yazı", "k@rekabet.gov.tr", "elif@buro.av.tr", "15 gün içinde", "<r1@x>",
                   date_str=today.strftime("%a, %d %b %Y 10:00:00 +0300"))
    eid, _ = core.desk.ingest(parse_rfc822(raw))
    core.desk.route(eid)
    d = core.db.one("SELECT * FROM deadlines WHERE email_id=?", [eid])
    assert d["due_date"] == (today + timedelta(days=15)).isoformat() and "15 gün" in d["rule"]
    assert d["matter_id"] == mid


def test_no_llm_regex_deadline(core):
    core.desk.create_matter({"code": "2026/041", "title": "Dosya"})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("2026/041", "k@rekabet.gov.tr", "elif@buro.av.tr",
                                                    "Bilgilerin 30 (otuz) gün içinde gönderilmesi rica olunur.", "<r2@x>",
                                                    date_str=date.today().strftime("%a, %d %b %Y 10:00:00 +0300"))))
    core.desk.route(eid)
    assert core.db.one("SELECT status FROM deadlines WHERE email_id=?", [eid])["status"] == "oneri"


# ------------------------------------------------------------------ arşiv
def test_archive_import_eml_and_mbox(core, tmp_path):
    arch = tmp_path / "arsiv"
    (arch / "alt").mkdir(parents=True)
    old = "Tue, 05 Mar 2024 10:00:00 +0300"
    (arch / "1.eml").write_bytes(make_eml("Çimento pazar tanımı", "gc@kaya.com.tr", "elif@buro.av.tr",
                                          "Coğrafi pazar bölgesel tanımlanmalı.", "<h1@x>", date_str=old))
    (arch / "alt" / "2.eml").write_bytes(make_eml("RE: Çimento pazar tanımı", "elif@buro.av.tr", "gc@kaya.com.tr",
                                                  "Görüşümüz ektedir.", "<h2@x>", date_str=old, irt="<h1@x>", refs="<h1@x>"))
    mb = mailbox.mbox(str(arch / "gmail.mbox"))
    mb.add(make_eml("Telekom bayilik", "hukuk@pera.com", "elif@buro.av.tr", "Münhasır bayilik sorusu", "<h3@x>", date_str=old))
    mb.flush()
    (arch / "notlar.docx").write_bytes(b"x")

    def fn(prompt, schema, model):
        client = "Kaya Çimento" if "kaya" in prompt.lower() else "Pera Telekom"
        return {"email_type": "muvekkil_talimati", "summary": "s", "decision": "new", "confidence": 0.8, "reason": "",
                "new_matter": {"title": f"{client} danışmanlık", "client": client, "matter_type": "uyum"}}
    llm = with_llm(core, fn)
    st = core.desk.import_archive(str(arch))
    assert st["faz"] == "tamamlandı" and st["okunan"] == 3 and st["zincir"] == 2 and st["yeni_dosya"] == 2
    assert len(llm.calls) == 2                     # zincir başına tek çağrı
    rows = core.db.query("SELECT status, title FROM matters ORDER BY title")
    assert all(r["status"] == "arsiv" for r in rows)
    assert core.db.one("SELECT COUNT(*) AS n FROM emails WHERE matter_id IS NOT NULL")["n"] == 3
    # tekrar içe aktarma: yinelenen yok
    st2 = core.desk.import_archive(str(arch))
    assert st2["yeni"] == 0


def test_archive_without_llm_keeps_searchable(core, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.eml").write_bytes(make_eml("Ortak girişim tam fonksiyonluk", "a@b.com", "elif@buro.av.tr",
                                                    "Tam fonksiyonlu ortak girişim değerlendirmesi", "<w1@x>"))
    st = core.desk.import_archive(str(tmp_path / "a"), use_llm=False)
    assert st["dosyasiz"] == 1
    res = core.views.knowledge("tam fonksiyonlu ortak girişim")
    assert res["sources"] and res["sources"][0]["title"].endswith("Ortak girişim tam fonksiyonluk")


# ------------------------------------------------------------------ soru-cevap
def test_ask_requires_citations(core):
    mid = core.desk.create_matter({"code": "2026/041", "title": "Atlas"})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("2026/041 pazar payı", "a@norden.com", "elif@buro.av.tr",
                                                    "Güncel pazar payı tahminimiz yüzde 18-20 aralığındadır.", "<z1@x>")))
    core.desk.route(eid)
    with_llm(core, lambda p, s, m: {"answer": "Yüzde 18-20 [1]", "citations": [1], "found": True})
    r = core.views.ask_matter(mid, "pazar payı tahmini nedir")
    assert r["found"] and r["sources"][0]["email_id"] == eid
    with_llm(core, lambda p, s, m: {"answer": "Uydurma cevap", "citations": [], "found": True})
    r = core.views.ask_matter(mid, "pazar payı tahmini nedir")
    assert not r["found"] and "bulamadım" in r["answer"]


def test_turkish_charsets():
    body = "Sayın Av. Elif Hanım, ekteki savunmayı inceledik. Çok teşekkürler."
    declared = (b"From: a@b.com\r\nTo: c@buro.av.tr\r\nSubject: =?windows-1254?Q?Savunma_g=F6r=FC=FE=FC?=\r\n"
                b"Message-ID: <cs1@x>\r\nContent-Type: text/plain; charset=windows-1254\r\n"
                b"Content-Transfer-Encoding: 8bit\r\n\r\n" + body.encode("windows-1254"))
    m = parse_rfc822(declared)
    assert m["subject"] == "Savunma görüşü" and "teşekkürler" in m["body_text"]
    undeclared = (b"From: a@b.com\r\nSubject: x\r\nMessage-ID: <cs2@x>\r\nContent-Type: text/plain\r\n"
                  b"Content-Transfer-Encoding: 8bit\r\n\r\n" + body.encode("windows-1254"))
    assert "Hanım" in parse_rfc822(undeclared)["body_text"]


def test_hallucinated_matter_code_never_auto_creates(core):
    core.desk.create_matter({"title": "Gerçek dosya", "client": "X"})
    with_llm(core, lambda p, s, m: {"email_type": "kurum_yazisi", "summary": "s", "decision": "existing",
                                    "matter_ref": "2019/999", "confidence": 0.99, "reason": "r"})
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("Yazı", "k@rekabet.gov.tr", "elif@buro.av.tr", "metin", "<hc@x>")))
    r = core.desk.route(eid)
    assert not r.get("applied") and core.db.one("SELECT COUNT(*) AS n FROM matters")["n"] == 1
    s = core.db.one("SELECT reason FROM suggestions WHERE email_id=?", [eid])
    assert "2019/999" in s["reason"]
