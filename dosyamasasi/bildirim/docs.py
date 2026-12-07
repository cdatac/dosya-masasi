"""Müvekkil belgelerinden sayfa sayfa metin çıkarma ve alıntı / tutar doğrulama."""
from __future__ import annotations

import io
import re
import zipfile
from decimal import Decimal, InvalidOperation

from ..mailparse import html_to_text, parse_rfc822, tr_lower

PAGE_CHARS = 3500          # sayfa yapısı olmayan belgelerde "bölüm" uzunluğu


def _chunks(text: str, size: int = PAGE_CHARS) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    out, cur = [], []
    n = 0
    for para in text.split("\n"):
        if n + len(para) > size and cur:
            out.append("\n".join(cur))
            cur, n = [], 0
        cur.append(para)
        n += len(para) + 1
    if cur:
        out.append("\n".join(cur))
    return out


def extract_pages(filename: str, data: bytes) -> tuple[list[dict], str]:
    """(sayfalar, yöntem) döner. Sayfa: {"page": n, "text": "..."}.
    Metin katmanı olmayan PDF'lerde sayfalar boş döner; yöntem 'scan' olur (Gemini PDF'i doğrudan okur)."""
    name = filename.lower()
    pages: list[str] = []
    method = "text"
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text() or "") for p in reader.pages]
        if sum(len(p.strip()) for p in pages) < 40 * max(1, len(pages)):
            method = "scan"
    elif name.endswith(".docx"):
        pages = _chunks(docx_text(data))
        method = "sections"
    elif name.endswith((".xlsx", ".xlsm")):
        pages = xlsx_sheets(data)
        method = "sheets"
    elif name.endswith((".eml", ".msg")):
        if name.endswith(".eml"):
            m = parse_rfc822(data)
            body = f"Kimden: {m['from_name']} <{m['from_addr']}>\nTarih: {m['sent_at']}\nKonu: {m['subject']}\n\n{m['body_text']}"
        else:
            body = data.decode("utf-8", "ignore")
        pages = _chunks(body)
        method = "sections"
    elif name.endswith((".htm", ".html")):
        pages = _chunks(html_to_text(data.decode("utf-8", "ignore")))
        method = "sections"
    else:
        for enc in ("utf-8", "windows-1254", "iso-8859-9"):
            try:
                pages = _chunks(data.decode(enc))
                break
            except UnicodeDecodeError:
                continue
        method = "sections"
    return [{"page": i + 1, "text": t} for i, t in enumerate(pages)], method


def docx_text(data: bytes) -> str:
    """Paragraflar ve tablolar belge sırasıyla; tablo satırları ' | ' ile."""
    import docx  # python-docx
    from docx.oxml.ns import qn
    d = docx.Document(io.BytesIO(data))
    out = []
    for block in d.element.body.iterchildren():
        if block.tag == qn("w:p"):
            out.append("".join(t.text or "" for t in block.iter(qn("w:t"))))
        elif block.tag == qn("w:tbl"):
            for row in block.iter(qn("w:tr")):
                cells = ["".join(t.text or "" for t in c.iter(qn("w:t"))) for c in row.iter(qn("w:tc"))]
                out.append(" | ".join(cells))
    return "\n".join(out)


def xlsx_sheets(data: bytes) -> list[str]:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        sheets = []
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                if any(cells):
                    rows.append(" | ".join(cells).rstrip(" |"))
            sheets.append(f"[Sayfa: {ws.title}]\n" + "\n".join(rows))
        return sheets
    except ImportError:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore") if "xl/sharedStrings.xml" in z.namelist() else ""
        return [" | ".join(re.findall(r"<t[^>]*>([^<]*)</t>", xml))]


# ---------------------------------------------------------------- doğrulama
def _norm(s: str) -> str:
    s = tr_lower(s or "")
    s = re.sub(r"[‘’“”\"'`´]", "", s)
    s = re.sub(r"[^\w%.,]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def find_quote(quote: str, pages: list[dict], hint_page: int | None = None) -> int | None:
    """Alıntının geçtiği sayfa numarası; bulunamazsa None. Önce belirtilen sayfaya bakar."""
    q = _norm(quote)
    if len(q) < 4:
        return None
    order = sorted(pages, key=lambda p: 0 if p["page"] == hint_page else 1)
    for p in order:
        if q in _norm(p["text"]):
            return p["page"]
    # PDF metin katmanında satır sonu/heceleme farkları: kelimelerin %90'ı aynı sırayla geçiyorsa kabul
    words = q.split()
    if len(words) >= 5:
        for p in order:
            text = _norm(p["text"])
            pos, hit = 0, 0
            for w in words:
                i = text.find(w, pos)
                if i >= 0:
                    hit += 1
                    pos = i + len(w)
            if hit / len(words) >= 0.9:
                return p["page"]
    return None


_MULT = {"bin": 10**3, "milyon": 10**6, "mn": 10**6, "milyar": 10**9, "mr": 10**9, "trilyon": 10**12,
         "thousand": 10**3, "million": 10**6, "billion": 10**9, "k": 10**3, "m": 10**6, "bn": 10**9}
_NUM = re.compile(r"(\d{1,3}(?:[.\s]\d{3})+(?:,\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)\s*(bin|milyon|milyar|trilyon|mn|mr|thousand|million|billion|bn|k|m)?\b",
                  re.IGNORECASE)


def numbers_in(text: str) -> list[Decimal]:
    out = []
    for raw, mult in _NUM.findall(text or ""):
        r = raw.replace(" ", "")
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", r):          # 2.270.000,50 (TR)
            r = r.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", r):        # 2,270,000.50 (EN)
            r = r.replace(",", "")
        else:
            r = r.replace(",", ".")                                    # 2,27 ya da 2.27
        try:
            v = Decimal(r)
        except InvalidOperation:
            continue
        if mult:
            v *= _MULT[mult.lower()]
        out.append(v)
        # "2.270" gibi tek nokta grupları hem 2270 hem 2,27 okunabilir
        if mult and re.fullmatch(r"\d{1,3}\.\d{3}", raw):
            out.append(Decimal(raw.replace(".", "")) * _MULT[mult.lower()])
    return out


def amount_supported(value, text: str, tolerance: float = 0.005) -> bool:
    """Tutar/oran metindeki bir sayıyla (birim çarpanı dahil) %0,5 içinde örtüşüyor mu?"""
    try:
        v = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return False
    if v == 0:
        return any(n == 0 for n in numbers_in(text))
    for n in numbers_in(text):
        if abs(n - v) <= abs(v) * Decimal(str(tolerance)):
            return True
    return False
