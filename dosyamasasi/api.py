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

from .pickers import pick_folder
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

    # ---------------------------------------------------------------- bildirim modülü
    F = _Live("filings")
    MAX_UPLOAD = 60 * 1024 * 1024

    def raw_upload(fn):
        async def handler(request: Request):
            bad = guard(request)
            if bad:
                return bad
            body = await request.body()
            if not body:
                return JSONResponse({"error": "dosya boş"}, 400)
            if len(body) > MAX_UPLOAD:
                return JSONResponse({"error": "dosya 60 MB'tan büyük"}, 400)
            from starlette.concurrency import run_in_threadpool
            try:
                return JSONResponse(await run_in_threadpool(fn, request, body))
            except KeyError:
                return JSONResponse({"error": "bulunamadı"}, 404)
            except (AuthError, RuntimeError, ValueError) as e:
                return JSONResponse({"error": str(e)}, 400)
            except Exception as e:  # pragma: no cover
                log.exception("Yükleme hatası")
                return JSONResponse({"error": f"Beklenmeyen hata: {e}"}, 500)
        return handler

    def docx_response(name_bytes):
        name, data = name_bytes
        from urllib.parse import quote
        return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})

    def mid(r):
        return int(r.path_params["mid"])

    B = "/api/matters/{mid:int}/bildirim"
    bildirim_routes = [
        Route(B, api(lambda r, b: F.overview(mid(r)))),
        Route(B + "/meta", api(lambda r, b: F.update_case_meta(mid(r), b)), methods=["POST"]),
        Route(B + "/docs", api(lambda r, b: F.documents(mid(r)))),
        Route(B + "/docs", raw_upload(lambda r, body: F.add_document(
            mid(r), r.query_params.get("name", "belge"), body, r.query_params.get("kind", "transaction_document"))), methods=["POST"]),
        Route(B + "/docs/attachments", api(lambda r, b: F.add_matter_attachments(mid(r))), methods=["POST"]),
        Route(B + "/docs/{did:int}/extract", api(lambda r, b: F.extract(mid(r), int(r.path_params["did"]))), methods=["POST"]),
        Route(B + "/docs/{did:int}/review", api(lambda r, b: F.review_document(mid(r), int(r.path_params["did"]), bool(b.get("reviewed", True)))), methods=["POST"]),
        Route(B + "/docs/{did:int}/delete", api(lambda r, b: F.delete_document(mid(r), int(r.path_params["did"])) or {"ok": True}), methods=["POST"]),
        Route(B + "/docs/{did:int}/page/{n:int}", api(lambda r, b: F.doc_page(int(r.path_params["did"]), int(r.path_params["n"])))),
        Route(B + "/facts", api(lambda r, b: F.facts(mid(r)))),
        Route(B + "/facts/{fid}", api(lambda r, b: F.edit_fact(mid(r), r.path_params["fid"], b)), methods=["POST"]),
        Route(B + "/statements", api(lambda r, b: F.add_statement(mid(r), b)), methods=["POST"]),
        Route(B + "/conflicts/{cid}", api(lambda r, b: F.resolve_conflict(mid(r), r.path_params["cid"], b["fact_id"], b.get("reason", ""))), methods=["POST"]),
        Route(B + "/role", api(lambda r, b: F.set_role(mid(r), b["subject"], b["role"]) or {"ok": True}), methods=["POST"]),
        Route(B + "/structure/unlock", api(lambda r, b: F.unlock_structure(mid(r)) or {"ok": True}), methods=["POST"]),
        Route(B + "/thresholds/verify", api(lambda r, b: F.verify_thresholds(mid(r), b.get("by", ""))), methods=["POST"]),
        Route(B + "/form", api(lambda r, b: F.form_view(mid(r)))),
        Route(B + "/form/draft", api(lambda r, b: F.draft_answers(mid(r), b.get("qids"), bool(b.get("overwrite")))), methods=["POST"]),
        Route(B + "/form/answer", api(lambda r, b: F.save_answer(mid(r), b["qid"], b.get("text", ""), b.get("fact_ids"), bool(b.get("na")))), methods=["POST"]),
        Route(B + "/check", api(lambda r, b: F.check(mid(r), bool(b.get("use_llm")))), methods=["POST"]),
        Route(B + "/check/external", raw_upload(lambda r, body: F.check_external(mid(r), body, r.query_params.get("llm") == "1")), methods=["POST"]),
        Route(B + "/export/form", api(lambda r, b: docx_response(F.export_form(mid(r), r.query_params.get("mode", "calisma"))))),
        Route(B + "/export/requests", api(lambda r, b: docx_response(F.export_requests(mid(r))))),
        Route("/api/bildirim/templates", api(lambda r, b: F.templates())),
        Route("/api/bildirim/templates", raw_upload(lambda r, body: F.import_template(
            r.query_params.get("name", "Bildirim formu"), body, r.query_params.get("verified") == "1")), methods=["POST"]),
    ]

    routes = [
        *bildirim_routes,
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
        Route("/api/outlook/check", api(lambda r, b: core.check_outlook()), methods=["POST"]),
        Route("/api/outlook/folders", api(lambda r, b: {"folders": core.outlook.folder_tree()})),
        Route("/api/ai", api(lambda r, b: {**core.ai_status(), "log": core.ai_log(int(r.query_params.get("limit", 100)))})),
        Route("/api/ai/secret", api(lambda r, b: core.set_ai_secret(b.get("name", ""), b.get("value", ""))), methods=["POST"]),
        Route("/api/ai/test", api(lambda r, b: core.ai_test(b.get("provider", ""))), methods=["POST"]),
        Route("/api/matters/{mid:int}/ai", api(lambda r, b: core.set_matter_ai(int(r.path_params["mid"]), bool(b.get("blocked")))), methods=["POST"]),
        Route("/api/outlook/stores", api(lambda r, b: {"stores": core.outlook.stores()})),
        Route("/api/pick-folder", api(lambda r, b: {"path": pick_folder(b.get("title") or "Klasör seçin", b.get("initial") or "")}), methods=["POST"]),
        Route("/api/profiles", api(lambda r, b: {"profiles": core.profiles.list(), "standards_matter_id": core.db.kv_get("standards_matter_id")})),
        Route("/api/profiles", api(lambda r, b: core.profiles.save(b)), methods=["POST"]),
        Route("/api/profiles/import", raw_upload(lambda r, body: core.import_sync_config(body)), methods=["POST"]),
        Route("/api/profiles/{pid:int}", api(lambda r, b: core.profiles.save(b, int(r.path_params["pid"]))), methods=["POST"]),
        Route("/api/profiles/{pid:int}/delete", api(lambda r, b: core.profiles.delete(int(r.path_params["pid"])) or {"ok": True}), methods=["POST"]),
        Route("/api/export/all", api(lambda r, b: core.export_all()), methods=["POST"]),
        Route("/api/matters/{mid:int}/export", api(lambda r, b: core.export_matter(int(r.path_params["mid"]))), methods=["POST"]),
        Route("/api/matters/{mid:int}/reply-draft", api(lambda r, b: core.replies.draft(
            int(r.path_params["mid"]), b.get("question", ""), b.get("email_id"), b.get("notes", ""))), methods=["POST"]),
        Route("/api/reply-check", api(lambda r, b: core.replies.check(b.get("text", ""), b.get("language", ""), b.get("recipient_kind", "muvekkil"))), methods=["POST"]),
        Route("/api/style-rules", api(lambda r, b: {"rules": core.replies.rules(), "custom": bool(core.db.kv_get("style_rules"))})),
        Route("/api/style-rules", raw_upload(lambda r, body: core.replies.set_rules(body.decode("utf-8-sig", errors="replace"))), methods=["POST"]),
        Route("/api/style-rules/reset", api(lambda r, b: core.replies.set_rules("")), methods=["POST"]),
        Route("/api/archive", api(archive_start), methods=["POST"]),
        Route("/api/auth/{which}/login", api(lambda r, b: core.login(r.path_params["which"])), methods=["POST"]),
        Route("/api/auth/{which}/logout", api(lambda r, b: core.logout(r.path_params["which"]) or {"ok": True}), methods=["POST"]),
        Mount("/static", StaticFiles(directory=str(STATIC)), name="static"),
    ]
    return Starlette(routes=routes)
