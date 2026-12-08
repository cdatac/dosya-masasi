"""Müvekkil yanıt taslağı: büronun yazışma kurallarına (AGENTS.md) göre.

Çıktı üç bölümdür (kurallardaki "Çıktı Yapısı"):
1. Tutarlılık ve risk özeti — önceki yazışmalarla uyumlu noktalar, çelişki riski, eksik vakıalar;
   her madde kaynak iletiyle (tarih) birlikte.
2. Gönderime hazır taslak — sorunun dilinde.
3. Doğrulama uyarısı — mevzuat ve karar atıfları kök kaynaktan doğrulanmadan kullanılmaz.

Gemini taslağı yazdıktan sonra kural tabanlı bir üslup denetimi çalışır (yasaklı ifadeler, ",00",
KDV kalıbı, gizlilik başlığı…). Denetim yalnızca uyarır; metni değiştirmez.
"""
from __future__ import annotations

import re

from .search import BM25

VERIFY_NOTE = ("Taslaktaki tüm mevzuat, Kurul ve Danıştay kararı atıfları (karar ile soruşturma heyeti / tetkik "
               "hâkimi görüşü ayrımı dahil) ve çeviriler, kullanılmadan önce hukukçu tarafından kök kaynaktan "
               "doğrulanmalıdır.")

DEFAULT_RULES = """# Müvekkil yazışma kuralları
- Müvekkille saygılı, ölçülü ve profesyonel dil; kişisel konulara girilmez.
- Önceki görüşlerle tam tutarlılık zorunludur; fark varsa açıkça belirtilir.
- Mevzuat ve karar atıfları kök kaynaktan doğrulanmadan kullanılmaz.
(Büronun kendi kurallarını Ayarlar → Büro yazışma kuralları bölümünden içe aktarın.)"""

DRAFT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "language": {"type": "STRING", "enum": ["tr", "en"]},
        "recipient_kind": {"type": "STRING", "enum": ["muvekkil", "yabanci_buro", "kurum", "diger"]},
        "consistency": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "kind": {"type": "STRING", "enum": ["uyumlu", "celiski_riski", "eksik_vakia"]},
            "point": {"type": "STRING"},
            "source": {"type": "INTEGER", "description": "Dayandığı kaynak numarası; yoksa 0"}},
            "required": ["kind", "point", "source"]}},
        "subject": {"type": "STRING"},
        "body": {"type": "STRING"},
        "to_verify": {"type": "ARRAY", "items": {"type": "STRING"},
                      "description": "Taslakta geçen ve doğrulanması gereken mevzuat/karar/çeviri atıfları"},
    },
    "required": ["language", "recipient_kind", "consistency", "subject", "body", "to_verify"],
}

SYSTEM = """Bir rekabet hukuku bürosunda müvekkil yazışmalarını hazırlayan avukat yardımcısısın.
Büronun yazışma kurallarına HARFİYEN uy; kurallar aşağıda verilir ve her şeyin önündedir.
Yalnızca verilen kaynaklara dayan; kaynakta olmayan vakıa, tarih, rakam veya önceki görüş uydurma.
Bir husus kaynaklarda yoksa taslağa yazma, 'eksik_vakia' olarak tutarlılık özetine ekle.
Önceki yazışmalarda verilmiş görüşlerle çelişme; zorunlu bir fark varsa 'celiski_riski' olarak belirt.
Taslağı sorunun dilinde yaz (Türkçe soruya Türkçe, İngilizce soruya İngilizce).
Kurallarda zorunlu başlık, hitap, kapanış ve standart paragraflar varsa taslağa ekle.
Mevzuat ya da karar atfı yaptıysan to_verify listesine ekle."""


# ------------------------------------------------------------------ üslup denetimi
def _f(code, level, pattern, message, flags=re.I):
    return {"code": code, "level": level, "re": re.compile(pattern, flags), "message": message}


