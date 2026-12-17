"""Yapay zekâ sağlayıcıları, yönlendirme ve gizlilik katmanı."""
import json

import pytest

from dosyamasasi.ai import (AIBlocked, ClaudeClient, Guard, Masker, OllamaClient, OpenAICompatClient, Router, ai_scope,
                            person_names, to_json_schema)
from dosyamasasi.app import App
from dosyamasasi.config import Config
from dosyamasasi.gemini import FakeLLM, LLMError


class Resp:
    def __init__(self, status, data=None, text=""):
        self.status_code, self._data = status, data
        self.text = text or json.dumps(data or {})

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


@pytest.fixture
def core(tmp_path):
    cfg = Config()
    cfg.app.data_dir = str(tmp_path)
    cfg.app.firm_domains = ["buro.av.tr"]
    return App(cfg)


def test_schema_conversion():
    g = {"type": "OBJECT", "properties": {"a": {"type": "ARRAY", "items": {"type": "STRING", "enum": ["x"]}},
                                          "b": {"type": "INTEGER", "nullable": True}}, "required": ["a"]}
    assert to_json_schema(g) == {"type": "object", "required": ["a"], "properties": {
        "a": {"type": "array", "items": {"type": "string", "enum": ["x"]}}, "b": {"type": "integer"}}}


def test_masker_roundtrip():
    m = Masker(names=["Ayşe Yılmaz", "Mehmet Kaya"], terms=["Proje Anka"])
    text = ("Ayşe Yılmaz (ayse@musteri.com.tr, 0532 123 45 67) Proje Anka için yazdı. TCKN 10000000146, "
            "geçersiz 12345678901. IBAN TR33 0006 1005 1978 6457 8413 26. Vergi No: 1234567890. "
            "Mehmet Kaya ve Ayşe Yılmaz toplantıda. Dosya 2026/041, ciro 1.250.000 TL.")
    masked = m.mask(text)
    for secret in ["Ayşe Yılmaz", "ayse@musteri.com.tr", "0532 123 45 67", "Proje Anka", "10000000146",
                   "TR33 0006", "No: 1234567890", "Mehmet Kaya"]:
        assert secret not in masked, secret
    assert "12345678901" in masked and "2026/041" in masked and "1.250.000 TL" in masked   # bunlara dokunulmaz
    assert masked.count(m.forward["Ayşe Yılmaz"]) == 2                                      # aynı kişi aynı yer tutucu
    back = m.unmask({"ozet": masked, "liste": [m.forward["Mehmet Kaya"] + " aradı", 3]})
    assert back["ozet"] == text and back["liste"] == ["Mehmet Kaya aradı", 3]


def test_person_names_skip_companies(core):
    for n, a in [("Ayşe Yılmaz", "a@x.com"), ("Kaya Çimento A.Ş.", "b@x.com"), ("Weil Gotshal LLP", "c@x.com"),
                 ("MEHMET DEMİR", "d@x.com"), ("legal@firma.com", "e@x.com"), ("Rekabet Kurumu", "f@x.com")]:
        core.db.insert("emails", {"from_name": n, "from_addr": a, "subject": "s", "message_id": a})
    names = person_names(core.db)
    assert "Ayşe Yılmaz" in names and "MEHMET DEMİR" in names
    assert not any(x in names for x in ["Kaya Çimento A.Ş.", "Weil Gotshal LLP", "Rekabet Kurumu"])


def make_guard(core, fn, local=False, mask=True, terms=()):
    fake = FakeLLM(fn)
    fake.local = local
    return Guard(fake, lambda m: "Bulut · test", local, core.db, mask, list(terms), "strong")


