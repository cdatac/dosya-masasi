"""İzlenen klasör: başka bir aracın (ör. büronun kendi indirme scripti) bıraktığı
.eml / .msg dosyalarını düzenli aralıklarla içe aktarır.

Her dosya yolu ve değişiklik zamanı kaydedilir; aynı dosya ikinci kez okunmaz.
Yazılmakta olan dosyaları yakalamamak için son birkaç saniyede değişen dosyalar
bir sonraki tura bırakılır. İçerik zaten veritabanındaysa (aynı ileti başka yoldan
gelmişse) yinelenen olarak atlanır.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from .importers import ImportStats, iter_archive

log = logging.getLogger(__name__)

EXTS = {".eml", ".msg"}
SETTLE_SECONDS = 5
SEEN_KEY = "watch:seen"


def scan_watch_folder(folder: str, desk, now: float | None = None) -> dict:
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"İzlenen klasör bulunamadı: {root}")
    now = now or time.time()
    seen: dict = desk.db.kv_get(SEEN_KEY) or {}
    stats = {"yeni": 0, "yonlendirilen": 0, "okunan": 0, "bekleyen": 0, "hata": 0}
    changed = False
    for f in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in EXTS):
        try:
            st = f.stat()
        except OSError:
            continue
        rel = str(f.resolve())
        stamp = f"{int(st.st_mtime)}:{st.st_size}"
        if seen.get(rel) == stamp:
            continue
        if now - st.st_mtime < SETTLE_SECONDS:
            stats["bekleyen"] += 1
            continue
        ist = ImportStats()
        ok = True
        for m in iter_archive(str(f), ist):
            m["source"] = "klasor"
            stats["okunan"] += 1
            eid, new = desk.ingest(m)
            if new:
                stats["yeni"] += 1
                desk.route(eid, "live")
                stats["yonlendirilen"] += 1
        if ist.errors or (ist.skipped and not ist.read):
            stats["hata"] += 1
            ok = not ist.skipped        # .msg okuyucu eksikse sonra yeniden denensin
            log.warning("İzlenen klasör: %s okunamadı (%s)", f, ist.as_dict())
        if ok:
            seen[rel] = stamp
            changed = True
    if changed:
        desk.db.kv_set(SEEN_KEY, seen)
    return stats
