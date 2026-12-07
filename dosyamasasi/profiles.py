"""Müvekkil / dosya profilleri: Outlook klasörleri ve katılımcı-anahtar kelime filtreleri.

Büronun "Outlook Yerel Yazışma Senkronizasyon Aracı"ndaki (sync-outlook.ps1) profil mantığının
Dosya Masası'ndaki karşılığıdır. Bir profil bir dosyaya bağlanır:

- **Klasör:** Profilin Outlook klasörlerinden (ve alt klasörlerinden) gelen her ileti doğrudan o dosyaya gider.
- **Filtre:** Gelen Kutusu / Gönderilmiş Öğeler'den gelen iletiler alan adı, e-posta adresi ve anahtar
  kelime filtreleriyle eşleştirilir. `all`: tanımlı her filtre türü sağlanmalı; `any`: biri yeterli.

Güvenlik kuralı (aracınkiyle aynı): Genel Gelen Kutusu / Gönderilmiş Öğeler'i hiçbir filtre olmadan
bir dosyaya bağlayan klasör tanımı yok sayılır; aksi hâlde tüm posta kutusu tek dosyaya giderdi.
"""
from __future__ import annotations

import json
import re

from .db import Database, now_iso
from .mailparse import domain_of

ROLES = {"dosya": "Müvekkil / dosya", "standart": "Ofis talimatları ve emsal yazışmalar"}
BROAD = re.compile(r"^(inbox|gelen kutusu|sent|sent items|gönderilmiş öğeler|gonderilmis ogeler)$", re.I)
LIST_FIELDS = ("folders", "email_domains", "emails", "keywords")


def tr_lower(s: str) -> str:
    return (s or "").replace("I", "ı").replace("İ", "i").lower()


def _list(v) -> list[str]:
    if isinstance(v, str):
        v = re.split(r"[,\n;]", v)
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def clean_folder(spec: str) -> str:
    """'Inbox\\\\Klasör' gibi çift ters bölü yazımlarını sadeleştirir."""
    return re.sub(r"\\{2,}", r"\\", spec.strip()).strip("\\")


def is_broad(spec: str) -> bool:
    return bool(BROAD.match(clean_folder(spec)))


def has_filter(p: dict) -> bool:
    return bool(p["email_domains"] or p["emails"] or p["keywords"])


def effective_folders(p: dict) -> tuple[list[str], list[str]]:
    """(kullanılacak klasörler, güvenlik kuralıyla atlananlar)."""
    use, skipped = [], []
    for f in p["folders"]:
        (skipped if is_broad(f) else use).append(f)
    return use, skipped