def test_guard_masks_logs_and_blocks(core):
    core.db.insert("emails", {"from_name": "Ayşe Yılmaz", "from_addr": "ayse@m.com", "subject": "s", "message_id": "1"})
    seen = {}

    def fn(prompt, schema, model):
        seen["prompt"] = prompt
        return {"ozet": "[KİŞİ_1] ek süre istedi ([EPOSTA_1])"}
    g = make_guard(core, fn)
    mid = core.desk.create_matter({"title": "Atlas"})
    with ai_scope(matter_id=mid, task="deneme"):
        out = g.generate_json("Ayşe Yılmaz (ayse@m.com) ek süre istiyor", {"type": "OBJECT"})
    assert "Ayşe" not in seen["prompt"] and "ayse@m.com" not in seen["prompt"]
    assert out["ozet"] == "Ayşe Yılmaz ek süre istedi (ayse@m.com)"
    row = core.db.one("SELECT * FROM ai_log ORDER BY id DESC LIMIT 1")
    assert row["matter_id"] == mid and row["task"] == "deneme" and row["masked"] == 2 and row["ok"] == 1 and not row["local"]
    core.set_matter_ai(mid, True)
    with ai_scope(matter_id=mid), pytest.raises(AIBlocked, match="kapalı"):
        g.generate_json("x", {"type": "OBJECT"})
    with pytest.raises(LLMError, match="taranmış belge"):
        g.generate_json_with_file("x", {}, b"%PDF", "application/pdf")
    # yerel sağlayıcıda maskeleme yapılmaz
    lg = make_guard(core, fn, local=True)
    lg.generate_json("Ayşe Yılmaz yazdı", {"type": "OBJECT"})
    assert "Ayşe Yılmaz" in seen["prompt"]


def test_router_tiers(core):
    fast = make_guard(core, lambda p, s, m: {"t": "fast"}, local=True)
    r = Router(fast, None, "yerel", "kapali")
    assert r.generate_json("x", {}, model="fast") == {"t": "fast"}
    with pytest.raises(LLMError, match="avukatın başlattığı işler için kapalı"):
        r.generate_json("x", {}, model="strong")


def test_ollama_client(monkeypatch):
    c = OllamaClient("http://macmini.local:11434/v1", "gemma4:12b", "gemma4:31b", api_key="k", context=16384)
    sent = {}

    def post(url, json=None, headers=None, timeout=None):
        sent.update(url=url, body=json, headers=headers)
        return Resp(200, {"message": {"content": '{"a": 1}'}})
    monkeypatch.setattr(c.session, "post", post)
    assert c.generate_json("soru", {"type": "OBJECT", "properties": {"a": {"type": "INTEGER"}}}, model="strong",
                           system="sistem") == {"a": 1}
    assert sent["url"] == "http://macmini.local:11434/api/chat" and sent["headers"]["Authorization"] == "Bearer k"
    b = sent["body"]
    assert b["model"] == "gemma4:31b" and b["options"]["num_ctx"] == 16384 and b["format"]["type"] == "object"
    assert b["messages"][0] == {"role": "system", "content": "sistem"}
    with pytest.raises(LLMError, match="metin içeren PDF"):
        c.generate_json_with_file("x", {}, b"%PDF", "application/pdf")
    monkeypatch.setattr(c.session, "post", lambda *a, **k: Resp(404, text='{"error":"model \\"gemma4:31b\\" not found"}'))
    with pytest.raises(LLMError, match="ollama pull gemma4:31b"):
        c.generate("x", model="strong")
    monkeypatch.setattr(c.session, "get", lambda *a, **k: Resp(200, {"models": [{"name": "gemma4:12b"}]}))
    p = c.ping()
    assert not p["ok"] and p["missing"] == ["gemma4:31b"]


def test_openai_compat_azure_and_fallback(monkeypatch):
    c = OpenAICompatClient("https://buro.openai.azure.com/openai/v1/", "gpt-x", "", api_key="sk")
    calls = []

    def post(url, json=None, headers=None, timeout=None):
        calls.append((url, json.copy(), headers))
        if json["response_format"]["type"] == "json_schema":
            return Resp(400, text='{"error": "response_format json_schema not supported"}')
        return Resp(200, {"choices": [{"message": {"content": '```json\n{"ok": true}\n```'}}]})
    monkeypatch.setattr(c.session, "post", post)
    assert c.generate_json("soru", {"type": "OBJECT"}, model="strong") == {"ok": True}
    assert calls[0][0] == "https://buro.openai.azure.com/openai/v1/chat/completions"
    assert calls[0][2] == {"api-key": "sk"} and calls[0][1]["model"] == "gpt-x"          # strong boşsa fast modeli
    assert calls[1][1]["response_format"] == {"type": "json_object"} and "YANIT BİÇİMİ" in calls[1][1]["messages"][-1]["content"]
    assert not c.local
    assert OpenAICompatClient("http://192.168.1.20:1234/v1", "m", "m").local