LINT = [
    _f("UZMANLIK", "hata", r"\buzmanl[ıi][kğ]\w*", "“Uzmanlık” kelimesi müvekkil yazışmalarında kullanılmaz."),
    _f("EXPERTISE", "uyari", r"\bexpertise\b|\bexperts?\b", "İngilizce uzmanlık iddiası (expertise/expert) — kuraldaki “uzmanlık” yasağına takılabilir."),
    _f("DISCUSSION", "hata", r"\bdiscussions?\b", "“Discussion” kelimesi kullanılmaz."),
    _f("CIFT_SIFIR", "hata", r"\d(?:[\d.,]*\d)?[.,]00(?![\d])", "Kuruş beyanı yoksa “,00 / .00” yazılmaz."),
    _f("KDV", "hata", r"VAT\s*\(\s*20\s*%\s*\)|VAT\s+of\s+20\s*%", "“VAT (20%)” yerine “VAT (currently levied at 20%)” yazılır."),
    _f("KDV_TR", "uyari", r"KDV\s*\(\s*%\s*20\s*\)|%\s*20\s+KDV", "Sabit KDV oranı taahhüdü gibi okunabilir; oranın “halihazırda” uygulandığı belirtilmeli."),
    _f("AVAILABLE", "hata", r"\bwe\s+are\s+available\b", "Zaman önerirken “we are available” değil “we propose” kullanılır."),
    _f("MENFAAT", "hata", r"menfaat\s+kontrol", "“Menfaat kontrolü” değil “menfaat çatışması incelemesi”."),
    _f("REKABET_EKIBI", "hata", r"rekabet\s+ekib", "“Rekabet ekibi” değil “rekabet hukuku ekibi”."),
    _f("COMPETITION_TEAM", "uyari", r"\bcompetition\s+team\b", "“Competition team” yerine “competition law team” düşünülmeli."),
    _f("WE_HELD", "uyari", r"\bwe\s+held\b", "“We held” — katılınan toplantılar için “attended” ayrımına dikkat; telefon görüşmesi toplantı değildir."),
    _f("TELEFON_TOPLANTI", "uyari", r"(telefon|phone|call)[^.\n]{0,60}(toplantı|meeting)|(toplantı|meeting)[^.\n]{0,60}(telefon|phone call)",
       "Telefon görüşmesi “toplantı / meeting” diye yazılmaz; kimin kimi aradığı belirtilir."),
    _f("SUC", "uyari", r"\bsuç(?:u|lu|tur|lar)?\b", "İdari kabahatler için “suç” yerine doğru idare hukuku kavramı kullanılmalı."),
    _f("SERT_DIL", "uyari", r"hukuka\s+aykırı\s+ve\s+keyfi|keyfi\s+bir|açıkça\s+hatalı|arbitrary|unlawful\s+and|blatant",
       "Kurum ve mahkemelere yönelik itham edici / çekişmeli ifade olabilir."),
]
HEADER_TR = re.compile(r"HUKUK[İI]\s+[İI]MT[İI]YAZA\s+VE\s+G[İI]ZL[İI]L[İI][ĞG]E\s+KONUDUR", re.I)
HEADER_EN = re.compile(r"privileged\s*&\s*confidential|confidential\s*&\s*privileged", re.I)
COUNSEL = re.compile(r"counsel[- ]to[- ]counsel", re.I)


def lint(text: str, language: str = "tr", recipient_kind: str = "muvekkil") -> list[dict]:
    out = []
    for r in LINT:
        for m in r["re"].finditer(text or ""):
            out.append({"code": r["code"], "level": r["level"], "message": r["message"], "match": m.group(0)})
            break
    if recipient_kind in ("muvekkil", "yabanci_buro"):
        if language == "tr" and not HEADER_TR.search(text):
            out.append({"code": "BASLIK", "level": "hata", "match": "",
                        "message": "Gizlilik ve hukuki imtiyaz başlığı eksik."})
        if language == "en" and not HEADER_EN.search(text):
            out.append({"code": "BASLIK", "level": "hata", "match": "",
                        "message": "“Privileged & Confidential” başlığı eksik."})
        if language == "en" and recipient_kind == "yabanci_buro" and not COUNSEL.search(text):
            out.append({"code": "COUNSEL", "level": "uyari", "match": "",
                        "message": "Yabancı hukuk bürosuyla yazışmada “Counsel-to-Counsel Communication” başlığı beklenir."})
        if language == "tr" and not re.search(r"\bSayın\b", text):
            out.append({"code": "HITAP", "level": "uyari", "match": "", "message": "“Sayın …” hitabı yok."})
        if language == "en" and not re.search(r"\bDear\b", text):
            out.append({"code": "HITAP", "level": "uyari", "match": "", "message": "“Dear …” hitabı yok."})
        if language == "tr" and not re.search(r"Saygılarımızla", text):
            out.append({"code": "KAPANIS", "level": "uyari", "match": "", "message": "“Saygılarımızla” kapanışı yok."})
        if language == "en" and not re.search(r"Best regards", text, re.I):
            out.append({"code": "KAPANIS", "level": "uyari", "match": "", "message": "“Best regards” kapanışı yok."})
    return out


