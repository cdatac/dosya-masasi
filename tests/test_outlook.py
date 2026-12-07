"""Masaüstü Outlook (COM) ve izlenen klasör kaynakları — sahte Outlook nesneleriyle."""
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from dosyamasasi.app import App
from dosyamasasi.config import Config
from dosyamasasi.outlook_local import (OL_APPOINTMENT, OL_CALENDAR, OL_INBOX, OL_MAIL_ITEM, OL_SENT, PR_ATTACH_CID,
                                       PR_HEADERS, PR_IN_REPLY_TO, PR_MESSAGE_ID, PR_SMTP, OutlookDesktop, sync_outlook)
from dosyamasasi.watch import scan_watch_folder


# ------------------------------------------------------------------ sahte Outlook
class PA:
    def __init__(self, props):
        self.props = props

    def GetProperty(self, tag):
        if tag not in self.props:
            raise Exception("özellik yok")
        return self.props[tag]


class Coll:
    def __init__(self, items):
        self.items = list(items)

    @property
    def Count(self):
        return len(self.items)

    def Item(self, i):
        return self.items[i - 1]


class ExUser:
    def __init__(self, smtp):
        self.PrimarySmtpAddress = smtp


class Entry:
    def __init__(self, typ, smtp=""):
        self.Type, self._smtp = typ, smtp
        self.PropertyAccessor = PA({PR_SMTP: smtp} if smtp else {})

    def GetExchangeUser(self):
        return ExUser(self._smtp) if self.Type == "EX" else None


class Recip:
    def __init__(self, addr, typ=1, ex_smtp=""):
        self.Address, self.Type = addr, typ
        self.AddressEntry = Entry("EX" if ex_smtp else "SMTP", ex_smtp)
        self.PropertyAccessor = PA({})


class Att:
    def __init__(self, name, data, cid=""):
        self.FileName, self._data, self.Type, self.Size = name, data, 1, len(data)
        self.PropertyAccessor = PA({PR_ATTACH_CID: cid} if cid else {})

    def SaveAsFile(self, path):
        with open(path, "wb") as f:
            f.write(self._data)


class Mail:
    Class = OL_MAIL_ITEM

    def __init__(self, subject, when, sender="ayse@musteri.com.tr", body="", msgid="", sender_ex="", to=(),
                 atts=(), headers="", conv="CONV", in_reply=""):
        self.Subject, self.ReceivedTime, self.SentOn = subject, when, when
        self.SenderName = "Ayşe Yılmaz"
        self.SenderEmailType = "EX" if sender_ex else "SMTP"
        self.SenderEmailAddress = "/O=EXCHANGELABS/OU=.../CN=ayse" if sender_ex else sender
        self.Sender = Entry("EX", sender_ex) if sender_ex else Entry("SMTP")
        self.Body, self.HTMLBody, self.ConversationID = body, f"<p>{body}</p>", conv
        self.Recipients = Coll(to)
        self.Attachments = Coll(atts)
        props = {PR_HEADERS: headers}
        if msgid:
            props[PR_MESSAGE_ID] = msgid
        if in_reply:
            props[PR_IN_REPLY_TO] = in_reply
        self.PropertyAccessor = PA(props)


class Meeting:
    Class = 53
    ReceivedTime = SentOn = None


class Items:
    def __init__(self, items):
        self.items, self.i = list(items), 0
        self.added = []

    @property
    def Count(self):
        return len(self.items)

    def Sort(self, key, desc):
        assert key == "[ReceivedTime]"
        self.items.sort(key=lambda x: x.ReceivedTime or datetime.min.replace(tzinfo=timezone.utc), reverse=desc)

    def GetFirst(self):
        self.i = 0
        return self.GetNext()

    def GetNext(self):
        if self.i >= len(self.items):
            return None
        self.i += 1
        return self.items[self.i - 1]

    def Add(self, kind):
        a = Appt()
        self.added.append(a)
        return a


class Folder:
    def __init__(self, name, items=(), subfolders=(), parent=None):
        self.Name, self._items, self.Folders, self.Parent = name, list(items), Coll(subfolders), parent

    @property
    def Items(self):
        return Items(self._items)


class Appt:
    saved = []

    def Save(self):
        self.EntryID = "APPT1"
        Appt.saved.append(self)


