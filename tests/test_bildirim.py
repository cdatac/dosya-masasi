"""Bildirim modülü: belge → olgu → doğrulama → çelişki → yapı → eşik → form → kontrol → çıktı."""
import io
import json
from datetime import date

import docx
import pytest

from dosyamasasi.app import App
from dosyamasasi.bildirim.docs import amount_supported, find_quote, numbers_in
from dosyamasasi.bildirim.template import parse_template, read_filled_form
from dosyamasasi.bildirim.workspace import Filings
from dosyamasasi.config import Config
from dosyamasasi.gemini import FakeLLM


def template_docx() -> bytes:
    d = docx.Document()
    d.add_paragraph("EK (Değişik:RG-11/2/2026-33165)")
    d.add_paragraph("BİRLEŞME VE DEVRALMALAR HAKKINDA BİLDİRİM FORMU")
    d.add_paragraph("BÖLÜM 1 İŞLEME İLİŞKİN BİLGİLER")
    d.add_paragraph("1.1. İşlemin niteliğini ve yapısını açıklayınız.")
    d.add_paragraph("1.2. İşlem bedelini belirtiniz.")
    d.add_paragraph("1.3. İşlem sonrası pay yapısını belirtiniz.")
    d.add_paragraph("BÖLÜM 2 TARAFLARA İLİŞKİN BİLGİLER")
    d.add_paragraph("2.1. İşlem taraflarının ticaret unvanını ve MERSİS numarasını yazınız.")
    t = d.add_table(rows=1, cols=1)
    t.cell(0, 0).text = "2.2. Tarafların son mali yıl Türkiye ve dünya cirolarını belirtiniz."
    d.add_paragraph("2.3. Tarafların faaliyet alanlarını belirtiniz.")
    d.add_paragraph("BÖLÜM 3 EKLER")
    d.add_paragraph("3.1. İşlem belgesinin bir suretini ekleyiniz.")
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


SPA = """PAY DEVİR SÖZLEŞMESİ
Bu sözleşme Atlas Gıda A.Ş. (Devralan) ile Norden Holding A.Ş. (Satıcı) arasında imzalanmıştır.
Devralan, Lavira Gıda A.Ş. (Hedef) paylarının %100'ünü devralacaktır.
İşlem bedeli 2.150 milyon TL olarak belirlenmiştir.
"""
FIN = """FİNANSAL CETVEL 2025
Atlas Gıda A.Ş. 2025 yılı Türkiye net satışları 2.500 milyon TL, dünya net satışları 4.000 milyon TL'dir.
Lavira Gıda A.Ş. 2025 yılı Türkiye net satışları 1.200 milyon TL, dünya net satışları 1.300 milyon TL'dir.
Atlas Gıda'nın Lavira'daki işlem sonrası payı %90 olacaktır.
"""


