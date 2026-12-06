"""Yerel HTTP API + arayüz (yalnızca 127.0.0.1 üzerinde dinler).

Başka web sitelerinin tarayıcı üzerinden yerel API'yi çağırmasını engellemek için her açılışta
rastgele bir oturum anahtarı üretilir; arayüz bunu X-Desk-Token başlığıyla gönderir.
"""
from __future__ import annotations

import logging
import secrets
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .app import App
from .auth import AuthError
from .service import EMAIL_TYPES, MATTER_TYPES, STAGES

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


def create_app(core: App) -> Starlette:
    token = secrets.token_urlsafe(24)

    def guard(request: Request):
        host = (request.headers.get("host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return JSONResponse({"error": "izin verilmeyen host"}, 403)
        if request.headers.get("x-desk-token") != token:
            return JSONResponse({"error": "oturum anahtarı geçersiz"}, 401)
        return None

    def api(fn):
        async def wrapper(request: Request):
            bad = guard(request)
            if bad:
                return bad
            body = {}
            if request.method in ("POST", "PUT", "PATCH"):
                try:
                    body = await request.json()
                except Exception:
                    body = {}
            from starlette.concurrency import run_in_threadpool
            try:
                out = await run_in_threadpool(fn, request, body)
            except KeyError:
                return JSONResponse({"error": "bulunamadı"}, 404)
            except (AuthError, RuntimeError, ValueError) as e:
                return JSONResponse({"error": str(e)}, 400)
            except Exception as e:  # pragma: no cover
                log.exception("API hatası")
                return JSONResponse({"error": f"Beklenmeyen hata: {e}"}, 500)
            return out if isinstance(out, Response) else JSONResponse(out)
        return wrapper

    # Ayarlar yeniden yüklenince desk/views yenilenir; her istekte güncel nesneyi kullan
    class _Live:
        def __init__(self, attr):
            self.attr = attr

        def __getattr__(self, name):
            return getattr(getattr(core, self.attr), name)
    v, d = _Live("views"), _Live("desk")

    def index(request: Request):
        html = (STATIC / "index.html").read_text("utf-8").replace("__DESK_TOKEN__", token)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    def meta(r, b):
        return {"email_types": EMAIL_TYPES, "matter_types": MATTER_TYPES, "stages": STAGES}

    def matters_create(r, b):
        mid = d.create_matter(b, created_by="user")
        return {"id": mid}

    def matter_update(r, b):
        d.verify_matter(int(r.path_params["mid"]), b)
        return {"ok": True}

    def suggestion(r, b):
        return d.resolve_suggestion(int(r.path_params["sid"]), b.get("action", "approve"),
                                    b.get("matter_id"), b.get("new_matter"))

    def deadline(r, b):
        did = int(r.path_params["did"])
        act = b.get("action", "approve")
        if act == "approve":
            return d.approve_deadline(did, b.get("edits"))
        d.set_deadline_status(did, {"reject": "reddedildi", "done": "tamamlandi"}[act])
        return {"ok": True}

    def deadline_create(r, b):
        from .db import now_iso
        did = core.db.insert("deadlines", {
            "matter_id": b.get("matter_id"), "title": b["title"], "due_date": b["due_date"],
            "kind": b.get("kind", "firm"), "status": "oneri", "basis": b.get("basis", "Elle eklendi"),
            "rule": b.get("rule", ""), "confidence": 1.0, "created_at": now_iso()})
        return d.approve_deadline(did)

    def relink(r, b):
        d.relink_email(int(r.path_params["eid"]), int(b["matter_id"]))
        return {"ok": True}

    def attachment(r, b):
        a = core.db.one("SELECT * FROM attachments WHERE id=?", [int(r.path_params["aid"])])
        if not a or not Path(a["path"]).is_file():
            raise KeyError("ek")
        return FileResponse(a["path"], filename=a["filename"])

    def archive_start(r, b):
        path = (b.get("path") or "").strip()
        if not path or not Path(path).expanduser().exists():
            raise ValueError("Klasör ya da dosya bulunamadı: " + path)
        return core.start_archive_import(path, use_llm=bool(b.get("use_llm", True)))

    def health(request: Request):
        return JSONResponse({"app": "dosyamasasi"})

    def ping(r, b):
        import time as _t
        core.last_ping = _t.time()
        return {"ok": True}

    routes = [
        Route("/", index),
        Route("/health", health),
        Route("/api/ping", api(ping), methods=["POST"]),
        Route("/api/settings", api(lambda r, b: core.settings())),
        Route("/api/settings", api(lambda r, b: core.save_settings(b)), methods=["POST"]),
        Route("/api/meta", api(meta)),
        Route("/api/status", api(lambda r, b: core.status())),
        Route("/api/briefing", api(lambda r, b: v.briefing())),
        Route("/api/queue", api(lambda r, b: v.queue())),
        Route("/api/matters", api(lambda r, b: v.matters(r.query_params.get("status", "acik"), r.query_params.get("q", "")))),
        Route("/api/matters", api(matters_create), methods=["POST"]),
        Route("/api/matters/{mid:int}", api(lambda r, b: v.matter_detail(int(r.path_params["mid"])))),
        Route("/api/matters/{mid:int}", api(matter_update), methods=["PATCH"]),
        Route("/api/matters/{mid:int}/ask", api(lambda r, b: v.ask_matter(int(r.path_params["mid"]), b.get("q", ""))), methods=["POST"]),
        Route("/api/matters/{mid:int}/extract", api(lambda r, b: v.extract(int(r.path_params["mid"]))), methods=["POST"]),
        Route("/api/emails/{eid:int}", api(lambda r, b: v.email(int(r.path_params["eid"])))),
        Route("/api/emails/{eid:int}/relink", api(relink), methods=["POST"]),
        Route("/api/attachments/{aid:int}", api(attachment)),
        Route("/api/suggestions/{sid:int}", api(suggestion), methods=["POST"]),
        Route("/api/deadlines", api(lambda r, b: v.calendar(r.query_params["start"], r.query_params["end"]))),
        Route("/api/deadlines", api(deadline_create), methods=["POST"]),
        Route("/api/deadlines/{did:int}", api(deadline), methods=["POST"]),
        Route("/api/knowledge", api(lambda r, b: v.knowledge(b.get("q", ""), bool(b.get("include_open", True)))), methods=["POST"]),
        Route("/api/sync", api(lambda r, b: core.sync_now()), methods=["POST"]),
        Route("/api/archive", api(archive_start), methods=["POST"]),
        Route("/api/auth/{which}/login", api(lambda r, b: core.login(r.path_params["which"])), methods=["POST"]),
        Route("/api/auth/{which}/logout", api(lambda r, b: core.logout(r.path_params["which"]) or {"ok": True}), methods=["POST"]),
        Mount("/static", StaticFiles(directory=str(STATIC)), name="static"),
    ]
    return Starlette(routes=routes)
