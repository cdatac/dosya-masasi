"""OAuth 2.0 girişleri (masaüstü uygulaması: sistem tarayıcısı + PKCE + yerel geri dönüş adresi).

* Microsoft 365 (Entra ID): Outlook postası ve takvimi için. Herkese açık (public) istemci, gizli anahtar yok.
* Gemini Enterprise (Google Cloud):
    - mode="oauth": Google hesabıyla giriş, kapsam cloud-platform.
    - mode="wif":   Microsoft'tan alınan kimlik belirteci (id_token) Google STS'de Workforce Identity
                    Federation ile kısa ömürlü Google erişim anahtarına çevrilir → ikinci giriş yok.

Yenileme belirteçleri işletim sisteminin kimlik kasasında (keyring kuruluysa) ya da yalnızca
kullanıcının okuyabildiği bir dosyada tutulur.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import logging
import os
import secrets
import socketserver
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

import requests

log = logging.getLogger(__name__)

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPES = ["openid", "email", "https://www.googleapis.com/auth/cloud-platform"]
STS_TOKEN = "https://sts.googleapis.com/v1/token"


class AuthError(RuntimeError):
    pass


# ------------------------------------------------------------------ belirteç kasası
class _DPAPI:
    """Windows: dosyayı kullanıcının Windows oturumuna bağlı DPAPI ile şifreler (boyut sınırı yok)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
        self.ctypes, self.BLOB = ctypes, BLOB
        self.crypt32, self.kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        P = ctypes.POINTER(BLOB)
        for fn in (self.crypt32.CryptProtectData, self.crypt32.CryptUnprotectData):
            fn.argtypes = [P, wintypes.LPCWSTR, P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, P]
            fn.restype = wintypes.BOOL
        self.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        self.kernel32.LocalFree.restype = ctypes.c_void_p

    def _call(self, fn, data: bytes) -> bytes:
        c = self.ctypes
        buf = c.create_string_buffer(data, len(data))
        inp = self.BLOB(len(data), c.cast(buf, c.POINTER(c.c_char)))
        out = self.BLOB()
        if not fn(c.byref(inp), None, None, None, None, 0x01, c.byref(out)):   # CRYPTPROTECT_UI_FORBIDDEN
            raise OSError("DPAPI işlemi başarısız")
        try:
            return c.string_at(out.pbData, out.cbData)
        finally:
            self.kernel32.LocalFree(out.pbData)

    def protect(self, data: bytes) -> bytes:
        return self._call(self.crypt32.CryptProtectData, data)

    def unprotect(self, data: bytes) -> bytes:
        return self._call(self.crypt32.CryptUnprotectData, data)


class TokenStore:
    """Oturum anahtarları: Windows'ta DPAPI ile şifreli dosya, macOS'ta Anahtar Zinciri (keyring),
    diğerlerinde yalnızca kullanıcının okuyabildiği dosya."""
    SERVICE = "DosyaMasasi"

    def __init__(self, data_dir: Path):
        import sys
        self.path = data_dir / "tokens.json"
        self.dpapi = None
        self.keyring = None
        if sys.platform == "win32":
            try:
                self.dpapi = _DPAPI()
                self.path = data_dir / "tokens.bin"
            except Exception:
                self.dpapi = None
        elif sys.platform == "darwin":
            try:
                import keyring  # type: ignore
                self.keyring = keyring
            except ImportError:
                pass
        self._lock = threading.Lock()

    def _read_all(self) -> dict:
        if not self.path.exists():
            return {}
        raw = self.path.read_bytes()
        if self.dpapi:
            raw = self.dpapi.unprotect(raw)
        return json.loads(raw.decode("utf-8"))

    def _write_all(self, data: dict):
        raw = json.dumps(data).encode("utf-8")
        if self.dpapi:
            raw = self.dpapi.protect(raw)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def get(self, name: str) -> dict | None:
        with self._lock:
            if self.keyring:
                v = self.keyring.get_password(self.SERVICE, name)
                return json.loads(v) if v else None
            return self._read_all().get(name)

    def set(self, name: str, value: dict | None):
        with self._lock:
            if self.keyring:
                if value is None:
                    try:
                        self.keyring.delete_password(self.SERVICE, name)
                    except Exception:
                        pass
                else:
                    self.keyring.set_password(self.SERVICE, name, json.dumps(value))
                return
            data = self._read_all()
            if value is None:
                data.pop(name, None)
            else:
                data[name] = value
            self._write_all(data)


# ------------------------------------------------------------------ PKCE + yerel geri dönüş
def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


_DONE_PAGE = """<!doctype html><meta charset="utf-8"><title>Dosya Masası</title>
<body style="font-family:system-ui;background:#0E1726;color:#fff;display:grid;place-items:center;height:100vh;margin:0">
<div style="text-align:center"><h2>{title}</h2><p style="color:#C9D3E3">{msg}</p></div></body>"""