def fake(prompt, schema, model):
    p = prompt
    if "Alan kataloğu" in p and "PAY DEVİR" in p:
        return {"facts": [
            {"subject_name": "Atlas Gıda A.Ş.", "field": "role", "value_text": "Devralan", "page": 1,
             "quote": "Atlas Gıda A.Ş. (Devralan) ile Norden Holding A.Ş. (Satıcı)"},
            {"subject_name": "Lavira Gıda A.Ş.", "field": "role", "value_text": "Hedef (devralınan)", "page": 1,
             "quote": "Lavira Gıda A.Ş. (Hedef) paylarının %100'ünü devralacaktır"},
            {"subject_name": "Norden Holding A.Ş.", "field": "role", "value_text": "Satıcı", "page": 1,
             "quote": "Norden Holding A.Ş. (Satıcı)"},
            {"subject_name": "Atlas Gıda A.Ş.", "field": "share_after", "value_text": "%100", "value_number": 100,
             "page": 1, "quote": "Lavira Gıda A.Ş. (Hedef) paylarının %100'ünü devralacaktır"},
            {"subject_name": "İşlem", "field": "price", "value_text": "2.150 milyon TL", "value_number": 2150000000,
             "currency": "TL", "page": 1, "quote": "İşlem bedeli 2.150 milyon TL olarak belirlenmiştir"},
            # uydurma alıntı
            {"subject_name": "İşlem", "field": "non_compete", "value_text": "5 yıl rekabet etmeme", "page": 1,
             "quote": "Satıcı beş yıl süreyle rekabet etmeyecektir"},
        ], "document_summary": "Pay devir sözleşmesi", "document_date": "2026-11-20"}
    if "Alan kataloğu" in p and "FİNANSAL" in p:
        return {"facts": [
            {"subject_name": "Atlas Gıda A.Ş.", "field": "net_sales", "value_text": "2.500 milyon TL", "value_number": 2500000000,
             "currency": "TL", "year": 2025, "geography": "TR", "page": 1,
             "quote": "Atlas Gıda A.Ş. 2025 yılı Türkiye net satışları 2.500 milyon TL"},
            {"subject_name": "Atlas Gıda A.Ş.", "field": "net_sales", "value_text": "4.000 milyon TL", "value_number": 4000000000,
             "currency": "TL", "year": 2025, "geography": "world", "page": 1, "quote": "dünya net satışları 4.000 milyon TL'dir"},
            {"subject_name": "Lavira Gıda A.Ş.", "field": "net_sales", "value_text": "1.200 milyon TL", "value_number": 1200000000,
             "currency": "TL", "year": 2025, "geography": "TR", "page": 1,
             "quote": "Lavira Gıda A.Ş. 2025 yılı Türkiye net satışları 1.200 milyon TL"},
            # yanlış tutar: alıntıda 1.300 milyon yazıyor
            {"subject_name": "Lavira Gıda A.Ş.", "field": "net_sales", "value_text": "13.000 milyon", "value_number": 13000000000,
             "currency": "TL", "year": 2025, "geography": "world", "page": 1, "quote": "dünya net satışları 1.300 milyon TL'dir"},
            # çelişki: sözleşme %100, cetvel %90
            {"subject_name": "Atlas Gıda A.Ş.", "field": "share_after", "value_text": "%90", "value_number": 90, "page": 1,
             "quote": "Atlas Gıda'nın Lavira'daki işlem sonrası payı %90 olacaktır"},
        ], "document_summary": "Finansal cetvel"}
    if "Sorular:" in p:
        ids = {}
        for line in p.splitlines():
            parts = [x.strip() for x in line.split("|")]
            if len(parts) == 5:
                ids[(parts[1], parts[2], parts[3])] = parts[0]
        def fid(subject, label_start, value_start):
            return next(v for (s, l, val), v in ids.items() if s.startswith(subject) and l.startswith(label_start) and val.startswith(value_start))
        answers = []
        if "1.2." in p:
            answers.append({"qid": "1.2", "text": "İşlem bedeli 2.150.000.000 TL'dir.", "fact_ids": [fid("İşlem", "İşlem bedeli", "2.150")]})
        if "1.1." in p:
            answers.append({"qid": "1.1", "text": "Atlas Gıda, Lavira Gıda'nın tüm paylarını devralacaktır; bedel 9.999.000.000 TL.",
                            "fact_ids": [fid("Atlas", "İşlemdeki rolü", "Devralan")]})
        if "1.3." in p:
            answers.append({"qid": "1.3", "text": "", "fact_ids": [], "missing": ["İşlem sonrası pay yapısını gösteren imzalı şema"]})
        if "2.2." in p:
            answers.append({"qid": "2.2", "text": "Atlas Gıda: Türkiye 2.500.000.000 TL, dünya 4.000.000.000 TL. Lavira: Türkiye 1.200.000.000 TL.",
                            "fact_ids": [fid("Atlas", "Net satışlar", "2.500"), fid("Atlas", "Net satışlar", "4.000"),
                                         fid("Lavira", "Net satışlar", "1.200")]})
        if "3.1." in p:
            answers.append({"qid": "3.1", "text": "", "fact_ids": [], "not_applicable": False, "missing": ["İmzalı SPA"]})
        return {"answers": answers}
    if "Form:" in p:
        return {"issues": [{"qid": "1.1", "severity": "hata", "issue": "1.1'deki bedel 1.2 ile çelişiyor."}]}
    raise AssertionError("beklenmeyen istem: " + p[:200])


