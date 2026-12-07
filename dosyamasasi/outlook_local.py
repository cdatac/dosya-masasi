"""Masaüstü Outlook üzerinden e-posta ve takvim (Microsoft Graph API izni gerekmez).

Windows'taki klasik Outlook programına COM ile bağlanır: Outlook'ta açık hesabın
Gelen Kutusu / Gönderilmiş Öğeler (ve istenen diğer klasörler) okunur, onaylanan
süreler Outlook takvimine yazılır. "Yeni Outlook" COM desteklemediği için çalışmaz.

COM nesneleri iş parçacığına bağlıdır; her işlem kendi iş parçacığında
CoInitialize yapar ve Outlook nesnelerini o işlem içinde oluşturur.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .mailparse import finalize, html_to_text

log = logging.getLogger(__name__)

OL_SENT, OL_INBOX, OL_CALENDAR = 5, 6, 9
OL_MAIL_ITEM, OL_APPOINTMENT = 43, 1
OL_BY_VALUE = 1
FOLDER_IDS = {"inbox": OL_INBOX, "sentitems": OL_SENT, "gelen": OL_INBOX, "giden": OL_SENT}
INBOX_NAMES = {"inbox", "gelen kutusu", "gelen"}
SENT_NAMES = {"sent", "sent items", "sentitems", "gönderilmiş öğeler", "gonderilmis ogeler"}
PROP = "http://schemas.microsoft.com/mapi/proptag/"
PR_MESSAGE_ID = PROP + "0x1035001F"
PR_IN_REPLY_TO = PROP + "0x1042001F"
PR_HEADERS = PROP + "0x007D001F"
PR_SMTP = PROP + "0x39FE001F"
PR_ATTACH_CID = PROP + "0x3712001F"
MAX_ATTACHMENT = 25 * 1024 * 1024
_lock = threading.RLock()       # Outlook aynı anda tek işlem


class OutlookError(RuntimeError):
    pass


def _default_factory():
    if sys.platform != "win32":
        raise OutlookError("Masaüstü Outlook bağlantısı yalnızca Windows'ta çalışır")
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except ImportError as e:
        raise OutlookError("Outlook bileşeni (pywin32) eksik") from e
    pythoncom.CoInitialize()
    try:
        return win32com.client.Dispatch("Outlook.Application")
    except Exception as e:
        raise OutlookError("Outlook açılamadı. Klasik Outlook kurulu mu? (Yeni Outlook desteklenmez) — " + str(e)) from e


def _local_iso(dt) -> str:
    """Outlook tarihleri yerel saattir; pywin32 bunları bazen UTC etiketiyle döndürür."""
    if dt is None:
        return ""
    try:
        naive = datetime(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)
    except Exception:
        return ""
    if naive.year < 1990 or naive.year > 4000:       # Outlook "yok" tarihi 4501-01-01
        return ""
    return naive.astimezone().replace(microsecond=0).isoformat()


def _prop(obj, tag: str) -> str:
    try:
        v = obj.PropertyAccessor.GetProperty(tag)
        return v if isinstance(v, str) else ""
    except Exception:
        return ""


def _smtp_of_entry(entry, fallback: str = "") -> str:
    """Exchange (EX) adreslerini SMTP adresine çevirir."""
    try:
        if entry is not None and str(getattr(entry, "Type", "")).upper() == "EX":
            u = entry.GetExchangeUser()
            if u is not None and u.PrimarySmtpAddress:
                return u.PrimarySmtpAddress
            s = _prop(entry, PR_SMTP)
            if s:
                return s
    except Exception:
        pass
    return fallback if "@" in (fallback or "") else (fallback or "")


def _header(headers: str, name: str) -> str:
    m = re.search(rf"^{name}:[ \t]*(.*(?:\r?\n[ \t].*)*)", headers or "", re.I | re.M)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


class OutlookDesktop:
    """Klasik Outlook'a COM ile erişim. `factory` testlerde sahte Outlook verir."""

    def __init__(self, store: str = "", factory: Callable | None = None, attach_tmp: Path | None = None):
        self.store = (store or "").strip()
        self.factory = factory or _default_factory
        self.attach_tmp = attach_tmp

    # ------------------------------------------------------------ temel
    def _ns(self):
        return self.factory().GetNamespace("MAPI")

    def _store_obj(self, ns):
        if not self.store:
            return None
        for i in range(1, ns.Stores.Count + 1):
            st = ns.Stores.Item(i)
            if self.store.lower() in (str(st.DisplayName).lower(), _store_smtp(st).lower()):
                return st
        raise OutlookError(f"Outlook'ta “{self.store}” adlı posta kutusu bulunamadı")

    def folder(self, ns, name: str):
        """Klasör tanımını çözer. 'inbox' / 'sentitems' kısa adları; 'Inbox\\Müvekkil' ya da
        'Gelen Kutusu/Müvekkil' gibi yollar. Klasör adında '/' geçebildiği için (ör. 'Edith/Rialto')
        her seviyede en uzun eşleşen ad denenir."""
        fid = FOLDER_IDS.get(name.lower().strip())
        if fid:
            return self._default(ns, fid)
        toks = [t for t in re.split(r"(\\+|/)", name.strip()) if t != ""]
        names, seps = toks[0::2], toks[1::2]
        if not names:
            raise OutlookError(f"Outlook klasörü bulunamadı: {name}")
        starts = []
        first = names[0].strip().lower()
        if first in INBOX_NAMES:
            starts.append((self._default(ns, OL_INBOX), 1))
        elif first in SENT_NAMES:
            starts.append((self._default(ns, OL_SENT), 1))
        else:
            root = self._root(ns)
            starts += [(root, 0), (self._default(ns, OL_INBOX), 0)]   # kökte yoksa Gelen Kutusu altında
        for base, i in starts:
            f = _walk(base, names, seps, i)
            if f is not None:
                return f
        raise OutlookError(f"Outlook klasörü bulunamadı: {name}")

    def _default(self, ns, fid):
        st = self._store_obj(ns)
        return st.GetDefaultFolder(fid) if st else ns.GetDefaultFolder(fid)

    def _root(self, ns):
        st = self._store_obj(ns)
        return st.GetRootFolder() if st else ns.GetDefaultFolder(OL_INBOX).Parent

    def stores(self) -> list[str]:
        """Outlook'ta açık posta kutuları (paylaşılan ve arşiv .pst dahil)."""
        with _lock:
            ns = self._ns()
            return [str(ns.Stores.Item(i).DisplayName) for i in range(1, ns.Stores.Count + 1)]

    def folder_tree(self, depth: int = 4) -> list[str]:
        """Profil tanımlarken seçim için posta kutusundaki klasör yolları."""
        out: list[str] = []
        with _lock:
            ns = self._ns()

            def rec(f, prefix, d):
                for i in range(1, f.Folders.Count + 1):
                    c = f.Folders.Item(i)
                    path = f"{prefix}\\{c.Name}" if prefix else str(c.Name)
                    out.append(path)
                    if d < depth:
                        rec(c, path, d + 1)
            rec(self._root(ns), "", 1)
        return out[:3000]

    def check(self) -> dict:
        """Bağlantıyı dener: hesap ve klasörleri döner."""
        with _lock:
            ns = self._ns()
            st = self._store_obj(ns)
            account = ""
            try:
                account = _store_smtp(st) if st else (ns.Accounts.Item(1).SmtpAddress if ns.Accounts.Count else "")
            except Exception:
                pass
            inbox = self.folder(ns, "inbox")
            return {"connected": True, "account": account or str(getattr(ns.CurrentUser, "Name", "")),
                    "store": str(st.DisplayName) if st else "", "inbox_count": int(inbox.Items.Count)}

    # ------------------------------------------------------------ okuma
    def fetch(self, folder_name: str, since: datetime, limit: int = 5000) -> list[dict]:
        """`since` sonrası gelen iletileri yeniden eskiye doğru okur."""
        with _lock:
            ns = self._ns()
            return self._read(self.folder(ns, folder_name), since, f"outlook:{folder_name}", True, limit)

    def fetch_profile(self, spec: str, include_subfolders: bool, since: datetime, origin: str,
                      attachments: bool = True, limit: int = 5000) -> tuple[list[dict], list[str]]:
        """Profil klasörünü (ve istenirse alt klasörlerini) okur. (iletiler, okunan klasör yolları)."""
        with _lock:
            ns = self._ns()
            base = self.folder(ns, spec)
            folders = [base] + (_descendants(base) if include_subfolders else [])
            out, paths = [], []
            for f in folders:
                path = str(getattr(f, "FolderPath", "") or getattr(f, "Name", ""))
                paths.append(path)
                out += self._read(f, since, f"{origin}|{path}", attachments, limit)
            return out, paths

    def _read(self, folder, since: datetime, origin: str, attachments: bool, limit: int) -> list[dict]:
        # Tarih biçimi yerel ayara bağlı Restrict yerine sıralı gezinme
        out: list[dict] = []
        since_iso = since.astimezone().replace(microsecond=0).isoformat()
        items = folder.Items
        try:
            items.Sort("[ReceivedTime]", True)
        except Exception:
            pass
        it = items.GetFirst()
        while it is not None and len(out) < limit:
            try:
                if int(getattr(it, "Class", 0)) == OL_MAIL_ITEM:
                    when = _local_iso(getattr(it, "ReceivedTime", None)) or _local_iso(getattr(it, "SentOn", None))
                    if when and when < since_iso:
                        break
                    out.append(self.to_message(it, origin, attachments))
            except Exception as e:      # tek bozuk ileti eşitlemeyi durdurmasın
                log.warning("Outlook iletisi okunamadı: %s", e)
            it = items.GetNext()
        return out

    def to_message(self, it, origin: str = "outlook", attachments: bool = True) -> dict:
        headers = _prop(it, PR_HEADERS)
        sender_type = str(getattr(it, "SenderEmailType", "") or "").upper()
        from_addr = str(getattr(it, "SenderEmailAddress", "") or "")
        if sender_type == "EX":
            try:
                from_addr = _smtp_of_entry(it.Sender, from_addr)
            except Exception:
                pass
        to, cc = [], []
        try:
            for i in range(1, it.Recipients.Count + 1):
                r = it.Recipients.Item(i)
                addr = _smtp_of_entry(getattr(r, "AddressEntry", None), str(getattr(r, "Address", "") or ""))
                if not addr or "@" not in addr:
                    addr = _prop(r, PR_SMTP) or addr
                (cc if int(getattr(r, "Type", 1)) == 2 else to if int(getattr(r, "Type", 1)) == 1 else []).append(addr.lower())
        except Exception as e:
            log.debug("Alıcılar okunamadı: %s", e)
        body = str(getattr(it, "Body", "") or "")
        if not body.strip():
            body = html_to_text(str(getattr(it, "HTMLBody", "") or ""))
        refs = _header(headers, "References").split()
        return finalize({
            "message_id": _prop(it, PR_MESSAGE_ID).strip() or _header(headers, "Message-ID"),
            "graph_id": None,
            "conversation_id": str(getattr(it, "ConversationID", "") or ""),
            "in_reply_to": _prop(it, PR_IN_REPLY_TO).strip() or _header(headers, "In-Reply-To"),
            "refs": refs,
            "subject": str(getattr(it, "Subject", "") or ""),
            "from_name": str(getattr(it, "SenderName", "") or ""), "from_addr": from_addr.lower(),
            "to_addrs": [a for a in to if a], "cc_addrs": [a for a in cc if a],
            "sent_at": _local_iso(getattr(it, "ReceivedTime", None)) or _local_iso(getattr(it, "SentOn", None)),
            "body_text": body, "attachments": self._attachments(it) if attachments else [],
            "bulk": bool(_header(headers, "List-Unsubscribe")),
            "origin": origin, "source": "outlook",
        })

    def _attachments(self, it) -> list[dict]:
        out = []
        try:
            n = it.Attachments.Count
        except Exception:
            return out
        if not n:
            return out
        tmpdir = Path(tempfile.mkdtemp(prefix="dm-ol-", dir=str(self.attach_tmp) if self.attach_tmp else None))
        try:
            for i in range(1, n + 1):
                a = it.Attachments.Item(i)
                try:
                    if int(getattr(a, "Type", OL_BY_VALUE)) != OL_BY_VALUE or int(getattr(a, "Size", 0)) > MAX_ATTACHMENT:
                        continue
                    name = str(getattr(a, "FileName", "") or f"ek{i}")
                    if _prop(a, PR_ATTACH_CID) and re.search(r"\.(png|jpe?g|gif|bmp)$", name, re.I):
                        continue                   # imza logosu vb. satır içi görsel
                    p = tmpdir / f"{i}_{re.sub(r'[^\w.\- ]', '_', name)[:120]}"
                    a.SaveAsFile(str(p))
                    out.append({"filename": name, "content_type": "", "data": p.read_bytes()})
                except Exception as e:
                    log.warning("Ek kaydedilemedi: %s", e)
        finally:
            for f in tmpdir.glob("*"):
                try:
                    f.unlink()
                except OSError:
                    pass
            try:
                tmpdir.rmdir()
            except OSError:
                pass
        return out

    # ------------------------------------------------------------ takvim
    def create_deadline_event(self, d: dict, matter: dict | None) -> str:
        day = date.fromisoformat(d["due_date"])
        title = f"SÜRE: {d['title']}" + (f" — {matter['code']} {matter['title']}" if matter else "")
        with _lock:
            app = self.factory()
            ns = app.GetNamespace("MAPI")
            st = self._store_obj(ns)
            appt = st.GetDefaultFolder(OL_CALENDAR).Items.Add(OL_APPOINTMENT) if st else app.CreateItem(OL_APPOINTMENT)
            appt.Subject = title[:250]
            appt.Body = (f"Dayanak: {d.get('basis', '')}\nHesaplama: {d.get('rule', '')}\n{d.get('warning', '') or ''}\n"
                         "Dosya Masası tarafından avukat onayıyla eklendi.")
            appt.Start = datetime(day.year, day.month, day.day)
            appt.AllDayEvent = True
            appt.BusyStatus = 0
            appt.Categories = "Süre"
            appt.ReminderSet = True
            appt.ReminderMinutesBeforeStart = 3 * 24 * 60
            appt.Save()
            return str(getattr(appt, "EntryID", "") or "")