def loopback_login(build_auth_url, host_for_redirect: str = "127.0.0.1", timeout: int = 300,
                   open_browser=webbrowser.open) -> tuple[str, str]:
    """Tarayıcıda giriş sayfasını açar, yerel portta yetki kodunu bekler. (code, redirect_uri) döner."""
    result: dict = {}
    state = secrets.token_urlsafe(16)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" not in q and "error" not in q:
                self.send_response(404)
                self.end_headers()
                return
            ok = q.get("state", [""])[0] == state and "code" in q
            result.update(code=q.get("code", [""])[0], error=q.get("error_description", q.get("error", [""]))[0], ok=ok)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            page = _DONE_PAGE.format(title="Giriş tamamlandı" if ok else "Giriş başarısız",
                                     msg="Bu pencereyi kapatıp Dosya Masası'na dönebilirsiniz." if ok else result["error"])
            self.wfile.write(page.encode("utf-8"))

        def log_message(self, *a):
            pass

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as srv:
        port = srv.server_address[1]
        redirect_uri = f"http://{host_for_redirect}:{port}"
        url = build_auth_url(redirect_uri, state)
        log.info("Giriş adresi: %s", url)
        open_browser(url)
        srv.timeout = 1
        deadline = time.time() + timeout
        while not result and time.time() < deadline:
            srv.handle_request()
    if not result:
        raise AuthError("Giriş zaman aşımına uğradı")
    if not result.get("ok"):
        raise AuthError(f"Giriş başarısız: {result.get('error') or 'state uyuşmadı'}")
    return result["code"], redirect_uri


def _jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


