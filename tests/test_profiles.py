"""Outlook-Sync profilleri, Markdown dışa aktarımı ve yanıt taslağı."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dosyamasasi.app import App
from dosyamasasi.config import Config
from dosyamasasi.gemini import FakeLLM
from dosyamasasi.outlook_local import OL_INBOX, OL_SENT
from dosyamasasi.replies import lint
from test_outlook import Att, Coll, Folder, Mail, NS, OutlookApp, Recip, local

FRIEND_CONFIG = {
    "settings": {"store_name": "", "output_dir": "G:\\Drive'ım\\Outlook-Sync", "lookback_days_default": 90},
    "profiles": [
        {"name": "ornek-muvekkil", "enabled": False, "folders": ["Inbox", "Sent Items"], "email_domains": ["muvekkilfirma.com"]},
        {"name": "ofis-standart-talimat", "enabled": True, "description": "Inbox\\GG ve Y-Örnek-Standart",
         "folders": ["Inbox\\GG", "Inbox\\Y-Örnek-Standart"], "include_subfolders": True, "days_back": 3650,
         "email_domains": [], "emails": [], "keywords": [], "match_mode": "all"},
        {"name": "B&D--Weil-Phoenix-Non FF JV- Vitol", "enabled": True, "description": "Vitol",
         "folders": ["Inbox\\\\B&D--Weil-Phoenix-Non FF JV- Vitol"], "days_back": 180},
        {"name": "White&Case", "enabled": True, "folders": ["Inbox\\\\B&D--WhiteCase-Edith/Rialto-AP Moller JV"], "days_back": 180},
        {"name": "AP Moller", "enabled": False, "folders": ["B&D--WhiteCase-Edith/Rialto-AP Moller JV"], "days_back": 365},
        {"name": "Michelin", "enabled": True, "folders": ["Inbox\\\\Michelin-SR"], "days_back": 1000},
        {"name": "Kaya Çimento", "enabled": True, "folders": ["Inbox", "Sent Items"],
         "email_domains": ["kayacimento.com.tr"], "keywords": ["çimento"], "match_mode": "all", "days_back": 365},
        {"name": "Filtresiz", "enabled": True, "folders": ["Inbox"], "days_back": 30},
    ],
}


def mailbox():
    vitol = Folder("B&D--Weil-Phoenix-Non FF JV- Vitol", [
        Mail("Phoenix JV — signing update", local(100), sender="partner@weil.com", msgid="<v1@weil>",
             atts=[Att("SPA draft.docx", b"PK docx")]),
        Mail("Phoenix JV — filing timeline", local(3), sender="partner@weil.com", msgid="<v2@weil>", conv="V2")])
    wc = Folder("B&D--WhiteCase-Edith/Rialto-AP Moller JV", [
        Mail("Rialto JV notification", local(10), sender="assoc@whitecase.com", msgid="<w1@wc>", conv="W1")])
    gg_sub = Folder("2025", [Mail("GG: KDV ifadesi", local(500), sender="gg@buro.av.tr", msgid="<g2@buro>",
                                  body="VAT (currently levied at 20%) kalıbı kullanılacak.")])
    gg = Folder("GG", [Mail("GG: Uzmanlık kelimesi", local(200), sender="gg@buro.av.tr", msgid="<g1@buro>",
                            body="Müvekkil yazışmalarında uzmanlık kelimesi kullanılmayacak.")], [gg_sub])
    ystd = Folder("Y-Örnek-Standart", [])
    michelin = Folder("Michelin-SR", [])
    root = Folder("elif@buro.av.tr")
    inbox = Folder("Gelen Kutusu", [
        Mail("Çimento pazarında fiyat artışı sorusu", local(2), sender="gc@kayacimento.com.tr", msgid="<k1@kaya>",
             body="Çimento fiyatları hakkında görüşünüzü rica ederiz.", conv="K1"),
        Mail("Toplantı daveti", local(1), sender="info@kayacimento.com.tr", msgid="<k2@kaya>", body="Yıl sonu yemeği.",
             conv="K2"),
        Mail("Phoenix JV — filing timeline", local(3), sender="partner@weil.com", msgid="<v2@weil>", conv="V2"),
    ], [vitol, wc, gg, ystd, michelin], parent=root)
    root.Folders = Coll([inbox])
    sent = Folder("Gönderilmiş Öğeler", [Mail("RE: Rialto JV notification", local(9), sender="elif@buro.av.tr",
                                              msgid="<w2@buro>", conv="W1", to=[Recip("assoc@whitecase.com")])])
    return OutlookApp(NS({OL_INBOX: inbox, OL_SENT: sent, 9: Folder("Takvim")}))


def make(tmp_path, llm=None):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path / "veri")
    cfg.app.firm_domains = ["buro.av.tr"]
    cfg.app.mail_source = "outlook"
    ol = mailbox()
    c = App(cfg, llm_override=llm, outlook_factory=lambda: ol)
    c._fake = ol
    return c


def test_import_friend_config_and_sync(tmp_path):
    c = make(tmp_path)
    kaya = c.desk.create_matter({"title": "Kaya Çimento", "client": "Kaya Çimento"})
    res = c.import_sync_config(json.dumps(FRIEND_CONFIG).encode())
    assert "ornek-muvekkil (örnek profil)" in res["atlanan"]
    assert set(res["eklenen"]) == {"ofis-standart-talimat", "B&D--Weil-Phoenix-Non FF JV- Vitol", "White&Case",
                                   "AP Moller", "Michelin", "Kaya Çimento", "Filtresiz"}
    assert any("Filtresiz" in u and "yok sayılacak" in u for u in res["uyarilar"])
    assert "export_dir" not in res.get("ayar_degisiklikleri", {})                  # G:\ bu bilgisayarda yok
    assert any("bu bilgisayarda yok" in u for u in res["uyarilar"])
    profs = {p["name"]: p for p in c.profiles.list()}
    assert profs["Kaya Çimento"]["matter_id"] == kaya                      # mevcut dosya adla bulundu
    assert profs["AP Moller"]["matter_id"] is None and not profs["AP Moller"]["enabled"]
    assert profs["ofis-standart-talimat"]["role"] == "standart"
    assert profs["B&D--Weil-Phoenix-Non FF JV- Vitol"]["folders"] == ["Inbox\\B&D--Weil-Phoenix-Non FF JV- Vitol"]
    std = c.db.kv_get("standards_matter_id")
    assert std == profs["ofis-standart-talimat"]["matter_id"]

    c.cfg.app.export_dir = ""
    st = c.sync_now()
    assert not st["hatalar"], st["hatalar"]
    em = {e["message_id"]: e for e in c.db.query("SELECT * FROM emails")}
    vitol = profs["B&D--Weil-Phoenix-Non FF JV- Vitol"]["matter_id"]
    wc = profs["White&Case"]["matter_id"]
    assert em["<v1@weil>"]["matter_id"] == vitol and em["<v1@weil>"]["link_method"].startswith("kural: Outlook klasörü")
    assert em["<v2@weil>"]["matter_id"] == vitol                           # Gelen Kutusu'ndaki kopya yinelenmedi
    assert em["<w1@wc>"]["matter_id"] == wc                                 # adında '/' geçen klasör
    assert em["<w2@buro>"]["matter_id"] == wc                               # gönderilen yanıt zincirden
    assert em["<g2@buro>"]["matter_id"] == std                              # alt klasör (2025) dahil
    assert em["<k1@kaya>"]["matter_id"] == kaya and "müvekkil profili" in em["<k1@kaya>"]["link_method"]
    assert em["<k2@kaya>"]["matter_id"] != kaya                             # 'all': anahtar kelime yok
    assert c.db.one("SELECT COUNT(*) AS n FROM attachments WHERE filename='SPA draft.docx'")["n"] == 1
    # 100 günlük ileti arşiv kipinde: süre önerisi yok
    assert not c.db.query("SELECT * FROM deadlines WHERE email_id=?", [em["<v1@weil>"]["id"]])


def test_message_moved_into_matter_folder_is_relinked(tmp_path):
    c = make(tmp_path)
    m = c.desk.create_matter({"title": "Michelin"})
    c.profiles.save({"name": "Michelin", "matter_id": m, "folders": ["Inbox\\Michelin-SR"], "days_back": 30})
    inbox = c._fake.ns.f[OL_INBOX]
    mail = Mail("Teklif talebi", local(1), sender="legal@michelin.com", msgid="<mi1@m>", conv="MI")
    inbox._items.append(mail)
    c.sync_now()
    assert c.db.one("SELECT matter_id FROM emails WHERE message_id='<mi1@m>'")["matter_id"] != m
    inbox._items.remove(mail)                                               # avukat klasöre taşıdı
    next(f for f in inbox.Folders.items if f.Name == "Michelin-SR")._items.append(mail)
    c.db.kv_set(f"outlook:varsayilan:profil:1:inbox\\michelin-sr", None)
    assert c.sync_now()["tasinan"] == 1
    assert c.db.one("SELECT matter_id FROM emails WHERE message_id='<mi1@m>'")["matter_id"] == m


def test_profile_validation(tmp_path):
    c = make(tmp_path)
    with pytest.raises(ValueError, match="dosyaya bağlı"):
        c.profiles.save({"name": "x", "folders": ["Inbox\\X"], "enabled": True})
    m = c.desk.create_matter({"title": "X"})
    p = c.profiles.save({"name": "X", "matter_id": m, "folders": "Inbox\\X, Inbox\\Y", "email_domains": "@X.com",
                         "match_mode": "any"})
    assert p["folders"] == ["Inbox\\X", "Inbox\\Y"] and p["email_domains"] == ["x.com"]
    with pytest.raises(ValueError, match="zaten var"):
        c.profiles.save({"name": "x", "matter_id": m})
    with pytest.raises(ValueError):
        c.profiles.save({"match_mode": "hepsi"}, p["id"])
    st = c.sync_now()
    assert any("bulunamadı" in h for h in st["hatalar"])                    # olmayan klasör raporlanır


def test_markdown_export(tmp_path):
    c = make(tmp_path)
    c.import_sync_config(json.dumps(FRIEND_CONFIG).encode())
    out = tmp_path / "Drive" / "Outlook-Sync"
    out.mkdir(parents=True)
    c.cfg.app.export_dir = str(out)
    st = c.sync_now()
    assert st["disa_aktarilan"] >= 3
    d = out / "White&Case"
    assert (d / "INDEX.md").is_file() and (d / "ALL_THREADS.md").is_file()
    threads = list((d / "threads").glob("*.md"))
    assert len(threads) == 1
    t = threads[0].read_text("utf-8")
    assert "· GELEN" in t and "· GÖNDERİLEN (BİZ)" in t and t.index("GELEN") < t.index("GÖNDERİLEN")
    v = out / "B&D--Weil-Phoenix-Non FF JV- Vitol"
    assert list((v / "attachments").rglob("*SPA draft.docx"))
    assert "SPA draft.docx" in (v / "ALL_THREADS.md").read_text("utf-8")
    (v / "notlarim.md").write_text("avukatın kendi notu", "utf-8")                  # bizim olmayan dosya korunur
    manifest = json.loads((v / ".dosyamasasi.json").read_text("utf-8"))
    assert "INDEX.md" in manifest["files"]
    # ileti başka dosyaya taşınınca eski zincir dosyası silinir, kullanıcı dosyası kalır
    e = c.db.one("SELECT id FROM emails WHERE message_id='<v1@weil>'")
    other = c.desk.create_matter({"title": "Başka"})
    c.desk.relink_email(e["id"], other)
    c.export_all()
    assert len(list((v / "threads").glob("*.md"))) == 1
    assert (v / "notlarim.md").is_file()
    assert not list((v / "attachments").rglob("*SPA draft.docx"))


def fake_draft(prompt, schema, model):
    if schema and "consistency" in schema.get("properties", {}):
        assert "BÜRO YAZIŞMA KURALLARI" in prompt and "kelimesi yasaktır" in prompt
        assert "ofis standardı" in prompt
        return {"language": "tr", "recipient_kind": "muvekkil",
                "consistency": [{"kind": "uyumlu", "point": "Önceki yazışmada fiyat bilgisi istenmişti.", "source": 1},
                                {"kind": "eksik_vakia", "point": "Fiyat artış oranı bilinmiyor.", "source": 0}],
                "subject": "RE: Çimento pazarında fiyat artışı sorusu",
                "body": "Sayın Ahmet Bey,\n\nUzmanlığımız çerçevesinde değerlendirdik. Ücret 10.000,00 TL + VAT (20%) "
                        "olup we are available on Monday. Menfaat kontrolü tamamlandı.\n\nSaygılarımızla",
                "to_verify": ["4054 sayılı Kanun m. 4"]}
    return {"decision": "none", "confidence": 0.2, "summary": "", "email_type": "diger", "important": False,
            "deadlines": [], "reason": "test"}


def test_reply_draft_with_rules_and_lint(tmp_path):
    c = make(tmp_path, llm=FakeLLM(fake_draft))
    c.import_sync_config(json.dumps(FRIEND_CONFIG).encode())
    c.cfg.app.export_dir = ""
    c.sync_now()
    rules = Path(__file__).with_name("fixtures_agents.md").read_text("utf-8")
    assert c.replies.set_rules(rules)["custom"]
    mid = c.db.one("SELECT matter_id FROM emails WHERE message_id='<k1@kaya>'")["matter_id"]
    eid = c.db.one("SELECT id FROM emails WHERE message_id='<k1@kaya>'")["id"]
    r = c.replies.draft(mid, email_id=eid)
    codes = {x["code"] for x in r["lint"]}
    assert {"UZMANLIK", "CIFT_SIFIR", "KDV", "MENFAAT", "BASLIK"} <= codes
    assert r["consistency"][1]["source"] is None and r["verify_note"].startswith("Taslaktaki")
    assert r["custom_rules"]
    with pytest.raises(ValueError):
        c.replies.draft(mid)


def test_lint_clean_texts():
    tr = ("İŞBU E-POSTA İLETİSİ VE EKLERİ ... HUKUKİ İMTİYAZA VE GİZLİLİĞE KONUDUR.\n\nSayın Ayşe Hanım,\n\n"
          "Menfaat çatışması incelemesi tamamlanmıştır. Ücret 10.000 TL + KDV olarak önerilmektedir.\n\nSaygılarımızla")
    assert lint(tr, "tr") == []
    en = ("Privileged & Confidential\nAttorney-Client Communication\n\nDear Mr. Smith,\n\nWe propose a call on Monday. "
          "Fees: EUR 5,000 + VAT (currently levied at 20%).\n\nBest regards")
    assert lint(en, "en") == []
    assert {x["code"] for x in lint("Dear X, we held a discussion. Best regards", "en")} >= {"DISCUSSION", "WE_HELD", "BASLIK"}
    assert "COUNSEL" in {x["code"] for x in lint(en, "en", "yabanci_buro")}
    assert lint("Sayın X, 1.250,50 TL. Saygılarımızla HUKUKİ İMTİYAZA VE GİZLİLİĞE KONUDUR", "tr") == []
