"""Gemini ile belgeden kaynaklı olgu çıkarımı ve otomatik doğrulama.

Model yalnızca belgede yazanı, sayfa numarası ve birebir alıntıyla döndürür. Uygulama her alıntının o
sayfada gerçekten geçtiğini ve her tutarın alıntıdaki bir sayıyla örtüştüğünü kendisi kontrol eder;
doğrulanamayan olgu işaretlenir ve form kontrolünde bulgu olarak çıkar.
"""
from __future__ import annotations

import re
import unicodedata

from .docs import amount_supported, find_quote

FIELDS = {
    # taraflar
    "legal_name": ("Ticaret unvanı", "metin"),
    "role": ("İşlemdeki rolü (devralan, devralınan/hedef, satıcı, birleşen, ortak kontrol sahibi, mevcut ortak)", "metin"),
    "mersis_no": ("MERSİS numarası", "metin"),
    "address": ("Adres", "metin"),
    "contact": ("İrtibat kişisi / temsilci (ad, görev, iletişim)", "metin"),
    "activity": ("Faaliyet alanları / ürün ve hizmetler", "metin"),
    "ultimate_controller": ("Nihai kontrol sahibi / ana şirket", "metin"),
    "group_companies": ("Kontrol ettiği şirketler (Türkiye'de faaliyet gösterenler öncelikli)", "metin"),
    # işlem
    "transaction_type": ("İşlem türü (devralma, birleşme, ortak girişim)", "metin"),
    "transaction_description": ("İşlemin konusu ve yapısı", "metin"),
    "price": ("İşlem bedeli", "TL ya da döviz"),
    "signing_date": ("İmza tarihi", "tarih"),
    "closing_date": ("Öngörülen kapanış tarihi", "tarih"),
    "share_before": ("İşlem öncesi pay oranı", "%"),
    "share_after": ("İşlem sonrası pay oranı", "%"),
    "acquired_scope": ("Devre konu pay/varlık/faaliyet", "metin"),
    # kontrol
    "control_right": ("Kontrol hakkı (bütçe, iş planı, üst yönetim atama, büyük yatırım, olumsuz kontrol/veto vb.)", "metin"),
    "board_composition": ("Yönetim kurulu yapısı ve atama hakları", "metin"),
    # ciro
    "net_sales": ("Net satışlar / ciro", "TL ya da döviz"),
    "intra_group_sales": ("Grup içi satışlar (eliminasyon)", "TL ya da döviz"),
    # pazar
    "market": ("İlgili/etkilenen ürün veya coğrafi pazar", "metin"),
    "market_share": ("Pazar payı", "%"),
    "market_size": ("Pazar büyüklüğü", "TL ya da döviz"),
    "competitors": ("Başlıca rakipler (ve payları)", "metin"),
    "customers": ("Başlıca müşteriler", "metin"),
    "suppliers": ("Başlıca tedarikçiler", "metin"),
    "overlap": ("Yatay örtüşme ya da dikey ilişki", "metin"),
    # yan sınırlamalar ve diğer
    "non_compete": ("Rekabet etmeme yükümlülüğü (süre, kapsam, coğrafya)", "metin"),
    "non_solicit": ("Çalışan ayartmama / müşteri ayartmama", "metin"),
    "other_filings": ("Diğer ülkelerde yapılan/yapılacak bildirimler", "metin"),
    "rationale": ("İşlemin ekonomik gerekçesi", "metin"),
}

EXTRACT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "facts": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "subject_name": {"type": "STRING"},
                    "field": {"type": "STRING", "enum": list(FIELDS)},
                    "value_text": {"type": "STRING"},
                    "value_number": {"type": "NUMBER"},
                    "currency": {"type": "STRING"},
                    "year": {"type": "INTEGER"},
                    "geography": {"type": "STRING", "enum": ["TR", "world", "other", "none"]},
                    "page": {"type": "INTEGER"},
                    "quote": {"type": "STRING"},
                    "confidence": {"type": "NUMBER"},
                },
                "required": ["subject_name", "field", "value_text", "page", "quote"],
            },
        },
        "document_summary": {"type": "STRING"},
        "document_date": {"type": "STRING"},
    },
    "required": ["facts"],
}

