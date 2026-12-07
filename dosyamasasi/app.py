"""Uygulama bileşenlerini birbirine bağlar ve arka plan işlerini yönetir."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from .auth import AuthError, GoogleAuth, MicrosoftAuth, TokenStore
from .config import Config, load_config
from .db import Database
from .gemini import GeminiClient
from .graph import GraphClient, sync_mail
from .outlook_local import OutlookDesktop, OutlookError, sync_outlook
from .watch import scan_watch_folder
from .service import Desk
from .views import Views

log = logging.getLogger(__name__)


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _merge(total: dict, st: dict):
    total["yeni"] += st.get("yeni", 0)
    total["yonlendirilen"] += st.get("yonlendirilen", 0)
    total["klasor"].update(st.get("klasor", {}))


class App:
    def __init__(self, cfg: Config | None = None, llm_override=None, outlook_factory=None):
        self.cfg = cfg or load_config()
        self.db = Database(self.cfg.app.database_url, self.cfg.app.data_path)
        self.store = TokenStore(self.cfg.app.data_path)
        self._llm_override = llm_override
        self._outlook_factory = outlook_factory
        self.jobs: dict[str, dict] = {}
        self._sync_lock = threading.Lock()
        self._stop = threading.Event()
        self.last_ping = 0.0
        self._wire()

    def _wire(self):
        self.ms = MicrosoftAuth(self.cfg.microsoft.tenant_id, self.cfg.microsoft.client_id,
                                self.cfg.microsoft.scopes, self.store)
        self.google = GoogleAuth(self.cfg.google, self.store, self.ms)
        self._llm = None
        self.outlook = OutlookDesktop(self.cfg.app.outlook_store, self._outlook_factory, self.cfg.app.data_path)
        self.desk = Desk(self.cfg, self.db, self.llm, self.calendar)
        self.views = Views(self.desk)
        from .bildirim.workspace import Filings
        self.filings = Filings(self.db, self.cfg.app.data_path, self.llm)

    def settings(self) -> dict:
        from .config import config_as_dict, default_config_path
        return {"values": config_as_dict(self.cfg), "path": self.cfg.source or str(default_config_path())}

    def save_settings(self, changes: dict) -> dict:
        """Ayarları yazar ve uygulamayı yeniden başlatmadan uygular (veritabanı adresi hariç)."""
        import copy
        from .config import save_config
        old_db = self.cfg.app.database_url
        new_cfg = copy.deepcopy(self.cfg)          # hatalı girişte mevcut ayarlar bozulmasın
        path = save_config(new_cfg, changes)
        self.cfg = new_cfg
        self._wire()
        return {"path": path, "restart_required": self.cfg.app.database_url != old_db, **self.settings()}

    # ------------------------------------------------------------ sağlayıcılar
    def llm(self):
        if self._llm_override is not None:
            return self._llm_override
        if not self.google.configured or not self.google.status().get("connected"):
            return None
        if self._llm is None:
            g = self.cfg.google
            self._llm = GeminiClient(self.google.access_token, g.project_id, g.location, g.fast_model, g.strong_model,
                                     g.api_endpoint, g.enterprise_app_id, g.enterprise_location)
        return self._llm

    def graph(self):
        if not self.ms.status().get("connected"):
            return None
        return GraphClient(self.ms.access_token)

    def calendar(self):
        """Onaylanan sürelerin yazılacağı takvim: seçili e-posta kaynağına göre."""
        src = self.cfg.app.mail_source
        if src == "outlook":
            return self.outlook
        if src == "microsoft365":
            return self.graph()
        return None

    def mail_status(self) -> dict:
        """Kenar çubuğu ve brifing için hızlı durum (Outlook'u açmaz; son denemenin sonucunu kullanır)."""
        a = self.cfg.app
        st = {"source": a.mail_source, "watch_folder": a.watch_folder, "outlook_store": a.outlook_store}
        if a.mail_source == "microsoft365":
            ms = self.ms.status()
            st.update(label="Microsoft 365", connected=bool(ms.get("connected")), configured=bool(ms.get("configured")),
                      account=ms.get("account", ""))
        elif a.mail_source == "outlook":
            last = self.db.kv_get("outlook_state") or {}
            st.update(label="Outlook (masaüstü)", configured=True, connected=bool(last.get("connected")),
                      account=last.get("account", ""), error=last.get("error", ""), checked_at=last.get("at", ""))
        else:
            st.update(label="İzlenen klasör" if a.watch_folder else "E-posta kaynağı yok", configured=bool(a.watch_folder),
                      connected=bool(a.watch_folder) and Path(a.watch_folder).expanduser().is_dir(), account="")
        if a.watch_folder:
            st["watch_ok"] = Path(a.watch_folder).expanduser().is_dir()
            st["watch_last"] = self.db.kv_get("watch_last")
        return st

    def check_outlook(self) -> dict:
        try:
            r = self.outlook.check()
            r["at"] = _now()
        except Exception as e:
            r = {"connected": False, "error": str(e), "at": _now()}
        self.db.kv_set("outlook_state", r)
        return r

    def status(self) -> dict:
        return {"microsoft": self.ms.status(), "google": self.google.status(), "mail": self.mail_status(), "sync_interval": self.cfg.app.sync_interval_minutes,
                "last_sync": self.db.kv_get("last_sync"), "config_file": self.cfg.source,
                "firm_domains": self.cfg.app.firm_domains, "jobs": self.jobs,
                "archive": self.db.kv_get("archive_progress")}

    # ------------------------------------------------------------ işler
    def sync_now(self, background: bool = False) -> dict:
        """Seçili e-posta kaynağını ve izlenen klasörü eşitler."""
        a = self.cfg.app
        total = {"yeni": 0, "yonlendirilen": 0, "klasor": {}, "kaynak": a.mail_source, "hatalar": []}
        with self._sync_lock:
            ran = False
            if a.mail_source == "microsoft365":
                g = self.graph()
                if g:
                    _merge(total, sync_mail(g, self.desk, a.sync_folders, a.initial_sync_days))
                    ran = True
                elif not background and not a.watch_folder:
                    raise AuthError("Microsoft 365'e bağlı değil")
            elif a.mail_source == "outlook":
                try:
                    _merge(total, sync_outlook(self.outlook, self.desk, a.sync_folders, a.initial_sync_days))
                    self.db.kv_set("outlook_state", {**(self.db.kv_get("outlook_state") or {}), "connected": True,
                                                     "error": "", "at": _now()})
                    ran = True
                except Exception as e:
                    self.db.kv_set("outlook_state", {**(self.db.kv_get("outlook_state") or {}), "connected": False,
                                                     "error": str(e), "at": _now()})
                    if not background and not a.watch_folder:
                        raise OutlookError(str(e)) from e
                    total["hatalar"].append(f"Outlook: {e}")
            if a.watch_folder:
                try:
                    w = scan_watch_folder(a.watch_folder, self.desk)
                    self.db.kv_set("watch_last", {**w, "at": _now()})
                    _merge(total, {"yeni": w["yeni"], "yonlendirilen": w["yonlendirilen"], "klasor": {"izlenen": w["yeni"]}})
                    ran = True
                except Exception as e:
                    self.db.kv_set("watch_last", {"hata_mesaji": str(e), "at": _now()})
                    if not background and not ran:
                        raise
                    total["hatalar"].append(f"İzlenen klasör: {e}")
            if ran:
                self.db.kv_set("last_sync", _now())
            elif not background:
                raise RuntimeError("E-posta kaynağı seçilmedi. Bağlantılar → Ayarlar'dan seçin.")
        return total

    def start_background_sync(self):
        def loop():
            while not self._stop.is_set():
                try:
                    st = self.sync_now(background=True)
                    if st["yeni"] or st["hatalar"]:
                        log.info("Eşitleme: %s", st)
                except Exception as e:
                    log.warning("Arka plan eşitleme hatası: %s", e)
                self._stop.wait(max(1, self.cfg.app.sync_interval_minutes) * 60)
        threading.Thread(target=loop, name="sync", daemon=True).start()

    def start_archive_import(self, path: str, use_llm: bool = True) -> dict:
        job = self.jobs.get("archive")
        if job and job.get("running"):
            raise RuntimeError("Arşiv içe aktarma zaten çalışıyor")
        self.jobs["archive"] = {"running": True, "path": path, "started": time.time()}

        def progress(st):
            self.db.kv_set("archive_progress", {**st, "path": path})

        def run():
            try:
                self.desk.import_archive(path, use_llm=use_llm, progress=progress)
            finally:
                self.jobs["archive"]["running"] = False
        threading.Thread(target=run, name="archive", daemon=True).start()
        return self.jobs["archive"]

    def login(self, which: str) -> dict:
        if which == "microsoft":
            return self.ms.login()
        if which == "google":
            self._llm = None
            return self.google.login()
        raise ValueError(which)

    def logout(self, which: str):
        (self.ms if which == "microsoft" else self.google).logout()
        self._llm = None

    def stop(self):
        self._stop.set()
