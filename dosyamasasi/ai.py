"""Yapay zekâ sağlayıcıları, yönlendirme ve gizlilik katmanı.

Uygulamanın geri kalanı yalnızca şu arayüzü bilir (GeminiClient ile aynı):
    generate(prompt, model="fast"|"strong", system="", schema=None) -> str
    generate_json(prompt, schema, model=..., system="") -> dict
    generate_json_with_file(prompt, schema, file_bytes, mime, model=..., system="") -> dict
"fast" = arka planda kendiliğinden çalışan toplu işler, "strong" = avukatın başlattığı işler.
Router bu iki grubu ayrı sağlayıcılara (ör. toplu → yerel model, isteğe bağlı → Claude ya da Vertex AI)
yönlendirir.

Guard her çağrıyı sarar:
  * Dosya bazında yasak: çağrı yapay zekâsı kapatılmış bir dosya için yapılıyorsa reddedilir.
  * Maskeleme: yerel olmayan sağlayıcıya giden metindeki e-posta adresi, telefon, T.C. kimlik no, IBAN,
    vergi no, kişi adları ve büronun tanımladığı ifadeler yer tutucularla değiştirilir; yanıtta geri konur.
  * Kayıt: her gönderim (zaman, sağlayıcı, model, iş, dosya, karakter sayısı, maskelenen öğe) kaydedilir.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import re
import time
from datetime import datetime, timezone

import requests

from .gemini import LLMError, parse_json

log = logging.getLogger(__name__)

_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar("ai_ctx", default={})


@contextlib.contextmanager
def ai_scope(matter_id=None, task: str = ""):
    """Bu blok içindeki yapay zekâ çağrıları hangi dosya ve iş için yapılıyor."""
    cur = dict(_ctx.get())
    if matter_id is not None:
        cur["matter_id"] = matter_id
    if task:
        cur["task"] = task
    tok = _ctx.set(cur)
    try:
        yield
    finally:
        _ctx.reset(tok)


def scoped(task: str):
    """Yöntemi (self, matter_id, …) ilgili dosya ve iş kapsamında çalıştırır."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, matter_id, *a, **kw):
            with ai_scope(matter_id=matter_id, task=task):
                return fn(self, matter_id, *a, **kw)
        return wrapper
    return deco


def current_scope() -> dict:
    return dict(_ctx.get())


# ================================================================== şema dönüştürme
def to_json_schema(s):
    """Gemini şeması (type: OBJECT/STRING…) → standart JSON Schema."""
    if isinstance(s, list):
        return [to_json_schema(x) for x in s]
    if not isinstance(s, dict):
        return s
    out = {}
    for k, v in s.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.lower()
        elif k in ("properties",):
            out[k] = {pk: to_json_schema(pv) for pk, pv in v.items()}
        elif k in ("items",):
            out[k] = to_json_schema(v)
        elif k in ("nullable", "propertyOrdering", "format") and not isinstance(v, (dict, list)):
            continue
        else:
            out[k] = to_json_schema(v)
    return out


def _schema_hint(schema) -> str:
    return ("\n\nYANIT BİÇİMİ: Yalnızca aşağıdaki JSON şemasına uyan tek bir JSON nesnesi döndür; açıklama ya da "
            "kod bloğu ekleme.\n" + json.dumps(to_json_schema(schema), ensure_ascii=False))