def test_app_providers_and_secrets(core, monkeypatch):
    core.cfg.ai.bulk_provider, core.cfg.ai.interactive_provider = "yerel", "kapali"
    core._wire()
    st = core.ai_status()
    assert st["bulk"]["ready"] and st["bulk"]["local"] and not st["interactive"]["ready"]
    llm = core.llm()
    assert llm.available("fast") and not llm.available("strong")
    with pytest.raises(ValueError, match="e-posta ya da parola"):
        core.set_ai_secret("openai_api_key", "harun@elig.com")
    core.set_ai_secret("openai_api_key", " sk-123 ")
    assert core.ai_secret("openai_api_key") == "sk-123" and "sk-123" not in (core.cfg.source or "")
    assert core.ai_status()["secrets"]["openai_api_key"]
    core.cfg.ai.interactive_provider = "openai"
    core._wire()
    assert "adresi ya da model adı girilmemiş" in core.ai_status()["interactive"]["reason"]
    core.cfg.ai.interactive_provider = "vertex"
    core._wire()
    assert "proje kimliği" in core.ai_status()["interactive"]["reason"]
    with pytest.raises(ValueError, match="kullanılamıyor"):
        core.ai_test("vertex")


def test_settings_validate_ai(core, tmp_path):
    core.cfg.source = str(tmp_path / "config.toml")
    core.save_settings({"ai": {"bulk_provider": "yerel", "local_url": "http://macmini.local:11434",
                               "mask_terms": "Proje Anka, Kod Adı X"}})
    assert core.cfg.ai.mask_terms == ["Proje Anka", "Kod Adı X"]
    assert "bulk_provider = 'yerel'" in (tmp_path / "config.toml").read_text("utf-8")
    with pytest.raises(ValueError, match="sağlayıcısı"):
        core.save_settings({"ai": {"bulk_provider": "chatgpt"}})
    with pytest.raises(ValueError, match="http"):
        core.save_settings({"ai": {"local_url": "macmini:11434"}})


def test_blocked_matter_hidden_from_ai(core):
    from dosyamasasi.mailparse import parse_rfc822
    from test_core import make_eml
    a = core.desk.create_matter({"code": "2026/041", "title": "Atlas çimento"})
    b = core.desk.create_matter({"code": "2026/042", "title": "Gizli çimento devralma"})
    core.set_matter_ai(b, True)
    eid, _ = core.desk.ingest(parse_rfc822(make_eml("çimento pazarı", "x@m.com", "e@buro.av.tr", "çimento", "<q@x>")))
    cands = core.desk.candidates(core.db.one("SELECT * FROM emails WHERE id=?", [eid]))
    assert [c["id"] for c in cands] == [a]
    seen = []
    core._llm_override = FakeLLM(lambda p, s, m: seen.append(p) or {"answer": "x [1]", "citations": [1], "found": True})
    e2, _ = core.desk.ingest(parse_rfc822(make_eml("2026/042 gizli ciro", "y@m.com", "e@buro.av.tr", "gizli ciro 5 milyar", "<q2@x>")))
    core.desk.route(e2)                                   # kuralla bağlanır ama yapay zekâya gönderilmez
    e3, _ = core.desk.ingest(parse_rfc822(make_eml("2026/041 ciro bilgisi", "z@m.com", "e@buro.av.tr", "açık ciro 2 milyar", "<q3@x>")))
    core.desk.route(e3)
    assert core.db.one("SELECT matter_id FROM emails WHERE id=?", [e2])["matter_id"] == b
    core.views.knowledge("ciro nedir")
    assert seen and all("gizli ciro" not in p for p in seen)
    with pytest.raises(Exception, match="kapalı"):
        core.views.ask_matter(b, "ciro")


def _claude_capture(monkeypatch, c, reply):
    calls = []

    def post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers))
        return reply(len(calls))
    monkeypatch.setattr(c.session, "post", post)
    return calls


