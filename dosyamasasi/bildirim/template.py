"""Resmî bildirim formu (.docx) okuma, doldurma ve doldurulmuş formu geri okuma.

Form yapısı koda gömülmez: büro Kurum'un yayımladığı güncel .docx dosyasını içe aktarır,
numaralı sorular (1.1, 2.3, 5.3.1 …) buradan çıkarılır. Form değişirse yeni dosya yüklenir.
"""
from __future__ import annotations

import io
import re
from copy import deepcopy

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

QNUM = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s*[-–)]?\s+(\S.*)$", re.S)
SECTION = re.compile(r"^\s*(BÖLÜM|BOLUM|KISIM)\b")
ANNEX_HINT = re.compile(r"\b(ek(ler)?|eklenmesi|ekleyiniz|sunulmalı|sununuz|ibraz)\b", re.IGNORECASE)


def _ptext(p) -> str:
    out = []
    for el in p.iter(qn("w:t"), qn("w:br"), qn("w:tab")):
        out.append(el.text or "" if el.tag == qn("w:t") else ("\n" if el.tag == qn("w:br") else " "))
    return "".join(out).strip()


def _all_paragraphs(document) -> list:
    """Gövdedeki tüm paragraflar (tablo hücreleri dahil) belge sırasıyla."""
    return list(document.element.body.iter(qn("w:p")))


IMPERATIVE = re.compile(r"(belirtiniz|açıklayınız|gösteriniz|veriniz|yazınız|özetleyiniz|ekleyiniz|sununuz|bulununuz|"
                        r"doldurunuz|ediniz)\b", re.IGNORECASE)
HEADING_NUM = re.compile(r"^\s*(\d)\.\s+[A-ZÇĞİÖŞÜ(][A-ZÇĞİÖŞÜ()\s,.'’-]{3,}$")


def _numpr(p) -> tuple[str | None, str | None]:
    ppr = p.find(qn("w:pPr"))
    if ppr is None or ppr.find(qn("w:numPr")) is None:
        return None, None
    np_ = ppr.find(qn("w:numPr"))
    nid, lvl = np_.find(qn("w:numId")), np_.find(qn("w:ilvl"))
    return (nid.get(qn("w:val")) if nid is not None else None,
            lvl.get(qn("w:val")) if lvl is not None else "0")


def parse_template(data: bytes) -> dict:
    """Numaralı soruları çıkarır. Word'ün otomatik numaralandırmasıyla yazılmış sorular (metinde numara
    görünmez) komşu sorulara ve bölüm başlıklarına bakılarak numaralandırılır; bu sorular 'inferred' işaretlenir."""
    d = docx.Document(io.BytesIO(data))
    paras = _all_paragraphs(d)
    items: list[dict] = []      # sırayla: {"kind": "q"|"heading", ...}
    title = ""
    for i, p in enumerate(paras):
        text = _ptext(p)
        if not text:
            continue
        if not title and "FORM" in text.upper():
            title = text
        nid, lvl = _numpr(p)
        in_tbl = _in_table(p)
        m = QNUM.match(text)
        if m:
            items.append({"kind": "q", "id": m.group(1), "text": m.group(2).strip(), "first_para": i, "last_para": i,
                          "in_table": in_tbl, "inferred": False})
            continue
        upper = text.upper() == text and any(c.isalpha() for c in text)
        if not in_tbl and (SECTION.match(text) or HEADING_NUM.match(text) or (upper and 4 < len(text) < 120 and (nid or _is_heading(p)))):
            items.append({"kind": "heading", "text": text, "para": i})
            continue
        if nid and lvl not in (None, "0") and IMPERATIVE.search(text[:400]):
            items.append({"kind": "q", "id": None, "text": text, "first_para": i, "last_para": i,
                          "in_table": in_tbl, "inferred": True})
            continue
        # önceki sorunun devamı (alt seçenekler, açıklama satırları)
        last_q = next((x for x in reversed(items) if x["kind"] == "q"), None)
        if last_q and items[-1] is last_q and i - last_q["last_para"] <= 3 and not _is_heading(p):
            if len(last_q["text"]) < 1500:
                last_q["text"] += "\n" + text
            last_q["last_para"] = i
    _infer_numbers(items)
    questions, section = [], ""
    explicit_majors = {}
    for it in items:
        if it["kind"] == "heading":
            section = it["text"]
            continue
        if not it["id"]:
            continue
        it.pop("kind")
        it["section"] = section
        questions.append(it)
    ids = [q["id"] for q in questions]
    dup = {x for x in ids if ids.count(x) > 1}
    for q in questions:
        q["annex_related"] = bool(ANNEX_HINT.search(q["text"])) or q["id"].startswith("6.")
        q["section_no"] = q["id"].split(".")[0]
    del explicit_majors
    return {"title": title or "Bildirim Formu", "questions": questions, "paragraph_count": len(paras),
            "duplicate_ids": sorted(dup), "inferred_ids": [q["id"] for q in questions if q["inferred"]]}


