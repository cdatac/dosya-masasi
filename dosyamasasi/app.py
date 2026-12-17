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
from .export import export_changed, export_matter
from .replies import ReplyDrafter
from .ai import ClaudeClient, Guard, OllamaClient, OpenAICompatClient, Router
from .service import Desk
from .views import Views

log = logging.getLogger(__name__)


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _merge(total: dict, st: dict):
    total["hatalar"] += st.get("hatalar", [])
    if st.get("tasinan"):
        total["tasinan"] = total.get("tasinan", 0) + st["tasinan"]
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
        self.profiles = self.desk.profiles
        self.replies = ReplyDrafter(self.db, self.desk)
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
    # ------------------------------------------------------------ yapay zekâ
    SECRET_KEYS = ("vertex_api_key", "openai_api_key", "local_api_key", "claude_api_key")

    def ai_secret(self, name: str) -> str:
        v = self.store.get(f"ai:{name}")
        return (v or {}).get("value", "") if isinstance(v, dict) else ""

    def set_ai_secret(self, name: str, value: str) -> dict:
        if name not in self.SECRET_KEYS:
            raise ValueError("Geçersiz anahtar adı")
        value = (value or "").strip()
        if value and "@" in value:
            raise ValueError("Bu alan bir API anahtarı içindir; e-posta ya da parola yazmayın.")
        self.store.set(f"ai:{name}", {"value": value} if value else None)
        self._llm = None
        return self.ai_status()

    def _provider(self, name: str):
        """Ham sağlayıcı istemcisi (koruma katmanı olmadan); kullanılamıyorsa (None, neden)."""
        a, g = self.cfg.ai, self.cfg.google
        if name == "kapali":
            return None, "kapalı"
        if name == "yerel":
            if not a.local_url:
                return None, "yerel model sunucusu adresi girilmemiş"
            return OllamaClient(a.local_url, a.local_fast_model, a.local_strong_model,
                                self.ai_secret("local_api_key"), a.local_context), ""
        if name == "openai":
            if not a.openai_url or not a.openai_fast_model:
                return None, "OpenAI uyumlu uç adresi ya da model adı girilmemiş"
            return OpenAICompatClient(a.openai_url, a.openai_fast_model, a.openai_strong_model,
                                      self.ai_secret("openai_api_key")), ""
        if name == "vertex":
            key = self.ai_secret("vertex_api_key")
            if not g.project_id:
                return None, "Google Cloud proje kimliği girilmemiş"
            if not key and not (self.google.configured and self.google.status().get("connected")):
                return None, "Google ile giriş yapılmamış (ya da Vertex AI API anahtarı girilmemiş)"
            return GeminiClient(self.google.access_token, g.project_id, g.location, g.fast_model, g.strong_model,
                                g.api_endpoint, g.enterprise_app_id, g.enterprise_location, api_key=key), ""
        if name == "claude":
            key = self.ai_secret("claude_api_key")
            if not a.claude_fast_model:
                return None, "Claude model adı girilmemiş"
            if a.claude_platform == "google":
                if not g.project_id:
                    return None, "Google Cloud proje kimliği girilmemiş"
                if not (self.google.configured and self.google.status().get("connected")):
                    return None, "Google ile giriş yapılmamış"
            elif not key:
                return None, ("Claude API anahtarı girilmemiş" if a.claude_platform == "anthropic"
                              else "Bedrock API anahtarı girilmemiş")
            return ClaudeClient(a.claude_platform, a.claude_fast_model, a.claude_strong_model,
                                token_provider=self.google.access_token, api_key=key, project=g.project_id,
                                region=a.claude_region, user_profile_id=a.claude_user_profile_id), ""
        return None, f"bilinmeyen sağlayıcı: {name}"

    def llm(self):
        a = self.cfg.ai
        if self._llm_override is not None:            # testler: sahte model, koruma katmanı yine çalışır
            inner = self._llm_override
            if getattr(self, "_override_router", (None,))[0] is not inner:
                mk = lambda tier: Guard(inner, lambda m: "Test", bool(getattr(inner, "local", True)), self.db,
                                        a.mask_cloud, a.mask_terms, tier)
                self._override_router = (inner, Router(mk("fast"), mk("strong"), "test", "test"))
            return self._override_router[1]
        if self._llm is not None:
            return self._llm
        tiers = {}
        for tier, name in (("fast", a.bulk_provider), ("strong", a.interactive_provider)):
            client, _why = self._provider(name)
            tiers[tier] = (Guard(client, client.label, bool(getattr(client, "local", False)), self.db,
                                 a.mask_cloud, a.mask_terms, tier) if client else None)
        if not tiers["fast"] and not tiers["strong"]:
            return None
        self._llm = Router(tiers["fast"], tiers["strong"], a.bulk_provider, a.interactive_provider)
        return self._llm

    def ai_status(self) -> dict:
        a = self.cfg.ai
        out = {"mask_cloud": a.mask_cloud, "secrets": {k: bool(self.ai_secret(k)) for k in self.SECRET_KEYS}}
        for tier, name in (("bulk", a.bulk_provider), ("interactive", a.interactive_provider)):
            client, why = self._provider(name)
            out[tier] = {"provider": name, "ready": client is not None, "reason": why,
                         "local": bool(getattr(client, "local", False)) if client else name == "yerel",
                         "label": client.label("fast" if tier == "bulk" else "strong") if client else ""}
        out["connected"] = out["bulk"]["ready"] or out["interactive"]["ready"]
        return out

    def ai_test(self, name: str) -> dict:
        client, why = self._provider(name)
        if not client:
            raise ValueError(f"Sağlayıcı kullanılamıyor: {why}")
        return {"provider": name, **client.ping()}

    def ai_log(self, limit: int = 100) -> list[dict]:
        return self.db.query("SELECT l.*, m.code AS matter_code FROM ai_log l LEFT JOIN matters m ON m.id=l.matter_id "
                             "ORDER BY l.id DESC LIMIT ?", [limit])

    def set_matter_ai(self, mid: int, blocked: bool) -> dict:
        self.db.update("matters", mid, {"ai_blocked": 1 if blocked else 0})
        return {"matter_id": mid, "ai_blocked": bool(blocked)}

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

    def export_matter(self, mid: int) -> dict:
        if not self.cfg.app.export_dir:
            raise ValueError("Önce Ayarlar'da dışa aktarım klasörünü belirleyin")
        return export_matter(self.db, self.desk, mid, self.cfg.app.export_dir)

    def export_all(self) -> dict:
        if not self.cfg.app.export_dir:
            raise ValueError("Önce Ayarlar'da dışa aktarım klasörünü belirleyin")
        self.db.kv_set("export_state", {})
        return export_changed(self.db, self.desk, self.cfg.app.export_dir, self.cfg.app.export_all_matters)

    def import_sync_config(self, raw: bytes) -> dict:
        res = self.profiles.import_sync_config(raw, self.desk)
        a = self.cfg.app
        changes = {}
        st = res["ayarlar"]
        if st.get("store_name") and not a.outlook_store:
            changes["outlook_store"] = st["store_name"]
        if st.get("output_dir") and not a.export_dir:
            if Path(st["output_dir"]).expanduser().is_dir():
                changes["export_dir"] = st["output_dir"]
            else:
                res["uyarilar"].append(f"Aracın çıktı klasörü ({st['output_dir']}) bu bilgisayarda yok; "
                                       "Markdown dışa aktarım klasörünü Bağlantılar ekranından seçin.")
        if a.mail_source != "outlook":
            changes["mail_source"] = "outlook"
        if changes:
            try:
                self.save_settings({"app": changes})
            except Exception:
                for k, v in changes.items():
                    setattr(a, k, v)
                self._wire()
            res["ayar_degisiklikleri"] = changes
        return res

    def check_outlook(self) -> dict:
        try:
            r = self.outlook.check()
            r["at"] = _now()
        except Exception as e:
            r = {"connected": False, "error": str(e), "at": _now()}
        self.db.kv_set("outlook_state", r)
        return r

    def status(self) -> dict:
        return {"microsoft": self.ms.status(), "google": self.google.status(), "mail": self.mail_status(), "ai": self.ai_status(), "sync_interval": self.cfg.app.sync_interval_minutes,
                "export_dir": self.cfg.app.export_dir,
                "export_ok": bool(self.cfg.app.export_dir) and Path(self.cfg.app.export_dir).expanduser().is_dir(),
                "export_all_matters": self.cfg.app.export_all_matters,
                "export_last": self.db.kv_get("export_last"), "style_rules_custom": bool(self.db.kv_get("style_rules")),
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
            if a.export_dir:
                try:
                    ex = export_changed(self.db, self.desk, a.export_dir, a.export_all_matters)
                    total["disa_aktarilan"] = len(ex["exported"])
                    total["hatalar"] += [f"Dışa aktarım: {x}" for x in ex["errors"]]
                    self.db.kv_set("export_last", {"at": _now(), "n": len(ex["exported"]), "errors": ex["errors"]})
                except Exception as e:
                    total["hatalar"].append(f"Dışa aktarım: {e}")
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