# ================================================================== sağlayıcılar
class OllamaClient:
    """Yerel model (Ollama). Veri bilgisayardan/ofis ağından çıkmaz."""
    kind, local = "yerel", True

    def __init__(self, url: str, fast_model: str, strong_model: str, api_key: str = "", context: int = 32768,
                 timeout: int = 900):
        self.base = url.rstrip("/").removesuffix("/v1")
        self.models = {"fast": fast_model, "strong": strong_model}
        self.api_key, self.context, self.timeout = api_key, context, timeout
        self.session = requests.Session()

    def label(self, model: str) -> str:
        return f"Yerel · {self.models.get(model, model)}"

    def generate(self, prompt, *, model="fast", system="", schema=None, max_tokens=8192, file_bytes=None, file_mime=""):
        if file_bytes is not None:
            raise LLMError("Taranmış (metin katmanı olmayan) belgeler yerel modelle okunamıyor. Belgeyi metin içeren "
                           "PDF'e çevirip yeniden yükleyin.")
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body = {"model": self.models.get(model, model), "messages": msgs, "stream": False,
                "options": {"num_ctx": self.context, "temperature": 0.2, "num_predict": max_tokens}}
        if schema is not None:
            body["format"] = to_json_schema(schema)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            r = self.session.post(f"{self.base}/api/chat", json=body, headers=headers, timeout=self.timeout)
        except requests.RequestException as e:
            raise LLMError(f"Yerel model sunucusuna ulaşılamadı ({self.base}): {e}") from e
        if r.status_code == 404 and "not found" in r.text.lower():
            raise LLMError(f"Yerel sunucuda “{body['model']}” modeli yok. Sunucuda: ollama pull {body['model']}")
        if r.status_code >= 400:
            raise LLMError(f"Yerel model {r.status_code}: {r.text[:300]}")
        return (r.json().get("message") or {}).get("content", "")

    def generate_json(self, prompt, schema, *, model="fast", system=""):
        return parse_json(self.generate(prompt, model=model, system=system, schema=schema))

    def generate_json_with_file(self, prompt, schema, file_bytes, mime, *, model="strong", system=""):
        return parse_json(self.generate(prompt, model=model, system=system, schema=schema, file_bytes=file_bytes))

    def ping(self) -> dict:
        try:
            r = self.session.get(f"{self.base}/api/tags", timeout=10,
                                 headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})
            r.raise_for_status()
        except Exception as e:
            raise LLMError(f"Yerel model sunucusuna ulaşılamadı ({self.base}): {e}") from e
        have = {m.get("name") for m in r.json().get("models", [])}
        missing = [m for m in set(self.models.values()) if m not in have and f"{m}:latest" not in have]
        return {"ok": not missing, "models": sorted(x for x in have if x),
                "missing": missing, "hint": " ".join(f"ollama pull {m}" for m in missing)}


