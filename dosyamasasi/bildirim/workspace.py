"""Bildirim çalışma alanı: belgeler → olgular → ciro/kontrol yapısı → form yanıtları → kontrol → çıktılar.

Vaka verisi Birleşme ve Devralma Bildirim Asistanı çekirdeğinin şemasında tutulur (core.py) ve her
değişiklikten sonra çekirdeğin doğrulamasından geçer. Yapay zekâ çıktısı hiçbir zaman doğrudan
'belgeli' sayılmaz: avukat belgeyi incelendi olarak işaretleyince ve alıntı belgede doğrulanmışsa
statü yükselir.
"""
from __future__ import annotations

from ..ai import scoped

import hashlib
import io
import json
import re
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from ..db import Database, now_iso
from . import core
from .docs import amount_supported, extract_pages, numbers_in
from .extract import FIELDS, run_extraction, slug
from .template import fill_template, parse_template, read_filled_form

REGISTRY_PATH = Path(__file__).with_name("legal_registry.json")
BUNDLED_FORM = Path(__file__).with_name("resmi_bildirim_formu_RG-2026-02-11.docx")
BUNDLED_FORM_NAME = "Resmî Bildirim Formu — RG 11/2/2026-33165 (Kurum sitesinden 27.10.2026'da indirildi)"
# Formun kendi açıklaması: koşullar sağlanırsa aşağıdakiler DIŞINDA 3., 4. ve 5. bölümlerdeki bilgiler gerekmez;
# Türkiye'de etkilenen pazar yoksa 3.2–3.6 da gerekmez.
SHORT_FORM_KEEP = {"3.1", "3.2", "3.3", "3.4", "3.5", "3.6", "4.1", "4.2", "5.1", "5.2", "5.3", "5.4", "5.5"}
NO_AFFECTED_MARKET_DROP = {"3.2", "3.3", "3.4", "3.5", "3.6"}
FORM_SCOPES = {"tam": "Tam form",
               "kisaltilmis": "Kısaltılmış (formun açıklamasındaki pay eşikleri / ortak→tek kontrol koşulu)",
               "kisaltilmis_pazar_yok": "Kısaltılmış ve Türkiye'de etkilenen pazar yok"}


def exempt_questions(qids: list[str], scope: str) -> set[str]:
    if scope not in ("kisaltilmis", "kisaltilmis_pazar_yok"):
        return set()
    out = {q for q in qids if q.split(".")[0] in ("3", "4", "5") and q not in SHORT_FORM_KEEP}
    if scope == "kisaltilmis_pazar_yok":
        out |= NO_AFFECTED_MARKET_DROP
    return out
STATUS_RANK = {"documented": 0, "derived": 1, "extracted_unreviewed": 2, "user_statement": 3, "estimate": 4, "open": 5}
STATUS_LABEL = {"documented": "belgeli", "derived": "türetilmiş", "extracted_unreviewed": "incelenmedi",
                "user_statement": "beyan", "estimate": "tahmin", "open": "açık"}
ROLE_MAP = [("ortak kontrol", "joint_controller"), ("devralınan", "target"), ("devralinan", "target"),
            ("hedef", "target"), ("target", "target"), ("devralan", "buyer"), ("alıcı", "buyer"),
            ("alici", "buyer"), ("buyer", "buyer"), ("acquirer", "buyer"), ("satıcı", "seller"),
            ("satici", "seller"), ("seller", "seller"), ("birleşen", "merging"), ("mevcut ortak", "existing_shareholder")]
ROLE_LABEL = {"buyer": "Devralan", "target": "Devralınan (hedef)", "seller": "Satıcı", "merging": "Birleşen",
              "joint_controller": "Ortak kontrol sahibi", "existing_shareholder": "Mevcut ortak", "other": "Diğer"}