def _infer_numbers(items: list[dict]):
    taken = {it["id"] for it in items if it["kind"] == "q" and it["id"]}
    prev = None               # (major, minor) son numaralı/çıkarılmış soru
    heading_since_prev = False
    for k, it in enumerate(items):
        if it["kind"] == "heading":
            heading_since_prev = True
            continue
        if it["id"]:
            parts = it["id"].split(".")
            prev = (int(parts[0]), int(parts[1]))
            heading_since_prev = False
            continue
        nxt = next((x["id"] for x in items[k + 1:] if x["kind"] == "q" and x["id"]), None)
        if heading_since_prev or prev is None:
            major = int(nxt.split(".")[0]) if nxt and (prev is None or int(nxt.split(".")[0]) > prev[0]) else (prev[0] + 1 if prev else 1)
            cand = (major, 1)
        else:
            cand = (prev[0], prev[1] + 1)
        cid = f"{cand[0]}.{cand[1]}"
        if cid in taken:
            continue          # numara çakışıyor: bu paragrafı soru sayma
        it["id"] = cid
        taken.add(cid)
        prev = cand
        heading_since_prev = False


def _in_table(p) -> bool:
    parent = p.getparent()
    while parent is not None:
        if parent.tag == qn("w:tc"):
            return True
        parent = parent.getparent()
    return False


def _is_heading(p) -> bool:
    style = p.find(qn("w:pPr"))
    if style is not None:
        s = style.find(qn("w:pStyle"))
        if s is not None and "heading" in (s.get(qn("w:val")) or "").lower():
            return True
    return False


# ---------------------------------------------------------------- doldurma
COLORS = {"draft": None, "conditional": "B45309", "open": "B91C1C", "na": "6B7280"}
HIGHLIGHT = {"conditional": "yellow", "open": "red"}


def _run(text: str, color: str | None = None, bold=False, italic=False, highlight: str | None = None, size: int | None = None):
    r = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    if bold:
        rpr.append(OxmlElement("w:b"))
    if italic:
        rpr.append(OxmlElement("w:i"))
    if color:
        c = OxmlElement("w:color")
        c.set(qn("w:val"), color)
        rpr.append(c)
    if size:
        s = OxmlElement("w:sz")
        s.set(qn("w:val"), str(size * 2))
        rpr.append(s)
    if highlight:
        h = OxmlElement("w:highlight")
        h.set(qn("w:val"), highlight)
        rpr.append(h)
    r.append(rpr)
    lines = (text or "").split("\n")
    for k, line in enumerate(lines):
        if k:
            r.append(OxmlElement("w:br"))
        t = OxmlElement("w:t")
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t.text = line
        r.append(t)
    return r


def _para(runs, indent_twips: int = 360):
    p = OxmlElement("w:p")
    ppr = OxmlElement("w:pPr")
    ind = OxmlElement("w:ind")
    ind.set(qn("w:left"), str(indent_twips))
    ppr.append(ind)
    sp = OxmlElement("w:spacing")
    sp.set(qn("w:after"), "120")
    ppr.append(sp)
    p.append(ppr)
    for r in runs:
        p.append(r)
    return p


