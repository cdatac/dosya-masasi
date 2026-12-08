"""Gemini Enterprise istemcisi.

İki uç kullanılır, ikisi de kullanıcının OAuth erişim anahtarıyla çağrılır:
  * Gemini modelleri (Gemini Enterprise Agent Platform / Vertex AI) — generateContent:
    sınıflandırma, dosyaya bağlama, süre çıkarma, özet, kaynaklı soru-cevap.
  * Gemini Enterprise uygulaması — streamAssist (isteğe bağlı): büronun Gemini
    Enterprise'a bağladığı veri kaynaklarında arama.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Callable

import requests

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class GeminiClient:
    kind, local = "vertex", False

    def label(self, model: str) -> str:
        return f"Vertex AI · {self.models.get(model, model)}"

    def ping(self) -> dict:
        out = self.generate("Yalnızca TAMAM yaz.", model="fast", max_tokens=20)
        return {"ok": True, "reply": out.strip()[:40]}
    def __init__(self, token_provider: Callable[[], str], project: str, location: str = "global",
                 fast_model: str = "gemini-3.5-flash", strong_model: str = "gemini-3.1-pro-preview",
                 api_endpoint: str = "", enterprise_app_id: str = "", enterprise_location: str = "global",
                 timeout: int = 120, api_key: str = ""):
        if not project:
            raise LLMError("Google Cloud proje kimliği (google.project_id) ayarlanmamış")
        self.token_provider = token_provider
        self.api_key = api_key            # Vertex AI API anahtarı (OAuth yerine)
        self.project, self.location = project, location
        self.models = {"fast": fast_model, "strong": strong_model}
        host = api_endpoint or ("aiplatform.googleapis.com" if location == "global" else f"{location}-aiplatform.googleapis.com")
        self.base = f"https://{host}/v1/projects/{project}/locations/{location}/publishers/google/models"
        self.enterprise_app_id, self.enterprise_location = enterprise_app_id, enterprise_location
        self.timeout = timeout
        self.session = requests.Session()

    # ------------------------------------------------------------- düşük seviye
    def _post(self, url: str, body: dict, extra_headers: dict | None = None) -> requests.Response:
        delay = 2.0
        for attempt in range(5):
            headers = ({"x-goog-api-key": self.api_key, "Content-Type": "application/json"} if self.api_key else
                       {"Authorization": f"Bearer {self.token_provider()}", "Content-Type": "application/json",
                        "x-goog-user-project": self.project})
            headers.update(extra_headers or {})
            r = self.session.post(url, json=body, headers=headers, timeout=self.timeout)
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code >= 400:
                raise LLMError(f"Gemini {r.status_code}: {r.text[:400]}")
            return r
        raise LLMError("Gemini yanıt vermedi")

    def generate(self, prompt: str, *, model: str = "fast", system: str = "",
                 schema: dict | None = None, max_tokens: int = 16384,
                 file_bytes: bytes | None = None, file_mime: str = "") -> str:
        gen: dict = {"maxOutputTokens": max_tokens}
        if schema is not None:
            gen["responseMimeType"] = "application/json"
            gen["responseSchema"] = schema
        parts: list[dict] = []
        if file_bytes is not None:
            import base64
            parts.append({"inlineData": {"mimeType": file_mime, "data": base64.b64encode(file_bytes).decode()}})
        parts.append({"text": prompt})
        body: dict = {"contents": [{"role": "user", "parts": parts}], "generationConfig": gen}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        url = f"{self.base}/{self.models.get(model, model)}:generateContent"
        data = self._post(url, body).json()
        try:
            parts = data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError):
            raise LLMError(f"Boş yanıt: {json.dumps(data)[:300]}")
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))

    def generate_json(self, prompt: str, schema: dict, *, model: str = "fast", system: str = "") -> dict:
        return parse_json(self.generate(prompt, model=model, system=system, schema=schema))

    def generate_json_with_file(self, prompt: str, schema: dict, file_bytes: bytes, mime: str, *,
                                model: str = "strong", system: str = "") -> dict:
        """Taranmış PDF gibi metin katmanı olmayan belgeleri Gemini'ye doğrudan verir (en fazla ~18 MB)."""
        if len(file_bytes) > 18 * 1024 * 1024:
            raise LLMError("Belge doğrudan gönderilemeyecek kadar büyük (18 MB üstü); bölerek yükleyin")
        return parse_json(self.generate(prompt, model=model, system=system, schema=schema,
                                        file_bytes=file_bytes, file_mime=mime))

    # ------------------------------------------------------------- StreamAssist
    def stream_assist(self, query: str) -> dict:
        if not self.enterprise_app_id:
            raise LLMError("Gemini Enterprise uygulama kimliği (google.enterprise_app_id) ayarlanmamış")
        loc = self.enterprise_location
        host = "discoveryengine.googleapis.com" if loc == "global" else f"{loc}-discoveryengine.googleapis.com"
        url = (f"https://{host}/v1/projects/{self.project}/locations/{loc}/collections/default_collection/"
               f"engines/{self.enterprise_app_id}/assistants/default_assistant:streamAssist")
        r = self._post(url, {"query": {"text": query}})
        return parse_stream_assist(r.text)


def parse_json(text: str) -> dict:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise LLMError(f"JSON çözülemedi: {t[:200]}")


def parse_stream_assist(raw: str) -> dict:
    """streamAssist yanıtı bir JSON dizisi (akış) olarak gelir; metni ve kaynakları toplar."""
    try:
        chunks = json.loads(raw)
    except json.JSONDecodeError:
        chunks = [json.loads(x) for x in re.findall(r"\{.*?\}(?=,\s*\{|\s*\]$)", raw, re.DOTALL)]
    if isinstance(chunks, dict):
        chunks = [chunks]
    texts, refs, session = [], [], ""
    for ch in chunks:
        ans = ch.get("answer", {}) or {}
        for rep in ans.get("replies", []) or []:
            gc = rep.get("groundedContent", {}) or {}
            content = gc.get("content", {}) or {}
            if content.get("text") and not content.get("thought"):
                texts.append(content["text"])
            for ref in (gc.get("textGroundingMetadata", {}) or {}).get("references", []) or []:
                doc = ref.get("documentMetadata", {}) or {}
                refs.append({"title": doc.get("title", ""), "uri": doc.get("uri", ""), "content": ref.get("content", "")[:300]})
        session = (ch.get("sessionInfo", {}) or {}).get("session", session)
    return {"text": "".join(texts).strip(), "references": refs, "session": session}


class FakeLLM:
    """Testler ve çevrimdışı deneme için: bir işlevle yanıt üretir."""

    def __init__(self, fn: Callable[[str, dict | None, str], dict | str]):
        self.fn = fn
        self.calls: list[tuple[str, str]] = []

    def generate(self, prompt, *, model="fast", system="", schema=None, max_tokens=4096, file_bytes=None, file_mime=""):
        self.calls.append((model, prompt))
        out = self.fn(prompt, schema, model)
        return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)

    def generate_json(self, prompt, schema, *, model="fast", system=""):
        self.calls.append((model, prompt))
        out = self.fn(prompt, schema, model)
        return out if isinstance(out, dict) else parse_json(out)

    def generate_json_with_file(self, prompt, schema, file_bytes, mime, *, model="strong", system=""):
        return self.generate_json(prompt + f"\n[EK DOSYA: {mime}, {len(file_bytes)} bayt]", schema, model=model, system=system)

    def stream_assist(self, query):
        raise LLMError("FakeLLM streamAssist desteklemez")