SYSTEM = """Rekabet hukuku bürosunda birleşme-devralma bildirimi hazırlayan bir avukat yardımcısısın.
Görevin verilen belgeden bildirim formu için gerekli olguları çıkarmak.
Kesin kurallar:
- YALNIZCA belgede açıkça yazanı çıkar. Hesap yapma, toplama, kur çevirisi yapma, tahmin etme.
- Her olgu için sayfa numarası ([SAYFA n] etiketi) ve o sayfadan BİREBİR kopyalanmış, en fazla 30 kelimelik bir alıntı ver.
  Alıntı, değeri içeren cümle ya da tablo satırı olmalı; kelimeleri değiştirme, düzeltme.
- subject_name: olgunun ait olduğu şirketin belgede geçen adı; işlemin kendisine aitse "İşlem".
- Tutarlar: value_number tam tutar (ör. "2.270 milyon TL" → 2270000000), currency belgedeki para birimi (TL, USD, EUR…).
  Belgede "bin TL" gibi bir birim başlığı varsa çarpanı uygula ve alıntıya o satırı koy.
- Oranlar: value_number yüzde değeri (ör. %55 → 55).
- Tarihler: value_text YYYY-AA-GG.
- year: ciro/pazar payı gibi döneme bağlı olgularda mali yıl. geography: Türkiye cirosu "TR", dünya cirosu "world".
- Aynı olgu belgede farklı değerlerle geçiyorsa HER BİRİNİ ayrı olgu olarak ver (çelişkiyi uygulama yakalar).
- confidence 0-1: belgedeki ifadenin açıklığı."""

FIELD_HELP = "\n".join(f"- {k}: {v[0]} ({v[1]})" for k, v in FIELDS.items())


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", (name or "").replace("ı", "i").replace("İ", "I")).encode("ascii", "ignore").decode()
    s = re.sub(r"\b(a\.?s|anonim|sirketi|ltd|limited|sti|ticaret|sanayi|ve|holding|inc|llc|gmbh|b\.?v|s\.?a)\b", " ", s.lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:40] or "bilinmeyen"


def batches(pages: list[dict], max_chars: int = 40_000) -> list[list[dict]]:
    out, cur, n = [], [], 0
    for p in pages:
        if cur and n + len(p["text"]) > max_chars:
            out.append(cur)
            cur, n = [], 0
        cur.append(p)
        n += len(p["text"])
    if cur:
        out.append(cur)
    return out


def run_extraction(llm, doc: dict, pages: list[dict], method: str, pdf_bytes: bytes | None = None) -> dict:
    """Belgeden ham olguları çıkarır ve doğrular. Dönen olgular henüz vaka şemasına çevrilmemiştir."""
    raw: list[dict] = []
    summary, doc_date = "", ""
    prompt_head = (f"Belge: {doc['filename']}\nAlan kataloğu (field):\n{FIELD_HELP}\n\n")
    if method == "scan" and pdf_bytes is not None and hasattr(llm, "generate_json_with_file"):
        out = llm.generate_json_with_file(prompt_head + "Belge PDF olarak ekte. Sayfa numaralarını PDF sayfa sırasına göre ver.",
                                          EXTRACT_SCHEMA, pdf_bytes, "application/pdf", model="strong", system=SYSTEM)
        raw += out.get("facts", [])
        summary, doc_date = out.get("document_summary", ""), out.get("document_date", "")
    else:
        for group in batches(pages):
            body = "\n\n".join(f"[SAYFA {p['page']}]\n{p['text']}" for p in group)
            out = llm.generate_json(prompt_head + body, EXTRACT_SCHEMA, model="strong", system=SYSTEM)
            raw += out.get("facts", [])
            summary = summary or out.get("document_summary", "")
            doc_date = doc_date or out.get("document_date", "")
    checked = []
    for f in raw:
        if f.get("field") not in FIELDS:
            continue
        quote = (f.get("quote") or "").strip()
        page = f.get("page") if isinstance(f.get("page"), int) else None
        if method == "scan":
            found, quote_ok = page, None            # taranmış: metin katmanı yok, alıntı doğrulanamaz
        else:
            found = find_quote(quote, pages, page)
            quote_ok = found is not None
        num = f.get("value_number")
        amount_ok = None
        if num is not None and quote:
            amount_ok = amount_supported(num, quote)
            if not amount_ok and f.get("field") in ("share_before", "share_after", "market_share"):
                amount_ok = amount_supported(num, quote.replace("%", " "))
        checked.append({**f, "page": found or page or 1, "quote": quote, "quote_verified": quote_ok,
                        "amount_verified": amount_ok})
    return {"facts": checked, "summary": summary, "document_date": doc_date}