class OpenAICompatClient:
    """OpenAI uyumlu Chat Completions uçları: Amazon Bedrock, Azure OpenAI (v1), OpenAI, LM Studio, vLLM…"""
    kind, local = "openai", False

    def __init__(self, url: str, fast_model: str, strong_model: str, api_key: str = "", timeout: int = 300):
        self.base = url.rstrip("/")
        self.models = {"fast": fast_model, "strong": strong_model or fast_model}
        self.api_key, self.timeout = api_key, timeout
        self.session = requests.Session()
        host = re.sub(r"^https?://", "", self.base).split("/")[0].lower()
        self.local = host.startswith(("localhost", "127.", "10.", "192.168.")) or host.endswith(".local")
        self.azure = ".azure.com" in host or ".azure.us" in host

    def label(self, model: str) -> str:
        host = re.sub(r"^https?://", "", self.base).split("/")[0]
        return f"{host} · {self.models.get(model, model)}"

    def _headers(self):
        if not self.api_key:
            return {}
        return {"api-key": self.api_key} if self.azure else {"Authorization": f"Bearer {self.api_key}"}

    def generate(self, prompt, *, model="fast", system="", schema=None, max_tokens=8192, file_bytes=None, file_mime=""):
        if file_bytes is not None:
            raise LLMError("Taranmış (metin katmanı olmayan) belgeler bu sağlayıcıya doğrudan gönderilemiyor. Belgeyi "
                           "metin içeren PDF'e çevirip yeniden yükleyin.")
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body = {"model": self.models.get(model, model), "messages": msgs, "temperature": 0.2,
                "max_tokens": max_tokens}
        if schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "yanit", "schema": to_json_schema(schema)}}
        delay = 2.0
        for attempt in range(4):
            try:
                r = self.session.post(f"{self.base}/chat/completions", json=body, headers=self._headers(),
                                      timeout=self.timeout)
            except requests.RequestException as e:
                raise LLMError(f"Yapay zekâ sunucusuna ulaşılamadı: {e}") from e
            if r.status_code == 400 and schema is not None and "response_format" in r.text and \
                    body.get("response_format", {}).get("type") == "json_schema":
                # Yapılandırılmış çıktıyı desteklemeyen uç: şemayı isteme yaz
                body["response_format"] = {"type": "json_object"}
                msgs[-1]["content"] = prompt + _schema_hint(schema)
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code >= 400:
                raise LLMError(f"Yapay zekâ {r.status_code}: {r.text[:300]}")
            try:
                return r.json()["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, ValueError):
                raise LLMError(f"Beklenmeyen yanıt: {r.text[:300]}")
        raise LLMError("Yapay zekâ yanıt vermedi")

    def generate_json(self, prompt, schema, *, model="fast", system=""):
        return parse_json(self.generate(prompt, model=model, system=system, schema=schema))

    def generate_json_with_file(self, prompt, schema, file_bytes, mime, *, model="strong", system=""):
        return parse_json(self.generate(prompt, model=model, system=system, schema=schema, file_bytes=file_bytes))

    def ping(self) -> dict:
        out = self.generate("Yalnızca TAMAM yaz.", model="fast", max_tokens=10)
        return {"ok": True, "reply": out.strip()[:40]}


class ClaudeClient:
    """Anthropic Claude — Messages API. Üç yol:
      google    — Google Cloud'da Claude (Vertex AI, rawPredict); Google ile giriş (OAuth)
      anthropic — Claude API (api.anthropic.com); API anahtarı
      bedrock   — Amazon Bedrock (InvokeModel); Bedrock API anahtarı

    Sıfır veri saklama (ZDR) ve Enterprise Frontier Safeguards (EFS) hesap/çalışma alanı düzeyinde açılır;
    istek tarafında yapılacak tek şey, istekler bir yazılım sağlayıcısının hesabından yapılıyorsa büronun
    kullanıcı profili kimliğini (uprof_…) her isteğe eklemektir: Claude API ve Google Cloud'da
    `anthropic-user-profile-id` başlığında, Bedrock'ta istek gövdesindeki `user_profile_id` alanında.
    Yapılandırılmış yanıt, tek araçlı zorunlu araç çağrısıyla alınır (üç yolda da aynı çalışır).
    """
    kind, local = "claude", False
    PLATFORMS = ("google", "anthropic", "bedrock")
    PLATFORM_LABELS = {"google": "Google Cloud", "anthropic": "Claude API", "bedrock": "Amazon Bedrock"}

    def __init__(self, platform: str, fast_model: str, strong_model: str, *, token_provider=None, api_key: str = "",
                 project: str = "", region: str = "", user_profile_id: str = "", api_version: str = "2023-06-01",
                 timeout: int = 300):
        if platform not in self.PLATFORMS:
            raise LLMError(f"Claude platformu: {', '.join(self.PLATFORMS)}")
        self.platform, self.models = platform, {"fast": fast_model, "strong": strong_model or fast_model}
        self.token_provider, self.api_key, self.project = token_provider, api_key, project
        self.region, self.user_profile_id, self.api_version = region, user_profile_id, api_version
        self.timeout, self.session = timeout, requests.Session()

    def label(self, model: str) -> str:
        return f"Claude · {self.PLATFORM_LABELS[self.platform]} · {self.models.get(model, model)}"

    # ------------------------------------------------------------- istek
    def _endpoint(self, model_id: str) -> tuple[str, dict]:
        if self.platform == "anthropic":
            h = {"x-api-key": self.api_key, "anthropic-version": self.api_version}
            if self.user_profile_id:
                h["anthropic-user-profile-id"] = self.user_profile_id
            return "https://api.anthropic.com/v1/messages", h
        if self.platform == "google":
            loc = self.region or "global"
            host = "aiplatform.googleapis.com" if loc == "global" else f"{loc}-aiplatform.googleapis.com"
            token = self.token_provider() if self.token_provider else ""
            h = {"Authorization": f"Bearer {token}", "x-goog-user-project": self.project}
            if self.user_profile_id:
                h["anthropic-user-profile-id"] = self.user_profile_id
            return (f"https://{host}/v1/projects/{self.project}/locations/{loc}/publishers/anthropic/models/"
                    f"{model_id}:rawPredict"), h
        from urllib.parse import quote
        return (f"https://bedrock-runtime.{self.region or 'eu-central-1'}.amazonaws.com/model/"
                f"{quote(model_id, safe='')}/invoke"), {"Authorization": f"Bearer {self.api_key}"}

    def _body(self, model_id, system, content, max_tokens, schema) -> dict:
        body = {"max_tokens": max_tokens, "messages": [{"role": "user", "content": content}]}
        if system:
            body["system"] = system
        if self.platform == "anthropic":
            body["model"] = model_id
        elif self.platform == "google":
            body["anthropic_version"] = "vertex-2023-10-16"
        else:
            body["anthropic_version"] = "bedrock-2023-05-31"
            if self.user_profile_id:            # Bedrock başlığı okumaz; kimlik gövdeye yazılır
                body["user_profile_id"] = self.user_profile_id
        if schema is not None:
            body["tools"] = [{"name": "yanit", "description": "Yanıtı bu şemaya uygun olarak ver.",
                              "input_schema": to_json_schema(schema)}]
            body["tool_choice"] = {"type": "tool", "name": "yanit"}
        return body

    def _call(self, prompt, *, model="fast", system="", schema=None, max_tokens=8192, file_bytes=None, file_mime=""):
        model_id = self.models.get(model, model)
        if not model_id:
            raise LLMError("Claude model adı girilmemiş")
        content: list | str = prompt
        if file_bytes is not None:
            import base64
            data = base64.b64encode(file_bytes).decode()
            mime = file_mime or "application/pdf"
            block = ({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data}}
                     if mime == "application/pdf" else
                     {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            content = [block, {"type": "text", "text": prompt}]
        url, headers = self._endpoint(model_id)
        headers["Content-Type"] = "application/json"
        body = self._body(model_id, system, content, max_tokens, schema)
        delay = 2.0
        for attempt in range(5):
            try:
                r = self.session.post(url, json=body, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                raise LLMError(f"Claude'a ulaşılamadı: {e}") from e
            if r.status_code in (429, 500, 502, 503, 504, 529) and attempt < 4:
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code in (401, 403):
                raise LLMError(f"Claude erişimi reddedildi ({r.status_code}): anahtarı ya da Google girişini, "
                               f"projede Claude modelinin etkin olduğunu kontrol edin. {r.text[:200]}")
            if r.status_code >= 400:
                raise LLMError(f"Claude {r.status_code}: {r.text[:300]}")
            try:
                return r.json()
            except ValueError:
                raise LLMError(f"Beklenmeyen yanıt: {r.text[:300]}")
        raise LLMError("Claude yanıt vermedi")

    @staticmethod
    def _text(resp: dict) -> str:
        return "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")

    @staticmethod
    def _tool(resp: dict) -> dict:
        for b in resp.get("content", []):
            if b.get("type") == "tool_use":
                return b.get("input") or {}
        txt = ClaudeClient._text(resp)
        if txt:
            return parse_json(txt)
        raise LLMError("Claude yapılandırılmış yanıt vermedi")

    def generate(self, prompt, *, model="fast", system="", schema=None, max_tokens=8192, file_bytes=None, file_mime=""):
        resp = self._call(prompt, model=model, system=system, schema=schema, max_tokens=max_tokens,
                          file_bytes=file_bytes, file_mime=file_mime)
        return json.dumps(self._tool(resp), ensure_ascii=False) if schema is not None else self._text(resp)

    def generate_json(self, prompt, schema, *, model="fast", system=""):
        return self._tool(self._call(prompt, model=model, system=system, schema=schema))

    def generate_json_with_file(self, prompt, schema, file_bytes, mime, *, model="strong", system=""):
        return self._tool(self._call(prompt, model=model, system=system, schema=schema,
                                     file_bytes=file_bytes, file_mime=mime))

    def ping(self) -> dict:
        out = self.generate("Yalnızca TAMAM yaz.", model="fast", max_tokens=20)
        return {"ok": True, "reply": out.strip()[:40]}


UPROF_RE = re.compile(r"^uprof_[A-Za-z0-9]{6,64}$")


def vertex_label(client, model: str) -> str:
    return f"Vertex AI · {client.models.get(model, model)}"


# ================================================================== maskeleme
_COMPANY = re.compile(r"\b(a\.?ş\.?|ltd|şti|llp|llc|gmbh|inc|plc|s\.?a\.?|b\.?v\.?|holding|group|grup|bank|"
                      r"law|hukuk|bürosu|ofisi|avukatlık|team|ekibi|kurumu|başkanlığı|bakanlığı|corp|limited)\b", re.I)
_NAME_WORD = r"[A-ZÇĞİÖŞÜ][a-zçğıöşü]+(?:-[A-ZÇĞİÖŞÜ][a-zçğıöşü]+)?"
PATTERNS = [
    ("EPOSTA", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("IBAN", re.compile(r"\bTR\d{2}(?:\s?\d{4}){5}\s?\d{2}\b", re.I)),
    ("TCKN", re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)")),
    ("VKN", re.compile(r"(?i)(?:vergi\s*(?:kimlik\s*)?(?:no|numarası)|vkn)\s*[:.]?\s*(\d{10})\b")),
    ("TEL", re.compile(r"(?<![\d/])(?:\+90[\s.-]?|0)?\(?5\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{2}[\s.-]?\d{2}(?!\d)|"
                       r"(?<![\d/])(?:\+90[\s.-]?|0)\(?[2-4]\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{2}[\s.-]?\d{2}(?!\d)")),
]


def _tckn_ok(s: str) -> bool:
    d = [int(c) for c in s]
    if d[0] == 0:
        return False
    if (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10 != d[9]:
        return False
    return sum(d[:10]) % 10 == d[10]


class Masker:
    """Geri alınabilir maskeleme. Aynı değer aynı yer tutucuyu alır (tutarlılık için)."""

    def __init__(self, names: list[str] | None = None, terms: list[str] | None = None):
        self.names = sorted({n.strip() for n in (names or []) if len(n.strip()) >= 5}, key=len, reverse=True)
        self.terms = sorted({t.strip() for t in (terms or []) if len(t.strip()) >= 2}, key=len, reverse=True)
        self.forward: dict[str, str] = {}
        self.back: dict[str, str] = {}
        self.counts: dict[str, int] = {}

    def _token(self, kind: str, value: str) -> str:
        if value in self.forward:
            return self.forward[value]
        self.counts[kind] = self.counts.get(kind, 0) + 1
        tok = f"[{kind}_{self.counts[kind]}]"
        self.forward[value], self.back[tok] = tok, value
        return tok

    def mask(self, text: str) -> str:
        if not text:
            return text
        for t in self.terms:
            text = re.sub(re.escape(t), lambda m: self._token("ÖZEL", m.group(0)), text, flags=re.I)
        for n in self.names:
            text = re.sub(rf"(?<![\w]){re.escape(n)}(?![\w])", lambda m: self._token("KİŞİ", m.group(0)), text)
        for kind, rx in PATTERNS:
            def rep(m, kind=kind):
                if kind == "VKN":
                    return m.group(0).replace(m.group(1), self._token("VKN", m.group(1)))
                if kind == "TCKN" and not _tckn_ok(m.group(0)):
                    return m.group(0)
                return self._token(kind, m.group(0))
            text = rx.sub(rep, text)
        return text

    def unmask(self, obj):
        if isinstance(obj, str):
            if "[" not in obj:
                return obj
            return re.sub(r"\[(?:ÖZEL|KİŞİ|EPOSTA|IBAN|TCKN|VKN|TEL)_\d+\]",
                          lambda m: self.back.get(m.group(0), m.group(0)), obj)
        if isinstance(obj, list):
            return [self.unmask(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self.unmask(v) for k, v in obj.items()}
        return obj

    @property
    def total(self) -> int:
        return len(self.forward)


def person_names(db, limit: int = 5000) -> list[str]:
    """Yazışmalardaki görünen adlardan kişi adları (şirket/kurum adları hariç)."""
    rows = db.query("SELECT DISTINCT from_name FROM emails WHERE from_name IS NOT NULL AND from_name<>'' LIMIT ?",
                    [limit])
    out = set()
    for r in rows:
        n = re.sub(r"\s*[\(<\[].*$", "", (r["from_name"] or "").strip().strip('"\''))
        n = re.sub(r"\s+", " ", n)
        if "@" in n or _COMPANY.search(n):
            continue
        if re.fullmatch(rf"{_NAME_WORD}(?: {_NAME_WORD}){{1,3}}", n) or \
                re.fullmatch(r"[A-ZÇĞİÖŞÜ]{2,}(?: [A-ZÇĞİÖŞÜ]{2,}){1,3}", n):
            out.add(n)
            if n.isupper():
                out.add(n.title())
    return sorted(out)


# ================================================================== koruma ve yönlendirme
class AIBlocked(LLMError):
    pass


class Guard:
    def __init__(self, inner, label_fn, local: bool, db, mask: bool, terms: list[str], tier: str):
        self.inner, self.label_fn, self.local, self.db = inner, label_fn, local, db
        self.mask, self.terms, self.tier = mask and not local, terms, tier
        self._names: list[str] | None = None
        self._names_at = 0.0

    def _check_scope(self) -> dict:
        sc = current_scope()
        mid = sc.get("matter_id")
        if mid:
            m = self.db.one("SELECT ai_blocked, code FROM matters WHERE id=?", [mid])
            if m and m.get("ai_blocked"):
                raise AIBlocked(f"{m['code']} dosyası için yapay zekâ kullanımı kapalı")
        return sc

    def _masker(self) -> Masker | None:
        if not self.mask:
            return None
        if self._names is None or time.time() - self._names_at > 600:
            self._names, self._names_at = person_names(self.db), time.time()
        return Masker(self._names, self.terms)

    def _log(self, sc, model, chars_in, chars_out, masked, ok, err=""):
        try:
            self.db.insert("ai_log", {
                "at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                "provider": self.label_fn(model), "local": 1 if self.local else 0, "tier": self.tier,
                "task": sc.get("task", ""), "matter_id": sc.get("matter_id"), "chars_in": chars_in,
                "chars_out": chars_out, "masked": masked, "ok": 1 if ok else 0, "error": (err or "")[:300]})
        except Exception as e:
            log.debug("ai_log yazılamadı: %s", e)

    def _call(self, fn, prompt, system, model, *args, **kw):
        sc = self._check_scope()
        mk = self._masker()
        p, s = (mk.mask(prompt), mk.mask(system)) if mk else (prompt, system)
        try:
            out = fn(p, *args, model=model, system=s, **kw)
        except Exception as e:
            self._log(sc, model, len(p) + len(s), 0, mk.total if mk else 0, False, str(e))
            raise
        size = len(out) if isinstance(out, str) else len(json.dumps(out, ensure_ascii=False))
        self._log(sc, model, len(p) + len(s), size, mk.total if mk else 0, True)
        return mk.unmask(out) if mk else out

    def generate(self, prompt, *, model="fast", system="", **kw):
        return self._call(self.inner.generate, prompt, system, model, **kw)

    def generate_json(self, prompt, schema, *, model="fast", system=""):
        return self._call(self.inner.generate_json, prompt, system, model, schema)

    def generate_json_with_file(self, prompt, schema, file_bytes, mime, *, model="strong", system=""):
        if self.mask:
            raise LLMError("Maskeleme açıkken taranmış belge (görüntü) buluta gönderilemez: içindeki kişisel veriler "
                           "maskelenemiyor. Belgeyi metin içeren PDF'e çevirin ya da bu iş için yerel model seçin.")
        return self._call(self.inner.generate_json_with_file, prompt, system, model, schema, file_bytes, mime)


class Router:
    """model='fast' → toplu işler sağlayıcısı, model='strong' → avukatın başlattığı işler sağlayıcısı."""

    def __init__(self, bulk: Guard | None, interactive: Guard | None, bulk_name: str, interactive_name: str):
        self.tiers = {"fast": bulk, "strong": interactive}
        self.names = {"fast": bulk_name, "strong": interactive_name}

    def _pick(self, model):
        tier = "strong" if model == "strong" else "fast"
        g = self.tiers[tier]
        if g is None:
            what = "avukatın başlattığı işler" if tier == "strong" else "arka plandaki toplu işler"
            raise LLMError(f"Yapay zekâ {what} için kapalı ya da sağlayıcı bağlı değil ({self.names[tier]}).")
        return g, tier

    def generate(self, prompt, *, model="fast", **kw):
        g, tier = self._pick(model)
        return g.generate(prompt, model=tier, **kw)

    def generate_json(self, prompt, schema, *, model="fast", system=""):
        g, tier = self._pick(model)
        return g.generate_json(prompt, schema, model=tier, system=system)

    def generate_json_with_file(self, prompt, schema, file_bytes, mime, *, model="strong", system=""):
        g, tier = self._pick(model)
        return g.generate_json_with_file(prompt, schema, file_bytes, mime, model=tier, system=system)

    def stream_assist(self, query):
        g = self.tiers["strong"]
        inner = getattr(g, "inner", None)
        if inner is None or not hasattr(inner, "stream_assist"):
            raise LLMError("Gemini Enterprise araması yalnızca Vertex AI sağlayıcısıyla kullanılabilir")
        return inner.stream_assist(query)

    @property
    def enterprise_app_id(self) -> str:
        g = self.tiers["strong"]
        return getattr(getattr(g, "inner", None), "enterprise_app_id", "") if g else ""

    def available(self, tier: str) -> bool:
        return self.tiers.get(tier) is not None
