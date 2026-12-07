import json
import threading
import time
import urllib.parse
import urllib.request

import pytest

from dosyamasasi.auth import GoogleAuth, MicrosoftAuth, TokenStore, loopback_login, pkce_pair
from dosyamasasi.config import Config, GoogleConfig
from dosyamasasi.gemini import GeminiClient, parse_stream_assist
from dosyamasasi.graph import GraphClient, sync_mail
from dosyamasasi.app import App


class FakeResp:
    def __init__(self, status, data=None, text=None, headers=None):
        self.status_code, self._data, self.headers = status, data, headers or {}
        self.text = text if text is not None else json.dumps(data)

    def json(self):
        return self._data if self._data is not None else json.loads(self.text)


def test_gemini_request_shape_and_retry(monkeypatch):
    calls = []
    responses = [FakeResp(429, {}), FakeResp(200, {"candidates": [{"content": {"parts": [
        {"text": "düşünce", "thought": True}, {"text": '```json\n{"decision": "new"}\n```'}]}}]})]

    def post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers))
        return responses.pop(0)
    monkeypatch.setattr("time.sleep", lambda s: None)
    c = GeminiClient(lambda: "TOK", "buro-ai", "global")
    monkeypatch.setattr(c.session, "post", post)
    out = c.generate_json("istem", {"type": "OBJECT"}, model="fast", system="sistem")
    assert out == {"decision": "new"} and len(calls) == 2
    url, body, headers = calls[1]
    assert url == ("https://aiplatform.googleapis.com/v1/projects/buro-ai/locations/global/"
                   "publishers/google/models/gemini-3.5-flash:generateContent")
    assert headers["Authorization"] == "Bearer TOK" and headers["x-goog-user-project"] == "buro-ai"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["systemInstruction"]["parts"][0]["text"] == "sistem"


def test_gemini_regional_endpoint():
    c = GeminiClient(lambda: "t", "p", "europe-west4")
    assert c.base.startswith("https://europe-west4-aiplatform.googleapis.com/v1/projects/p/locations/europe-west4/")


def test_stream_assist_parse():
    raw = json.dumps([
        {"answer": {"replies": [{"groundedContent": {"content": {"text": "Coğrafi pazar "}}}]}},
        {"answer": {"replies": [{"groundedContent": {"content": {"text": "bölgeseldir."},
                                                     "textGroundingMetadata": {"references": [
                                                         {"content": "x", "documentMetadata": {"title": "Görüş", "uri": "gs://a"}}]}}}]},
         "sessionInfo": {"session": "projects/1/sessions/9"}}])
    r = parse_stream_assist(raw)
    assert r["text"] == "Coğrafi pazar bölgeseldir." and r["references"][0]["title"] == "Görüş"
    assert r["session"].endswith("/9")


def test_pkce_and_loopback_login():
    v, c = pkce_pair()
    assert 43 <= len(v) <= 128 and "=" not in c
    seen = {}

    def fake_browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        seen.update(q)

        def hit():
            time.sleep(0.2)
            redirect = q["redirect_uri"][0]
            urllib.request.urlopen(f"{redirect}/?code=ABC&state={q['state'][0]}").read()
        threading.Thread(target=hit, daemon=True).start()
        return True

    code, redirect = loopback_login(lambda r, s: "https://login.example/authorize?" + urllib.parse.urlencode(
        {"redirect_uri": r, "state": s}), open_browser=fake_browser, timeout=10)
    assert code == "ABC" and redirect.startswith("http://127.0.0.1:")


def test_loopback_rejects_wrong_state():
    def fake_browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        threading.Thread(target=lambda: (time.sleep(0.2), urllib.request.urlopen(
            f"{q['redirect_uri'][0]}/?code=ABC&state=YANLIS").read()), daemon=True).start()
    with pytest.raises(Exception, match="state"):
        loopback_login(lambda r, s: "https://x/?" + urllib.parse.urlencode({"redirect_uri": r, "state": s}),
                       open_browser=fake_browser, timeout=10)


