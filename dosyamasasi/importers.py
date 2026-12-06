"""Geçmiş e-posta arşivini okuma.

Desteklenen biçimler (klasör içinde karışık olabilir, alt klasörler taranır):
  .eml   — libratom / Outlook / Thunderbird dışa aktarımı (önerilen)
  .mbox  — Gmail Takeout, Thunderbird
  .msg   — Outlook tek ileti (isteğe bağlı: pip install extract-msg)
  .pst   — Outlook veri dosyası (isteğe bağlı: pip install libpff-python)
"""
from __future__ import annotations

import logging
import mailbox
from pathlib import Path
from typing import Iterator

from .mailparse import finalize, parse_rfc822

log = logging.getLogger(__name__)


class ImportStats:
    def __init__(self):
        self.read = 0
        self.skipped: dict[str, int] = {}
        self.errors = 0

    def skip(self, why: str):
        self.skipped[why] = self.skipped.get(why, 0) + 1

    def as_dict(self):
        return {"okunan": self.read, "atlanan": self.skipped, "hata": self.errors}


def iter_archive(path: str, stats: ImportStats | None = None) -> Iterator[dict]:
    stats = stats or ImportStats()
    p = Path(path).expanduser()
    files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
    for f in files:
        ext = f.suffix.lower()
        try:
            if ext == ".eml":
                yield _count(stats, parse_rfc822(f.read_bytes(), origin=str(f)))
            elif ext == ".mbox" or (ext == "" and _looks_like_mbox(f)):
                for i, m in enumerate(mailbox.mbox(str(f), create=False)):
                    try:
                        yield _count(stats, parse_rfc822(m.as_bytes(), origin=f"{f}#{i}"))
                    except Exception:
                        stats.errors += 1
            elif ext == ".msg":
                m = _read_msg(f)
                if m is None:
                    stats.skip(".msg (extract-msg kurulu değil)")
                else:
                    yield _count(stats, m)
            elif ext == ".pst":
                yield from _read_pst(f, stats)
            else:
                stats.skip(ext or "uzantısız")
        except Exception as e:  # bozuk dosya tüm içe aktarmayı durdurmasın
            log.warning("Okunamadı %s: %s", f, e)
            stats.errors += 1


def _count(stats: ImportStats, m: dict) -> dict:
    stats.read += 1
    return m


def _looks_like_mbox(f: Path) -> bool:
    try:
        with open(f, "rb") as fh:
            return fh.read(5) == b"From "
    except OSError:
        return False


def _read_msg(f: Path) -> dict | None:
    try:
        import extract_msg  # type: ignore
    except ImportError:
        return None
    from email.utils import getaddresses
    from .mailparse import _iso, html_to_text
    msg = extract_msg.Message(str(f))
    try:
        frm = getaddresses([msg.sender or ""])
        to = getaddresses([msg.to or ""])
        cc = getaddresses([msg.cc or ""])
        body = msg.body or html_to_text((msg.htmlBody or b"").decode("utf-8", "ignore"))
        atts = []
        for a in msg.attachments:
            data = getattr(a, "data", None)
            if isinstance(data, bytes):
                atts.append({"filename": a.longFilename or a.shortFilename or "ek",
                             "content_type": getattr(a, "mimetype", "") or "", "data": data})
        return finalize({
            "message_id": (msg.messageId or "").strip(),
            "graph_id": None, "conversation_id": "",
            "in_reply_to": (msg.inReplyTo or "").strip(), "refs": [],
            "subject": msg.subject or "",
            "from_name": frm[0][0] if frm else "", "from_addr": (frm[0][1] if frm else "").lower(),
            "to_addrs": [a.lower() for _, a in to if a], "cc_addrs": [a.lower() for _, a in cc if a],
            "sent_at": _iso(msg.date) if msg.date else "",
            "body_text": body, "attachments": atts, "bulk": False, "origin": str(f),
        })
    finally:
        msg.close()


def _read_pst(f: Path, stats: ImportStats) -> Iterator[dict]:
    try:
        import pypff  # type: ignore
    except ImportError:
        stats.skip(".pst (libpff-python kurulu değil — önce libratom ile .eml'e çevirin)")
        return
    pst = pypff.file()
    pst.open(str(f))
    try:
        stack = [pst.get_root_folder()]
        while stack:
            folder = stack.pop()
            for i in range(folder.number_of_sub_folders):
                stack.append(folder.get_sub_folder(i))
            for i in range(folder.number_of_sub_messages):
                try:
                    m = folder.get_sub_message(i)
                    headers = m.transport_headers or ""
                    body = m.plain_text_body or b""
                    if isinstance(body, bytes):
                        body = body.decode("utf-8", "ignore")
                    raw = (headers.strip() + "\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n" + body).encode("utf-8")
                    yield _count(stats, parse_rfc822(raw, origin=f"{f}#{folder.name}/{i}"))
                except Exception:
                    stats.errors += 1
    finally:
        pst.close()


def archive_size_hint(path: str) -> int:
    p = Path(path).expanduser()
    if p.is_file():
        return 1
    return sum(1 for x in p.rglob("*") if x.is_file() and x.suffix.lower() in (".eml", ".msg", ".mbox", ".pst"))


__all__ = ["iter_archive", "ImportStats", "archive_size_hint"]