# ------------------------------------------------------------------ taslak
class ReplyDrafter:
    def __init__(self, db, desk):
        self.db, self.desk = db, desk

    def rules(self) -> str:
        return self.db.kv_get("style_rules") or DEFAULT_RULES

    def set_rules(self, text: str) -> dict:
        text = (text or "").strip()
        if len(text) > 60_000:
            raise ValueError("Kural metni çok uzun (en fazla 60.000 karakter)")
        self.db.kv_set("style_rules", text or None)
        return {"rules": self.rules(), "custom": bool(text)}

    def _sources(self, mid: int, query: str, k_matter: int = 10, k_std: int = 6) -> list[dict]:
        def rows(m):
            return self.db.query("SELECT id, sent_at, subject, from_addr, from_name, clean_text, summary FROM emails "
                                 "WHERE matter_id=? ORDER BY sent_at", [m])
        picked: list[dict] = []
        own = rows(mid)
        recent = own[-4:]                                   # son yazışmalar her zaman bağlamda
        rest = own[:-4]
        if rest:
            idx = BM25([(i, f"{r['subject']} {r['clean_text'] or ''}") for i, r in enumerate(rest)])
            picked += [rest[i] for i, _ in sorted(idx.search(query, k_matter - len(recent)), key=lambda x: x[0])]
        picked += recent
        out = [{**r, "kaynak": "dosya"} for r in sorted(picked, key=lambda r: r["sent_at"] or "")]
        std = self.db.kv_get("standards_matter_id")
        if std and int(std) != mid:
            srows = rows(int(std))
            if srows:
                idx = BM25([(i, f"{r['subject']} {r['clean_text'] or ''}") for i, r in enumerate(srows)])
                ids = [i for i, _ in idx.search(query, k_std)]
                ids += [i for i in range(len(srows) - 1, -1, -1) if i not in ids][:max(0, k_std - len(ids))]
                out += [{**srows[i], "kaynak": "ofis standardı"} for i in ids]   # eşleşme azsa en yeniler
        return out

    def draft(self, mid: int, question: str = "", email_id: int | None = None, notes: str = "") -> dict:
        from .ai import ai_scope
        with ai_scope(matter_id=mid, task="müvekkil yanıt taslağı"):
            return self._draft(mid, question, email_id, notes)

    def _draft(self, mid: int, question: str = "", email_id: int | None = None, notes: str = "") -> dict:
        llm = self.desk.llm_provider()
        if not llm:
            raise RuntimeError("Yapay zekâ bağlı değil")
        m = self.db.one("SELECT * FROM matters WHERE id=?", [mid])
        if not m:
            raise KeyError(mid)
        incoming = None
        if email_id:
            incoming = self.db.one("SELECT * FROM emails WHERE id=?", [email_id])
            if not incoming:
                raise KeyError(email_id)
            question = question or f"Konu: {incoming['subject']}\nKimden: {incoming['from_name']} <{incoming['from_addr']}>\n\n{incoming['clean_text'] or incoming['body_text']}"
        if not (question or "").strip():
            raise ValueError("Yanıtlanacak soru ya da ileti gerekli")
        srcs = [s for s in self._sources(mid, question) if not incoming or s["id"] != incoming["id"]]
        blocks = []
        for n, s in enumerate(srcs, 1):
            yon = "GÖNDERİLEN (BİZ)" if self.desk._firm(s["from_addr"] or "") else "GELEN"
            blocks.append(f"[{n}] {s['kaynak']} · {(s['sent_at'] or '')[:10]} · {yon} · {s['from_name'] or s['from_addr']}\n"
                          f"Konu: {s['subject']}\n{(s['clean_text'] or '')[:3500]}")
        prompt = (f"BÜRO YAZIŞMA KURALLARI\n{self.rules()}\n\n"
                  f"DOSYA: {m['code']} — {m['title']} · Müvekkil: {m['client'] or '-'} · Aşama: {m['stage'] or '-'}\n\n"
                  f"ÖNCEKİ YAZIŞMALAR VE OFİS STANDARTLARI (kaynaklar)\n" + ("\n\n".join(blocks) or "(kaynak yok)") +
                  f"\n\nYANITLANACAK SORU / İLETİ\n{question}\n" +
                  (f"\nAVUKATIN NOTLARI (yanıtın içeriği için)\n{notes}\n" if notes.strip() else "") +
                  "\nTutarlılık özetini, gönderime hazır taslağı ve doğrulanacak atıfları üret.")
        out = llm.generate_json(prompt, DRAFT_SCHEMA, model="strong", system=SYSTEM)
        lang = out.get("language") if out.get("language") in ("tr", "en") else (
            "en" if re.search(r"\b(the|please|dear|regards)\b", question, re.I) else "tr")
        kind = out.get("recipient_kind") or "muvekkil"
        body = out.get("body") or ""
        src_meta = [{"n": n, "email_id": s["id"], "date": (s["sent_at"] or "")[:10], "subject": s["subject"],
                     "kaynak": s["kaynak"]} for n, s in enumerate(srcs, 1)]
        cons = []
        for c in out.get("consistency") or []:
            n = c.get("source") or 0
            cons.append({"kind": c.get("kind", "eksik_vakia"), "point": c.get("point", ""),
                         "source": next((s for s in src_meta if s["n"] == n), None)})
        return {"language": lang, "recipient_kind": kind, "subject": out.get("subject") or "",
                "body": body, "consistency": cons, "to_verify": out.get("to_verify") or [],
                "verify_note": VERIFY_NOTE, "lint": lint(body, lang, kind), "sources": src_meta,
                "custom_rules": bool(self.db.kv_get("style_rules"))}

    def check(self, text: str, language: str = "", recipient_kind: str = "muvekkil") -> dict:
        lang = language or ("en" if re.search(r"\b(the|dear|regards|please)\b", text, re.I) else "tr")
        return {"language": lang, "lint": lint(text, lang, recipient_kind)}