def _children(f) -> list:
    try:
        return [f.Folders.Item(i) for i in range(1, f.Folders.Count + 1)]
    except Exception:
        return []


def _walk(base, names: list[str], seps: list[str], i: int):
    if i >= len(names):
        return base
    kids = {str(c.Name).strip().casefold(): c for c in _children(base)}
    for j in range(len(names), i, -1):              # en uzun ad önce: 'Edith/Rialto' tek klasör olabilir
        cand = "".join(n + (seps[k] if k < j - 1 else "") for k, n in enumerate(names) if i <= k < j)
        c = kids.get(cand.strip().casefold())
        if c is not None:
            r = _walk(c, names, seps, j)
            if r is not None:
                return r
    return None


def _descendants(f, depth: int = 6) -> list:
    out = []
    if depth <= 0:
        return out
    for c in _children(f):
        out.append(c)
        out += _descendants(c, depth - 1)
    return out


def _store_smtp(st) -> str:
    try:
        return str(st.DisplayName)          # Outlook'ta posta kutusu adı genellikle e-posta adresidir
    except Exception:
        return ""


LIVE_DAYS = 14      # bundan eski iletiler arşiv kipinde işlenir (süre çıkarılmaz, Gemini özeti yapılmaz)


def _process(desk, msgs: list[dict], stats: dict, label: str, profile: dict | None = None) -> str:
    n, newest = 0, ""
    live_from = (datetime.now(timezone.utc) - timedelta(days=LIVE_DAYS)).astimezone().isoformat()
    for m in reversed(msgs):                            # eskiden yeniye: zincirler doğru kurulsun
        eid, new = desk.ingest(m)
        if new:
            n += 1
            desk.route(eid, "live" if (m.get("sent_at") or "") >= live_from else "archive")
            stats["yonlendirilen"] += 1
        elif profile:
            # İleti Gelen Kutusu'ndan alındıktan sonra avukat onu dosya klasörüne taşımış olabilir
            e = desk.db.one("SELECT matter_id, link_method FROM emails WHERE id=?", [eid])
            if e and e["matter_id"] != profile["matter_id"] and not (e["link_method"] or "").startswith("avukat"):
                desk.link(eid, profile["matter_id"], f"kural: Outlook klasörü ({profile['name']})", 0.99,
                          whole_thread=False)
                stats["tasinan"] = stats.get("tasinan", 0) + 1
        if m.get("sent_at") and m["sent_at"] > newest:
            newest = m["sent_at"]
    stats["klasor"][label] = stats["klasor"].get(label, 0) + n
    stats["yeni"] += n
    return newest