def fill_template(data: bytes, template: dict, answers: dict, mode: str = "calisma",
                  sources_table: list[dict] | None = None) -> bytes:
    """answers: {qid: {"text", "status": draft|conditional|open|na, "note", "citations": [str]}}
    mode="calisma": statü renkleri, koşul/eksik notları ve kaynak tablosu eklenir.
    mode="temiz":   yalnızca yanıt metni (açık/koşullu yanıt varsa başa uyarı eklenir)."""
    d = docx.Document(io.BytesIO(data))
    paras = _all_paragraphs(d)
    if len(paras) != template.get("paragraph_count"):
        raise ValueError("Yüklenen dosya içe aktarılan form şablonuyla aynı değil")
    for q in reversed(template["questions"]):
        a = answers.get(q["id"])
        anchor = paras[q["first_para"]]          # sorunun hemen altına (şablonun alt tablosundan önce)
        status = (a or {}).get("status", "open")
        text = (a or {}).get("text", "").strip()
        if mode == "temiz":
            if status == "open" and not text:
                continue
            anchor.addnext(_para([_run(text)]))
            continue
        runs = []
        if status == "open" and not text:
            runs.append(_run("[EKSİK] ", COLORS["open"], bold=True, highlight=HIGHLIGHT["open"]))
            runs.append(_run((a or {}).get("note") or "Bu soru için bilgi/belge yok.", COLORS["open"], italic=True))
        else:
            if status in ("conditional", "open"):
                label = "[KOŞULLU] " if status == "conditional" else "[EKSİK] "
                runs.append(_run(label, COLORS[status], bold=True, highlight=HIGHLIGHT[status]))
            runs.append(_run(text, COLORS.get(status)))
            if (a or {}).get("note"):
                runs.append(_run("\n" + a["note"], COLORS["conditional"], italic=True, size=9))
        if (a or {}).get("citations"):
            runs.append(_run("\nDayanak: " + "; ".join(a["citations"]), "6B7280", italic=True, size=8))
        anchor.addnext(_para(runs))
    body = d.element.body
    sect = body.find(qn("w:sectPr"))
    if mode == "temiz":
        n_open = sum(1 for q in template["questions"] if (answers.get(q["id"]) or {}).get("status") in ("open", "conditional"))
        if n_open:
            first = body[0]
            first.addprevious(_para([_run(f"UYARI: {n_open} soruda koşullu ya da eksik yanıt var; bu sürüm sunulmaya hazır değildir.",
                                           COLORS["open"], bold=True)], 0))
    elif sources_table:
        new = [_para([_run("KAYNAK TABLOSU (çalışma sürümü — sunulacak forma eklenmez)", bold=True)], 0)]
        for s in sources_table:
            new.append(_para([_run(f"[{s['id']}] ", bold=True, size=9),
                              _run(f"{s['label']}: {s['value']} — {s['source']}, s.{s['page']}: “{s['quote']}” ({s['status']})", size=9)], 0))
        for p in new:
            if sect is not None:
                sect.addprevious(p)
            else:
                body.append(p)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def _raw_answers(data: bytes, template: dict) -> dict[str, list[str]]:
    d = docx.Document(io.BytesIO(data))
    known = {q["id"] for q in template["questions"]}
    inferred_heads = {q["text"].split("\n")[0].strip() for q in template["questions"] if q.get("inferred")}
    out: dict[str, list[str]] = {}
    current = None
    for p in _all_paragraphs(d):
        text = _ptext(p)
        if not text:
            continue
        if text in inferred_heads:        # otomatik numaralı soru başlığı: önceki sorunun bloğu biter
            current = None
            continue
        m = QNUM.match(text)
        if m and m.group(1) in known:
            current = m.group(1)
            out[current] = []
            continue
        if SECTION.match(text) or HEADING_NUM.match(text):
            current = None
            continue
        if current:
            out[current].append(text)
    return out


def read_filled_form(data: bytes, template: dict, template_bytes: bytes | None = None) -> dict:
    """Doldurulmuş (başkasının hazırladığı) formdan soru numarasına göre yanıtları çıkarır.
    Boş şablon verilirse, şablonda zaten bulunan satırlar (soru metni, tablo başlıkları, 'TOPLAM' vb.) yanıttan çıkarılır."""
    filled = _raw_answers(data, template)
    noise: dict[str, set[str]] = {}
    if template_bytes is not None:
        for qid, lines in _raw_answers(template_bytes, template).items():
            noise[qid] = {x.strip() for x in lines}
    answers = {}
    for q in template["questions"]:
        qlines = {x.strip() for x in q["text"].split("\n")}
        lines = [x for x in filled.get(q["id"], []) if x.strip() not in qlines and x.strip() not in noise.get(q["id"], set())]
        # otomatik numaralı sorular: metinde numara yok, soru metninden sonrasını al
        answers[q["id"]] = {"text": "\n".join(lines).strip()}
    inferred = [q for q in template["questions"] if q.get("inferred")]
    if inferred:
        d = docx.Document(io.BytesIO(data))
        texts = [_ptext(p) for p in _all_paragraphs(d)]
        tmpl_lines = set()
        if template_bytes is not None:
            tmpl_lines = {_ptext(p) for p in _all_paragraphs(docx.Document(io.BytesIO(template_bytes)))}
        heads = [(i, q) for q in inferred for i, t in enumerate(texts) if t and t == q["text"].split("\n")[0].strip()]
        all_starts = sorted({i for i, t in enumerate(texts) if t and (QNUM.match(t) or SECTION.match(t) or HEADING_NUM.match(t))}
                            | {i for i, _ in heads})
        for i, q in heads:
            nxt = next((j for j in all_starts if j > i), len(texts))
            qlines = {x.strip() for x in q["text"].split("\n")}
            body = [t for t in texts[i + 1:nxt] if t and t not in qlines and t not in tmpl_lines]
            answers[q["id"]] = {"text": "\n".join(body).strip()}
    return answers
