"""Microsoft Graph: Outlook postası (delta eşitleme) ve takvim."""
from __future__ import annotations

import base64
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable

import requests

from .mailparse import finalize, html_to_text

log = logging.getLogger(__name__)
GRAPH = "https://graph.microsoft.com/v1.0"
SELECT = ("id,internetMessageId,conversationId,subject,from,toRecipients,ccRecipients,receivedDateTime,"
          "sentDateTime,body,hasAttachments,inferenceClassification,isDraft")
MAX_ATTACHMENT = 25 * 1024 * 1024


class GraphError(RuntimeError):
    pass


class GraphClient:
    def __init__(self, token_fn: Callable[[], str]):
        self.token_fn = token_fn
        self.s = requests.Session()

    def _req(self, method: str, url: str, **kw) -> requests.Response:
        if not url.startswith("http"):
            url = GRAPH + url
        delay = 2.0
        extra = kw.pop("headers", {})
        for attempt in range(5):
            headers = {"Authorization": f"Bearer {self.token_fn()}", **extra}
            r = self.s.request(method, url, headers=headers, timeout=60, **kw)
            if r.status_code in (429, 503, 504) and attempt < 4:
                time.sleep(float(r.headers.get("Retry-After", delay)))
                delay *= 2
                continue
            if r.status_code >= 400:
                raise GraphError(f"Graph {r.status_code}: {r.text[:300]}")
            return r
        raise GraphError("Graph yanıt vermedi")

    def me(self) -> dict:
        return self._req("GET", "/me?$select=displayName,mail,userPrincipalName").json()

    # ------------------------------------------------------------ delta eşitleme
    def delta(self, folder: str, delta_link: str | None, since_days: int) -> tuple[list[dict], str]:
        """Klasördeki yeni/değişen iletileri getirir. (iletiler, yeni_delta_link) döner."""
        if delta_link:
            url = delta_link
        else:
            since = (datetime.now(timezone.utc) - timedelta(days=since_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            url = (f"/me/mailFolders/{folder}/messages/delta?$select={SELECT}"
                   f"&$filter=receivedDateTime+ge+{since}")
        out: list[dict] = []
        headers = {"Prefer": 'outlook.body-content-type="text", odata.maxpagesize=50'}
        while True:
            data = self._req("GET", url, headers=dict(headers)).json()
            for m in data.get("value", []):
                if "@removed" in m or m.get("isDraft"):
                    continue
                out.append(m)
            if "@odata.nextLink" in data:
                url = data["@odata.nextLink"]
                continue
            return out, data.get("@odata.deltaLink", "")

    def attachments(self, graph_id: str) -> list[dict]:
        data = self._req("GET", f"/me/messages/{graph_id}/attachments").json()
        out = []
        for a in data.get("value", []):
            if a.get("@odata.type") != "#microsoft.graph.fileAttachment" or a.get("size", 0) > MAX_ATTACHMENT:
                continue
            out.append({"filename": a.get("name", "ek"), "content_type": a.get("contentType", ""),
                        "data": base64.b64decode(a.get("contentBytes") or b"")})
        return out

    def to_message(self, m: dict, with_attachments: bool = True) -> dict:
        def addr(x):
            return ((x or {}).get("emailAddress") or {})
        body = (m.get("body") or {})
        text = body.get("content", "")
        if body.get("contentType") == "html":
            text = html_to_text(text)
        atts = []
        if with_attachments and m.get("hasAttachments"):
            try:
                atts = self.attachments(m["id"])
            except GraphError as e:
                log.warning("Ekler alınamadı: %s", e)
        return finalize({
            "message_id": m.get("internetMessageId", ""), "graph_id": m["id"],
            "conversation_id": m.get("conversationId", ""), "in_reply_to": "", "refs": [],
            "subject": m.get("subject") or "",
            "from_name": addr(m.get("from")).get("name", ""), "from_addr": (addr(m.get("from")).get("address") or "").lower(),
            "to_addrs": [(addr(x).get("address") or "").lower() for x in m.get("toRecipients", [])],
            "cc_addrs": [(addr(x).get("address") or "").lower() for x in m.get("ccRecipients", [])],
            "sent_at": (m.get("receivedDateTime") or m.get("sentDateTime") or "").replace("Z", "+00:00"),
            "body_text": text, "attachments": atts,
            "bulk": m.get("inferenceClassification") == "other",
            "origin": "graph", "source": "graph",
        })

    # ------------------------------------------------------------ takvim
    def create_deadline_event(self, d: dict, matter: dict | None) -> str:
        day = date.fromisoformat(d["due_date"])
        title = f"SÜRE: {d['title']}" + (f" — {matter['code']} {matter['title']}" if matter else "")
        body = (f"Dayanak: {d.get('basis', '')}<br>Hesaplama: {d.get('rule', '')}<br>"
                f"{d.get('warning', '')}<br><i>Dosya Masası tarafından avukat onayıyla eklendi.</i>")
        ev = self._req("POST", "/me/events", json={
            "subject": title[:250],
            "body": {"contentType": "HTML", "content": body},
            "start": {"dateTime": f"{day.isoformat()}T00:00:00", "timeZone": "Europe/Istanbul"},
            "end": {"dateTime": f"{(day + timedelta(days=1)).isoformat()}T00:00:00", "timeZone": "Europe/Istanbul"},
            "isAllDay": True, "showAs": "free", "categories": ["Süre"],
            "isReminderOn": True, "reminderMinutesBeforeStart": 3 * 24 * 60,
        }).json()
        return ev.get("id", "")


def sync_mail(graph: GraphClient, desk, folders: list[str], since_days: int) -> dict:
    """Tüm klasörleri eşitler, yeni iletileri kaydedip yönlendirir."""
    stats = {"yeni": 0, "yonlendirilen": 0, "klasor": {}}
    for folder in folders:
        key = f"delta:{folder}"
        link = desk.db.kv_get(key)
        try:
            msgs, new_link = graph.delta(folder, link, since_days)
        except GraphError as e:
            if link and "410" in str(e):          # delta süresi doldu → baştan
                desk.db.kv_set(key, None)
                msgs, new_link = graph.delta(folder, None, since_days)
            else:
                raise
        n = 0
        for m in msgs:
            norm = graph.to_message(m)
            eid, new = desk.ingest(norm)
            if new:
                n += 1
                desk.route(eid, "live")
                stats["yonlendirilen"] += 1
        stats["klasor"][folder] = n
        stats["yeni"] += n
        if new_link:
            desk.db.kv_set(key, new_link)
    desk.db.kv_set("last_sync", datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    return stats

