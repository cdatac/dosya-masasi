"""Yapılandırma: config.toml + varsayılanlar.

Arama sırası: DOSYA_CONFIG ortam değişkeni → ./config.toml → <veri klasörü>/config.toml
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class AppConfig:
    data_dir: str = "~/DosyaMasasi"
    database_url: str = ""          # boşsa yerel SQLite; ekip için "postgresql://..."
    host: str = "127.0.0.1"
    port: int = 8765
    firm_domains: list[str] = field(default_factory=list)
    # Büro dosya kodu (konu satırı / gövde). Varsayılan: 2026/041
    matter_code_pattern: str = r"\b(20\d{2})/(\d{3,4})\b"
    # Rekabet Kurumu dosya numarası. Büronun gördüğü biçime göre düzenleyin.
    kurum_no_pattern: str = r"\b20\d{2}-\d{1,2}-\d{1,4}\b"
    auto_link_threshold: float = 0.85
    auto_create_matters: bool = True
    auto_create_threshold: float = 0.90
    archive_after_days: int = 180
    sync_interval_minutes: int = 5
    initial_sync_days: int = 30
    sync_folders: list[str] = field(default_factory=lambda: ["inbox", "sentitems"])
    # E-posta kaynağı: "microsoft365" (Graph API, Entra uygulama kaydı gerekir),
    # "outlook" (bu bilgisayardaki klasik Outlook programı, API izni gerekmez) ya da "yok"
    mail_source: str = "microsoft365"
    outlook_store: str = ""         # boşsa Outlook'taki varsayılan posta kutusu
    watch_folder: str = ""          # .eml/.msg bırakılan klasör (boşsa kapalı)
    export_dir: str = ""            # yazışmaların Markdown kopyası (NotebookLM vb.); boşsa kapalı
    export_all_matters: bool = False   # False: yalnızca Outlook profili olan dosyalar
    archive_workers: int = 4
    # Hiçbir dosyaya kural olarak bağlanmaması gereken genel alan adları
    generic_domains: list[str] = field(default_factory=lambda: [
        "gmail.com", "hotmail.com", "outlook.com", "yahoo.com", "icloud.com",
        "yandex.com", "live.com", "msn.com", "rekabet.gov.tr",
    ])

    @property
    def data_path(self) -> Path:
        p = Path(os.path.expanduser(self.data_dir))
        p.mkdir(parents=True, exist_ok=True)
        return p


@dataclass
class MicrosoftConfig:
    tenant_id: str = ""
    client_id: str = ""
    scopes: list[str] = field(default_factory=lambda: [
        "openid", "profile", "email", "offline_access",
        "User.Read", "Mail.Read", "Calendars.ReadWrite",
    ])


@dataclass
class GoogleConfig:
    # "oauth": Google hesabıyla giriş (Desktop OAuth istemcisi)
    # "wif":   Microsoft girişini Workforce Identity Federation ile Google'a taşı
    mode: str = "oauth"
    client_id: str = ""
    client_secret: str = ""         # Desktop istemcilerinde gizli sayılmaz ama Google ister
    project_id: str = ""
    location: str = "global"
    api_endpoint: str = ""          # boşsa konumdan türetilir
    fast_model: str = "gemini-3.5-flash"
    strong_model: str = "gemini-3.1-pro-preview"
    workforce_pool: str = ""
    workforce_provider: str = ""
    # İsteğe bağlı: Gemini Enterprise uygulaması (StreamAssist) — büro verisinde arama
    enterprise_app_id: str = ""
    enterprise_location: str = "global"


@dataclass
class AiConfig:
    """Yapay zekâ sağlayıcıları ve gizlilik.

    İki iş grubu ayrı sağlayıcıya yönlendirilebilir:
      bulk        — arka planda kendiliğinden çalışan işler (e-postayı dosyaya bağlama, özet, süre tespiti,
                    arşiv) → gizlilik için yerel model önerilir;
      interactive — avukatın düğmeye basarak başlattığı işler (soru-cevap, yanıt taslağı, belgeden olgu
                    çıkarma, bildirim formu).
    Sağlayıcılar: vertex (Google Cloud, OAuth ya da API anahtarı), yerel (Ollama), openai (OpenAI uyumlu
    uç: LM Studio, vLLM, Azure OpenAI v1…), claude (Anthropic Claude: Google Cloud, Claude API ya da Bedrock;
    sıfır veri saklama / Enterprise Frontier Safeguards), kapali.
    API anahtarları bu dosyada değil, Windows'un şifreli deposunda tutulur.
    """
    bulk_provider: str = "vertex"
    interactive_provider: str = "vertex"
    local_url: str = "http://localhost:11434"
    local_fast_model: str = "gemma4:12b"
    local_strong_model: str = "gemma4:31b"
    local_context: int = 32768
    openai_url: str = ""            # ör. https://KAYNAK.openai.azure.com/openai/v1
    openai_fast_model: str = ""
    openai_strong_model: str = ""
    # Anthropic Claude: google (Google Cloud'da Claude) | anthropic (Claude API) | bedrock (Amazon Bedrock)
    claude_platform: str = "google"
    claude_region: str = "global"   # Google Cloud konumu (ör. europe-west1) ya da Bedrock bölgesi (ör. eu-central-1)
    claude_fast_model: str = "claude-haiku-5-5"
    claude_strong_model: str = "claude-opus-5-5"
    claude_user_profile_id: str = ""   # istekler yazılım sağlayıcısının hesabından yapılıyorsa büronun uprof_… kimliği
    mask_cloud: bool = True         # yerel olmayan sağlayıcıya giden metinde kişisel veriler maskelenir
    mask_terms: list[str] = field(default_factory=list)   # ayrıca her zaman maskelenecek ifadeler


AI_PROVIDERS = ("vertex", "claude", "yerel", "openai", "kapali")
CLAUDE_PLATFORMS = ("google", "anthropic", "bedrock")


@dataclass
class Config:
    app: AppConfig = field(default_factory=AppConfig)
    microsoft: MicrosoftConfig = field(default_factory=MicrosoftConfig)
    google: GoogleConfig = field(default_factory=GoogleConfig)
    ai: AiConfig = field(default_factory=AiConfig)
    source: str = ""


def _apply(obj, values: dict):
    for k, v in (values or {}).items():
        if hasattr(obj, k):
            setattr(obj, k, v)


def load_config(path: str | None = None) -> Config:
    cfg = Config()
    candidates = [path, os.environ.get("DOSYA_CONFIG"), "config.toml",
                  os.path.join(os.path.expanduser(cfg.app.data_dir), "config.toml")]
    for c in candidates:
        if c and os.path.isfile(c):
            with open(c, "rb") as f:
                raw = tomllib.load(f)
            _apply(cfg.app, raw.get("app", {}))
            _apply(cfg.microsoft, raw.get("microsoft", {}))
            _apply(cfg.google, raw.get("google", {}))
            _apply(cfg.ai, raw.get("ai", {}))
            cfg.source = os.path.abspath(c)
            break
    cfg.app.firm_domains = [d.lower() for d in cfg.app.firm_domains]
    cfg.app.generic_domains = [d.lower() for d in cfg.app.generic_domains]
    return cfg


# ------------------------------------------------------------------ ayar dosyası yazma
EDITABLE = {
    "app": ["database_url", "port", "firm_domains", "matter_code_pattern", "kurum_no_pattern",
            "auto_link_threshold", "auto_create_matters", "auto_create_threshold", "archive_after_days",
            "sync_interval_minutes", "initial_sync_days", "sync_folders", "archive_workers",
            "mail_source", "outlook_store", "watch_folder", "export_dir", "export_all_matters"],
    "microsoft": ["tenant_id", "client_id"],
    "google": ["mode", "project_id", "location", "api_endpoint", "fast_model", "strong_model", "client_id",
               "client_secret", "workforce_pool", "workforce_provider", "enterprise_app_id", "enterprise_location"],
    "ai": ["bulk_provider", "interactive_provider", "local_url", "local_fast_model", "local_strong_model",
           "local_context", "openai_url", "openai_fast_model", "openai_strong_model", "claude_platform", "claude_region",
           "claude_fast_model", "claude_strong_model", "claude_user_profile_id", "mask_cloud", "mask_terms"],
}


MAIL_SOURCES = ("microsoft365", "outlook", "yok")
GOOGLE_CLIENT_RE = re.compile(r"^\d{6,}-[0-9a-z]{10,}\.apps\.googleusercontent\.com$")


def check_google_client_id(v: str):
    """Google OAuth istemci kimliği biçimi: 123456789012-abc….apps.googleusercontent.com"""
    if GOOGLE_CLIENT_RE.match(v or ""):
        return
    hint = ""
    if v.startswith("AIza"):
        hint = " Girilen değer bir API anahtarı."
    elif re.fullmatch(r"\d{6,}", v):
        hint = " Girilen değer bir proje numarası."
    elif "apps.googleusercontent.com" not in v:
        hint = " Girilen değer bir proje ya da uygulama kimliği olabilir."
    raise ValueError("Google OAuth istemci kimliği “123456789012-abc….apps.googleusercontent.com” biçiminde olmalı."
                     + hint + " Google Cloud → Google Auth Platform → Clients → (Desktop app) Client ID değerini kopyalayın.")


def default_config_path() -> Path:
    return Path(os.path.expanduser(AppConfig().data_dir)) / "config.toml"


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    s = str(v)
    if "'" not in s and "\n" not in s:
        return f"'{s}'"                      # literal string: ters bölü (regex) olduğu gibi kalır
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def config_as_dict(cfg: Config) -> dict:
    return {sec: {k: getattr(getattr(cfg, sec), k) for k in keys} for sec, keys in EDITABLE.items()}


def save_config(cfg: Config, changes: dict, path: str | None = None) -> str:
    """Değişiklikleri doğrulayıp TOML olarak yazar; yazılan dosyanın yolunu döner."""
    import re
    for sec, keys in EDITABLE.items():
        obj = getattr(cfg, sec)
        for k, v in (changes.get(sec) or {}).items():
            if k not in keys:
                continue
            cur = getattr(obj, k)
            if isinstance(cur, bool):
                v = v in (True, "true", "1", 1, "on")
            elif isinstance(cur, int):
                v = int(v)
            elif isinstance(cur, float):
                v = float(v)
                if not 0 <= v <= 1:
                    raise ValueError(f"{k} 0 ile 1 arasında olmalı")
            elif isinstance(cur, list):
                v = [x.strip() for x in (v.split(",") if isinstance(v, str) else v) if str(x).strip()]
            else:
                v = str(v).strip()
            if k.endswith("_pattern"):
                re.compile(v)
            if sec == "app" and k == "mail_source" and v not in MAIL_SOURCES:
                raise ValueError("E-posta kaynağı: " + ", ".join(MAIL_SOURCES))
            if isinstance(v, str):
                v = v.strip().strip('"\'').strip()
            if sec == "google" and k == "client_id" and v:
                check_google_client_id(v)
            if sec == "google" and k == "project_id" and v and not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", v):
                raise ValueError("Google Cloud proje kimliği küçük harf, rakam ve tireden oluşur (ör. elig-dosya-masasi)"
                                 + (" — e-posta adresi değil." if "@" in v else ".")
                                 + " Google Cloud konsolunda proje seçicide “ID” sütunundaki değerdir.")
            if sec == "google" and k == "client_secret" and v and "@" in v:
                raise ValueError("OAuth istemci gizli anahtarı bir e-posta ya da parola değildir; Google Cloud'da istemciyi "
                                 "oluştururken verilen “GOCSPX-…” değeridir. Google hesabınızın parolasını buraya yazmayın.")
            if sec == "ai" and k.endswith("_provider") and v not in AI_PROVIDERS:
                raise ValueError("Yapay zekâ sağlayıcısı: " + ", ".join(AI_PROVIDERS))
            if sec == "ai" and k in ("local_url", "openai_url") and v and not re.match(r"^https?://", v):
                raise ValueError("Adres http:// ya da https:// ile başlamalı")
            if sec == "ai" and k == "claude_platform" and v not in CLAUDE_PLATFORMS:
                raise ValueError("Claude platformu: google (Google Cloud), anthropic (Claude API) ya da bedrock")
            if sec == "ai" and k == "claude_user_profile_id" and v and not re.fullmatch(r"uprof_[A-Za-z0-9]{6,64}", v):
                raise ValueError("Kullanıcı profili kimliği “uprof_” ile başlar; yazılım sağlayıcınız verir. "
                                 "Büro Claude'u kendi hesabıyla kullanıyorsa boş bırakın.")
            if sec == "ai" and k == "claude_region" and v and not re.fullmatch(r"[a-z0-9-]{2,30}", v):
                raise ValueError("Bölge örn. global, europe-west1 ya da eu-central-1 gibi yazılır")
            if sec == "google" and k == "mode" and v not in ("oauth", "wif"):
                raise ValueError("mode 'oauth' ya da 'wif' olmalı")
            setattr(obj, k, v)
    target = Path(path or cfg.source or default_config_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Dosya Masası ayarları — uygulamanın Ayarlar ekranından da düzenlenebilir.", ""]
    for sec, vals in config_as_dict(cfg).items():
        lines.append(f"[{sec}]")
        lines += [f"{k} = {_toml_value(v)}" for k, v in vals.items()]
        lines.append("")
    if cfg.app.data_dir != AppConfig().data_dir:
        lines.insert(3, f"data_dir = {_toml_value(cfg.app.data_dir)}")
    target.write_text("\n".join(lines), "utf-8")
    cfg.source = str(target)
    return str(target)