class Profiles:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------ okuma / yazma
    @staticmethod
    def _row(r: dict) -> dict:
        r = dict(r)
        for k in LIST_FIELDS:
            try:
                r[k] = json.loads(r.get(k) or "[]")
            except ValueError:
                r[k] = []
        for k in ("include_subfolders", "include_attachments", "enabled"):
            r[k] = bool(r.get(k))
        r["broad_folders"] = [f for f in r["folders"] if is_broad(f)]
        r["has_filter"] = has_filter(r)
        return r

    def list(self, enabled_only: bool = False) -> list[dict]:
        sql = ("SELECT p.*, m.code AS matter_code, m.title AS matter_title FROM mail_profiles p "
               "LEFT JOIN matters m ON m.id=p.matter_id")
        if enabled_only:
            sql += " WHERE p.enabled=1 AND p.matter_id IS NOT NULL"
        return [self._row(r) for r in self.db.query(sql + " ORDER BY p.name")]

    def get(self, pid: int) -> dict:
        r = self.db.one("SELECT * FROM mail_profiles WHERE id=?", [pid])
        if not r:
            raise KeyError(pid)
        return self._row(r)

    def _clean(self, data: dict) -> dict:
        out = {}
        for k in ("name", "description", "match_mode", "role", "export_name"):
            if k in data:
                out[k] = str(data[k] or "").strip()
        if "match_mode" in out and out["match_mode"] not in ("all", "any"):
            raise ValueError("Eşleşme biçimi 'all' ya da 'any' olmalı")
        if "role" in out and out["role"] not in ROLES:
            raise ValueError("Geçersiz profil rolü")
        for k in LIST_FIELDS:
            if k in data:
                vals = _list(data[k])
                if k == "folders":
                    vals = [clean_folder(v) for v in vals]
                elif k in ("email_domains", "emails"):
                    vals = [v.lower().lstrip("@") for v in vals]
                out[k] = json.dumps(vals, ensure_ascii=False)
        for k in ("include_subfolders", "include_attachments", "enabled"):
            if k in data:
                out[k] = 1 if data[k] else 0
        if "days_back" in data:
            out["days_back"] = max(1, min(int(data["days_back"] or 180), 20000))
        if "matter_id" in data:
            out["matter_id"] = int(data["matter_id"]) if data["matter_id"] else None
        return out

    def save(self, data: dict, pid: int | None = None) -> dict:
        row = self._clean(data)
        cur = self.db.one("SELECT * FROM mail_profiles WHERE id=?", [pid]) if pid else {}
        if pid and not cur:
            raise KeyError(pid)
        merged = {"enabled": 1, "role": "dosya", "matter_id": None, **(cur or {}), **row}
        if merged["enabled"] and not merged["matter_id"] and merged["role"] == "dosya":
            raise ValueError("Etkin bir profil bir dosyaya bağlı olmalı")
        if pid:
            if row:
                self.db.update("mail_profiles", pid, row)
        else:
            if not row.get("name"):
                raise ValueError("Profil adı gerekli")
            if self.db.one("SELECT id FROM mail_profiles WHERE lower(name)=lower(?)", [row["name"]]):
                raise ValueError(f"“{row['name']}” adında bir profil zaten var")
            pid = self.db.insert("mail_profiles", {**row, "created_at": now_iso()})
        p = self.get(pid)
        if p["role"] == "standart" and p["matter_id"]:
            self.db.kv_set("standards_matter_id", p["matter_id"])
        return p

    def delete(self, pid: int):
        self.db.execute("DELETE FROM mail_profiles WHERE id=?", [pid])

    # ------------------------------------------------------------ eşleşme
    def by_origin(self, origin: str) -> dict | None:
        m = re.match(r"outlook-profil:(\d+)\|", origin or "")
        if not m:
            return None
        try:
            p = self.get(int(m.group(1)))
        except KeyError:
            return None
        return p if p["enabled"] and p["matter_id"] else None

    @staticmethod
    def matches(p: dict, addrs: list[str], text: str) -> bool:
        checks = []
        if p["email_domains"] or p["emails"]:
            doms = set(p["email_domains"])
            mails = set(p["emails"])
            checks.append(any(a in mails or domain_of(a) in doms or
                              any(domain_of(a).endswith("." + d) for d in doms) for a in addrs))
        if p["keywords"]:
            t = tr_lower(text)
            checks.append(any(tr_lower(k) in t for k in p["keywords"]))
        if not checks:
            return False
        return all(checks) if p["match_mode"] == "all" else any(checks)

    def filter_match(self, addrs: list[str], text: str, open_ids: set[int]) -> dict | None:
        hits = [p for p in self.list(enabled_only=True) if p["matter_id"] in open_ids and has_filter(p)
                and self.matches(p, addrs, text)]
        mids = {p["matter_id"] for p in hits}
        return hits[0] if len(mids) == 1 else None

    # ------------------------------------------------------------ içe aktarma
    def import_sync_config(self, raw: bytes | str, desk) -> dict:
        """Outlook Yerel Yazışma Senkronizasyon Aracı'nın config.json dosyasını içe aktarır."""
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
        try:
            cfg = json.loads(text)
        except ValueError as e:
            raise ValueError(f"config.json okunamadı: {e}") from e
        profiles = cfg.get("profiles") if isinstance(cfg, dict) else None
        if not isinstance(profiles, list):
            raise ValueError("Dosyada 'profiles' listesi yok; Outlook-Sync config.json dosyası mı?")
        settings = cfg.get("settings") or {}
        out = {"eklenen": [], "guncellenen": [], "atlanan": [], "uyarilar": [], "yeni_dosyalar": [],
               "ayarlar": {k: settings.get(k) for k in ("store_name", "output_dir") if settings.get(k)}}
        seen_folders: dict[tuple, str] = {}
        for prof in profiles:
            name = str(prof.get("name") or "").strip()
            if not name:
                continue
            if name.lower().startswith("ornek") and not prof.get("enabled"):
                out["atlanan"].append(f"{name} (örnek profil)")
                continue
            data = {
                "name": name, "description": prof.get("description") or "",
                "folders": [clean_folder(f) for f in prof.get("folders") or []],
                "include_subfolders": prof.get("include_subfolders", True),
                "email_domains": prof.get("email_domains") or [],
                "emails": list(prof.get("emails") or []) + list(prof.get("sender_emails") or []),
                "keywords": prof.get("keywords") or [],
                "match_mode": prof.get("match_mode") or "all",
                "days_back": prof.get("days_back") or settings.get("lookback_days_default") or 180,
                "include_attachments": prof.get("include_attachments", True),
                "enabled": bool(prof.get("enabled")), "export_name": name,
            }
            role = "standart" if re.search(r"standart|talimat", name, re.I) else "dosya"
            data["role"] = role
            key = tuple(sorted(f.lower() for f in data["folders"]))
            if data["enabled"] and key and key in seen_folders and not has_filter(data):
                out["uyarilar"].append(f"“{name}” profili “{seen_folders[key]}” ile aynı klasörü okuyor; "
                                       "aynı dosyaya bağlandı.")
            use, skipped = effective_folders(data)
            if skipped and not has_filter(data) and not prof.get("allow_unfiltered_mailbox"):
                out["uyarilar"].append(f"“{name}”: filtresiz genel klasör ({', '.join(skipped)}) yok sayılacak.")
            existing = self.db.one("SELECT * FROM mail_profiles WHERE lower(name)=lower(?)", [name])
            mid = existing["matter_id"] if existing else None
            if not mid and key in seen_folders:
                twin = self.db.one("SELECT matter_id FROM mail_profiles WHERE lower(name)=lower(?)", [seen_folders[key]])
                mid = twin and twin["matter_id"]
            if not mid and data["enabled"]:
                mid = self._find_matter(name, data["description"])
                if not mid:
                    title = ("Ofis talimatları ve standartlar" if role == "standart"
                             else (data["description"] if len(data["description"]) > 3 else name))
                    mid = desk.create_matter({"title": title, "client": "" if role == "standart" else name,
                                              "keywords": " ".join(data["keywords"]),
                                              "notes": f"Outlook-Sync profilinden açıldı: {name}"},
                                             created_by="outlook-sync", verified=False)
                    out["yeni_dosyalar"].append(title)
            data["matter_id"] = mid
            if existing:
                self.save(data, existing["id"])
                out["guncellenen"].append(name)
            else:
                self.save(data)
                out["eklenen"].append(name)
            if key and data["enabled"]:
                seen_folders.setdefault(key, name)
        return out

    def _find_matter(self, name: str, desc: str) -> int | None:
        for cand in (name, desc):
            c = tr_lower(cand).strip()
            if len(c) < 3:
                continue
            for m in self.db.query("SELECT id, code, title, client FROM matters"):
                if c in (tr_lower(m["code"] or ""), tr_lower(m["title"]), tr_lower(m["client"] or "")):
                    return m["id"]
        return None
