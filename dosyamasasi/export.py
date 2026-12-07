"""Yazışmaların Markdown dışa aktarımı (NotebookLM, Gemini ya da başka bir araca kaynak olarak).

Büronun Outlook-Sync aracının çıktı düzeniyle aynıdır, böylece aynı klasör kullanılmaya devam edilebilir:

    <çıktı klasörü>/<profil ya da dosya adı>/
        INDEX.md          tüm yazışma zincirlerinin tarih sıralı listesi
        ALL_THREADS.md    tüm zincirler tek dosyada (NotebookLM kaynak sınırı için)
        threads/*.md      her zincir kronolojik, GELEN / GÖNDERİLEN (BİZ) etiketli
        attachments/<zincir>/   ekler

Yalnızca bu modülün yazdığı dosyalar (.dosyamasasi.json listesinde) güncellenir ya da silinir;
klasördeki başka dosyalara dokunulmaz.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

MANIFEST = ".dosyamasasi.json"
DIRECTION = {True: "GÖNDERİLEN (BİZ)", False: "GELEN"}


def safe_name(text: str, limit: int = 80) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", (text or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .-")
    return (s[:limit].rstrip(" .-") or "adsiz")


def _slug(text: str, limit: int = 50) -> str:
    s = safe_name(text, limit * 2).replace(" ", "-")
    return re.sub(r"-{2,}", "-", s)[:limit].strip("-") or "konu"


def _short(key: str) -> str:
    return hashlib.sha1((key or "").encode()).hexdigest()[:8]


def _when(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return iso or "?"


def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_text("utf-8", errors="replace") == text:
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, "utf-8")
    os.replace(tmp, path)


def export_name(db, mid: int) -> str:
    p = db.one("SELECT export_name, name FROM mail_profiles WHERE matter_id=? AND enabled=1 ORDER BY id LIMIT 1", [mid])
    if p:
        return safe_name(p["export_name"] or p["name"])
    m = db.one("SELECT code, title FROM matters WHERE id=?", [mid])
    return safe_name(f"{m['code']} {m['title']}" if m else str(mid))


def export_matter(db, desk, mid: int, root: str | Path) -> dict:
    m = db.one("SELECT * FROM matters WHERE id=?", [mid])
    if not m:
        raise KeyError(mid)
    root = Path(root).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"Dışa aktarım klasörü bulunamadı: {root}")
    out = root / export_name(db, mid)
    emails = db.query("SELECT * FROM emails WHERE matter_id=? ORDER BY sent_at, id", [mid])
    threads: dict[str, list[dict]] = {}
    for e in emails:
        threads.setdefault(e["thread_key"] or f"e{e['id']}", []).append(e)

    manifest_path = out / MANIFEST
    try:
        old = set(json.loads(manifest_path.read_text("utf-8")).get("files", []))
    except (OSError, ValueError):
        old = set()
    written: set[str] = set()
    rendered = []
    for key, msgs in threads.items():
        topic = (msgs[0]["subject"] or "(konusuz)").strip()
        h = _short(key)
        first = msgs[0]["sent_at"] or ""
        bare = re.sub(r"^((re|fw|fwd|ynt|ilt|cevap)\s*:\s*)+", "", topic, flags=re.I)
        fname = f"threads/{first[:10].replace('-', '')}_{_slug(bare)}_{h}.md"
        body = [f"# {topic}", "",
                f"- Dosya: {m['code']} — {m['title']}",
                f"- İleti sayısı: {len(msgs)} · İlk: {_when(msgs[0]['sent_at'])} · Son: {_when(msgs[-1]['sent_at'])}",
                f"- Katılımcılar: {', '.join(sorted({a for x in msgs for a in _addrs(x)}))}", "", "---", ""]
        for e in msgs:
            ours = desk._firm(e["from_addr"] or "")
            body += [f"## {_when(e['sent_at'])} · {DIRECTION[ours]}", "",
                     f"**Kimden:** {e['from_name'] or ''} <{e['from_addr'] or ''}>  ",
                     f"**Kime:** {e['to_addrs'] or ''}  "]
            if e["cc_addrs"]:
                body.append(f"**Bilgi:** {e['cc_addrs']}  ")
            body.append(f"**Konu:** {e['subject'] or ''}  ")
            atts = db.query("SELECT * FROM attachments WHERE email_id=?", [e["id"]])
            links = []
            for a in atts:
                src = Path(a["path"] or "")
                if not src.is_file():
                    continue
                stamp_ = (e["sent_at"] or "")[:16].replace("-", "").replace(":", "").replace("T", "_")
                rel = f"attachments/{h}/{stamp_}_{safe_name(a['filename'], 100)}"
                dst = out / rel
                if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dst)
                written.add(rel)
                links.append(f"[{a['filename']}](../{rel.replace(' ', '%20')})")
            if links:
                body.append(f"**Ekler:** {', '.join(links)}  ")
            if e["summary"]:
                body.append(f"**Özet:** {e['summary']}  ")
            body += ["", (e["clean_text"] or e["body_text"] or "").strip(), "", "---", ""]
        text = "\n".join(body)
        _write(out / fname, text)
        written.add(fname)
        rendered.append((msgs[-1]["sent_at"] or "", topic, len(msgs), fname, text))

    rendered.sort(key=lambda r: r[0], reverse=True)
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    head = [f"# {m['code']} — {m['title']}", "",
            f"Müvekkil: {m['client'] or '-'} · Kurum dosya no: {m['kurum_no'] or '-'} · "
            f"{len(emails)} ileti, {len(rendered)} yazışma zinciri · Güncelleme: {stamp}", ""]
    idx = head + ["| Son ileti | Konu | İleti | Dosya |", "|---|---|---|---|"]
    idx += [f"| {_when(r[0])} | {r[1].replace('|', '/')} | {r[2]} | [{Path(r[3]).name}]({r[3].replace(' ', '%20')}) |"
            for r in rendered]
    _write(out / "INDEX.md", "\n".join(idx) + "\n")
    _write(out / "ALL_THREADS.md", "\n".join(head) + "\n\n" +
           "\n\n".join(r[4] for r in sorted(rendered, key=lambda r: r[0])))
    written |= {"INDEX.md", "ALL_THREADS.md"}
    for stale in old - written:                      # yalnızca daha önce bizim yazdığımız dosyalar
        p = out / stale
        if p.is_file():
            p.unlink()
    _write(manifest_path, json.dumps({"matter_id": mid, "files": sorted(written), "updated": stamp},
                                     ensure_ascii=False, indent=1))
    return {"folder": str(out), "threads": len(rendered), "messages": len(emails)}


def _addrs(e: dict) -> list[str]:
    return [a for a in [e["from_addr"] or ""] + (e["to_addrs"] or "").split(",") + (e["cc_addrs"] or "").split(",") if a]


def export_changed(db, desk, root: str, all_matters: bool = False) -> dict:
    """Son dışa aktarımdan bu yana iletisi değişen dosyaları yeniden yazar."""
    state = db.kv_get("export_state") or {}
    if all_matters:
        mids = [r["id"] for r in db.query("SELECT id FROM matters")]
    else:
        mids = [r["matter_id"] for r in db.query(
            "SELECT DISTINCT matter_id FROM mail_profiles WHERE enabled=1 AND matter_id IS NOT NULL")]
    done, errors = [], []
    for mid in mids:
        sig = db.one("SELECT COUNT(*) AS n, MAX(id) AS mx FROM emails WHERE matter_id=?", [mid])
        key = f"{sig['n']}:{sig['mx']}"
        if state.get(str(mid)) == key or not sig["n"]:
            continue
        try:
            export_matter(db, desk, mid, root)
            state[str(mid)] = key
            done.append(mid)
        except Exception as e:
            errors.append(f"{mid}: {e}")
    db.kv_set("export_state", state)
    return {"exported": done, "errors": errors}
