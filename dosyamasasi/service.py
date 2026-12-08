"""Çekirdek iş mantığı: e-postayı al → dosyaya bağla ya da yeni dosya aç → süre öner.

Bağlama sırası (tasarım raporundaki gibi):
  1. Kesin kurallar: büro dosya kodu, Kurum dosya no, aynı yazışma zinciri,
     aynı konu + ortak muhatap, öğrenilmiş adres/alan adı ipuçları.
  2. Kural yoksa BM25 ile en olası 3 dosya adayı.
  3. Gemini (hızlı model) adaylar arasından seçer ya da yeni dosya önerir; gerekçe yazar.
  4. Güven eşiğinin altındaki her karar onay kuyruğuna düşer. Süreler HİÇBİR ZAMAN
     onaysız takvime girmez.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .config import Config
from .db import Database, now_iso
from .profiles import Profiles
from .ai import ai_scope
from .mailparse import attachment_text, domain_of, tr_lower
from .search import BM25, tokens

log = logging.getLogger(__name__)

EMAIL_TYPES = {
    "muvekkil_talimati": "Müvekkil",
    "kurum_yazisi": "Kurum yazısı",
    "karsi_taraf": "Karşı taraf",
    "ic_yazisma": "İç yazışma",
    "mahkeme": "Mahkeme / tebligat",
    "bulten": "Bülten / önemsiz",
    "diger": "Diğer",
}
MATTER_TYPES = {
    "birlesme_devralma": "Birleşme-devralma",
    "sorusturma": "Soruşturma / önaraştırma",
    "uyum": "Uyum ve danışmanlık",
    "dava": "Dava takibi",
    "diger": "Diğer",
}
STAGES = {
    "birlesme_devralma": ["Ön değerlendirme", "Bildirim hazırlığı", "Kurum'a sunuldu",
                          "Eksiklik / ek bilgi", "Nihai inceleme (II. aşama)", "Karar", "Kapanış ve sonrası"],
    "sorusturma": ["Önaraştırma", "Soruşturma", "Yazılı savunma", "Sözlü savunma", "Karar", "Kapanış"],
    "uyum": ["Açık", "Görüş hazırlanıyor", "Görüş verildi", "Kapanış"],
    "dava": ["Dava açılacak", "Derdest", "İstinaf / temyiz", "Kesinleşti"],
    "diger": ["Açık", "Kapanış"],
}

TRIAGE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "email_type": {"type": "STRING", "enum": list(EMAIL_TYPES)},
        "important": {"type": "BOOLEAN"},
        "summary": {"type": "STRING"},
        "decision": {"type": "STRING", "enum": ["existing", "new", "none"]},
        "matter_ref": {"type": "STRING"},
        "confidence": {"type": "NUMBER"},
        "reason": {"type": "STRING"},
        "new_matter": {
            "type": "OBJECT",
            "properties": {
                "title": {"type": "STRING"},
                "client": {"type": "STRING"},
                "matter_type": {"type": "STRING", "enum": list(MATTER_TYPES)},
                "parties": {"type": "ARRAY", "items": {"type": "STRING"}},
                "kurum_no": {"type": "STRING"},
            },
        },
        "deadlines": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "due_date": {"type": "STRING"},
                    "relative_days": {"type": "INTEGER"},
                    "from_date": {"type": "STRING"},
                    "basis": {"type": "STRING"},
                    "kind": {"type": "STRING", "enum": ["firm", "watch"]},
                    "confidence": {"type": "NUMBER"},
                },
                "required": ["title"],
            },
        },
    },
    "required": ["email_type", "summary", "decision", "confidence", "reason"],
}

TRIAGE_SYSTEM = """Sen Türkiye'de rekabet hukuku alanında çalışan bir avukatlık bürosunun dosya asistanısın.
Görevin gelen bir e-postayı (ya da yazışma zincirini) sınıflandırmak ve doğru dosyaya yönlendirmek.

Kurallar:
- Yalnızca verilen metne dayan; tahmin ettiğin bilgiyi kesinmiş gibi yazma.
- decision="existing": e-posta adaylardan birine açıkça aitse; matter_ref adayın KODU olmalı.
- decision="new": yeni bir iş/talep başlatıyorsa (yeni işlem, yeni soruşturma, yeni danışmanlık sorusu, yeni dava).
- decision="none": bülten, reklam, toplantı daveti gibi dosyayla ilgisi olmayan iletiler.
- confidence 0-1 arası; emin değilsen düşük ver. Düşük güvenli kararlar avukat onayına gider.
- summary: Türkçe, tek satır, en fazla 160 karakter; kim, ne istedi/bildirdi, varsa süre.
- deadlines: yalnızca metinde açıkça geçen süreler. Tarih yazıyorsa due_date=YYYY-MM-DD.
  "tebliğden itibaren 15 gün" gibi göreli sürelerde relative_days ve from_date (biliniyorsa) doldur, due_date boş kalsın.
  Rekabet Kurulu'nun kendi karar süreleri gibi büroya değil Kurum'a ait süreler kind="watch".
