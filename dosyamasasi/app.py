"""Uygulama bileşenlerini birbirine bağlar ve arka plan işlerini yönetir."""
from __future__ import annotations

import logging
import threading
import time

from .auth import AuthError, GoogleAuth, MicrosoftAuth, TokenStore
from .config import Config, load_config
from .db import Database
from .gemini import GeminiClient
from .graph import GraphClient, sync_mail
from .service import Desk
from .views import Views

log = logging.getLogger(__name__)


class App:
    def __init__(self, cfg: Config | None = None, llm_override=None):
        self.cfg = cfg or load_config()
        self.db = Database(self.cfg.app.database_url, self.cfg.app.data_path)
        self.store = TokenStore(self.cfg.app.data_path)
        self._llm_override = llm_override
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
        self.desk = Desk(self.cfg, self.db, self.llm, self.graph)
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

    def status(self) -> dict:
        return {"microsoft": self.ms.status(), "google": self.google.status(),
                "last_sync": self.db.kv_get("last_sync"), "config_file": self.cfg.source,
                "firm_domains": self.cfg.app.firm_domains, "jobs": self.jobs,
                "archive": self.db.kv_get("archive_progress")}

    # ------------------------------------------------------------ işler
    def sync_now(self) -> dict:
        g = self.graph()
        if not g:
            raise AuthError("Microsoft 365'e bağlı değil")
        with self._sync_lock:
            return sync_mail(g, self.desk, self.cfg.app.sync_folders, self.cfg.app.initial_sync_days)

    def start_background_sync(self):
        def loop():
            while not self._stop.is_set():
                try:
                    if self.graph():
                        st = self.sync_now()
                        if st["yeni"]:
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
