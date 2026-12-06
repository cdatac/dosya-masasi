"""E-posta ayrıştırma ve temizleme (RFC 822 / .eml ve Graph iletileri için ortak biçim)."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

# ---------------------------------------------------------------- metin yardımcıları

_TR_LOWER = str.maketrans({"I": "ı", "İ": "i"})


def tr_lower(s: str) -> str:
    return (s or "").translate(_TR_LOWER).lower()


class _HTMLText(HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head"):
            self.skip += 1
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head") and self.skip:
            self.skip -= 1
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    p = _HTMLText()
    try:
        p.feed(html or "")
        p.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", html or "")
    text = "".join(p.out).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


_SUBJ_PREFIX = re.compile(
    r"^\s*((re|fw|fwd|ynt|yan[ıi]t|cevap|ilt|i̇lt|ilet|aw|wg|tr)\s*(\[\d+\])?\s*:\s*)+",
    re.IGNORECASE,
)


def normalize_subject(subject: str) -> str:
    s = _SUBJ_PREFIX.sub("", subject or "")
    s = re.sub(r"\[(external|harici|dış)\]", "", s, flags=re.IGNORECASE)
    return tr_lower(re.sub(r"\s+", " ", s).strip())


# Alıntı ve imza kesme noktaları (Türkçe + İngilizce Outlook/Gmail kalıpları)
_CUT_PATTERNS = [
    r"^-{2,}\s*(original message|özgün ileti|orijinal mesaj|asıl ileti)\s*-{2,}",
    r"^_{10,}\s*$",
    r"^(from|kimden|gönderen)\s*:.*\n(sent|gönderildi|tarih|date|to|kime)\s*:",
    r"^on .{5,120} wrote:\s*$",
    r"^.{5,160}(tarihinde|zamanında).{0,120}(şunu )?yazdı:\s*$",
    r"^-- ?$",
    r"^(bu e-?posta|bu ileti|this e-?mail|this message)[^\n]{0,80}(gizli|confidential|privileged)",
]
_CUT_RE = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in _CUT_PATTERNS]


def clean_body(text: str, max_chars: int = 12000) -> str:
    """Alıntılanan önceki iletileri, imzayı ve gizlilik uyarısını ayıklar."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    cut = len(t)
    for rx in _CUT_RE:
        m = rx.search(t)
        if m and m.start() > 20:          # en baştaki eşleşmeyi kesme
            cut = min(cut, m.start())
    t = t[:cut]
    lines = [ln for ln in t.split("\n") if not ln.lstrip().startswith(">")]
    t = "\n".join(lines)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t[:max_chars]


def content_hash(from_addr: str, sent_at: str, subject: str, clean_text: str) -> str:
    h = hashlib.sha256()
    for part in (tr_lower(from_addr), (sent_at or "")[:16], normalize_subject(subject), clean_text[:2000]):
        h.update(part.encode("utf-8", "ignore"))
        h.update(b"\x00")
    return h.hexdigest()


def domain_of(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].lower() if addr and "@" in addr else ""


# ---------------------------------------------------------------- ek metni