@pytest.fixture
def env(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.app.firm_domains = ["buro.av.tr"]
    core = App(cfg, llm_override=FakeLLM(fake))
    mid = core.desk.create_matter({"title": "Atlas / Lavira devralma", "matter_type": "birlesme_devralma"})
    return core, core.filings, mid


def test_number_parsing_and_quotes():
    assert amount_supported(2150000000, "İşlem bedeli 2.150 milyon TL")
    assert amount_supported(2150000000, "bedel 2.150.000.000 TL")
    assert amount_supported(2150000000, "price USD 2,150,000,000")
    assert amount_supported(1300000000, "1,3 milyar TL")
    assert not amount_supported(13000000000, "dünya net satışları 1.300 milyon TL'dir")
    assert numbers_in("%55 pay") == [55]
    pages = [{"page": 1, "text": "Bu   sözleşme\nAtlas Gıda A.Ş. ile"}, {"page": 2, "text": "İşlem bedeli 2.150 milyon TL"}]
    assert find_quote("İşlem bedeli 2.150 milyon TL", pages, 1) == 2
    assert find_quote("bu sözleşme atlas gıda", pages) == 1
    assert find_quote("hiç geçmeyen bir cümle burada", pages) is None


def test_template_parse_fill_and_read_back():
    raw = template_docx()
    t = parse_template(raw)
    assert [q["id"] for q in t["questions"]] == ["1.1", "1.2", "1.3", "2.1", "2.2", "2.3", "3.1"]
    assert t["questions"][4]["in_table"] and t["questions"][0]["section"].startswith("BÖLÜM 1")
    assert t["questions"][6]["annex_related"]
    from dosyamasasi.bildirim.template import fill_template
    out = fill_template(raw, t, {"1.2": {"text": "Bedel 10 TL.", "status": "draft"},
                                 "2.2": {"text": "Ciro tablosu", "status": "conditional", "note": "incelenmedi"}}, "calisma")
    back = read_filled_form(out, t)
    assert "Bedel 10 TL." in back["1.2"]["text"] and "[KOŞULLU]" in back["2.2"]["text"]
    assert "[EKSİK]" in back["1.1"]["text"]
    clean = read_filled_form(fill_template(raw, t, {"1.2": {"text": "Bedel 10 TL.", "status": "draft"}}, "temiz"), t)
    assert clean["1.2"]["text"] == "Bedel 10 TL." and clean["1.1"]["text"] == ""


def test_full_flow(env):
    core, fl, mid = env
    tpl = fl.import_template("Resmî form (test)", template_docx(), verified=True)
    assert tpl["questions"] == 7
    fl.update_case_meta(mid, {"template_id": tpl["id"]})
    d1 = fl.add_document(mid, "SPA.txt", SPA.encode("utf-8"))
    d2 = fl.add_document(mid, "finansal.docx", _docx(FIN))
    with pytest.raises(ValueError):
        fl.add_document(mid, "SPA-kopya.txt", SPA.encode("utf-8"))          # aynı içerik
    fl.extract(mid, d1["id"])
    fl.extract(mid, d2["id"])
    facts = {(x["subject"], x["field"], x.get("geography"), str(x["value"])): x for x in fl.facts(mid)}
    nc = next(x for x in fl.facts(mid) if x["field"] == "non_compete")
    assert nc["quote_verified"] is False                                       # uydurma alıntı yakalandı
    bad = next(x for x in fl.facts(mid) if x["field"] == "net_sales" and x["value"] == 13000000000)
    assert bad["amount_verified"] is False                                     # yanlış tutar yakalandı
    assert all(x["status"] == "extracted_unreviewed" for x in fl.facts(mid) if x.get("ai_extracted"))
    ov = fl.overview(mid)
    roles = {p["id"]: p["role"] for p in ov["parties"]}
    assert roles["atlas-gida"] == "buyer" and roles["lavira-gida"] == "target" and roles["norden"] == "seller"
    assert any(c["state"] == "open" and "pay" in c["label"].lower() for c in ov["conflicts"])
    assert ov["evaluation"]["ok"], ov["evaluation"]
    # bildirim tarihi eşik kaydının son doğrulamasından sonraysa sonuç üretilmez
    fl.update_case_meta(mid, {"as_of": "2099-01-01", "turnover_year": date.today().year - 1})
    ov = fl.overview(mid)
    assert any("doğrulanmamış" in w for w in ov["evaluation"]["warnings"]) and not any(r.get("a") for r in ov["evaluation"]["matrix"])
    fl.update_case_meta(mid, {"as_of": date.today().isoformat()})
    # avukat incelemesi: alıntısı doğrulananlar belgeli olur, diğerleri incelenmedi kalır
    fl.review_document(mid, d1["id"])
    fl.review_document(mid, d2["id"])
    fx = {x["id"]: x for x in fl.facts(mid)}
    assert fx[nc["id"]]["status"] == "extracted_unreviewed" and fx[bad["id"]]["status"] == "extracted_unreviewed"
    price = next(x for x in fx.values() if x["field"] == "price")
    assert price["status"] == "documented"
    # yanlış tutarı avukat düzeltir
    fl.edit_fact(mid, bad["id"], {"value": "1300000000"})
    assert {x["id"]: x for x in fl.facts(mid)}[bad["id"]]["amount_verified"] is True
    # çelişkiyi çöz
    c = next(c for c in fl.overview(mid)["conflicts"] if c["state"] == "open")
    fl.resolve_conflict(mid, c["id"], c["fact_ids"][0], "İmzalı sözleşme esas")
    assert all(c["state"] != "open" for c in fl.overview(mid)["conflicts"])
    # eşikler bugün doğrulandı → koşullu hesap
    ev = fl.verify_thresholds(mid, "Av. Test")
    assert ev["ok"] and ev["decision_matrix"]
    row = ev["decision_matrix"][0]
    assert row["a"] is True and row["notifiable_under_assumptions"] is True and row["requires_human_review"]
    # form
    r = fl.draft_answers(mid)
    assert r["drafted"] == 5
    fv = {q["id"]: q["answer"] for q in fl.form_view(mid)["questions"]}
    assert fv["1.2"]["status"] == "draft" and "SPA.txt" in fv["1.2"]["citations"][0]
    assert fv["1.1"]["status"] == "conditional" and "9.999.000.000" in fv["1.1"]["note"]     # kaynaksız rakam
    assert fv["1.3"]["status"] == "open" and fv["1.3"]["missing"]
    # avukat düzeltir
    fl.save_answer(mid, "1.1", "Atlas Gıda, Lavira Gıda'nın tüm paylarını devralacaktır.")
    chk = fl.check(mid, use_llm=True)
    codes = {(x["code"], x["qid"]) for x in chk["findings"]}
    assert ("BOS", "1.3") in codes and ("BOS", "2.1") in codes and ("GEMINI", "1.1") in codes
    assert any(x["code"] == "ALINTI" for x in chk["findings"]) and not chk["ready"]
    # çıktılar
    name, data = fl.export_form(mid, "calisma")
    back = read_filled_form(data, parse_template(template_docx()))
    assert "2.150.000.000" in back["1.2"]["text"] and name.endswith("calisma.docx")
    assert "KAYNAK TABLOSU" in "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
    name, data = fl.export_requests(mid)
    text = "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
    assert "İşlem sonrası pay yapısını" in text
    # başkasının doldurduğu formu kontrol et
    _, temiz = fl.export_form(mid, "temiz")
    ext = fl.check_external(mid, temiz, use_llm=False)
    assert ext["filled_questions"] >= 3 and ext["external"]


def test_scanned_pdf_goes_to_gemini_directly(env, tmp_path):
    core, fl, mid = env
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    w.write(buf)
    d = fl.add_document(mid, "tarama.pdf", buf.getvalue())
    assert d["method"] == "scan"
    core._llm_override = FakeLLM(lambda p, s, m: {"facts": [
        {"subject_name": "Atlas Gıda", "field": "role", "value_text": "Devralan", "page": 1, "quote": "Devralan"}]}
        if "[EK DOSYA: application/pdf" in p else {"facts": []})
    fl.extract(mid, d["id"])
    x = fl.facts(mid)[0]
    assert x["quote_verified"] is None
    fl.review_document(mid, d["id"])
    assert fl.facts(mid)[0]["status"] == "documented"


def test_statement_and_structure_lock(env):
    core, fl, mid = env
    fl.add_statement(mid, {"subject_name": "Atlas Gıda", "field": "role", "value": "devralan"})
    fl.add_statement(mid, {"subject_name": "Lavira", "field": "role", "value": "hedef"})
    fl.add_statement(mid, {"subject_name": "Atlas Gıda", "field": "net_sales", "value": "2.500.000.000", "year": date.today().year - 1,
                           "geography": "TR", "estimate": True, "note": "CFO sözlü"})
    ov = fl.overview(mid)
    assert ov["evaluation"]["ok"], ov["evaluation"]
    texts = " ".join(q["text"] for q in ov["questions"])
    assert "dünya cirosu" in texts and "Lavira" in texts                     # eksik cirolar müvekkilden istenir
    units, scen = ov["economic_units"], ov["control_scenarios"]
    fl.set_structure(mid, units, scen, lock=True)
    assert fl.overview(mid)["structure_locked"]
    with pytest.raises(ValueError):
        fl.set_structure(mid, units, [{**scen[0], "target_unit_id": "yok"}])


def _docx(text: str) -> bytes:
    d = docx.Document()
    for line in text.splitlines():
        d.add_paragraph(line)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def test_real_official_form_bundled_and_roundtrip(tmp_path):
    from pathlib import Path
    from dosyamasasi.bildirim.template import fill_template
    from dosyamasasi.bildirim.workspace import BUNDLED_FORM, exempt_questions
    raw = BUNDLED_FORM.read_bytes()
    t = parse_template(raw)
    ids = [q["id"] for q in t["questions"]]
    assert len(ids) == 58 and not t["duplicate_ids"]            # 52 soru + 6 ek (önceki çalışmayla aynı)
    assert t["inferred_ids"] == ["1.1", "1.2", "2.2", "5.5", "5.6", "5.7", "5.8", "5.9"]
    assert sum(1 for i in ids if i.startswith("6.")) == 6
    answers = {q: {"text": f"YANIT-{q}", "status": "draft"} for q in ids}
    back = read_filled_form(fill_template(raw, t, answers, "temiz"), t, raw)
    assert all(back[q]["text"] == f"YANIT-{q}" for q in ids)
    assert not any(a["text"] for a in read_filled_form(raw, t, raw).values())     # boş şablon boş okunur
    ex = exempt_questions(ids, "kisaltilmis")
    assert "3.7" in ex and "3.6" not in ex and "5.5" not in ex and "5.6" in ex and "4.3" in ex and "2.5" not in ex
    assert {"3.2", "3.6"} <= exempt_questions(ids, "kisaltilmis_pazar_yok")
    # uygulama ilk açılışta resmî formu hazır şablon olarak yükler
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    core = App(cfg)
    assert core.filings.templates()[0]["questions"] == 58 and core.filings.templates()[0]["verified"]