def sync_outlook(ol: OutlookDesktop, desk, folders: list[str], since_days: int) -> dict:
    """Önce dosya profillerinin klasörleri, sonra genel klasörler (Gelen / Gönderilmiş) artımlı okunur.
    Her klasör için son görülen tarih saklanır (10 dk örtüşmeyle)."""
    from .profiles import effective_folders
    stats = {"yeni": 0, "yonlendirilen": 0, "klasor": {}, "hatalar": []}
    now = datetime.now(timezone.utc)
    store = (ol.store or "varsayilan").lower()

    def since_for(key: str, days: int) -> datetime:
        last = desk.db.kv_get(key)
        return (datetime.fromisoformat(last) - timedelta(minutes=10)) if last else now - timedelta(days=days)

    for p in desk.profiles.list(enabled_only=True):
        use, _ = effective_folders(p)
        for spec in use:
            key = f"outlook:{store}:profil:{p['id']}:{spec.lower()}"
            try:
                msgs, _paths = ol.fetch_profile(spec, p["include_subfolders"], since_for(key, p["days_back"]),
                                                f"outlook-profil:{p['id']}", p["include_attachments"])
            except Exception as e:
                stats["hatalar"].append(f"{p['name']}: {e}")
                continue
            newest = _process(desk, msgs, stats, f"{p['name']}", p)
            desk.db.kv_set(key, newest or desk.db.kv_get(key) or now.isoformat())
    for folder in folders:
        key = f"outlook:{store}:{folder}"
        msgs = ol.fetch(folder, since_for(key, since_days))
        newest = _process(desk, msgs, stats, folder)
        desk.db.kv_set(key, newest or desk.db.kv_get(key) or now.isoformat())
    return stats