class Store:
    def __init__(self, name, folders):
        self.DisplayName, self.f = name, folders

    def GetDefaultFolder(self, fid):
        return self.f[fid]

    def GetRootFolder(self):
        return self.f["root"]


class NS:
    def __init__(self, folders, stores=()):
        self.f, self.Stores = folders, Coll(stores)
        self.Accounts = Coll([type("A", (), {"SmtpAddress": "elif@buro.av.tr"})()])
        self.CurrentUser = type("U", (), {"Name": "Elif"})()

    def GetDefaultFolder(self, fid):
        return self.f[fid]


class OutlookApp:
    def __init__(self, ns):
        self.ns, self.created = ns, []

    def GetNamespace(self, name):
        assert name == "MAPI"
        return self.ns

    def CreateItem(self, kind):
        assert kind == OL_APPOINTMENT
        a = Appt()
        self.created.append(a)
        return a


def local(days_ago=0, hour=10):
    # pywin32 tarihleri yerel saati UTC etiketiyle döndürür; bunu taklit et
    d = datetime.now() - timedelta(days=days_ago)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)


def make_outlook():
    sub = Folder("Müvekkiller", [Mail("Alt klasör iletisi", local(1), msgid="<sub@x>")])
    inbox_items = [
        Mail("2026/041 ek bilgi talebi", local(1), msgid="<a1@musteri>", body="Ekte yazı var.",
             to=[Recip("elif@buro.av.tr"), Recip("", 2, ex_smtp="can@buro.av.tr")],
             atts=[Att("yazi.pdf", b"%PDF-1.4 sahte"), Att("image001.png", b"PNG", cid="logo@01")],
             headers="Message-ID: <a1@musteri>\r\nReferences: <r0@x>\r\n <r1@x>\r\n"),
        Mail("Bülten: Aralık", local(2), sender="bulten@hukuk.com", headers="List-Unsubscribe: <mailto:x>\r\n"),
        Mail("Kurum içi not", local(3), sender_ex="mehmet@buro.av.tr", msgid="<ex@buro>"),
        Mail("Çok eski ileti", local(90), msgid="<old@x>"),
        Meeting(),
    ]
    root = Folder("elif@buro.av.tr")
    inbox = Folder("Gelen Kutusu", inbox_items, [sub], parent=root)
    root.Folders = Coll([inbox])
    sent = Folder("Gönderilmiş Öğeler", [Mail("Re: 2026/041 ek bilgi talebi", local(0, 9), sender="elif@buro.av.tr",
                                               msgid="<s1@buro>", in_reply="<a1@musteri>")])
    cal = Folder("Takvim")
    return OutlookApp(NS({OL_INBOX: inbox, OL_SENT: sent, OL_CALENDAR: cal}))