# ------------------------------------------------------------------ Microsoft
class MicrosoftAuth:
    def __init__(self, tenant_id: str, client_id: str, scopes: list[str], store: TokenStore):
        self.tenant, self.client_id, self.scopes, self.store = tenant_id or "organizations", client_id, scopes, store
        self.base = f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0"
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.client_id)

    def status(self) -> dict:
        t = self.store.get("microsoft")
        if not t:
            return {"connected": False, "configured": self.configured}
        claims = _jwt_claims(t.get("id_token", ""))
        return {"connected": True, "configured": True,
                "account": claims.get("preferred_username") or claims.get("email") or "", "name": claims.get("name", "")}

    def login(self, open_browser=webbrowser.open) -> dict:
        if not self.configured:
            raise AuthError("microsoft.client_id ayarlanmamış (Entra'da uygulama kaydı gerekli)")
        verifier, challenge = pkce_pair()

        def build(redirect_uri, state):
            return f"{self.base}/authorize?" + urllib.parse.urlencode({
                "client_id": self.client_id, "response_type": "code", "redirect_uri": redirect_uri,
                "response_mode": "query", "scope": " ".join(self.scopes), "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})

        # Entra herkese açık istemcilerde http://localhost geri dönüşünde portu yok sayar
        code, redirect_uri = loopback_login(build, host_for_redirect="localhost", open_browser=open_browser)
        r = requests.post(f"{self.base}/token", data={
            "client_id": self.client_id, "grant_type": "authorization_code", "code": code,
            "redirect_uri": redirect_uri, "code_verifier": verifier, "scope": " ".join(self.scopes)}, timeout=30)
        self._save(r)
        return self.status()

    def _save(self, r: requests.Response):
        if r.status_code >= 400:
            raise AuthError(f"Microsoft belirteci alınamadı: {r.text[:300]}")
        t = r.json()
        old = self.store.get("microsoft") or {}
        self.store.set("microsoft", {
            "access_token": t["access_token"], "expires_at": time.time() + int(t.get("expires_in", 3600)) - 120,
            "refresh_token": t.get("refresh_token") or old.get("refresh_token"),
            "id_token": t.get("id_token") or old.get("id_token", ""),
            "id_expires_at": _jwt_claims(t.get("id_token") or old.get("id_token", "")).get("exp", 0) - 120,
        })

    def _refresh(self, t: dict):
        if not t.get("refresh_token"):
            raise AuthError("Microsoft oturumu sona erdi; yeniden giriş yapın")
        r = requests.post(f"{self.base}/token", data={
            "client_id": self.client_id, "grant_type": "refresh_token", "refresh_token": t["refresh_token"],
            "scope": " ".join(self.scopes)}, timeout=30)
        self._save(r)

    def access_token(self) -> str:
        with self._lock:
            t = self.store.get("microsoft")
            if not t:
                raise AuthError("Microsoft 365'e bağlı değil")
            if time.time() >= t["expires_at"]:
                self._refresh(t)
                t = self.store.get("microsoft")
            return t["access_token"]

    def id_token(self) -> str:
        with self._lock:
            t = self.store.get("microsoft")
            if not t:
                raise AuthError("Microsoft 365'e bağlı değil")
            if time.time() >= t.get("id_expires_at", 0):
                self._refresh(t)
                t = self.store.get("microsoft")
            return t["id_token"]

    def logout(self):
        self.store.set("microsoft", None)


# ------------------------------------------------------------------ Google / Gemini Enterprise
class GoogleAuth:
    def __init__(self, cfg, store: TokenStore, microsoft: MicrosoftAuth | None = None):
        self.cfg, self.store, self.ms = cfg, store, microsoft
        self._lock = threading.Lock()
        self._wif_cache: dict = {}

    @property
    def mode(self) -> str:
        return self.cfg.mode

    @property
    def configured(self) -> bool:
        if not self.cfg.project_id:
            return False
        if self.mode == "wif":
            return bool(self.cfg.workforce_pool and self.cfg.workforce_provider and self.ms and self.ms.configured)
        return bool(self.cfg.client_id)

    def status(self) -> dict:
        base = {"configured": self.configured, "mode": self.mode, "project": self.cfg.project_id,
                "location": self.cfg.location, "models": [self.cfg.fast_model, self.cfg.strong_model],
                "enterprise_app": bool(self.cfg.enterprise_app_id)}
        if self.mode == "wif":
            ok = bool(self.ms and self.ms.status().get("connected")) and self.configured
            return {**base, "connected": ok, "account": self.ms.status().get("account", "") if ok else ""}
        t = self.store.get("google")
        return {**base, "connected": bool(t), "account": _jwt_claims((t or {}).get("id_token", "")).get("email", "")}

    def login(self, open_browser=webbrowser.open) -> dict:
        if self.mode == "wif":
            if not self.ms:
                raise AuthError("WIF modu için önce Microsoft girişi gerekli")
            self.access_token()  # değişimi dene; hata varsa kullanıcıya göster
            return self.status()
        if not self.cfg.client_id:
            raise AuthError("google.client_id ayarlanmamış (Google Cloud'da 'Desktop app' OAuth istemcisi gerekli)")
        from .config import check_google_client_id
        try:
            check_google_client_id(self.cfg.client_id.strip())
        except ValueError as e:
            raise AuthError(str(e)) from e
        verifier, challenge = pkce_pair()

        def build(redirect_uri, state):
            return f"{GOOGLE_AUTH}?" + urllib.parse.urlencode({
                "client_id": self.cfg.client_id, "response_type": "code", "redirect_uri": redirect_uri,
                "scope": " ".join(GOOGLE_SCOPES), "state": state, "code_challenge": challenge,
                "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})

        code, redirect_uri = loopback_login(build, open_browser=open_browser)
        r = requests.post(GOOGLE_TOKEN, data={
            "client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret, "code": code,
            "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect_uri}, timeout=30)
        self._save(r)
        return self.status()

    def _save(self, r: requests.Response):
        if r.status_code >= 400:
            raise AuthError(f"Google belirteci alınamadı: {r.text[:300]}")
        t = r.json()
        old = self.store.get("google") or {}
        self.store.set("google", {
            "access_token": t["access_token"], "expires_at": time.time() + int(t.get("expires_in", 3600)) - 120,
            "refresh_token": t.get("refresh_token") or old.get("refresh_token"),
            "id_token": t.get("id_token") or old.get("id_token", "")})

    def access_token(self) -> str:
        with self._lock:
            if self.mode == "wif":
                return self._wif_token()
            t = self.store.get("google")
            if not t:
                raise AuthError("Gemini Enterprise'a bağlı değil")
            if time.time() >= t["expires_at"]:
                if not t.get("refresh_token"):
                    raise AuthError("Google oturumu sona erdi; yeniden giriş yapın")
                self._save(requests.post(GOOGLE_TOKEN, data={
                    "client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret,
                    "refresh_token": t["refresh_token"], "grant_type": "refresh_token"}, timeout=30))
                t = self.store.get("google")
            return t["access_token"]

    def _wif_token(self) -> str:
        c = self._wif_cache
        if c and time.time() < c["expires_at"]:
            return c["token"]
        audience = (f"//iam.googleapis.com/locations/global/workforcePools/{self.cfg.workforce_pool}"
                    f"/providers/{self.cfg.workforce_provider}")
        r = requests.post(STS_TOKEN, data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "audience": audience,
            "scope": "https://www.googleapis.com/auth/cloud-platform",
            "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "subject_token": self.ms.id_token(),
            "subject_token_type": "urn:ietf:params:oauth:token-type:id_token",
            "options": json.dumps({"userProject": self.cfg.project_id}),
        }, timeout=30)
        if r.status_code >= 400:
            raise AuthError(f"Workforce Identity Federation değişimi başarısız: {r.text[:300]}")
        t = r.json()
        self._wif_cache = {"token": t["access_token"], "expires_at": time.time() + int(t.get("expires_in", 3600)) - 120}
        return t["access_token"]

    def logout(self):
        self.store.set("google", None)
        self._wif_cache = {}