def _jwt(claims):
    import base64
    b = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"x.{b}.y"


def test_wif_exchange(monkeypatch, tmp_path):
    store = TokenStore(tmp_path)
    store.set("microsoft", {"access_token": "MS", "expires_at": time.time() + 999, "refresh_token": "R",
                            "id_token": _jwt({"preferred_username": "elif@buro.av.tr", "exp": time.time() + 999}),
                            "id_expires_at": time.time() + 900})
    ms = MicrosoftAuth("tenant", "client", ["openid"], store)
    g = GoogleAuth(GoogleConfig(mode="wif", project_id="buro-ai", workforce_pool="havuz", workforce_provider="entra"), store, ms)
    sent = {}

    def post(url, data=None, timeout=None):
        sent.update(url=url, **data)
        return FakeResp(200, {"access_token": "GOOG", "expires_in": 3600})
    monkeypatch.setattr("dosyamasasi.auth.requests.post", post)
    assert g.access_token() == "GOOG" and g.access_token() == "GOOG"   # ikinci çağrı önbellekten
    assert sent["url"] == "https://sts.googleapis.com/v1/token"
    assert sent["audience"] == "//iam.googleapis.com/locations/global/workforcePools/havuz/providers/entra"
    assert sent["subject_token_type"].endswith(":id_token") and json.loads(sent["options"])["userProject"] == "buro-ai"
    assert g.status()["connected"] and g.status()["account"] == "elif@buro.av.tr"


def test_google_refresh(monkeypatch, tmp_path):
    store = TokenStore(tmp_path)
    store.set("google", {"access_token": "OLD", "expires_at": 0, "refresh_token": "RT", "id_token": ""})
    g = GoogleAuth(GoogleConfig(client_id="cid", client_secret="sec", project_id="p"), store)
    monkeypatch.setattr("dosyamasasi.auth.requests.post",
                        lambda url, data=None, timeout=None: FakeResp(200, {"access_token": "NEW", "expires_in": 3600}))
    assert g.access_token() == "NEW" and store.get("google")["refresh_token"] == "RT"


def test_graph_sync_routes_new_messages(tmp_path, monkeypatch):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.app.firm_domains = ["buro.av.tr"]
    core = App(cfg)
    mid = core.desk.create_matter({"code": "2026/041", "title": "Atlas"})
    msg = {"id": "AAA", "internetMessageId": "<g1@x>", "conversationId": "C1", "subject": "2026/041 ek bilgi",
           "from": {"emailAddress": {"name": "Kurum", "address": "Birlesme@Rekabet.gov.tr"}},
           "toRecipients": [{"emailAddress": {"address": "elif@buro.av.tr"}}], "ccRecipients": [],
           "receivedDateTime": "2026-12-07T06:00:00Z", "body": {"contentType": "text", "content": "Ek bilgi."},
           "hasAttachments": True, "inferenceClassification": "focused"}
    pages = {"first": {"value": [msg], "@odata.nextLink": "next"},
             "next": {"value": [{"id": "BBB", "@removed": {"reason": "deleted"}}], "@odata.deltaLink": "DELTA"}}
    urls = []

    def req(self, method, url, **kw):
        urls.append(url)
        if "/attachments" in url:
            import base64
            return FakeResp(200, {"value": [{"@odata.type": "#microsoft.graph.fileAttachment", "name": "yazi.txt",
                                             "contentType": "text/plain", "size": 5,
                                             "contentBytes": base64.b64encode("yazı".encode()).decode()}]})
        if url == "next":
            return FakeResp(200, pages["next"])
        if url == "DELTA":
            return FakeResp(200, {"value": [], "@odata.deltaLink": "DELTA2"})
        return FakeResp(200, pages["first"])
    monkeypatch.setattr(GraphClient, "_req", req)
    g = GraphClient(lambda: "T")
    st = sync_mail(g, core.desk, ["inbox"], 30)
    assert st["yeni"] == 1 and "receivedDateTime+ge+" in urls[0]
    e = core.db.one("SELECT * FROM emails WHERE graph_id='AAA'")
    assert e["matter_id"] == mid and e["from_addr"] == "birlesme@rekabet.gov.tr"
    assert core.db.one("SELECT filename FROM attachments WHERE email_id=?", [e["id"]])["filename"] == "yazi.txt"
    assert core.db.kv_get("delta:inbox") == "DELTA"
    st2 = sync_mail(g, core.desk, ["inbox"], 30)
    assert st2["yeni"] == 0 and core.db.kv_get("delta:inbox") == "DELTA2"