def attachment_text(filename: str, content_type: str, data: bytes, limit: int = 200_000) -> str:
    name = (filename or "").lower()
    try:
        if name.endswith(".pdf") or content_type == "application/pdf":
            try:
                from pypdf import PdfReader  # isteğe bağlı
            except ImportError:
                return ""
            reader = PdfReader(io.BytesIO(data))
            out = []
            for page in reader.pages[:60]:
                out.append(page.extract_text() or "")
                if sum(map(len, out)) > limit:
                    break
            return "\n".join(out)[:limit]
        if name.endswith(".docx"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
            xml = re.sub(r"</w:p>", "\n", xml)
            return html_to_text(re.sub(r"<[^>]+>", "", xml))[:limit]
        if name.endswith(".xlsx"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "xl/sharedStrings.xml" not in z.namelist():
                    return ""
                xml = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
            return " | ".join(re.findall(r"<t[^>]*>([^<]*)</t>", xml))[:limit]
        if name.endswith((".txt", ".csv")) or content_type.startswith("text/plain"):
            return _decode(data)[:limit]
        if name.endswith((".htm", ".html")) or content_type == "text/html":
            return html_to_text(_decode(data))[:limit]
    except Exception:
        return ""
    return ""


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "windows-1254", "iso-8859-9"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace")


# ---------------------------------------------------------------- RFC 822

def _addr_list(values) -> list[tuple[str, str]]:
    return [(n.strip(), a.strip().lower()) for n, a in getaddresses([str(v) for v in values if v]) if a]


def _iso(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _msgids(value: str) -> list[str]:
    return re.findall(r"<[^<>\s]+>", value or "")


def _safe_text(part) -> str:
    """Bildirilen karakter kümesine göre çözer; bildirilmemişse UTF-8 → windows-1254 → ISO-8859-9 dener."""
    payload = part.get_payload(decode=True) or b""
    cs = (part.get_content_charset() or "").lower()
    if cs and cs not in ("us-ascii", "ascii"):
        try:
            return payload.decode(cs)
        except (LookupError, UnicodeDecodeError):
            pass
    return _decode(payload)


def parse_rfc822(raw: bytes, origin: str = "") -> dict:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    frm = _addr_list(msg.get_all("From", []))
    to = _addr_list(msg.get_all("To", []))
    cc = _addr_list(msg.get_all("Cc", []))
    try:
        date = parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
    except Exception:
        date = None

    plain, html, attachments = [], [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        disp = part.get_content_disposition()
        ctype = part.get_content_type()
        fname = part.get_filename()
        if disp == "attachment" or (fname and disp != "inline") or (fname and not ctype.startswith("text/")):
            data = part.get_payload(decode=True) or b""
            attachments.append({"filename": fname or "ek", "content_type": ctype, "data": data})
        elif ctype == "text/plain":
            plain.append(_safe_text(part))
        elif ctype == "text/html":
            html.append(_safe_text(part))
    body = "\n".join(plain).strip() or html_to_text("\n".join(html))

    message_id = (_msgids(msg.get("Message-ID", "")) or [""])[0]
    refs = _msgids(msg.get("References", ""))
    irt = (_msgids(msg.get("In-Reply-To", "")) or [""])[0]
    subject = str(msg.get("Subject", "") or "")
    bulk = bool(msg.get("List-Unsubscribe") or msg.get("List-Id")
                or str(msg.get("Precedence", "")).lower() in ("bulk", "list", "junk")
                or str(msg.get("Auto-Submitted", "no")).lower() not in ("no", ""))
    return finalize({
        "message_id": message_id,
        "graph_id": None,
        "conversation_id": "",
        "in_reply_to": irt,
        "refs": refs,
        "subject": subject,
        "from_name": frm[0][0] if frm else "",
        "from_addr": frm[0][1] if frm else "",
        "to_addrs": [a for _, a in to],
        "cc_addrs": [a for _, a in cc],
        "sent_at": _iso(date),
        "body_text": body,
        "attachments": attachments,
        "bulk": bulk,
        "origin": origin,
    })


def finalize(m: dict) -> dict:
    m["norm_subject"] = normalize_subject(m.get("subject", ""))
    m["clean_text"] = clean_body(m.get("body_text", ""))
    m["content_hash"] = content_hash(m.get("from_addr", ""), m.get("sent_at", ""), m.get("subject", ""), m["clean_text"])
    if not m.get("message_id"):
        m["message_id"] = "<hash-" + m["content_hash"][:32] + "@dosyamasasi>"
    if re.match(r"^(no-?reply|donotreply|do-not-reply|bulten|newsletter|mailer-daemon)", m.get("from_addr", "")):
        m["bulk"] = True
    return m
