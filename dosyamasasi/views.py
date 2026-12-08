"""Okuma tarafı: brifing, portföy, dosya sayfası, kaynaklı soru-cevap, bilgi bankası, çıkarım."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from .db import now_iso
from .ai import ai_scope
from .search import BM25
from .service import EMAIL_TYPES, MATTER_TYPES, STAGES, Desk

ASK_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "answer": {"type": "STRING"},
        "citations": {"type": "ARRAY", "items": {"type": "INTEGER"}},
        "found": {"type": "BOOLEAN"},
    },
    "required": ["answer", "citations", "found"],
}
ASK_SYSTEM = """Bir rekabet hukuku bürosunun araştırma asistanısın. YALNIZCA verilen numaralı kaynaklara dayanarak
Türkçe ve kısa cevap ver. Her iddianın sonunda kaynağı [n] biçiminde göster ve citations listesine ekle.
Kaynaklarda cevap yoksa found=false yap ve "Kaynaklarda bunun cevabını bulamadım." yaz; tahmin yürütme."""

MA_SCHEMA = {
    "type": "OBJECT",
    "properties": {k: {"type": "OBJECT", "properties": {"value": {"type": "STRING"}, "source": {"type": "INTEGER"}}}
                   for k in ["islem_taraflari", "islem_turu", "kontrolun_niteligi", "turkiye_cirolari", "dunya_cirolari",
                             "esik_degerlendirmesi", "etkilenen_pazarlar", "ortusme_turu", "diger_yetki_alanlari",
                             "kapanis_hedefi"]},
}
MA_LABELS = {
    "islem_taraflari": "İşlem tarafları", "islem_turu": "İşlem türü", "kontrolun_niteligi": "Kontrolün niteliği",
    "turkiye_cirolari": "Türkiye cirosu", "dunya_cirolari": "Dünya cirosu", "esik_degerlendirmesi": "Eşik değerlendirmesi",
    "etkilenen_pazarlar": "Etkilenen pazarlar", "ortusme_turu": "Örtüşme türü",
    "diger_yetki_alanlari": "Diğer yetki alanları", "kapanis_hedefi": "Kapanış hedefi",
}


def _days_left(d: str) -> int:
    return (date.fromisoformat(d) - date.today()).days


class Views:
    def __init__(self, desk: Desk):
        self.desk, self.db = desk, desk.db

    # ---------------------------------------------------------------- brifing
    def briefing(self) -> dict:
        today = date.today()
        horizon = (today + timedelta(days=7)).isoformat()
        deadlines = self.db.query(
            "SELECT d.*, m.code, m.title AS matter_title FROM deadlines d LEFT JOIN matters m ON m.id=d.matter_id "
            "WHERE d.status='onayli' AND d.due_date<=? ORDER BY d.due_date", [horizon])
        for d in deadlines:
            d["days_left"] = _days_left(d["due_date"])
        since = (datetime.now(timezone.utc) - timedelta(hours=36)).replace(microsecond=0).isoformat()
        mails = self.db.query(
            "SELECT e.id, e.subject, e.from_name, e.from_addr, e.sent_at, e.summary, e.email_type, e.confidence, "
            "e.link_method, e.matter_id, m.code, m.title AS matter_title FROM emails e "
            "LEFT JOIN matters m ON m.id=e.matter_id WHERE e.source<>'archive' AND e.important=1 AND e.sent_at>=? "
            "ORDER BY e.sent_at DESC LIMIT 30", [since])
        for m in mails:
            m["type_label"] = EMAIL_TYPES.get(m["email_type"], "")
        counts = self.db.one("SELECT COUNT(*) AS n FROM emails WHERE source<>'archive' AND sent_at>=?", [since])
        return {
            "today": today.isoformat(),
            "deadlines": deadlines,
            "emails": mails,
            "email_count_36h": counts["n"] if counts else 0,
            "queue": self.queue(),
            "last_sync": self.db.kv_get("last_sync"),
        }

    def queue(self) -> list[dict]:
        out = []
        for s in self.db.query(
                "SELECT s.*, e.subject, e.from_name, e.from_addr, e.sent_at, e.summary FROM suggestions s "
                "LEFT JOIN emails e ON e.id=s.email_id WHERE s.status='pending' ORDER BY s.created_at DESC LIMIT 100"):
            p = json.loads(s["payload"] or "{}")
            item = {"type": "suggestion", "id": s["id"], "kind": s["kind"], "confidence": s["confidence"],
                    "reason": s["reason"], "email": {"id": s["email_id"], "subject": s["subject"],
                                                    "from": s["from_name"] or s["from_addr"], "sent_at": s["sent_at"],
                                                    "summary": s["summary"]}}
            if s["kind"] == "link":
                m = self.db.one("SELECT id, code, title FROM matters WHERE id=?", [p.get("matter_id")])
                item["matter"] = m
                item["alternatives"] = self.db.query(
                    f"SELECT id, code, title FROM matters WHERE id IN ({','.join('?' * len(p.get('alternatives', [])))})",
                    p["alternatives"]) if p.get("alternatives") else []
            else:
                item["new_matter"] = p.get("new_matter", {})
                item["alternatives"] = self.db.query(
                    f"SELECT id, code, title FROM matters WHERE id IN ({','.join('?' * len(p.get('alternatives', [])))})",
                    p["alternatives"]) if p.get("alternatives") else []
            out.append(item)
        for d in self.db.query(
                "SELECT d.*, m.code, m.title AS matter_title FROM deadlines d LEFT JOIN matters m ON m.id=d.matter_id "
                "WHERE d.status='oneri' ORDER BY d.due_date"):
            d["days_left"] = _days_left(d["due_date"])
            out.append({"type": "deadline", **d})
        for m in self.db.query("SELECT id, code, title, client, matter_type, opened_at FROM matters "
                               "WHERE verified=0 AND status='acik' ORDER BY opened_at DESC LIMIT 50"):
            out.append({"type": "unverified_matter", **m, "type_label": MATTER_TYPES.get(m["matter_type"], "")})
        return out

    # ---------------------------------------------------------------- portföy
    def matters(self, status: str = "acik", q: str = "") -> list[dict]:
        sql = ("SELECT m.*, (SELECT MIN(due_date) FROM deadlines d WHERE d.matter_id=m.id AND d.status='onayli' "
               "AND d.due_date>=?) AS next_due, (SELECT COUNT(*) FROM emails e WHERE e.matter_id=m.id) AS email_count "
               "FROM matters m")
        params: list = [date.today().isoformat()]
        if status != "tum":
            sql += " WHERE m.status=?"
            params.append(status)
        rows = self.db.query(sql + " ORDER BY m.last_activity DESC", params)
        if q:
            idx = BM25([(r["id"], f"{r['code']} {r['title']} {r['client']}") for r in rows])
            keep = {i for i, _ in idx.search(q, 50)}
            rows = [r for r in rows if r["id"] in keep]
        now = datetime.now(timezone.utc)
        for r in rows:
            r["type_label"] = MATTER_TYPES.get(r["matter_type"], "")
            r["stages"] = STAGES.get(r["matter_type"], STAGES["diger"])
            try:
                r["idle_days"] = (now - datetime.fromisoformat(r["last_activity"])).days if r["last_activity"] else None
            except ValueError:
                r["idle_days"] = None
            r["next_due_days"] = _days_left(r["next_due"]) if r["next_due"] else None
        return rows

    def matter_detail(self, mid: int) -> dict:
        m = self.db.one("SELECT * FROM matters WHERE id=?", [mid])
        if not m:
            raise KeyError(mid)
        m["type_label"] = MATTER_TYPES.get(m["matter_type"], "")
        m["stages"] = STAGES.get(m["matter_type"], STAGES["diger"])
        emails = self.db.query(
            "SELECT id, subject, from_name, from_addr, to_addrs, sent_at, summary, email_type, link_method, confidence, "
            "source, SUBSTR(clean_text, 1, 600) AS preview FROM emails WHERE matter_id=? ORDER BY sent_at DESC", [mid])
        for e in emails:
            e["type_label"] = EMAIL_TYPES.get(e["email_type"], "")
            e["direction"] = "out" if self.desk._firm(e["from_addr"] or "") else "in"
        atts = self.db.query(
            "SELECT a.id, a.filename, a.content_type, a.size, a.email_id, e.sent_at, e.from_name, e.from_addr "
            "FROM attachments a JOIN emails e ON e.id=a.email_id WHERE e.matter_id=? ORDER BY e.sent_at DESC", [mid])
        deadlines = self.db.query("SELECT * FROM deadlines WHERE matter_id=? AND status<>'reddedildi' ORDER BY due_date", [mid])
        for d in deadlines:
            d["days_left"] = _days_left(d["due_date"])
        ext = self.db.one("SELECT * FROM extractions WHERE matter_id=?", [mid])
        return {
            "matter": m,
            "parties": self.db.query("SELECT * FROM parties WHERE matter_id=?", [mid]),
            "emails": emails,
            "attachments": _group_versions(atts),
            "deadlines": deadlines,
            "extraction": {**ext, "data": json.loads(ext["data"]), "labels": MA_LABELS} if ext else None,
        }

    def email(self, eid: int) -> dict:
        e = self.db.one("SELECT * FROM emails WHERE id=?", [eid])
        if not e:
            raise KeyError(eid)
        e["attachments"] = self.db.query("SELECT id, filename, size, content_type FROM attachments WHERE email_id=?", [eid])
        e["type_label"] = EMAIL_TYPES.get(e["email_type"], "")
        return e

    # ---------------------------------------------------------------- kaynaklı soru-cevap
    def _chunks(self, where: str, params: list) -> list[tuple[str, dict]]:
        out = []
        for e in self.db.query(f"SELECT id, subject, from_name, from_addr, sent_at, clean_text, matter_id FROM emails {where}", params):
            text = e["clean_text"] or ""
            for i in range(0, max(1, len(text)), 1500):
                out.append((f"{e['subject']}\n{text[i:i + 1500]}",
                            {"kind": "email", "email_id": e["id"], "matter_id": e["matter_id"],
                             "title": f"{e['from_name'] or e['from_addr']} — {e['subject']}", "date": (e["sent_at"] or "")[:10]}))
        att_where = where.replace("WHERE", "WHERE a.text<>'' AND", 1) if where else "WHERE a.text<>''"
        att_where = att_where.replace("matter_id", "e.matter_id").replace("source", "e.source")
        for a in self.db.query(f"SELECT a.id, a.filename, a.text, a.email_id, e.sent_at, e.matter_id FROM attachments a "
                               f"JOIN emails e ON e.id=a.email_id {att_where}", params):
            text = a["text"] or ""
            for i in range(0, min(len(text), 60_000), 1500):
                out.append((f"{a['filename']}\n{text[i:i + 1500]}",
                            {"kind": "ek", "email_id": a["email_id"], "matter_id": a["matter_id"],
                             "title": a["filename"], "date": (a["sent_at"] or "")[:10]}))
        return out

    def _answer(self, question: str, chunks: list[tuple[str, dict]], k: int = 8) -> dict:
        if not chunks:
            return {"answer": "Bu kapsamda aranacak içerik yok.", "sources": [], "found": False}
        idx = BM25([(i, c[0]) for i, c in enumerate(chunks)])
        hits = idx.search(question, k)
        sources = [{"n": n + 1, **chunks[i][1], "excerpt": chunks[i][0][:400]} for n, (i, _) in enumerate(hits)]
        llm = self.desk.llm_provider()
        if not llm:
            return {"answer": "", "sources": sources, "found": bool(sources), "llm": False}
        if not sources:
            return {"answer": "Kaynaklarda bunun cevabını bulamadım.", "sources": [], "found": False, "llm": True}
        ctx = "\n\n".join(f"[{s['n']}] ({s['date']}, {s['title']})\n{chunks[i][0]}" for s, (i, _) in zip(sources, hits))
        out = llm.generate_json(f"Soru: {question}\n\nKaynaklar:\n{ctx}", ASK_SCHEMA, model="strong", system=ASK_SYSTEM)
        cited = {int(c) for c in out.get("citations", []) if str(c).isdigit() or isinstance(c, int)}
        if not out.get("found") or not cited:
            return {"answer": "Kaynaklarda bunun cevabını bulamadım.", "sources": sources, "found": False, "llm": True}
        return {"answer": out.get("answer", ""), "sources": [s for s in sources if s["n"] in cited],
                "found": True, "llm": True}

    def ask_matter(self, mid: int, question: str) -> dict:
        with ai_scope(matter_id=mid, task="dosyaya soru"):
            return self._answer(question, self._chunks("WHERE matter_id=?", [mid]))

    def knowledge(self, question: str, include_open: bool = True) -> dict:
        blocked = {r["id"] for r in self.db.query("SELECT id FROM matters WHERE COALESCE(ai_blocked,0)=1")}
        where = "" if include_open else "WHERE source='archive'"
        chunks = [c for c in self._chunks(where, []) if c[1].get("matter_id") not in blocked]
        with ai_scope(task="bilgi bankası sorusu"):
            res = self._answer(question, chunks, k=10)
        llm = self.desk.llm_provider()
        if llm and getattr(llm, "enterprise_app_id", ""):
            try:
                res["enterprise"] = llm.stream_assist(question)
            except Exception as ex:
                res["enterprise_error"] = str(ex)
        return res

    # ---------------------------------------------------------------- yapılandırılmış çıkarım
    def extract(self, mid: int) -> dict:
        with ai_scope(matter_id=mid, task="dosya bilgisi çıkarma"):
            return self._extract(mid)

    def _extract(self, mid: int) -> dict:
        llm = self.desk.llm_provider()
        if not llm:
            raise RuntimeError("Yapay zekâ bağlı değil")
        chunks = self._chunks("WHERE matter_id=?", [mid])
        idx = BM25([(i, c[0]) for i, c in enumerate(chunks)])
        q = "işlem taraf devralma ortak girişim kontrol ciro eşik pazar yatay dikey örtüşme bildirim yetki kapanış"
        hits = idx.search(q, 12)
        src = [{"n": n + 1, **chunks[i][1]} for n, (i, _) in enumerate(hits)]
        ctx = "\n\n".join(f"[{n + 1}] {chunks[i][0]}" for n, (i, _) in enumerate(hits))
        out = llm.generate_json(
            "Aşağıdaki kaynaklardan birleşme-devralma şemasını doldur. Her alan için value (Türkçe, kısa) ve source "
            f"(kaynak numarası) ver; kaynakta yoksa value boş kalsın.\n\n{ctx}", MA_SCHEMA, model="strong")
        data = {k: {"value": (v or {}).get("value", ""), "source": next((s for s in src if s["n"] == (v or {}).get("source")), None)}
                for k, v in out.items() if k in MA_LABELS}
        row = {"matter_id": mid, "schema_name": "birlesme_devralma", "data": json.dumps(data, ensure_ascii=False),
               "updated_at": now_iso()}
        ex = self.db.one("SELECT id FROM extractions WHERE matter_id=?", [mid])
        if ex:
            self.db.update("extractions", ex["id"], row)
        else:
            self.db.insert("extractions", row)
        return {"data": data, "labels": MA_LABELS}

    def calendar(self, start: str, end: str) -> list[dict]:
        rows = self.db.query(
            "SELECT d.*, m.code, m.title AS matter_title FROM deadlines d LEFT JOIN matters m ON m.id=d.matter_id "
            "WHERE d.due_date>=? AND d.due_date<=? AND d.status<>'reddedildi' ORDER BY d.due_date", [start, end])
        for d in rows:
            d["days_left"] = _days_left(d["due_date"])
        return rows


def _group_versions(atts: list[dict]) -> list[dict]:
    """Aynı taslağın sürümlerini grupla: 'Savunma v3.docx', 'Savunma_v2.docx', 'Savunma (2).docx' → 'savunma'."""
    import re
    groups: dict[str, list] = {}
    for a in atts:
        stem = re.sub(r"\.[a-z0-9]{2,5}$", "", (a["filename"] or "").lower())
        stem = re.sub(r"([_\-\s]*(v|rev|sürüm|versiyon)\s*\d+|\(\d+\)|[_\-\s]+(son|final|nihai|taslak|draft))+$", "", stem).strip(" _-")
        groups.setdefault(stem, []).append(a)
    out = []
    for stem, items in groups.items():
        latest = items[0]
        out.append({**latest, "versions": len(items), "history": items})
    return out