TL = {"TL", "TRY", "₺", "TL.", ""}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS filings (
  id {pk}, matter_id INTEGER UNIQUE, case_json TEXT, answers_json TEXT, template_id INTEGER,
  settings_json TEXT, check_json TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS filing_docs (
  id {pk}, filing_id INTEGER, filename TEXT, path TEXT, sha256 TEXT, kind TEXT, method TEXT,
  pages_json TEXT, summary TEXT, doc_date TEXT, extract_status TEXT, extract_error TEXT,
  added_at TEXT, reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS form_templates (
  id {pk}, name TEXT, path TEXT, sha256 TEXT, parsed_json TEXT, verified INTEGER DEFAULT 0,
  imported_at TEXT, notes TEXT
);
"""

ANSWER_SCHEMA = {
    "type": "OBJECT",
    "properties": {"answers": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "qid": {"type": "STRING"}, "text": {"type": "STRING"},
        "fact_ids": {"type": "ARRAY", "items": {"type": "STRING"}},
        "missing": {"type": "ARRAY", "items": {"type": "STRING"}},
        "not_applicable": {"type": "BOOLEAN"}, "reason": {"type": "STRING"}},
        "required": ["qid", "text", "fact_ids"]}}},
    "required": ["answers"],
}
ANSWER_SYSTEM = """Türkiye Rekabet Kurumu birleşme-devralma bildirim formunu dolduran bir rekabet hukuku avukatı yardımcısısın.
- Her soruyu YALNIZCA verilen olgulara dayanarak, resmî ve kısa Türkçe ile yanıtla.
- Kullandığın her olgunun kimliğini fact_ids listesine yaz. Olguda olmayan bilgi, rakam ya da tarih EKLEME; hesap yapma.
- Rakamları olgudaki değerle aynen yaz (binlik ayırıcı nokta, ör. 2.270.000.000 TL).
- Bilgi yoksa text boş kalsın ve missing listesine müvekkilden istenecek bilgi/belgeyi yaz.
- Statüsü "incelenmedi", "beyan", "tahmin" olan olguları kullanabilirsin; uygulama yanıtı koşullu işaretler.
- Soru işleme ya da taraflara uygulanmıyorsa not_applicable=true ve reason yaz.
- Hukuki sonuç (bildirime tabidir/değildir, kontrol vardır/yoktur) yazma; olguyu aktar."""

REVIEW_SCHEMA = {
    "type": "OBJECT",
    "properties": {"issues": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "qid": {"type": "STRING"}, "severity": {"type": "STRING", "enum": ["hata", "uyarı"]},
        "issue": {"type": "STRING"}, "fact_ids": {"type": "ARRAY", "items": {"type": "STRING"}}},
        "required": ["qid", "severity", "issue"]}}},
    "required": ["issues"],
}
REVIEW_SYSTEM = """Bir birleşme-devralma bildirim formunu kontrol eden kıdemli rekabet hukuku avukatısın.
Yanıtları olgularla ve birbirleriyle karşılaştır; yalnızca somut sorunları bildir:
olgularla çelişen ya da olguda bulunmayan rakam/tarih/unvan, sorular arası tutarsızlık (ör. farklı pay oranı,
farklı ciro), sorulanı karşılamayan yanıt, eksik bırakılmış zorunlu bilgi. Her sorunda soru numarasını ver.
Üslup, dil bilgisi ya da biçim önerisi yapma. Sorun yoksa boş liste döndür."""


def _is_transaction(name: str) -> bool:
    from ..mailparse import tr_lower
    return tr_lower(name or "").strip() in ("işlem", "islem", "transaction", "işlemin kendisi")


def _qkey(qid):
    return [int(p) if str(p).isdigit() else 0 for p in str(qid or "999").split(".")]


def _today() -> str:
    return date.today().isoformat()


def _fmt(v) -> str:
    if isinstance(v, (int, Decimal)) or (isinstance(v, float) and v.is_integer()):
        return f"{int(v):,}".replace(",", ".")
    return str(v)


class Filings:
    def __init__(self, db: Database, data_dir: Path, llm_provider):
        self.db, self.llm_provider = db, llm_provider
        self.dir = data_dir / "bildirim"
        self.dir.mkdir(parents=True, exist_ok=True)
        pk = "BIGSERIAL PRIMARY KEY" if db.is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
        with db.lock:
            for stmt in [s.strip() for s in SCHEMA_SQL.replace("{pk}", pk).split(";") if s.strip()]:
                db._raw(stmt)
        self.registry = json.loads(REGISTRY_PATH.read_text("utf-8"))
        if not db.one("SELECT id FROM form_templates LIMIT 1") and BUNDLED_FORM.is_file():
            self.import_template(BUNDLED_FORM_NAME, BUNDLED_FORM.read_bytes(), verified=True)

    # ============================================================ kayıt
    def get(self, matter_id: int, create: bool = True) -> dict:
        r = self.db.one("SELECT * FROM filings WHERE matter_id=?", [matter_id])
        if not r:
            if not create:
                raise KeyError(matter_id)
            case = {"id": f"DM-{matter_id}", "schema_version": 1, "data_class": "client_confidential",
                    "as_of": _today(), "transaction_type": "acquisition", "technology_status": "not_applicable",
                    "turnover_year": date.today().year - 1,
                    "product_scope_decision": "conditional_notifiability_included",
                    "sources": [], "facts": [], "parties": [], "economic_units": [], "control_scenarios": [],
                    "conflicts": [], "questions": [], "form_fields": [],
                    "roles": {"preparer": None, "reviewer": None, "authorized_notifier": None},
                    "rejected_facts": [], "structure_locked": False}
            tpl = self.db.one("SELECT id FROM form_templates WHERE verified=1 ORDER BY imported_at DESC LIMIT 1") or \
                self.db.one("SELECT id FROM form_templates ORDER BY imported_at DESC LIMIT 1")
            self.db.insert("filings", {"matter_id": matter_id, "case_json": json.dumps(case, ensure_ascii=False),
                                       "answers_json": "{}", "template_id": tpl["id"] if tpl else None,
                                       "settings_json": json.dumps({"scope": "conditional_notifiability_included"}),
                                       "check_json": "null", "created_at": now_iso(), "updated_at": now_iso()})
            r = self.db.one("SELECT * FROM filings WHERE matter_id=?", [matter_id])
        r["case"] = json.loads(r["case_json"])
        r["answers"] = json.loads(r["answers_json"] or "{}")
        r["settings"] = json.loads(r["settings_json"] or "{}")
        r["check"] = json.loads(r["check_json"] or "null")
        return r

    def _save(self, f: dict, case: dict | None = None, answers: dict | None = None, **extra):
        upd = {"updated_at": now_iso(), **extra}
        if case is not None:
            upd["case_json"] = json.dumps(core.serial(case), ensure_ascii=False)
        if answers is not None:
            upd["answers_json"] = json.dumps(answers, ensure_ascii=False)
        self.db.update("filings", f["id"], upd)

    def update_case_meta(self, matter_id: int, data: dict) -> dict:
        f = self.get(matter_id)
        case = f["case"]
        for k in ("as_of", "transaction_type", "technology_status", "turnover_year"):
            if k in data and data[k] not in (None, ""):
                case[k] = int(data[k]) if k == "turnover_year" else data[k]
        if "form_scope" in data:
            if data["form_scope"] not in FORM_SCOPES:
                raise ValueError("geçersiz form kapsamı")
            f["settings"]["form_scope"] = data["form_scope"]
        if "scope" in data:
            if data["scope"] not in core.PRODUCT_SCOPES:
                raise ValueError("geçersiz kapsam")
            f["settings"]["scope"] = data["scope"]
        if "template_id" in data:
            self._save(f, template_id=data["template_id"])
        date.fromisoformat(case["as_of"])
        self._rebuild(case)
        self._save(f, case, settings_json=json.dumps(f["settings"]))
        return self.overview(matter_id)

    # ============================================================ belgeler
    def add_document(self, matter_id: int, filename: str, data: bytes, kind: str = "transaction_document") -> dict:
        f = self.get(matter_id)
        sha = hashlib.sha256(data).hexdigest()
        if self.db.one("SELECT id FROM filing_docs WHERE filing_id=? AND sha256=?", [f["id"], sha]):
            raise ValueError(f"{filename} bu dosyaya zaten eklenmiş")
        folder = self.dir / str(f["id"])
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w.\- ]", "_", filename)[:120] or "belge"
        path = folder / f"{sha[:10]}_{safe}"
        path.write_bytes(data)
        pages, method = extract_pages(filename, data)
        did = self.db.insert("filing_docs", {
            "filing_id": f["id"], "filename": filename, "path": str(path), "sha256": sha, "kind": kind,
            "method": method, "pages_json": json.dumps(pages, ensure_ascii=False), "summary": "",
            "doc_date": "", "extract_status": "bekliyor", "extract_error": "", "added_at": now_iso()})
        case = f["case"]
        case["sources"].append({"id": f"D{did}", "kind": kind, "version": "1", "date": _today(),
                                "state": "unreviewed", "path": str(path), "sha256": sha,
                                "confidentiality": "client_confidential", "filename": filename})
        self._save(f, case)
        return {"id": did, "pages": len(pages), "method": method}

    def add_matter_attachments(self, matter_id: int) -> list[dict]:
        out = []
        for a in self.db.query("SELECT a.filename, a.path FROM attachments a JOIN emails e ON e.id=a.email_id "
                               "WHERE e.matter_id=?", [matter_id]):
            p = Path(a["path"])
            if not p.is_file() or not a["filename"].lower().endswith((".pdf", ".docx", ".xlsx", ".txt", ".eml")):
                continue
            try:
                out.append({"filename": a["filename"], **self.add_document(matter_id, a["filename"], p.read_bytes())})
            except ValueError:
                continue
        return out

    def documents(self, matter_id: int) -> list[dict]:
        f = self.get(matter_id)
        rows = self.db.query("SELECT id, filename, kind, method, summary, doc_date, extract_status, extract_error, "
                             "added_at, reviewed_at FROM filing_docs WHERE filing_id=? ORDER BY id", [f["id"]])
        counts = defaultdict(int)
        for fact in f["case"]["facts"]:
            for r in fact.get("refs", []):
                counts[r["source_id"]] += 1
        for r in rows:
            r["fact_count"] = counts[f"D{r['id']}"]
            r["reviewed"] = bool(r["reviewed_at"])
        return rows

    def doc_page(self, doc_id: int, page: int) -> dict:
        d = self.db.one("SELECT filename, pages_json FROM filing_docs WHERE id=?", [doc_id])
        if not d:
            raise KeyError(doc_id)
        pages = json.loads(d["pages_json"])
        p = next((x for x in pages if x["page"] == page), None)
        return {"filename": d["filename"], "page": page, "pages": len(pages), "text": p["text"] if p else ""}

    @scoped("bildirim: belgeden olgu çıkarma")
    def extract(self, matter_id: int, doc_id: int) -> dict:
        llm = self.llm_provider()
        if not llm:
            raise RuntimeError("Yapay zekâ bağlı değil")
        f = self.get(matter_id)
        d = self.db.one("SELECT * FROM filing_docs WHERE id=? AND filing_id=?", [doc_id, f["id"]])
        if not d:
            raise KeyError(doc_id)
        self.db.update("filing_docs", doc_id, {"extract_status": "çalışıyor", "extract_error": ""})
        try:
            pages = json.loads(d["pages_json"])
            pdf = Path(d["path"]).read_bytes() if d["method"] == "scan" else None
            res = run_extraction(llm, d, pages, d["method"], pdf)
        except Exception as e:
            self.db.update("filing_docs", doc_id, {"extract_status": "hata", "extract_error": str(e)[:500]})
            raise
        f = self.get(matter_id)   # uzun çağrı sırasında değişmiş olabilir
        case = f["case"]
        sid = f"D{doc_id}"
        reviewed = bool(d["reviewed_at"])
        # bu belgeden gelen, avukatın dokunmadığı eski olguları değiştir
        case["facts"] = [x for x in case["facts"]
                         if not (x.get("doc_id") == doc_id and not x.get("edited_by_lawyer"))]
        n = 0
        for raw in res["facts"]:
            n += 1
            case["facts"].append(self._to_fact(raw, doc_id, sid, n, reviewed, case))
        self._rebuild(case)
        self._save(f, case)
        self.db.update("filing_docs", doc_id, {"extract_status": "tamam", "summary": res["summary"][:600],
                                              "doc_date": res["document_date"][:10]})
        return {"facts": n}

    def _to_fact(self, raw: dict, doc_id: int, sid: str, n: int, reviewed: bool, case: dict) -> dict:
        field = raw["field"]
        unit_hint = FIELDS[field][1]
        currency = (raw.get("currency") or "").strip().upper()
        num = raw.get("value_number")
        if "TL" in unit_hint and num is not None:
            unit = "TL" if currency in TL else currency
            value = int(Decimal(str(num))) if unit == "TL" else num
        elif unit_hint == "%" and num is not None:
            unit, value = "%", num
        else:
            unit, value = None, (raw.get("value_text") or "").strip()
        geo = raw.get("geography") if raw.get("geography") in ("TR", "world") else None
        year = raw.get("year") if isinstance(raw.get("year"), int) else None
        status = "documented" if reviewed and raw.get("quote_verified") is not False \
            and raw.get("amount_verified") is not False else "extracted_unreviewed"
        fact = {
            "id": f"F{doc_id}-{n}", "subject": "transaction" if _is_transaction(raw["subject_name"]) else slug(raw["subject_name"]),
            "subject_name": raw["subject_name"], "field": field, "value": value, "status": status,
            "independently_verified": False, "period": str(year) if year else None, "basis": geo or unit,
            "refs": [{"source_id": sid, "location": f"s.{raw['page']}", "page": int(raw["page"]) or 1,
                      "supporting_text": raw["quote"][:400] or "(alıntı yok)",
                      "text_type": "verbatim_quote" if raw.get("quote_verified") else "unverified_quote"}],
            "doc_id": doc_id, "quote_verified": raw.get("quote_verified"), "amount_verified": raw.get("amount_verified"),
            "confidence": raw.get("confidence"), "ai_extracted": True,
        }
        if unit:
            fact["unit"] = unit
        if year:
            fact["year"] = year
        if geo:
            fact["geography"] = geo
        if field == "role":
            fact["role_code"] = next((code for key, code in ROLE_MAP if key in str(value).lower()), "other")
        return fact

    def review_document(self, matter_id: int, doc_id: int, reviewed: bool = True) -> dict:
        f = self.get(matter_id)
        case = f["case"]
        sid = f"D{doc_id}"
        for s in case["sources"]:
            if s["id"] == sid:
                s["state"] = "reviewed" if reviewed else "unreviewed"
        for x in case["facts"]:
            if x.get("doc_id") == doc_id and x["status"] in ("extracted_unreviewed", "documented"):
                ok = x.get("quote_verified") is not False and x.get("amount_verified") is not False
                x["status"] = "documented" if (reviewed and ok and x.get("value") not in (None, "")) else "extracted_unreviewed"
        self._rebuild(case)
        self._save(f, case)
        self.db.update("filing_docs", doc_id, {"reviewed_at": now_iso() if reviewed else None})
        return {"ok": True}

    def delete_document(self, matter_id: int, doc_id: int):
        f = self.get(matter_id)
        case = f["case"]
        sid = f"D{doc_id}"
        if any(x.get("doc_id") == doc_id and x.get("edited_by_lawyer") for x in case["facts"]):
            raise ValueError("Bu belgeden avukatın düzelttiği olgular var; önce onları silin")
        case["facts"] = [x for x in case["facts"] if x.get("doc_id") != doc_id]
        case["sources"] = [s for s in case["sources"] if s["id"] != sid]
        self._rebuild(case)
        self._save(f, case)
        self.db.execute("DELETE FROM filing_docs WHERE id=?", [doc_id])

    # ============================================================ olgular
    def facts(self, matter_id: int) -> list[dict]:
        case = self.get(matter_id)["case"]
        srcs = {s["id"]: s for s in case["sources"]}
        out = []
        for x in case["facts"]:
            ref = (x.get("refs") or [{}])[0]
            out.append({**x, "label": FIELDS.get(x["field"], (x["field"],))[0],
                        "status_label": STATUS_LABEL.get(x["status"], x["status"]),
                        "source_name": (srcs.get(ref.get("source_id")) or {}).get("filename", ref.get("source_id", "")),
                        "page": ref.get("page"), "quote": ref.get("supporting_text", "")})
        return out

    def edit_fact(self, matter_id: int, fact_id: str, data: dict) -> dict:
        f = self.get(matter_id)
        case = f["case"]
        x = next((x for x in case["facts"] if x["id"] == fact_id), None)
        if not x:
            raise KeyError(fact_id)
        if data.get("reject"):
            case["facts"].remove(x)
            case["rejected_facts"].append({**x, "rejected_at": now_iso()})
        else:
            if "value" in data:
                v = data["value"]
                if x.get("unit") == "TL":
                    v = int(Decimal(str(v).replace(".", "").replace(",", ".")))
                x["value"] = v
                x["amount_verified"] = amount_supported(v, x["refs"][0]["supporting_text"]) if x.get("unit") else x.get("amount_verified")
            for k in ("year", "geography", "subject_name"):
                if k in data:
                    x[k] = data[k]
            if "subject_name" in data:
                x["subject"] = "transaction" if _is_transaction(data["subject_name"]) else slug(data["subject_name"])
            if "role_code" in data:
                x["role_code"] = data["role_code"]
            x["edited_by_lawyer"] = True
            x["period"] = str(x["year"]) if x.get("year") else x.get("period")
            x["basis"] = x.get("geography") or x.get("unit")
        self._rebuild(case)
        self._save(f, case)
        return {"ok": True}

    def add_statement(self, matter_id: int, data: dict) -> dict:
        """Müvekkil ya da avukat beyanı (belgeyle desteklenmeyen bilgi) — çekirdekte 'user_statement'/'estimate'."""
        f = self.get(matter_id)
        case = f["case"]
        if not any(s["id"] == "U1" for s in case["sources"]):
            case["sources"].append({"id": "U1", "kind": "user_statement", "version": "1", "date": _today(),
                                    "state": "reviewed", "filename": "Müvekkil / avukat beyanları"})
        field = data["field"]
        if field not in FIELDS:
            raise ValueError("bilinmeyen alan")
        n = 1 + sum(1 for x in case["facts"] if x["id"].startswith("U1-"))
        fact = {"id": f"U1-{n}", "subject": "transaction" if _is_transaction(data["subject_name"]) else slug(data["subject_name"]),
                "subject_name": data["subject_name"], "field": field,
                "status": "estimate" if data.get("estimate") else "user_statement",
                "independently_verified": False, "refs": [{"source_id": "U1", "location": data.get("who") or "beyan",
                                                           "page": 1, "supporting_text": data.get("note") or "Beyan",
                                                           "text_type": "statement"}]}
        v = data.get("value")
        if "TL" in FIELDS[field][1] and v not in (None, ""):
            fact["unit"] = "TL"
            fact["value"] = int(Decimal(str(v).replace(".", "").replace(",", ".")))
        else:
            fact["value"] = v
        if data.get("year"):
            fact["year"] = int(data["year"])
            fact["period"] = str(fact["year"])
        if data.get("geography") in ("TR", "world"):
            fact["geography"] = data["geography"]
        fact["basis"] = fact.get("geography") or fact.get("unit")
        if field == "role":
            fact["role_code"] = data.get("role_code") or next((c for k, c in ROLE_MAP if k in str(v).lower()), "other")
        case["facts"].append(fact)
        self._rebuild(case)
        self._save(f, case)
        return fact

    def resolve_conflict(self, matter_id: int, conflict_id: str, fact_id: str, reason: str) -> dict:
        f = self.get(matter_id)
        case = f["case"]
        c = next((c for c in case["conflicts"] if c["id"] == conflict_id), None)
        if not c or fact_id not in c["fact_ids"]:
            raise KeyError(conflict_id)
        chosen = next(x for x in case["facts"] if x["id"] == fact_id)
        st = self.add_statement(matter_id, {"subject_name": chosen.get("subject_name", chosen["subject"]),
                                            "field": chosen["field"], "value": chosen["value"],
                                            "year": chosen.get("year"), "geography": chosen.get("geography"),
                                            "note": f"Avukat tercihi ({fact_id}): {reason or 'gerekçe yazılmadı'}",
                                            "who": "Avukat tercihi"})
        f = self.get(matter_id)
        case = f["case"]
        for x in case["facts"]:
            if x["id"] in c["fact_ids"] and x["id"] != fact_id:
                x["superseded_by"] = fact_id
        case.setdefault("resolutions", {})[",".join(sorted(c["fact_ids"]))] = {"chosen": fact_id, "statement": st["id"]}
        self._rebuild(case)
        self._save(f, case)
        return {"ok": True}

    # ============================================================ türetilen yapı
    def _best(self, case, subject, field, year=None, geo=None):
        cands = [x for x in case["facts"] if x["subject"] == subject and x["field"] == field
                 and not x.get("superseded_by") and x.get("value") not in (None, "")
                 and (year is None or x.get("year") == year) and (geo is None or x.get("geography") == geo)]
        cands.sort(key=lambda x: (STATUS_RANK.get(x["status"], 9), x["id"].startswith("F")))
        return cands[0] if cands else None

    def _rebuild(self, case: dict):
        """Taraflar, çelişkiler, ekonomik birimler, senaryolar ve açık sorular olgulardan yeniden kurulur."""
        facts = case["facts"]
        # açık olgu yer tutucularını temizle (yeniden üretilecek)
        case["facts"] = facts = [x for x in facts if not x["id"].startswith("open-")]
        # --- taraflar
        names: dict[str, str] = {}
        roles: dict[str, str] = {}
        for x in facts:
            if x["subject"] != "transaction":
                names.setdefault(x["subject"], x.get("subject_name") or x["subject"])
            if x["field"] == "role" and not x.get("superseded_by"):
                prev = roles.get(x["subject"])
                if prev is None or (prev == "other" and x.get("role_code") != "other") or x.get("edited_by_lawyer"):
                    roles[x["subject"]] = x.get("role_code", "other")
        overrides = case.get("role_overrides", {})
        case["parties"] = [{"id": s, "name": names[s], "role": overrides.get(s) or roles.get(s, "other")} for s in names]
        # --- çelişkiler (aynı konu/alan/dönem/kapsam, farklı değer)
        groups = defaultdict(list)
        for x in facts:
            if x.get("value") in (None, "") or x["field"] in ("activity", "transaction_description", "rationale",
                                                               "group_companies", "control_right", "competitors",
                                                               "customers", "suppliers", "market", "overlap", "contact"):
                continue
            groups[(x["subject"], x["field"], x.get("period"), x.get("basis"))].append(x)
        resolutions = case.get("resolutions", {})
        conflicts = []
        for key, xs in groups.items():
            vals = {self._norm_val(x["value"]) for x in xs}
            if len(vals) < 2:
                continue
            ids = [x["id"] for x in xs]
            res = resolutions.get(",".join(sorted(ids)))
            c = {"id": f"C-{len(conflicts) + 1}", "fact_ids": ids,
                 "state": "explained_by_statement" if res else "open",
                 "label": f"{names.get(key[0], 'İşlem')} · {FIELDS[key[1]][0]}" + (f" · {key[2]}" if key[2] else "")
                          + (f" · {key[3]}" if key[3] else "")}
            if res:
                c["resolution_fact_id"] = res["statement"]
            conflicts.append(c)
        case["conflicts"] = conflicts
        # --- ekonomik birimler ve kontrol senaryoları (avukat kilitlemediyse)
        year = case["turnover_year"]
        questions = []
        open_facts = []

        def open_fact(subject, field, geo=None, unit=None):
            fid = f"open-{subject}-{field}" + (f"-{geo}" if geo else "")
            if not any(o["id"] == fid for o in open_facts):
                o = {"id": fid, "subject": subject, "subject_name": names.get(subject, subject), "field": field,
                     "value": None, "status": "open", "independently_verified": False, "refs": []}
                if unit:
                    o.update(unit=unit, year=year, geography=geo)
                open_facts.append(o)
            return fid

        if not case.get("structure_locked"):
            relevant = [p for p in case["parties"] if p["role"] in ("buyer", "target", "merging", "joint_controller")]
            units = []
            for p in relevant:
                comp = {"id": f"{p['id']}-grup", "allocation": "full",
                        "rationale": ("Devralınan taraf: yalnız devre konu varlık/faaliyetin cirosu (satıcının kalan faaliyetleri hariç)."
                                      if p["role"] == "target" else
                                      "İşlem öncesi ekonomik bütünlüğün tamamı; pay yüzdesi ciro çarpanı değildir.")}
                for geo, key in (("TR", "tr_fact"), ("world", "world_fact")):
                    best = self._best(case, p["id"], "net_sales", year, geo)
                    comp[key] = best["id"] if best and best.get("unit") == "TL" else open_fact(p["id"], "net_sales", geo, "TL")
                unit = {"id": p["id"], "party_id": p["id"], "components": [comp]}
                elims = [x for x in facts if x["subject"] == p["id"] and x["field"] == "intra_group_sales"
                         and x.get("year") == year and x.get("unit") == "TL" and not x.get("superseded_by")]
                if elims:
                    unit["elimination_options"] = [
                        {"id": f"E{i + 1}", "tr_fact": x["id"], "world_fact": x["id"],
                         "rationale": f"Grup içi satış {_fmt(x['value'])} TL ({x['id']}).",
                         "geography_assumption": "Kaynak tek grup içi toplam verdiğinden tutar hem Türkiye hem dünya cirosundan düşülmüştür; teyit edin."}
                        for i, x in enumerate(elims)]
                units.append(unit)
            case["economic_units"] = units
            target = next((p["id"] for p in relevant if p["role"] == "target"), None) or \
                next((p["id"] for p in relevant if p["role"] == "merging"), None)
            buyers = [p["id"] for p in relevant if p["role"] in ("buyer", "merging") and p["id"] != target]
            jcs = [p["id"] for p in relevant if p["role"] == "joint_controller"]
            rights = [x["id"] for x in facts if x["field"] in ("control_right", "board_composition") and not x.get("superseded_by")]
            if not rights:
                rights = [open_fact("transaction", "control_right")]
            scen = []
            if target and buyers:
                scen.append({"id": "KS-A", "kind": "single", "economic_unit_ids": buyers[:1] + [target],
                             "target_unit_id": target, "right_fact_ids": rights,
                             "conditions": ["Devralan, kapanışta hedef üzerinde tek başına belirleyici etkiye sahipse."]})
                if jcs or len(buyers) > 1:
                    scen.append({"id": "KS-B", "kind": "joint", "economic_unit_ids": buyers + jcs + [target],
                                 "target_unit_id": target, "right_fact_ids": rights,
                                 "conditions": ["Diğer pay sahiplerinin stratejik kararlarda (bütçe, iş planı, üst yönetim) onay/veto hakkı kapanışta geçerliyse."]})
            case["control_scenarios"] = scen
            if not target or not buyers:
                questions.append({"text": "İşlem tarafları ve rolleri (devralan / devralınan) belgelerden belirlenemedi.",
                                  "affects_form": True, "affects_control": True,
                                  "evidence_needed": ["İmzalı işlem sözleşmesi ya da niyet mektubu"]})
        else:
            for u in case["economic_units"]:
                for comp in u["components"]:
                    for key, geo in (("tr_fact", "TR"), ("world_fact", "world")):
                        if str(comp.get(key, "")).startswith("open-"):
                            comp[key] = open_fact(u["party_id"], "net_sales", geo, "TL")
            for sc in case["control_scenarios"]:
                sc["right_fact_ids"] = [open_fact("transaction", "control_right") if str(i).startswith("open-") else i
                                        for i in sc.get("right_fact_ids", [])]
        case["facts"] = facts + open_facts
        # --- müvekkilden istenecekler
        for o in open_facts:
            if o["field"] == "net_sales":
                geo = "Türkiye" if o.get("geography") == "TR" else "dünya"
                questions.append({"text": f"{o['subject_name']} ekonomik bütünlüğünün {year} yılı {geo} cirosu (TL, grup içi satışlar düşülmüş).",
                                  "affects_form": True, "evidence_needed": [f"{o['subject_name']} {year} yılı konsolide finansal tablolar / ciro tablosu"]})
            elif o["field"] == "control_right":
                questions.append({"text": "Kapanış sonrası yönetim ve stratejik kararlara (bütçe, iş planı, üst yönetim, büyük yatırımlar) ilişkin haklar.",
                                  "affects_form": True, "affects_control": True,
                                  "evidence_needed": ["Pay sahipleri sözleşmesi", "Esas sözleşme taslağı"]})
        for x in facts:
            if x["field"] == "net_sales" and x.get("unit") not in (None, "TL") and not x.get("superseded_by"):
                questions.append({"text": f"{x.get('subject_name')} {x.get('year')} cirosu {x['unit']} cinsinden ({_fmt(x['value'])}); TL karşılığı ve kullanılan kur.",
                                  "affects_form": True, "evidence_needed": ["Kur dayanağı (ilgili yıl TCMB ortalama döviz alış kuru) ile TL hesaplaması"]})
        for c in conflicts:
            if c["state"] == "open":
                vals = " / ".join(_fmt(next(x["value"] for x in facts if x["id"] == i)) for i in c["fact_ids"])
                questions.append({"text": f"Çelişki — {c['label']}: {vals}. Hangisi güncel ve doğru?",
                                  "affects_form": True, "conflict_id": c["id"],
                                  "evidence_needed": ["Güncel imzalı belge ya da yazılı teyit"]})
        case["questions"] = [{"id": f"S-{i + 1:02d}", **q} for i, q in enumerate(questions)]

    @staticmethod
    def _norm_val(v):
        if isinstance(v, (int, float, Decimal)):
            return Decimal(str(v)).normalize()
        return re.sub(r"\s+", " ", str(v)).strip().lower()

    def set_role(self, matter_id: int, subject: str, role: str):
        if role not in ROLE_LABEL:
            raise ValueError("geçersiz rol")
        f = self.get(matter_id)
        f["case"].setdefault("role_overrides", {})[subject] = role
        self._rebuild(f["case"])
        self._save(f, f["case"])

    def set_structure(self, matter_id: int, economic_units: list, control_scenarios: list, lock: bool = True):
        f = self.get(matter_id)
        case = deepcopy(f["case"])
        case["economic_units"], case["control_scenarios"], case["structure_locked"] = economic_units, control_scenarios, lock
        self._rebuild(case)
        core.validate_case(self._core_case(case, {}))
        self._save(f, case)

    def unlock_structure(self, matter_id: int):
        f = self.get(matter_id)
        f["case"]["structure_locked"] = False
        self._rebuild(f["case"])
        self._save(f, f["case"])

    # ============================================================ çekirdek değerlendirmesi
    def _core_case(self, case: dict, answers: dict) -> dict:
        c = deepcopy(case)
        c["form_fields"] = []
        known = {x["id"] for x in c["facts"]}
        for qid, a in sorted(answers.items()):
            ids = [i for i in a.get("fact_ids", []) if i in known]
            st = "open" if not ids else ("conditional" if a.get("status") == "conditional" else "draft")
            c["form_fields"].append({"id": qid, "status": st, "fact_ids": ids})
        for k in ("rejected_facts", "structure_locked", "role_overrides", "resolutions"):
            c.pop(k, None)
        return c

    def effective_registry(self, settings: dict) -> dict:
        reg = deepcopy(self.registry)
        ov = settings.get("thresholds_verified")
        if ov:
            reg["general_thresholds"]["verified_on"] = ov["on"]
            reg["general_thresholds"]["verified_by"] = ov.get("by", "")
        return reg

    def verify_thresholds(self, matter_id: int, by: str) -> dict:
        f = self.get(matter_id)
        f["settings"]["thresholds_verified"] = {"on": _today(), "by": by or "avukat"}
        self._save(f, settings_json=json.dumps(f["settings"]))
        return self.evaluate(matter_id)

    def evaluate(self, matter_id: int) -> dict:
        f = self.get(matter_id)
        cc = self._core_case(f["case"], f["answers"])
        scope = f["settings"].get("scope", "conditional_notifiability_included")
        try:
            res = core.evaluate(cc, self.effective_registry(f["settings"]), product_scope=scope)
            return {"ok": True, **res}
        except ValueError as e:
            return {"ok": False, "error": str(e)}

    # ============================================================ şablon
    def import_template(self, name: str, data: bytes, verified: bool) -> dict:
        parsed = parse_template(data)
        if len(parsed["questions"]) < 5:
            raise ValueError("Bu dosyada numaralı form sorusu bulunamadı (ör. '2.3. …'). Resmî bildirim formunun .docx hâlini yükleyin.")
        sha = hashlib.sha256(data).hexdigest()
        path = self.dir / f"sablon_{sha[:12]}.docx"
        path.write_bytes(data)
        tid = self.db.insert("form_templates", {"name": name, "path": str(path), "sha256": sha,
                                                "parsed_json": json.dumps(parsed, ensure_ascii=False),
                                                "verified": 1 if verified else 0, "imported_at": now_iso(), "notes": ""})
        return {"id": tid, "questions": len(parsed["questions"]), "title": parsed["title"],
                "duplicate_ids": parsed["duplicate_ids"]}

    def templates(self) -> list[dict]:
        rows = self.db.query("SELECT id, name, sha256, verified, imported_at, parsed_json FROM form_templates ORDER BY imported_at DESC")
        for r in rows:
            p = json.loads(r.pop("parsed_json"))
            r["questions"] = len(p["questions"])
            r["title"] = p["title"]
        return rows

    def _template(self, f) -> tuple[dict, bytes]:
        if not f["template_id"]:
            raise ValueError("Form şablonu seçilmemiş. Önce resmî bildirim formunu (.docx) içe aktarın.")
        t = self.db.one("SELECT * FROM form_templates WHERE id=?", [f["template_id"]])
        if not t:
            raise ValueError("Form şablonu bulunamadı")
        return {**json.loads(t["parsed_json"]), "verified": bool(t["verified"]), "name": t["name"]}, Path(t["path"]).read_bytes()

    # ============================================================ form yanıtları
    def _facts_for_prompt(self, case) -> str:
        lines = []
        for x in case["facts"]:
            if x.get("superseded_by") or x["status"] == "open":
                continue
            v = _fmt(x["value"]) + (f" {x['unit']}" if x.get("unit") else "")
            extra = " ".join(filter(None, [str(x.get("year") or ""), x.get("geography") or ""]))
            lines.append(f"{x['id']} | {x.get('subject_name', x['subject'])} | {FIELDS.get(x['field'], (x['field'],))[0]} | "
                         f"{v} {extra} | {STATUS_LABEL.get(x['status'])}")
        return "\n".join(lines) or "(olgu yok)"

    @scoped("bildirim: form doldurma")
    def draft_answers(self, matter_id: int, qids: list[str] | None = None, overwrite_edited: bool = False) -> dict:
        llm = self.llm_provider()
        if not llm:
            raise RuntimeError("Yapay zekâ bağlı değil")
        f = self.get(matter_id)
        tpl, _ = self._template(f)
        case, answers = f["case"], f["answers"]
        roles = "\n".join(f"- {p['name']}: {ROLE_LABEL.get(p['role'], p['role'])}" for p in case["parties"]) or "(belirlenmedi)"
        facts_txt = self._facts_for_prompt(case)
        exempt = exempt_questions([q["id"] for q in tpl["questions"]], f["settings"].get("form_scope", "tam"))
        todo = [q for q in tpl["questions"] if (not qids or q["id"] in qids) and (qids or q["id"] not in exempt)
                and (overwrite_edited or not (answers.get(q["id"]) or {}).get("edited"))]
        by_section = defaultdict(list)
        for q in todo:
            by_section[q["section_no"]].append(q)
        done = 0
        for _, qs in sorted(by_section.items(), key=lambda kv: [int(p) for p in kv[0].split(".") if p.isdigit()] or [0]):
            for i in range(0, len(qs), 12):
                chunk = qs[i:i + 12]
                prompt = (f"İşlem türü: {case['transaction_type']}; ciro yılı: {case['turnover_year']}\nTaraflar:\n{roles}\n\n"
                          f"Olgular (kimlik | şirket | alan | değer | statü):\n{facts_txt}\n\nSorular:\n" +
                          "\n".join(f"{q['id']}. {q['text']}" for q in chunk))
                out = llm.generate_json(prompt, ANSWER_SCHEMA, model="strong", system=ANSWER_SYSTEM)
                got = {a["qid"].rstrip("."): a for a in out.get("answers", [])}
                for q in chunk:
                    a = got.get(q["id"])
                    if a is None:
                        continue
                    answers[q["id"]] = self._finalize_answer(case, a)
                    done += 1
        f["answers"] = answers
        self._save(f, answers=answers)
        return {"drafted": done}

    def _finalize_answer(self, case: dict, a: dict, edited: bool = False) -> dict:
        facts = {x["id"]: x for x in case["facts"]}
        ids = [i for i in a.get("fact_ids", []) if i in facts]
        text = (a.get("text") or "").strip()
        notes = []
        if a.get("not_applicable"):
            status = "na"
            text = text or f"Uygulanmaz. {a.get('reason', '')}".strip()
        elif not text:
            status = "open"
        else:
            status = "conditional" if any(facts[i]["status"] in core.CONDITIONAL_STATUSES for i in ids) or not ids else "draft"
            support = " ".join(str(facts[i].get("value")) for i in ids) + " " + " ".join(
                facts[i]["refs"][0]["supporting_text"] for i in ids if facts[i].get("refs"))
            plain = re.sub(r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}(\.\d{1,2}){1,3}\.?\s", " ", text)
            stray = [n for n in numbers_in(plain) if n >= 100 and not (1900 <= n <= 2100 and n == n.to_integral_value())
                     and not amount_supported(n, support)]
            if stray:
                status = "conditional"
                notes.append("Kaynakta bulunamayan sayı: " + ", ".join(_fmt(n) for n in stray[:5]))
            if not ids:
                notes.append("Yanıt hiçbir olguya dayanmıyor.")
        missing = [m for m in a.get("missing", []) if m]
        if missing:
            notes.append("Eksik: " + "; ".join(missing))
        cites = []
        for i in ids:
            x = facts[i]
            ref = x["refs"][0] if x.get("refs") else {}
            src = next((s for s in case["sources"] if s["id"] == ref.get("source_id")), {})
            cites.append(f"{i} ({src.get('filename', ref.get('source_id', ''))}, s.{ref.get('page', '?')})")
        return {"text": text, "status": status, "fact_ids": ids, "missing": missing, "note": " ".join(notes),
                "citations": cites, "edited": edited, "updated_at": now_iso()}

    def save_answer(self, matter_id: int, qid: str, text: str, fact_ids: list[str] | None = None,
                    not_applicable: bool = False) -> dict:
        f = self.get(matter_id)
        prev = f["answers"].get(qid, {})
        a = self._finalize_answer(f["case"], {"text": text, "fact_ids": fact_ids if fact_ids is not None else prev.get("fact_ids", []),
                                              "missing": [] if text else prev.get("missing", []),
                                              "not_applicable": not_applicable}, edited=True)
        f["answers"][qid] = a
        self._save(f, answers=f["answers"])
        return a

    def form_view(self, matter_id: int) -> dict:
        f = self.get(matter_id)
        try:
            tpl, _ = self._template(f)
        except ValueError as e:
            return {"template": None, "error": str(e), "templates": self.templates()}
        # yanıtların statüsünü güncel olgu statüsüne göre tazele (belge incelendikçe koşullu → taslak)
        out = []
        exempt = exempt_questions([q["id"] for q in tpl["questions"]], f["settings"].get("form_scope", "tam"))
        for q in tpl["questions"]:
            a = f["answers"].get(q["id"])
            if a:
                a = {**a, **{k: v for k, v in self._finalize_answer(
                    f["case"], {**a, "not_applicable": a.get("status") == "na"}, a.get("edited", False)).items()
                    if k in ("status", "note", "citations")}}
            out.append({**q, "answer": a, "exempt": q["id"] in exempt})
        counts = defaultdict(int)
        for q in out:
            counts["exempt" if q["exempt"] and not q["answer"] else (q["answer"] or {}).get("status", "open")] += 1
        return {"template": {"id": f["template_id"], "name": tpl["name"], "title": tpl["title"], "verified": tpl["verified"],
                             "inferred_ids": tpl.get("inferred_ids", [])},
                "questions": out, "counts": dict(counts), "templates": self.templates(),
                "form_scope": f["settings"].get("form_scope", "tam"), "form_scopes": FORM_SCOPES}

    # ============================================================ kontrol
    @scoped("bildirim: form denetimi")
    def check(self, matter_id: int, use_llm: bool = False, external: dict | None = None) -> dict:
        """Form kontrolü. external verilirse (başkasının doldurduğu form) onun yanıtları denetlenir."""
        f = self.get(matter_id)
        case = f["case"]
        facts = {x["id"]: x for x in case["facts"]}
        findings: list[dict] = []

        def add(sev, code, msg, qid=None, fact_ids=None):
            findings.append({"severity": sev, "code": code, "message": msg, "qid": qid, "fact_ids": fact_ids or []})

        try:
            tpl, _ = self._template(f)
        except ValueError as e:
            tpl = None
            add("hata", "SABLON", str(e))
        if tpl and not tpl["verified"]:
            add("uyarı", "SABLON", "Kullanılan şablonun Kurum'un güncel resmî formu olduğu teyit edilmedi.")
        answers = external if external is not None else {
            q: {**a, **self._finalize_answer(case, {**a, "not_applicable": a.get("status") == "na"}, a.get("edited", False))}
            for q, a in f["answers"].items()}
        exempt = exempt_questions([q["id"] for q in tpl["questions"]], f["settings"].get("form_scope", "tam")) if tpl else set()
        if exempt:
            add("bilgi", "KAPSAM", f"Kısaltılmış kapsam: {len(exempt)} soru formun açıklaması uyarınca yanıtlanmayabilir. "
                "Koşulların sağlandığını ve Kurum'un tam form istemediğini kontrol edin.")
        if tpl:
            for q in tpl["questions"]:
                a = answers.get(q["id"]) or {}
                if not (a.get("text") or "").strip() and q["id"] in exempt:
                    continue
                if not (a.get("text") or "").strip():
                    add("hata", "BOS", "Yanıt yok." + (f" Eksik: {'; '.join(a.get('missing', []))}" if a.get("missing") else ""), q["id"])
                elif a.get("status") == "conditional":
                    add("uyarı", "KOSULLU", "Yanıt incelenmemiş belgeye, beyana ya da tahmine dayanıyor. " + (a.get("note") or ""), q["id"],
                        a.get("fact_ids"))
                if a.get("note", "").startswith("Kaynakta bulunamayan") or "Kaynakta bulunamayan" in a.get("note", ""):
                    add("hata", "RAKAM", a["note"], q["id"])
            if external is not None:
                allvals = " ".join(str(x.get("value")) + " " + (x["refs"][0]["supporting_text"] if x.get("refs") else "")
                                   for x in case["facts"])
                for q in tpl["questions"]:
                    txt = (answers.get(q["id"]) or {}).get("text", "")
                    stray = [n for n in numbers_in(txt) if n >= 1000 and not amount_supported(n, allvals)]
                    if stray and case["facts"]:
                        add("uyarı", "RAKAM", "Belgelerde bulunamayan sayı: " + ", ".join(_fmt(n) for n in stray[:5]), q["id"])
        for s in case["sources"]:
            if s["kind"] == "transaction_document" and s["state"] != "reviewed":
                add("uyarı", "BELGE", f"{s.get('filename', s['id'])} henüz avukat tarafından incelenmedi.")
        for x in case["facts"]:
            if x.get("superseded_by") or x["status"] == "open":
                continue
            if x.get("quote_verified") is False:
                add("hata", "ALINTI", f"{x['id']} ({x.get('subject_name')} · {FIELDS.get(x['field'], (x['field'],))[0]}): yapay zekânın verdiği alıntı belgede bulunamadı.", fact_ids=[x["id"]])
            if x.get("amount_verified") is False:
                add("hata", "TUTAR", f"{x['id']}: {_fmt(x['value'])} değeri alıntıdaki sayılarla örtüşmüyor.", fact_ids=[x["id"]])
        for c in case["conflicts"]:
            if c["state"] == "open":
                add("hata", "CELISKI", f"Çelişki — {c['label']}: " + " / ".join(
                    f"{i}={_fmt(facts[i]['value'])}" for i in c["fact_ids"]), fact_ids=c["fact_ids"])
        try:
            if int(case["turnover_year"]) != date.fromisoformat(case["as_of"]).year - 1:
                add("uyarı", "CIRO_YILI", f"Ciro yılı {case['turnover_year']}, bildirim tarihinden ({case['as_of']}) bir önceki yıl değil; ciro döneminin doğru olduğunu kontrol edin.")
        except ValueError:
            pass
        by_party = defaultdict(dict)
        for x in case["facts"]:
            if x["field"] == "net_sales" and x.get("unit") == "TL" and not x.get("superseded_by") and x.get("value") is not None:
                by_party[(x["subject"], x.get("year"))][x.get("geography")] = x
        for (subj, yr), g in by_party.items():
            if "TR" in g and "world" in g and g["world"]["value"] < g["TR"]["value"]:
                add("hata", "CIRO", f"{g['TR'].get('subject_name')} {yr}: dünya cirosu Türkiye cirosundan küçük.",
                    fact_ids=[g["TR"]["id"], g["world"]["id"]])
        for x in case["facts"]:
            if x["field"] in ("share_before", "share_after", "market_share") and isinstance(x.get("value"), (int, float)) \
                    and not 0 <= x["value"] <= 100:
                add("hata", "PAY", f"{x['id']}: pay oranı 0–100 aralığında değil ({x['value']}).", fact_ids=[x["id"]])
        ev = self.evaluate(matter_id)
        if not ev["ok"]:
            add("hata", "CEKIRDEK", f"Vaka çekirdek doğrulamasından geçmedi: {ev['error']}")
        else:
            for w in ev.get("warnings", []):
                add("bilgi", "CEKIRDEK", w)
        for q in case["questions"]:
            add("bilgi", "MUVEKKIL", f"{q['id']}: {q['text']}")
        if use_llm and tpl:
            llm = self.llm_provider()
            if not llm:
                raise RuntimeError("Yapay zekâ bağlı değil")
            qa = "\n\n".join(f"{q['id']}. {q['text'][:400]}\nYANIT: {(answers.get(q['id']) or {}).get('text', '')[:1500]}"
                             for q in tpl["questions"] if (answers.get(q["id"]) or {}).get("text"))
            out = llm.generate_json(f"Olgular:\n{self._facts_for_prompt(case)}\n\nForm:\n{qa}", REVIEW_SCHEMA,
                                    model="strong", system=REVIEW_SYSTEM)
            valid_q = {q["id"] for q in tpl["questions"]}
            for i in out.get("issues", []):
                qid = i.get("qid", "").rstrip(".")
                add(i.get("severity") if i.get("severity") in ("hata", "uyarı") else "uyarı", "GEMINI",
                    i.get("issue", ""), qid if qid in valid_q else None, [x for x in i.get("fact_ids", []) if x in facts])
        order = {"hata": 0, "uyarı": 1, "bilgi": 2}
        findings.sort(key=lambda x: (order[x["severity"]], x["code"] == "BOS", _qkey(x["qid"]), x["code"]))
        summary = {k: sum(1 for x in findings if x["severity"] == k) for k in order}
        result = {"findings": findings, "summary": summary, "checked_at": now_iso(), "external": external is not None,
                  "ready": summary["hata"] == 0 and summary["uyarı"] == 0}
        if external is None:
            self._save(f, check_json=json.dumps(result, ensure_ascii=False))
        return result

    def check_external(self, matter_id: int, data: bytes, use_llm: bool) -> dict:
        f = self.get(matter_id)
        tpl, raw = self._template(f)
        answers = read_filled_form(data, tpl, raw)
        filled = sum(1 for a in answers.values() if a["text"])
        res = self.check(matter_id, use_llm=use_llm, external=answers)
        res["filled_questions"] = filled
        return res

    # ============================================================ çıktılar
    def export_form(self, matter_id: int, mode: str) -> tuple[str, bytes]:
        f = self.get(matter_id)
        tpl, raw = self._template(f)
        view = {q["id"]: q["answer"] for q in self.form_view(matter_id)["questions"] if q["answer"]}
        facts = {x["id"]: x for x in f["case"]["facts"]}
        used = sorted({i for a in view.values() for i in a.get("fact_ids", [])}, key=lambda s: (len(s), s))
        srcs = {s["id"]: s for s in f["case"]["sources"]}
        table = [{"id": i, "label": f"{facts[i].get('subject_name', '')} · {FIELDS.get(facts[i]['field'], (facts[i]['field'],))[0]}",
                  "value": _fmt(facts[i]["value"]) + (f" {facts[i]['unit']}" if facts[i].get("unit") else ""),
                  "source": srcs.get(facts[i]["refs"][0]["source_id"], {}).get("filename", "") if facts[i].get("refs") else "",
                  "page": facts[i]["refs"][0]["page"] if facts[i].get("refs") else "",
                  "quote": facts[i]["refs"][0]["supporting_text"][:200] if facts[i].get("refs") else "",
                  "status": STATUS_LABEL.get(facts[i]["status"])} for i in used if i in facts]
        data = fill_template(raw, tpl, view, mode=mode, sources_table=table)
        m = self.db.one("SELECT code FROM matters WHERE id=?", [matter_id])
        code = (m or {}).get("code", str(matter_id)).replace("/", "-")
        return f"Bildirim-Formu-{code}-{'calisma' if mode == 'calisma' else 'temiz'}.docx", data

    def export_requests(self, matter_id: int) -> tuple[str, bytes]:
        import docx
        f = self.get(matter_id)
        m = self.db.one("SELECT code, title, client FROM matters WHERE id=?", [matter_id]) or {}
        d = docx.Document()
        d.add_heading(f"Bildirim için istenen bilgi ve belgeler — {m.get('title', '')}", level=1)
        d.add_paragraph(f"Dosya: {m.get('code', '')} · Müvekkil: {m.get('client', '')} · Tarih: {date.today().strftime('%d.%m.%Y')}")
        case = f["case"]
        if case["questions"]:
            d.add_heading("Bilgi talepleri", level=2)
            for q in case["questions"]:
                p = d.add_paragraph(style="List Number")
                p.add_run(q["text"])
                for ev in q.get("evidence_needed", []):
                    d.add_paragraph(f"Belge: {ev}", style="List Bullet 2")
        try:
            tpl, _ = self._template(f)
            miss = [(qid, a) for qid, a in f["answers"].items() if a.get("missing")]
            if miss:
                d.add_heading("Form soruları için eksik bilgiler", level=2)
                texts = {q["id"]: q["text"].split("\n")[0][:160] for q in tpl["questions"]}
                for qid, a in sorted(miss, key=lambda kv: [int(p) for p in kv[0].split(".") if p.isdigit()]):
                    p = d.add_paragraph(style="List Bullet")
                    p.add_run(f"Form {qid} ({texts.get(qid, '')}): ").bold = True
                    p.add_run("; ".join(a["missing"]))
        except ValueError:
            pass
        out = io.BytesIO()
        d.save(out)
        return f"Bilgi-Talep-Listesi-{(m.get('code') or str(matter_id)).replace('/', '-')}.docx", out.getvalue()

    # ============================================================ özet
    def overview(self, matter_id: int) -> dict:
        f = self.get(matter_id)
        case = f["case"]
        docs = self.documents(matter_id)
        ev = self.evaluate(matter_id)
        matrix = ev.get("decision_matrix", []) if ev.get("ok") else []
        fv = self.form_view(matter_id)
        steps = [
            {"key": "belgeler", "label": "Müvekkil belgeleri yüklendi", "done": bool(docs)},
            {"key": "cikarim", "label": "Belgelerden olgular çıkarıldı", "done": bool(docs) and all(d["extract_status"] == "tamam" for d in docs)},
            {"key": "inceleme", "label": "Belgeler avukat tarafından incelendi", "done": bool(docs) and all(d["reviewed"] for d in docs)},
            {"key": "celiski", "label": "Çelişkiler giderildi", "done": not any(c["state"] == "open" for c in case["conflicts"])},
            {"key": "form", "label": "Form soruları yanıtlandı", "done": bool(fv.get("template")) and fv.get("counts", {}).get("open", 0) == 0},
            {"key": "kontrol", "label": "Form kontrolü temiz", "done": bool(f["check"] and f["check"].get("ready"))},
        ]
        return {
            "meta": {k: case[k] for k in ("as_of", "transaction_type", "technology_status", "turnover_year")},
            "scope": f["settings"].get("scope"), "thresholds_verified": f["settings"].get("thresholds_verified"),
            "registry": {"verified_on": self.registry["general_thresholds"]["verified_on"],
                         "valid_from": self.registry["general_thresholds"]["valid_from"],
                         "rules": {k: self.registry["general_thresholds"][k] for k in ("tr_total", "tr_each", "target_tr", "other_world")}},
            "parties": [{**p, "role_label": ROLE_LABEL.get(p["role"], p["role"])} for p in case["parties"]],
            "economic_units": case["economic_units"], "control_scenarios": case["control_scenarios"],
            "structure_locked": case.get("structure_locked", False),
            "conflicts": [{**c, "facts": [{"id": i, "value": _fmt(next((x["value"] for x in case["facts"] if x["id"] == i), "")),
                                          "source": next((x.get("refs", [{}])[0].get("source_id") for x in case["facts"] if x["id"] == i), "")}
                                         for i in c["fact_ids"]]} for c in case["conflicts"]],
            "questions": case["questions"], "documents": docs,
            "evaluation": {"ok": ev.get("ok"), "error": ev.get("error"), "warnings": ev.get("warnings", []),
                           "matrix": matrix, "group_variants": ev.get("group_variants", {}),
                           "readiness": (ev.get("preparation_workspace") or {}).get("readiness")},
            "form_counts": fv.get("counts", {}), "template": fv.get("template"),
            "check": f["check"], "steps": steps,
            "role_options": ROLE_LABEL, "fields": {k: v[0] for k, v in FIELDS.items()},
        }