def test_claude_google_profile_header_and_tool_json(monkeypatch):
    c = ClaudeClient("google", "claude-haiku-5-5", "claude-opus-5-5", token_provider=lambda: "tok",
                     project="elig-dosya-masasi", region="europe-west1", user_profile_id="uprof_011CZkZCu8hG")
    calls = _claude_capture(monkeypatch, c, lambda n: Resp(200, {"content": [
        {"type": "tool_use", "name": "yanit", "input": {"dosya": "A-12"}}]}))
    assert c.generate_json("soru", {"type": "OBJECT", "properties": {"dosya": {"type": "STRING"}}},
                           model="strong", system="kurallar") == {"dosya": "A-12"}
    url, body, h = calls[0]
    assert url == ("https://europe-west1-aiplatform.googleapis.com/v1/projects/elig-dosya-masasi/locations/"
                   "europe-west1/publishers/anthropic/models/claude-opus-5-5:rawPredict")
    assert h["Authorization"] == "Bearer tok" and h["anthropic-user-profile-id"] == "uprof_011CZkZCu8hG"
    assert body["anthropic_version"] == "vertex-2023-10-16" and "model" not in body and "user_profile_id" not in body
    assert body["system"] == "kurallar" and body["tool_choice"] == {"type": "tool", "name": "yanit"}
    assert body["tools"][0]["input_schema"]["properties"]["dosya"]["type"] == "string"
    assert c.label("strong") == "Claude · Google Cloud · claude-opus-5-5" and not c.local


def test_claude_bedrock_body_profile_and_retry(monkeypatch):
    c = ClaudeClient("bedrock", "eu.anthropic.claude-haiku-5-5", "", api_key="bk", region="eu-central-1",
                     user_profile_id="uprof_abcdef12")
    monkeypatch.setattr("dosyamasasi.ai.time.sleep", lambda s: None)
    calls = _claude_capture(monkeypatch, c, lambda n: Resp(529, text="overloaded") if n == 1 else
                            Resp(200, {"content": [{"type": "text", "text": "TAMAM"}]}))
    assert c.ping() == {"ok": True, "reply": "TAMAM"}
    url, body, h = calls[1]
    assert url == "https://bedrock-runtime.eu-central-1.amazonaws.com/model/eu.anthropic.claude-haiku-5-5/invoke"
    assert body["user_profile_id"] == "uprof_abcdef12" and "anthropic-user-profile-id" not in h
    assert body["anthropic_version"] == "bedrock-2023-05-31" and h["Authorization"] == "Bearer bk"


def test_claude_api_and_file_block(monkeypatch):
    c = ClaudeClient("anthropic", "claude-haiku-5-5", "claude-fable-5-2", api_key="sk-ant")
    calls = _claude_capture(monkeypatch, c, lambda n: Resp(200, {"content": [
        {"type": "text", "text": '```json\n{"ok": true}\n```'}]}))
    assert c.generate_json_with_file("oku", {"type": "OBJECT"}, b"%PDF", "application/pdf") == {"ok": True}
    url, body, h = calls[0]
    assert url == "https://api.anthropic.com/v1/messages" and body["model"] == "claude-fable-5-2"
    assert h["x-api-key"] == "sk-ant" and "anthropic-user-profile-id" not in h
    assert body["messages"][0]["content"][0]["type"] == "document"


def test_app_claude_provider(core, tmp_path):
    core.cfg.source = str(tmp_path / "config.toml")
    core.save_settings({"ai": {"interactive_provider": "claude", "claude_platform": "anthropic"}})
    assert "Claude API anahtarı" in core.ai_status()["interactive"]["reason"]
    core.set_ai_secret("claude_api_key", "sk-ant-1")
    core._wire()
    st = core.ai_status()["interactive"]
    assert st["ready"] and st["label"] == "Claude · Claude API · claude-opus-5-5"
    core.save_settings({"ai": {"claude_platform": "google"}})
    assert "proje kimliği" in core.ai_status()["interactive"]["reason"]
    with pytest.raises(ValueError, match="uprof_"):
        core.save_settings({"ai": {"claude_user_profile_id": "buro-7"}})
    with pytest.raises(ValueError, match="platformu"):
        core.save_settings({"ai": {"claude_platform": "azure"}})
    core.save_settings({"ai": {"claude_user_profile_id": "uprof_011CZkZCu8hG"}})
    assert core.cfg.ai.claude_user_profile_id == "uprof_011CZkZCu8hG"