@pytest.fixture
def core(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.app.firm_domains = ["buro.av.tr"]
    cfg.app.mail_source = "outlook"
    ol = make_outlook()
    c = App(cfg, outlook_factory=lambda: ol)
    c._fake = ol
    return c


def test_outlook_message_mapping(core):
    msgs = core.outlook.fetch("inbox", datetime.now(timezone.utc) - timedelta(days=30))
    assert [m["subject"] for m in msgs] == ["2026/041 ek bilgi talebi", "Bülten: Aralık", "Kurum içi not"]
    a = msgs[0]
    assert a["message_id"] == "<a1@musteri>" and a["refs"] == ["<r0@x>", "<r1@x>"]
    assert a["to_addrs"] == ["elif@buro.av.tr"] and a["cc_addrs"] == ["can@buro.av.tr"]
    assert [x["filename"] for x in a["attachments"]] == ["yazi.pdf"]          # imza logosu atlandı
    assert a["attachments"][0]["data"].startswith(b"%PDF") and a["source"] == "outlook"
    assert a["sent_at"].startswith(local(1).strftime("%Y-%m-%dT10:00:00"))     # yerel saat korunur
    assert msgs[1]["bulk"] is True
    assert msgs[2]["from_addr"] == "mehmet@buro.av.tr"                         # Exchange adresi SMTP'ye çevrildi


def test_outlook_subfolder_path(core):
    msgs = core.outlook.fetch("Gelen Kutusu/Müvekkiller", datetime.now(timezone.utc) - timedelta(days=30))
    assert msgs[0]["message_id"] == "<sub@x>"
    with pytest.raises(Exception, match="bulunamadı"):
        core.outlook.fetch("Gelen Kutusu/Yok", datetime.now(timezone.utc))


def test_outlook_sync_incremental_and_routing(core):
    mid = core.desk.create_matter({"code": "2026/041", "title": "Atlas"})
    st = core.sync_now()
    assert st["yeni"] == 4 and st["klasor"] == {"inbox": 3, "sentitems": 1}
    e = core.db.one("SELECT * FROM emails WHERE message_id='<a1@musteri>'")
    assert e["matter_id"] == mid and e["source"] == "outlook"
    assert core.db.one("SELECT filename FROM attachments WHERE email_id=?", [e["id"]])["filename"] == "yazi.pdf"
    reply = core.db.one("SELECT * FROM emails WHERE message_id='<s1@buro>'")
    assert reply["matter_id"] == mid                                           # aynı zincir
    assert core.db.kv_get("last_sync") and core.mail_status()["connected"]
    # ikinci tur: hiçbir şey yeni değil; yeni gelen ileti alınır
    assert core.sync_now()["yeni"] == 0
    core._fake.ns.f[OL_INBOX]._items.append(Mail("Yeni talimat 2026/041", local(0, 11), msgid="<n1@musteri>"))
    assert core.sync_now()["yeni"] == 1


def test_outlook_error_is_reported(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.app.mail_source = "outlook"

    def broken():
        raise RuntimeError("Outlook açılamadı")
    c = App(cfg, outlook_factory=broken)
    with pytest.raises(Exception, match="Outlook açılamadı"):
        c.sync_now()
    st = c.mail_status()
    assert not st["connected"] and "açılamadı" in st["error"]
    assert c.sync_now(background=True)["hatalar"]          # arka planda hata yükseltilmez
    assert c.check_outlook()["connected"] is False


def test_outlook_check_and_calendar(core):
    r = core.check_outlook()
    assert r["connected"] and r["account"] == "elif@buro.av.tr" and r["inbox_count"] == 5
    mid = core.desk.create_matter({"code": "2026/041", "title": "Atlas"})
    did = core.db.insert("deadlines", {"matter_id": mid, "title": "Ek bilgi cevabı", "due_date": "2026-12-21",
                                       "kind": "firm", "status": "oneri", "basis": "Kurum yazısı", "rule": "15 gün"})
    d = core.desk.approve_deadline(did)
    appt = core._fake.created[-1]
    assert d["outlook_event_id"] == "APPT1" and appt.AllDayEvent and appt.Start == datetime(2026, 12, 21)
    assert appt.Subject.startswith("SÜRE: Ek bilgi cevabı — 2026/041") and appt.ReminderMinutesBeforeStart == 4320


def test_settings_mail_source_validation(core, tmp_path):
    core.cfg.source = str(tmp_path / "config.toml")
    core.save_settings({"app": {"mail_source": "yok", "watch_folder": str(tmp_path)}})
    assert core.mail_status()["label"] == "İzlenen klasör" and core.calendar() is None
    with pytest.raises(ValueError):
        core.save_settings({"app": {"mail_source": "imap"}})


EML = """From: Ayşe <ayse@musteri.com.tr>
To: elif@buro.av.tr
Subject: 2026/041 imzalı sözleşme {mid}
Message-ID: <{mid}>
Date: Mon, 07 Dec 2026 09:00:00 +0300
Content-Type: text/plain; charset=utf-8

İmzalı sözleşme ektedir.
"""


def test_watch_folder(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path / "veri")
    cfg.app.mail_source = "yok"
    w = tmp_path / "gelen"
    (w / "alt").mkdir(parents=True)
    cfg.app.watch_folder = str(w)
    c = App(cfg)
    mid = c.desk.create_matter({"code": "2026/041", "title": "Atlas"})
    old = time.time() - 60
    for i, p in enumerate([w / "a.eml", w / "alt" / "b.eml"]):
        p.write_text(EML.format(mid=f"w{i}@x"), "utf-8")
        os.utime(p, (old, old))
    (w / "notlar.txt").write_text("yok say")
    fresh = w / "yaziliyor.eml"
    fresh.write_text(EML.format(mid="w9@x"), "utf-8")           # henüz yazılıyor: sonraki tura kalır
    st = c.sync_now()
    assert st["yeni"] == 2 and c.db.kv_get("watch_last")["bekleyen"] == 1
    assert c.db.one("SELECT matter_id, source FROM emails WHERE message_id='<w0@x>'") == {"matter_id": mid, "source": "klasor"}
    os.utime(fresh, (old, old))
    assert c.sync_now()["yeni"] == 1
    assert c.sync_now()["yeni"] == 0                              # aynı dosyalar yeniden okunmaz
    assert scan_watch_folder(str(w), c.desk)["okunan"] == 0
    with pytest.raises(FileNotFoundError):
        scan_watch_folder(str(tmp_path / "yok"), c.desk)


def test_no_source_selected_message(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.app.mail_source = "yok"
    with pytest.raises(RuntimeError, match="kaynağı seçilmedi"):
        App(cfg).sync_now()


def test_pick_folder_windows(monkeypatch):
    import subprocess
    from dosyamasasi import pickers
    seen = {}

    def fake_run(cmd, **kw):
        seen["env"] = kw["env"]
        return subprocess.CompletedProcess(cmd, 0, "C:\\Users\\Elif\\Google Drive\\Outlook-Sync\r\n".encode("utf-8"), b"")
    monkeypatch.setattr(pickers.sys, "platform", "win32")
    monkeypatch.setattr(pickers.subprocess, "run", fake_run)
    assert pickers.pick_folder("Seçin", "C:\\") == "C:\\Users\\Elif\\Google Drive\\Outlook-Sync"
    assert seen["env"]["DM_TITLE"] == "Seçin"
    monkeypatch.setattr(pickers.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, b"", b""))
    assert pickers.pick_folder() is None                      # vazgeçildi


def test_import_skips_missing_output_dir(core):
    res = core.import_sync_config(b'{"settings": {"output_dir": "Q:\\\\Yok\\\\Outlook-Sync"}, "profiles": []}')
    assert any("bu bilgisayarda yok" in u for u in res["uyarilar"]) and not core.cfg.app.export_dir


class ComError(Exception):
    """pywintypes.com_error benzeri: (hresult, metin, (wcode, kaynak, açıklama, yardım, id, scode), argerr)."""


STORE_FAIL = ComError(-2147352567, "Özel durum oluştu.",
                      (4096, "Microsoft Outlook", "The information store could not be opened.", None, 0, -2147221219), None)


def test_store_failure_is_explained_and_worked_around(tmp_path):
    from dosyamasasi.outlook_local import OutlookDesktop, OutlookError, friendly
    assert "posta kutusunu açamadı" in friendly(STORE_FAIL)
    good = make_outlook()
    ns = good.ns
    inbox = ns.f[OL_INBOX]

    class BrokenStore:
        DisplayName = "Çevrimiçi Arşiv - elif@buro.av.tr"
        def GetRootFolder(self): raise STORE_FAIL
        def GetDefaultFolder(self, fid): raise STORE_FAIL

    from test_outlook import Store as _S  # noqa
    ok_store = Store("elif@buro.av.tr", {OL_INBOX: inbox, OL_SENT: ns.f[OL_SENT], "root": inbox.Parent})
    ns.Stores = Coll([BrokenStore(), ok_store])
    logons = []
    ns.Logon = lambda *a: logons.append(a)
    real = ns.GetDefaultFolder
    ns.GetDefaultFolder = lambda fid: (_ for _ in ()).throw(STORE_FAIL)   # varsayılan kutu açılamıyor
    ol = OutlookDesktop("", lambda: good)
    assert ol.stores() == ["elif@buro.av.tr"]                       # açılamayan kutu listelenmez
    assert ol.check()["inbox_count"] == 5 and logons                # açılabilen kutuya düşer, oturum açılır
    ns.Stores = Coll([BrokenStore()])
    try:
        ol.check()
        assert False
    except OutlookError as e:
        assert "posta kutusunu açamadı" in str(e) and "-2147" not in str(e)
    ns.GetDefaultFolder = real
