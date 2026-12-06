"""Deneme ortamı: kurgusal bir arşiv ve gelen kutusu üretir, Gemini yerine kural tabanlı sahte
bir model kullanarak uygulamayı doldurur ve arayüzü açar. Gerçek hesaplara dokunmaz.

  python scripts/demo.py            # ~/DosyaMasasi-demo klasörüne kurar ve başlatır
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dosyamasasi.app import App  # noqa: E402
from dosyamasasi.config import Config  # noqa: E402
from dosyamasasi.gemini import FakeLLM  # noqa: E402
from dosyamasasi.mailparse import parse_rfc822  # noqa: E402

FIRM = "buro.av.tr"


def eml(subject, frm, to, body, mid, when: datetime, irt=None, attach=None):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"], m["Message-ID"] = subject, frm, to, mid
    m["Date"] = format_datetime(when)
    if irt:
        m["In-Reply-To"] = irt
        m["References"] = irt
    m.set_content(body)
    if attach:
        m.add_attachment(attach[1].encode("utf-8"), maintype="text", subtype="plain", filename=attach[0])
    return bytes(m)


CLIENTS = {
    "kaya": ("Kaya Çimento soruşturması", "Kaya Çimento A.Ş.", "sorusturma", ["Kaya Çimento A.Ş."]),
    "norden": ("Atlas Gıda / Norden Holding devralma", "Norden Holding A.Ş.", "birlesme_devralma", ["Norden Holding", "Atlas Gıda"]),
    "pera": ("Pera Telekom bayilik uyum danışmanlığı", "Pera Telekom A.Ş.", "uyum", ["Pera Telekom"]),
    "mavi": ("Mavi Lojistik — Kurul kararına iptal davası", "Mavi Lojistik A.Ş.", "dava", ["Mavi Lojistik"]),
    "ege": ("Ege Enerji / Delta Güç ortak girişim", "Ege Enerji A.Ş.", "birlesme_devralma", ["Ege Enerji", "Delta Güç"]),
}


def fake_model(prompt: str, schema, model):
    p = prompt.lower()
    if "kaynaklar:" in p and "soru:" in p:
        return {"answer": "Kaynaklara göre coğrafi pazar fabrika merkezli bölgesel çaplar üzerinden tanımlanmış [1].",
                "citations": [1], "found": True}
    key = next((k for k in CLIENTS if k in p.split("=== e-posta ===")[-1]), None)
    if not key:
        return {"email_type": "diger", "summary": "Genel yazışma", "decision": "none", "confidence": 0.5, "reason": "ilgisiz"}
    title, client, mtype, parties = CLIENTS[key]
    code = None
    for line in prompt.splitlines():
        if line.startswith("- KOD ") and client.split()[0].lower() in line.lower():
            code = line.split()[2].rstrip(":")
    etype = "kurum_yazisi" if "rekabet.gov.tr" in p else "muvekkil_talimati"
    out = {"email_type": etype, "important": True,
           "summary": {"kaya": "Savunma taslağı ve coğrafi pazar değerlendirmesi", "norden": "Kurum ek bilgi istedi; 15 gün süre",
                       "pera": "Bayilik sözleşmesindeki münhasırlık şartı soruldu", "mavi": "Gerekçeli karar tebliğ edildi; dava süresi işliyor",
                       "ege": "Ortak girişim için bildirim gerekip gerekmediği soruldu"}[key],
           "reason": "Taraf adları ve konu eşleşiyor"}
    if code:
        out.update(decision="existing", matter_ref=code, confidence=0.93 if key != "pera" else 0.7)
    else:
        out.update(decision="new", confidence=0.95, new_matter={"title": title, "client": client, "matter_type": mtype, "parties": parties})
    if "=== ilk ileti ===" not in p and "geçmiş" not in p and key == "norden":
        out["deadlines"] = [{"title": "Ek bilgi talebine cevap", "relative_days": 15, "kind": "firm", "confidence": 0.9,
                             "basis": "Kurum yazısı"}]
    if "geçmiş" not in p and key == "mavi":
        out["deadlines"] = [{"title": "İptal davası açma süresinin son günü", "due_date": (date.today() + timedelta(days=4)).isoformat(),
                             "kind": "firm", "confidence": 0.85, "basis": "Gerekçeli karar tebliği"}]
    return out


def build(data_dir: Path) -> App:
    cfg = Config()
    cfg.app.data_dir = str(data_dir)
    cfg.app.firm_domains = [FIRM]
    core = App(cfg, llm_override=FakeLLM(fake_model))
    if core.db.one("SELECT id FROM emails LIMIT 1"):
        return core
    arch = Path(tempfile.mkdtemp()) / "arsiv"
    arch.mkdir()
    old = datetime(2025, 3, 4, 10, tzinfo=timezone.utc)
    (arch / "1.eml").write_bytes(eml("Kaya Çimento — coğrafi pazar", "gc@kayacimento.com.tr", f"elif@{FIRM}",
                                     "Kaya Çimento olarak bölgesel pazar tanımı konusundaki görüşünüzü rica ederiz.", "<a1@kaya>", old))
    (arch / "2.eml").write_bytes(eml("RE: Kaya Çimento — coğrafi pazar", f"elif@{FIRM}", "gc@kayacimento.com.tr",
                                     "Coğrafi pazarın fabrika merkezli ekonomik sevkiyat çapına göre bölgesel tanımlanması gerektiği görüşündeyiz. "
                                     "Taşıma maliyeti nedeniyle ulusal pazar tanımı uygun değildir.", "<a2@kaya>", old + timedelta(days=2),
                                     irt="<a1@kaya>", attach=("Kaya_gorus_v2.txt", "Coğrafi pazar görüşü: bölgesel çap, 250 km.")))
    (arch / "3.eml").write_bytes(eml("Mavi Lojistik dosyası", "hukuk@mavilojistik.com", f"elif@{FIRM}",
                                     "Mavi Lojistik hakkındaki önaraştırma için bilgi talebi geldi.", "<a3@mavi>", old + timedelta(days=40)))
    core.desk.import_archive(str(arch))
    core.db.execute("UPDATE matters SET status='acik', responsible='Av. Elif Demir'")

    now = datetime.now(timezone.utc)
    inbox = [
        ("Ek bilgi talebi — Atlas Gıda / Norden Holding", "birlesme@rekabet.gov.tr",
         "Norden Holding tarafından Atlas Gıda'nın devralınmasına ilişkin bildirim kapsamında dikey örtüşen pazara dair müşteri listesinin "
         "yazının tebliğinden itibaren 15 gün içinde gönderilmesi rica olunur.", "<i1@rek>"),
        ("Norden — güncel ciro tablosu", "cfo@norden.com.tr", "Norden Holding Türkiye cirosu güncellendi, tablo ektedir.", "<i2@nor>"),
        ("Gerekçeli karar tebliği", "hukuk@mavilojistik.com", "Mavi Lojistik hakkındaki Kurul kararı bugün tebliğ edildi.", "<i3@mavi>"),
        ("Ortak girişim bildirimi", "gc@egeenerji.com", "Ege Enerji ve Delta Güç ortak girişim kuruyor; bildirim gerekir mi?", "<i4@ege>"),
        ("Bayilik sözleşmesi", "hukuk@peratelekom.com", "Pera Telekom bayilik sözleşmesindeki münhasırlık şartı hakkında görüş rica ederiz.", "<i5@pera>"),
    ]
    core.desk.create_matter({"title": CLIENTS["pera"][0], "client": CLIENTS["pera"][1], "matter_type": "uyum",
                             "responsible": "Av. Can Yıldız", "parties": ["Pera Telekom"]})
    for i, (subj, frm, body, mid) in enumerate(inbox):
        m = parse_rfc822(eml(subj, frm, f"elif@{FIRM}", body, mid, now - timedelta(hours=10 - i)))
        m["source"] = "graph"
        eid, _ = core.desk.ingest(m)
        core.desk.route(eid, "live")
    core.db.kv_set("last_sync", now.replace(microsecond=0).isoformat())
    # bir öneriyi onaylanmış süre yap
    d = core.db.one("SELECT id FROM deadlines WHERE status='oneri' ORDER BY due_date LIMIT 1")
    if d:
        core.desk.approve_deadline(d["id"])
    return core


if __name__ == "__main__":
    import uvicorn
    from dosyamasasi.api import create_app
    target = Path(os.environ.get("DEMO_DIR", Path.home() / "DosyaMasasi-demo"))
    core = build(target)
    port = int(os.environ.get("PORT", "8766"))
    print(f"Demo: http://127.0.0.1:{port}/  (veri: {target})")
    uvicorn.run(create_app(core), host="127.0.0.1", port=port, log_level="warning")