- important: Kurum yazıları, müvekkil talimatları, karşı taraf yazışmaları, süre içeren iletiler önemlidir.
"""


def _clamp(x, lo=0.0, hi=1.0) -> float:
    try:
        return max(lo, min(hi, float(x)))
    except (TypeError, ValueError):
        return 0.0


def _parse_date(s: str) -> date | None:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


class Desk:
    def __init__(self, cfg: Config, db: Database, llm_provider: Callable[[], object | None] = lambda: None,
                 graph_provider: Callable[[], object | None] = lambda: None):
        self.cfg, self.db = cfg, db
        self.llm_provider = llm_provider
        self.graph_provider = graph_provider
        self.code_re = re.compile(cfg.app.matter_code_pattern)
        self.kurum_re = re.compile(cfg.app.kurum_no_pattern)
        self.attach_dir = cfg.app.data_path / "ekler"
        self._create_lock = threading.Lock()
        self.profiles = Profiles(db)

    # ================================================================ alım
    def ingest(self, m: dict) -> tuple[int, bool]:
        """İletiyi kaydeder. (email_id, yeni_mi) döner; yinelenenleri ayıklar."""
        dup = self.db.one("SELECT id FROM emails WHERE message_id=? OR content_hash=?",
                          [m["message_id"], m["content_hash"]])
        if dup:
            if m.get("graph_id"):
                self.db.execute("UPDATE emails SET graph_id=? WHERE id=? AND graph_id IS NULL", [m["graph_id"], dup["id"]])
            return dup["id"], False
        eid = self.db.insert("emails", {
            "message_id": m["message_id"], "graph_id": m.get("graph_id"),
            "conversation_id": m.get("conversation_id", ""), "thread_key": self._thread_key(m),
            "in_reply_to": m.get("in_reply_to", ""), "refs": " ".join(m.get("refs", [])),
            "norm_subject": m["norm_subject"], "subject": m.get("subject", ""),
            "from_addr": m.get("from_addr", ""), "from_name": m.get("from_name", ""),
            "to_addrs": ",".join(m.get("to_addrs", [])), "cc_addrs": ",".join(m.get("cc_addrs", [])),
            "sent_at": m.get("sent_at", ""), "body_text": (m.get("body_text") or "")[:200_000],
            "clean_text": m["clean_text"], "bulk": 1 if m.get("bulk") else 0,
            "source": m.get("source", "archive"), "origin": m.get("origin", ""),
            "content_hash": m["content_hash"], "created_at": now_iso(),
        })
        for a in m.get("attachments", []):
            self._save_attachment(eid, a)
        return eid, True

    def _thread_key(self, m: dict) -> str:
        cid = m.get("conversation_id")
        if cid:
            r = self.db.one("SELECT thread_key FROM emails WHERE conversation_id=? LIMIT 1", [cid])
            if r:
                return r["thread_key"]
        ids = [x for x in [*m.get("refs", []), m.get("in_reply_to", "")] if x]
        for mid in ids:
            r = self.db.one("SELECT thread_key FROM emails WHERE message_id=?", [mid])
            if r:
                return r["thread_key"]
        if ids:
            return ids[0]
        # Bu ileti, daha önce alınmış yanıtların kökü olabilir
        r = self.db.one("SELECT thread_key FROM emails WHERE in_reply_to=? OR thread_key=? LIMIT 1",
                        [m["message_id"], m["message_id"]])
        if r:
            return r["thread_key"]
        return f"conv:{cid}" if cid else m["message_id"]

    def _save_attachment(self, eid: int, a: dict):
        data: bytes = a.get("data") or b""
        fname = re.sub(r"[^\w.\- ]", "_", a.get("filename") or "ek")[:120] or "ek"
        folder = self.attach_dir / str(eid)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / fname
        path.write_bytes(data)
        self.db.insert("attachments", {
            "email_id": eid, "filename": a.get("filename") or fname, "content_type": a.get("content_type", ""),
            "size": len(data), "path": str(path),
            "text": attachment_text(fname, a.get("content_type", ""), data),
        })

    # ================================================================ yardımcılar
    def _firm(self, addr: str) -> bool:
        return domain_of(addr) in self.cfg.app.firm_domains

    def counterparts(self, e: dict) -> list[str]:
        addrs = [e["from_addr"], *filter(None, (e.get("to_addrs") or "").split(",")),
                 *filter(None, (e.get("cc_addrs") or "").split(","))]
        seen, out = set(), []
        for a in addrs:
            a = a.strip().lower()
            if a and a not in seen and not self._firm(a):
                seen.add(a)
                out.append(a)
        return out

    def _open_matter_ids(self) -> list[int]:
        return [r["id"] for r in self.db.query("SELECT id FROM matters WHERE status='acik'")]

    # ================================================================ kurallar
    def rule_match(self, e: dict) -> tuple[int, str, float] | None:
        text = f"{e['subject']}\n{(e.get('clean_text') or '')[:4000]}"

        prof = self.profiles.by_origin(e.get("origin") or "")
        if prof:
            return prof["matter_id"], f"kural: Outlook klasörü ({prof['name']})", 0.99

        codes = {f"{a}/{b}" for a, b in self.code_re.findall(text)} if self.code_re.groups >= 2 \
            else set(self.code_re.findall(text))
        hits = {r["id"] for c in codes for r in self.db.query("SELECT id FROM matters WHERE code=?", [c])}
        if len(hits) == 1:
            return hits.pop(), "kural: dosya kodu", 0.99

        nums = set(self.kurum_re.findall(text))
        hits = {r["id"] for n in nums for r in self.db.query("SELECT id FROM matters WHERE kurum_no=?", [n])}
        if len(hits) == 1:
            return hits.pop(), "kural: Kurum dosya no", 0.97

        addrs = [a for a in [e.get("from_addr") or ""] + (e.get("to_addrs") or "").split(",") +
                 (e.get("cc_addrs") or "").split(",") if a]
        prof = self.profiles.filter_match(addrs, f"{e['subject']}\n{e.get('body_text') or ''}",
                                          set(self._open_matter_ids()))
        if prof:
            return prof["matter_id"], f"kural: müvekkil profili ({prof['name']})", 0.95

        r = self.db.one("SELECT matter_id FROM emails WHERE thread_key=? AND matter_id IS NOT NULL AND id<>? "
                        "ORDER BY sent_at DESC LIMIT 1", [e["thread_key"], e["id"]])
        if r:
            return r["matter_id"], "kural: aynı yazışma zinciri", 0.95

        cps = set(self.counterparts(e))
        if len(e.get("norm_subject") or "") >= 8 and cps:
            for r in self.db.query("SELECT matter_id, from_addr, to_addrs, cc_addrs FROM emails WHERE norm_subject=? "
                                   "AND matter_id IS NOT NULL AND id<>? ORDER BY sent_at DESC LIMIT 20",
                                   [e["norm_subject"], e["id"]]):
                if cps & set(self.counterparts(r)):
                    return r["matter_id"], "kural: aynı konu ve muhatap", 0.9

        open_ids = set(self._open_matter_ids())
        if cps:
            addr_hits = {r["matter_id"] for a in cps for r in
                         self.db.query("SELECT matter_id FROM hints WHERE kind='adres' AND value=?", [a])} & open_ids
            if len(addr_hits) == 1:
                return addr_hits.pop(), "kural: öğrenilmiş adres", 0.9
            doms = {domain_of(a) for a in cps} - set(self.cfg.app.generic_domains)
            dom_hits = {r["matter_id"] for d in doms for r in
                        self.db.query("SELECT matter_id FROM hints WHERE kind='alan' AND value=?", [d])} & open_ids
            if len(dom_hits) == 1:
                return dom_hits.pop(), "kural: müvekkil alan adı", 0.86
        return None

    # ================================================================ adaylar
    def matter_profile(self, m: dict) -> str:
        parts = [m["code"] or "", m["title"], m["client"], m["kurum_no"] or "", m["keywords"] or "",
                 MATTER_TYPES.get(m["matter_type"], "")]
        for p in self.db.query("SELECT name, aliases FROM parties WHERE matter_id=?", [m["id"]]):
            parts += [p["name"], p["aliases"] or ""]
        for r in self.db.query("SELECT subject, summary FROM emails WHERE matter_id=? ORDER BY sent_at DESC LIMIT 12", [m["id"]]):
            parts += [r["subject"] or "", r["summary"] or ""]
        return "\n".join(parts)

    def candidates(self, e: dict, k: int = 3, include_closed: bool = False) -> list[dict]:
        # Yapay zekâsı kapatılmış dosyalar yapay zekâya aday olarak bile gösterilmez
        where = "WHERE COALESCE(ai_blocked,0)=0" + ("" if include_closed else " AND status='acik'")
        matters = self.db.query(f"SELECT * FROM matters {where}")
        if not matters:
            return []
        idx = BM25([(m["id"], self.matter_profile(m)) for m in matters])
        q = f"{e['subject']} {e.get('from_name', '')} {(e.get('clean_text') or '')[:2500]}"
        by_id = {m["id"]: m for m in matters}
        return [{**by_id[mid], "score": round(s, 2)} for mid, s in idx.search(q, k)]

    # ================================================================ yönlendirme
    def route(self, email_id: int, mode: str = "live") -> dict:
        e = self.db.one("SELECT * FROM emails WHERE id=?", [email_id])
        if not e:
            raise KeyError(email_id)
        if e["bulk"]:
            self.db.update("emails", email_id, {"email_type": "bulten", "routed": 1, "important": 0})
            return {"decision": "none", "reason": "toplu ileti / bülten"}

        rule = self.rule_match(e)
        llm = self.llm_provider()
        if rule:
            mid, method, conf = rule
            self.link(email_id, mid, method, conf)
            res = {"decision": "existing", "matter_id": mid, "method": method, "confidence": conf}
            if llm and mode == "live":
                try:
                    with ai_scope(matter_id=mid, task="e-posta özeti ve süre tespiti"):
                        tri = self._triage(llm, e, [self.db.one("SELECT * FROM matters WHERE id=?", [mid])], mode)
                    self._apply_meta(e, tri)
                    self._add_deadlines(e, tri.get("deadlines") or [], mid)
                except Exception as ex:
                    log.warning("Özetleme başarısız (%s): %s", email_id, ex)
                    self._fallback_meta(e)
            else:
                self._fallback_meta(e)
                if mode == "live":
                    self._regex_deadlines(e, mid)
            self.db.update("emails", email_id, {"routed": 1})
            return res

        cands = self.candidates(e, include_closed=(mode == "archive"))
        if llm:
            try:
                with ai_scope(task="e-postayı dosyaya bağlama" + (" (arşiv)" if mode == "archive" else "")):
                    tri = self._triage(llm, e, cands, mode)
            except Exception as ex:
                log.warning("Gemini triage başarısız (%s): %s — sezgisel yönteme dönülüyor", email_id, ex)
                tri = self._heuristic(e, cands)
        else:
            tri = self._heuristic(e, cands)
        return self._apply(e, tri, cands, mode)

    def _email_block(self, e: dict, max_body: int = 6000) -> str:
        atts = self.db.query("SELECT filename, text FROM attachments WHERE email_id=?", [e["id"]])
        att_lines = "\n".join(f"- {a['filename']}: {(a['text'] or '')[:1200]}" for a in atts) or "(yok)"
        return (f"Kimden: {e['from_name']} <{e['from_addr']}>\nKime: {e['to_addrs']}\nBilgi: {e['cc_addrs']}\n"
                f"Tarih: {e['sent_at']}\nKonu: {e['subject']}\n\nMetin:\n{(e['clean_text'] or '')[:max_body]}\n\n"
                f"Ekler:\n{att_lines}")

    def _thread_block(self, e: dict) -> str:
        rows = self.db.query("SELECT * FROM emails WHERE thread_key=? ORDER BY sent_at", [e["thread_key"]])
        if len(rows) <= 1:
            return self._email_block(e)
        head = "\n".join(f"- {r['sent_at'][:10]} {r['from_addr']}: {r['subject']}" for r in rows[:30])
        return (f"Zincirde {len(rows)} ileti var:\n{head}\n\n=== İlk ileti ===\n{self._email_block(rows[0], 4000)}"
                f"\n\n=== Son ileti ===\n{self._email_block(rows[-1], 2500)}")

    def _triage(self, llm, e: dict, cands: list[dict], mode: str) -> dict:
        cand_txt = "\n".join(
            f"- KOD {c['code']}: {c['title']} | müvekkil: {c['client']} | tür: {MATTER_TYPES.get(c['matter_type'], '')}"
            f" | aşama: {c['stage']} | Kurum no: {c['kurum_no'] or '-'}"
            for c in cands if c) or "(aday yok)"
        mode_note = ("Bu, büronun GEÇMİŞ arşivinden bir yazışma zinciridir: süre çıkarma (deadlines boş kalsın)."
                     if mode == "archive" else f"Bugünün tarihi: {date.today().isoformat()}.")
        body = self._thread_block(e) if mode == "archive" else self._email_block(e)
        prompt = (f"{mode_note}\nBüro alan adları: {', '.join(self.cfg.app.firm_domains) or '-'}\n\n"
                  f"Aday dosyalar:\n{cand_txt}\n\n=== E-POSTA ===\n{body}")
        return llm.generate_json(prompt, TRIAGE_SCHEMA, model="fast", system=TRIAGE_SYSTEM)

    def _heuristic(self, e: dict, cands: list[dict]) -> dict:
        """Gemini bağlı değilken: BM25 skoruna göre öneri (hep onaya düşer)."""
        etype = self._guess_type(e)
        if cands and cands[0]["score"] >= 4 and (len(cands) == 1 or cands[0]["score"] >= 1.5 * cands[1]["score"]):
            return {"email_type": etype, "decision": "existing", "matter_ref": cands[0]["code"],
                    "confidence": 0.6, "reason": "Metin benzerliği (Gemini bağlı değil)", "summary": ""}
        return {"email_type": etype, "decision": "new", "confidence": 0.5, "summary": "",
                "reason": "Eşleşen dosya bulunamadı (Gemini bağlı değil)",
                "new_matter": {"title": e["subject"] or "(konusuz)", "client": e["from_name"] or e["from_addr"],
                               "matter_type": "diger", "parties": []}}

    def _guess_type(self, e: dict) -> str:
        d = domain_of(e["from_addr"])
        if d.endswith("rekabet.gov.tr"):
            return "kurum_yazisi"
        if d.endswith("uyap.gov.tr") or "tebligat" in tr_lower(e["subject"] or ""):
            return "mahkeme"
        if self._firm(e["from_addr"]) and not self.counterparts(e):
            return "ic_yazisma"
        return "diger"

    def _fallback_meta(self, e: dict):
        if not e.get("email_type"):
            t = self._guess_type(e)
            self.db.update("emails", e["id"], {"email_type": t, "important": 1 if t in ("kurum_yazisi", "mahkeme") else 0})

    def _apply_meta(self, e: dict, tri: dict):
        etype = tri.get("email_type") if tri.get("email_type") in EMAIL_TYPES else self._guess_type(e)
        self.db.update("emails", e["id"], {
            "email_type": etype, "summary": (tri.get("summary") or "")[:300],
            "important": 1 if tri.get("important") else 0,
        })

    def _apply(self, e: dict, tri: dict, cands: list[dict], mode: str) -> dict:
        self._apply_meta(e, tri)
        conf = _clamp(tri.get("confidence"))
        decision = tri.get("decision")
        reason = tri.get("reason", "")
        by_code = {c["code"]: c for c in cands}
        result = {"decision": decision, "confidence": conf, "reason": reason}

        if decision == "existing" and tri.get("matter_ref") in by_code:
            mid = by_code[tri["matter_ref"]]["id"]
            if conf >= self.cfg.app.auto_link_threshold or (mode == "archive" and conf >= 0.7):
                self.link(e["id"], mid, "yapay zekâ", conf, whole_thread=(mode == "archive"))
                result.update(matter_id=mid, applied=True)
            else:
                self._suggest("link", e, mid, conf, reason,
                              {"matter_id": mid, "alternatives": [c["id"] for c in cands if c["id"] != mid]})
                result.update(matter_id=mid, applied=False)
        elif decision in ("new", "existing"):
            nm = tri.get("new_matter") or {}
            if not nm.get("title"):
                nm["title"] = e["subject"] or "(konusuz)"
            etype = tri.get("email_type")
            # Model aday listesinde olmayan bir kod döndürdüyse (uydurma) asla kendiliğinden dosya açma
            auto = decision == "new" and (
                (mode == "archive" and conf >= 0.6 and etype != "bulten") or (
                    mode == "live" and self.cfg.app.auto_create_matters and conf >= self.cfg.app.auto_create_threshold
                    and etype in ("muvekkil_talimati", "kurum_yazisi", "mahkeme", "karsi_taraf")))
            if decision == "existing":
                reason = f"Model listede olmayan bir dosya kodu verdi ({tri.get('matter_ref')}); kontrol edin. {reason}"
            if auto:
                mid = self._create_or_reuse(nm, e, mode)
                self.link(e["id"], mid, "yapay zekâ (yeni dosya)", conf, whole_thread=(mode == "archive"))
                result.update(matter_id=mid, applied=True, created=True)
            elif mode == "live":
                self._suggest("new_matter", e, None, conf, reason, {"new_matter": nm,
                              "alternatives": [c["id"] for c in cands]})
                result.update(applied=False)
        if mode == "live":
            self._add_deadlines(e, tri.get("deadlines") or [], result.get("matter_id") if result.get("applied") else None)
            if not self.llm_provider():
                self._regex_deadlines(e, result.get("matter_id") if result.get("applied") else None)
        self.db.update("emails", e["id"], {"routed": 1, "confidence": conf})
        return result

    # ================================================================ dosya işlemleri
    def next_code(self, year: int) -> str:
        rows = self.db.query("SELECT code FROM matters WHERE code LIKE ?", [f"{year}/%"])
        nums = [int(r["code"].split("/")[1]) for r in rows if r["code"] and r["code"].split("/")[1].isdigit()]
        return f"{year}/{(max(nums) + 1 if nums else 1):03d}"

    def create_matter(self, data: dict, created_by: str = "user", verified: bool = True,
                      opened_at: str | None = None, status: str = "acik") -> int:
        mtype = data.get("matter_type") if data.get("matter_type") in MATTER_TYPES else "diger"
        opened = opened_at or now_iso()
        with self._create_lock:
            code = data.get("code") or self.next_code(int(opened[:4]))
            mid = self.db.insert("matters", {
                "code": code, "title": data.get("title") or "(adsız dosya)", "client": data.get("client", ""),
                "matter_type": mtype, "stage": data.get("stage") or STAGES[mtype][0], "status": status,
                "responsible": data.get("responsible", ""), "kurum_no": data.get("kurum_no", ""),
                "opened_at": opened, "last_activity": opened, "created_by": created_by,
                "verified": 1 if verified else 0, "keywords": data.get("keywords", ""), "notes": data.get("notes", ""),
            })
        for p in data.get("parties") or []:
            name = p if isinstance(p, str) else p.get("name", "")
            if name:
                self.db.insert("parties", {"matter_id": mid, "name": name,
                                           "role": "" if isinstance(p, str) else p.get("role", "")})
        return mid

    def _create_or_reuse(self, nm: dict, e: dict, mode: str) -> int:
        """Aynı içe aktarma sırasında aynı iş için ikinci dosya açılmasın."""
        with self._create_lock:
            client = tr_lower(nm.get("client") or "")
            title_t = set(tokens(nm.get("title", "")))
            for m in self.db.query("SELECT id, title, client FROM matters WHERE created_by='ai' AND verified=0"):
                if client and tr_lower(m["client"]) == client:
                    other = set(tokens(m["title"]))
                    if title_t and len(title_t & other) / max(1, len(title_t | other)) >= 0.5:
                        return m["id"]
            opened = e["sent_at"] or now_iso()
            status = "acik"
            if mode == "archive":
                last = self.db.one("SELECT MAX(sent_at) AS s FROM emails WHERE thread_key=?", [e["thread_key"]])["s"] or opened
                try:
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(last)
                    if age.days > self.cfg.app.archive_after_days:
                        status = "arsiv"
                except ValueError:
                    pass
        # create_matter kendi kilidini alır; arşivde _apply sıralı çalıştığı için yarış yok
        return self.create_matter(nm, created_by="ai", verified=False, opened_at=opened, status=status)

    def link(self, email_id: int, matter_id: int, method: str, conf: float, whole_thread: bool = True):
        e = self.db.one("SELECT thread_key, sent_at FROM emails WHERE id=?", [email_id])
        self.db.execute("UPDATE emails SET matter_id=?, link_method=?, confidence=? WHERE id=?",
                        [matter_id, method, conf, email_id])
        if whole_thread and e:
            self.db.execute("UPDATE emails SET matter_id=?, link_method=?, confidence=?, routed=1 "
                            "WHERE thread_key=? AND matter_id IS NULL",
                            [matter_id, "kural: aynı yazışma zinciri", conf, e["thread_key"]])
        self.db.execute("UPDATE deadlines SET matter_id=? WHERE email_id=? AND matter_id IS NULL", [matter_id, email_id])
        last = self.db.one("SELECT MAX(sent_at) AS s FROM emails WHERE matter_id=?", [matter_id])["s"]
        self.db.execute("UPDATE matters SET last_activity=? WHERE id=?", [last, matter_id])

    def learn(self, email_id: int, matter_id: int):
        """Avukatın onayı/düzeltmesi sonraki tahminleri iyileştirir: muhatap adresini ve alan adını öğren."""
        e = self.db.one("SELECT * FROM emails WHERE id=?", [email_id])
        for addr in self.counterparts(e):
            self._hint(matter_id, "adres", addr)
            d = domain_of(addr)
            if d and d not in self.cfg.app.generic_domains:
                self._hint(matter_id, "alan", d)

    def _hint(self, mid: int, kind: str, value: str):
        if not self.db.one("SELECT id FROM hints WHERE matter_id=? AND kind=? AND value=?", [mid, kind, value]):
            self.db.insert("hints", {"matter_id": mid, "kind": kind, "value": value})

    def _suggest(self, kind: str, e: dict, matter_id, conf: float, reason: str, payload: dict):
        if self.db.one("SELECT id FROM suggestions WHERE email_id=? AND kind=? AND status='pending'", [e["id"], kind]):
            return
        self.db.insert("suggestions", {"kind": kind, "email_id": e["id"], "matter_id": matter_id,
                                       "payload": json.dumps(payload, ensure_ascii=False), "confidence": conf,
                                       "reason": reason, "status": "pending", "created_at": now_iso()})

    # ================================================================ süreler
    def _add_deadlines(self, e: dict, items: list[dict], matter_id):
        today = date.today()
        sent = _parse_date(e["sent_at"]) or today
        for d in items:
            due = _parse_date(d.get("due_date", ""))
            rule = ""
            if not due and d.get("relative_days"):
                start = _parse_date(d.get("from_date", "")) or sent
                due = start + timedelta(days=int(d["relative_days"]))
                rule = f"{start.strftime('%d.%m.%Y')} + {int(d['relative_days'])} gün" + \
                       ("" if d.get("from_date") else " (başlangıç: e-posta tarihi — tebliğ tarihini kontrol edin)")
            if not due or due < today:
                continue
            warning = "Son gün hafta sonuna denk geliyor; sürenin uzayıp uzamadığını kontrol edin." if due.weekday() >= 5 else ""
            if self.db.one("SELECT id FROM deadlines WHERE email_id=? AND due_date=? AND title=?",
                           [e["id"], due.isoformat(), d.get("title", "")]):
                continue
            # aynı dosyada aynı güne düşen benzer süre zaten varsa (zincirdeki alıntılar) yineleme
            if matter_id and any(
                    len(set(tokens(x["title"])) & set(tokens(d.get("title", "")))) >= 1
                    for x in self.db.query("SELECT title FROM deadlines WHERE matter_id=? AND due_date=? "
                                           "AND status<>'reddedildi'", [matter_id, due.isoformat()])):
                continue
            self.db.insert("deadlines", {
                "matter_id": matter_id, "email_id": e["id"], "title": (d.get("title") or "Süre")[:200],
                "due_date": due.isoformat(), "kind": d.get("kind") if d.get("kind") in ("firm", "watch") else "firm",
                "status": "oneri", "basis": d.get("basis") or f"{e['from_name'] or e['from_addr']} · {e['sent_at'][:10]}",
                "rule": rule or "Metinde açık tarih", "warning": warning,
                "confidence": _clamp(d.get("confidence", 0.7)), "created_at": now_iso(),
            })

    _REL = re.compile(r"(\d{1,3})\s*(?:\([^)]{1,20}\))?\s*(?:iş\s+)?gün(?:lük)?\s*(?:içinde|içerisinde|süre)", re.IGNORECASE)

    def _regex_deadlines(self, e: dict, matter_id):
        m = self._REL.search(e["clean_text"] or "")
        if m and 1 <= int(m.group(1)) <= 120:
            self._add_deadlines(e, [{"title": "E-postada belirtilen süre", "relative_days": int(m.group(1)),
                                     "basis": f"“{m.group(0)}”", "confidence": 0.4}], matter_id)

    def approve_deadline(self, did: int, edits: dict | None = None) -> dict:
        d = self.db.one("SELECT * FROM deadlines WHERE id=?", [did])
        if not d:
            raise KeyError(did)
        upd = {k: v for k, v in (edits or {}).items() if k in ("title", "due_date", "kind", "matter_id")}
        upd["status"] = "onayli"
        self.db.update("deadlines", did, upd)
        d.update(upd)
        graph = self.graph_provider()
        if graph and d.get("kind") == "firm":
            try:
                m = self.db.one("SELECT code, title FROM matters WHERE id=?", [d["matter_id"]]) if d["matter_id"] else None
                ev = graph.create_deadline_event(d, m)
                self.db.update("deadlines", did, {"outlook_event_id": ev})
                d["outlook_event_id"] = ev
            except Exception as ex:
                log.warning("Outlook takvimine yazılamadı: %s", ex)
                d["outlook_error"] = str(ex)
        return d

    def set_deadline_status(self, did: int, status: str):
        if status not in ("reddedildi", "tamamlandi", "oneri", "onayli"):
            raise ValueError(status)
        self.db.update("deadlines", did, {"status": status})

    # ================================================================ onay kuyruğu
    def resolve_suggestion(self, sid: int, action: str, matter_id: int | None = None, new_matter: dict | None = None) -> dict:
        s = self.db.one("SELECT * FROM suggestions WHERE id=?", [sid])
        if not s or s["status"] != "pending":
            raise KeyError(sid)
        payload = json.loads(s["payload"] or "{}")
        res: dict = {"action": action}
        if action == "reject":
            self.db.update("suggestions", sid, {"status": "rejected", "resolved_at": now_iso()})
            self.db.update("emails", s["email_id"], {"link_method": "reddedildi"})
            return res
        if action == "approve":
            if s["kind"] == "link":
                mid = payload["matter_id"]
            else:
                nm = {**payload.get("new_matter", {}), **(new_matter or {})}
                mid = self.create_matter(nm, created_by="user", verified=True)
                res["created"] = mid
            status = "approved"
        elif action == "correct":
            if matter_id:
                mid = matter_id
            else:
                mid = self.create_matter(new_matter or payload.get("new_matter", {}), created_by="user")
                res["created"] = mid
            status = "corrected"
        else:
            raise ValueError(action)
        self.link(s["email_id"], mid, "avukat onayı" if action == "approve" else "avukat düzeltmesi", 1.0)
        self.learn(s["email_id"], mid)
        self.db.update("suggestions", sid, {"status": status, "resolved_at": now_iso(),
                                            "resolution": json.dumps({"matter_id": mid})})
        res["matter_id"] = mid
        return res

    def relink_email(self, email_id: int, matter_id: int):
        self.link(email_id, matter_id, "avukat düzeltmesi", 1.0, whole_thread=False)
        self.learn(email_id, matter_id)
        self.db.execute("UPDATE suggestions SET status='corrected', resolved_at=? WHERE email_id=? AND status='pending'",
                        [now_iso(), email_id])

    def verify_matter(self, mid: int, edits: dict | None = None):
        """Dosyayı günceller; 'verify': true gelirse (ya da düzenleme yoksa) doğrulanmış işaretler."""
        edits = edits or {}
        upd = {k: v for k, v in edits.items()
               if k in ("title", "client", "matter_type", "stage", "status", "responsible", "kurum_no", "keywords", "notes")}
        if upd.get("matter_type") and upd["matter_type"] not in MATTER_TYPES:
            raise ValueError("geçersiz iş türü")
        if upd.get("status") and upd["status"] not in ("acik", "kapali", "arsiv"):
            raise ValueError("geçersiz durum")
        if edits.get("verify") or not upd:
            upd["verified"] = 1
        if upd.get("status") in ("kapali", "arsiv"):
            upd["closed_at"] = now_iso()
        if not self.db.one("SELECT id FROM matters WHERE id=?", [mid]):
            raise KeyError(mid)
        self.db.update("matters", mid, upd)

    # ================================================================ toplu işleme
    def process_unrouted(self, mode: str = "live", limit: int = 500) -> int:
        rows = self.db.query("SELECT id FROM emails WHERE routed=0 AND source<>'archive' ORDER BY sent_at LIMIT ?", [limit]) \
            if mode == "live" else []
        for r in rows:
            try:
                self.route(r["id"], "live")
            except Exception as ex:
                log.exception("Yönlendirme hatası %s: %s", r["id"], ex)
        return len(rows)

    def import_archive(self, path: str, use_llm: bool = True, progress: Callable[[dict], None] | None = None) -> dict:
        from .importers import ImportStats, archive_size_hint, iter_archive
        st = {"faz": "okunuyor", "dosya_sayisi": archive_size_hint(path), "okunan": 0, "yeni": 0,
              "zincir": 0, "islenen_zincir": 0, "bagli": 0, "yeni_dosya": 0, "dosyasiz": 0,
              "baslangic": now_iso(), "bitis": None, "hata": None}
        emit = progress or (lambda s: None)
        stats = ImportStats()
        try:
            for m in iter_archive(path, stats):
                m["source"] = "archive"
                _, new = self.ingest(m)
                st["okunan"] = stats.read
                st["yeni"] += 1 if new else 0
                if stats.read % 200 == 0:
                    emit(st)
            st["atlanan"] = stats.skipped
            st["okuma_hatasi"] = stats.errors
            threads = [r["thread_key"] for r in self.db.query(
                "SELECT thread_key, MIN(sent_at) AS s FROM emails WHERE routed=0 AND source='archive' "
                "GROUP BY thread_key ORDER BY s")]
            st.update(faz="dosyalara dağıtılıyor", zincir=len(threads))
            emit(st)
            llm = self.llm_provider() if use_llm else None
            workers = max(1, self.cfg.app.archive_workers)
            pending_llm: list[dict] = []

            def flush():
                if not pending_llm:
                    return
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    results = list(ex.map(lambda item: self._safe_triage(llm, item["e"], item["cands"]), pending_llm))
                for item, tri in zip(pending_llm, results):
                    if tri is None:
                        st["dosyasiz"] += 1
                        self.db.execute("UPDATE emails SET routed=1 WHERE thread_key=?", [item["e"]["thread_key"]])
                        continue
                    # adayları güncel durumla yeniden kontrol et (bu toplu işte açılan dosyalar)
                    r = self._apply(item["e"], tri, item["cands"], "archive")
                    if r.get("created"):
                        st["yeni_dosya"] += 1
                    elif r.get("applied"):
                        st["bagli"] += 1
                    else:
                        st["dosyasiz"] += 1
                    self.db.execute("UPDATE emails SET routed=1 WHERE thread_key=?", [item["e"]["thread_key"]])
                pending_llm.clear()

            for tk in threads:
                rows = self.db.query("SELECT * FROM emails WHERE thread_key=? ORDER BY sent_at", [tk])
                if not rows:
                    continue
                st["islenen_zincir"] += 1
                if all(r["bulk"] for r in rows):
                    self.db.execute("UPDATE emails SET routed=1, email_type='bulten' WHERE thread_key=?", [tk])
                    continue
                hit = None
                for r in rows:
                    hit = self.rule_match(r)
                    if hit:
                        break
                if hit:
                    self.link(rows[0]["id"], hit[0], hit[1], hit[2])
                    self.db.execute("UPDATE emails SET routed=1 WHERE thread_key=?", [tk])
                    st["bagli"] += 1
                elif llm:
                    e = next((r for r in rows if not r["bulk"]), rows[0])
                    pending_llm.append({"e": e, "cands": self.candidates(e, include_closed=True)})
                    if len(pending_llm) >= workers * 4:
                        flush()
                else:
                    self.db.execute("UPDATE emails SET routed=1 WHERE thread_key=?", [tk])
                    st["dosyasiz"] += 1
                if st["islenen_zincir"] % 25 == 0:
                    emit(st)
            flush()
            st["faz"] = "tamamlandı"
        except Exception as ex:
            log.exception("Arşiv içe aktarma hatası")
            st["hata"] = str(ex)
            st["faz"] = "hata"
        st["bitis"] = now_iso()
        emit(st)
        return st

    def _safe_triage(self, llm, e, cands):
        try:
            return self._triage(llm, e, cands, "archive")
        except Exception as ex:
            log.warning("Arşiv triage hatası (%s): %s", e["id"], ex)
            return None