def test_graph_event_payload(monkeypatch):
    sent = {}

    def req(self, method, url, **kw):
        sent.update(method=method, url=url, **kw)
        return FakeResp(201, {"id": "EV1"})
    monkeypatch.setattr(GraphClient, "_req", req)
    ev = GraphClient(lambda: "T").create_deadline_event(
        {"title": "Cevap", "due_date": "2026-12-21", "basis": "Kurum yazısı", "rule": "15 gün", "warning": ""},
        {"code": "2026/041", "title": "Atlas"})
    assert ev == "EV1" and sent["json"]["isAllDay"] and sent["json"]["end"]["dateTime"].startswith("2026-12-22")


def test_settings_roundtrip_and_live_reload(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.source = str(tmp_path / "config.toml")
    core = App(cfg)
    assert not core.ms.configured
    r = core.save_settings({"microsoft": {"tenant_id": "t", "client_id": "c"},
                            "app": {"firm_domains": "buro.av.tr, b.com", "auto_link_threshold": "0.8"},
                            "google": {"project_id": "proje-1", "client_id": " 123456789012-abcdefghij123.apps.googleusercontent.com ", "mode": "oauth"}})
    assert core.ms.configured and core.google.configured and core.desk.cfg.app.auto_link_threshold == 0.8
    assert not r["restart_required"] and "buro.av.tr" in r["values"]["app"]["firm_domains"]
    from dosyamasasi.config import load_config
    again = load_config(r["path"])
    assert again.app.data_dir == str(tmp_path) and again.app.firm_domains == ["buro.av.tr", "b.com"]
    with pytest.raises(ValueError):
        core.save_settings({"app": {"auto_link_threshold": "5"}})
    with pytest.raises(Exception):
        core.save_settings({"app": {"kurum_no_pattern": "(("}})


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="yalnızca Windows")
def test_dpapi_token_store_large_tokens(tmp_path):
    store = TokenStore(tmp_path)
    assert store.dpapi is not None
    big = {"access_token": "a" * 6000, "refresh_token": "r" * 3000, "id_token": "i" * 3000}
    store.set("microsoft", big)
    assert store.get("microsoft") == big
    assert b"aaaa" not in (tmp_path / "tokens.bin").read_bytes()


def test_google_client_id_format():
    import pytest
    from dosyamasasi.config import check_google_client_id
    check_google_client_id("123456789012-abcdefghij123.apps.googleusercontent.com")
    for bad, hint in [("AIzaSyD-xxxx", "API anahtarı"), ("123456789012", "proje numarası"), ("elig-gemini", "proje ya da uygulama")]:
        with pytest.raises(ValueError, match=hint):
            check_google_client_id(bad)


def test_google_settings_reject_email_and_password(tmp_path):
    import pytest
    from dosyamasasi.app import App
    from dosyamasasi.config import Config
    cfg = Config(); cfg.app.data_dir = str(tmp_path); cfg.source = str(tmp_path / "config.toml")
    c = App(cfg)
    with pytest.raises(ValueError, match="e-posta adresi değil"):
        c.save_settings({"google": {"project_id": "harun.gunduz@elig.com"}})
    with pytest.raises(ValueError, match="parolasını"):
        c.save_settings({"google": {"client_secret": "harun.gunduz@elig.com"}})
    c.save_settings({"google": {"project_id": "elig-dosya-masasi"}})
