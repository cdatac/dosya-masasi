"""Komut satırı.

  python -m dosyamasasi serve              # uygulamayı başlat (pencereyi açar)
  python -m dosyamasasi import <klasör>    # geçmiş arşivi içe aktar (Gemini ile dosyalara dağıtır)
  python -m dosyamasasi import <klasör> --no-llm
  python -m dosyamasasi sync               # Outlook'u bir kez eşitle
  python -m dosyamasasi login microsoft|google
  python -m dosyamasasi status
"""
from __future__ import annotations

import argparse
import json
import logging
import shutil
import subprocess
import sys
import threading
import time
import webbrowser


def open_window(url: str, profile_dir: str | None = None):
    """Edge ya da Chrome varsa adres çubuğu olmayan 'uygulama penceresi' açar, yoksa varsayılan tarayıcı."""
    candidates = [
        "msedge", "microsoft-edge", "google-chrome", "chrome", "chromium",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for c in candidates:
        exe = shutil.which(c) or (c if ("/" in c or "\\" in c) and __import__("os").path.exists(c) else None)
        if exe:
            try:
                args = [exe, f"--app={url}", "--window-size=1440,960", "--no-first-run", "--no-default-browser-check"]
                if profile_dir:
                    args.append(f"--user-data-dir={profile_dir}")
                subprocess.Popen(args)
                return
            except OSError:
                continue
    webbrowser.open(url)


def _existing_instance(port: int) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.5) as r:
            return b"dosyamasasi" in r.read()
    except Exception:
        return False


def _port_free(port: int) -> bool:
    import socket
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _watchdog(core, grace_first: int = 600, grace: int = 90):
    """Kurulu uygulama modunda: pencere kapanınca (arayüzden ping gelmeyince) sunucuyu kapatır."""
    import os
    started = time.time()
    while True:
        time.sleep(15)
        busy = core.jobs.get("archive", {}).get("running")
        if busy:
            continue
        idle = time.time() - (core.last_ping or started)
        if idle > (grace if core.last_ping else grace_first):
            logging.getLogger(__name__).info("Pencere kapandı; çıkılıyor")
            os._exit(0)


def main(argv=None):
    if argv is None and getattr(sys, "frozen", False) and len(sys.argv) == 1:
        argv = ["serve", "--app"]          # kurulu uygulamaya çift tıklama
    p = argparse.ArgumentParser(prog="dosyamasasi")
    p.add_argument("--config")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--no-window", action="store_true")
    s.add_argument("--no-sync", action="store_true")
    s.add_argument("--app", action="store_true", help="kurulu uygulama modu: tek örnek, günlük dosyası, pencere kapanınca çık")
    i = sub.add_parser("import")
    i.add_argument("path")
    i.add_argument("--no-llm", action="store_true")
    sub.add_parser("sync")
    lg = sub.add_parser("login")
    lg.add_argument("which", choices=["microsoft", "google"])
    sub.add_parser("status")
    a = p.parse_args(argv)

    from .config import load_config
    cfg = load_config(a.config)
    app_mode = a.cmd == "serve" and a.app
    no_console = sys.stderr is None or sys.stdout is None      # pencereli (konsolsuz) paket
    to_file = app_mode or no_console
    log_kw = {"filename": str(cfg.app.data_path / "dosyamasasi.log"), "encoding": "utf-8"} if to_file else {}
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", **log_kw)
    profile = str(cfg.app.data_path / "pencere") if app_mode else None

    if a.cmd == "serve":
        port = cfg.app.port
        if _existing_instance(port):              # zaten açık: yalnızca pencereyi getir
            if not a.no_window:
                open_window(f"http://127.0.0.1:{port}/", profile)
            return 0
        while not _port_free(port) and port < cfg.app.port + 20:
            port += 1
        cfg.app.port = port

    from .app import App
    core = App(cfg)

    if a.cmd == "serve":
        import uvicorn
        from .api import create_app
        url = f"http://127.0.0.1:{core.cfg.app.port}/"
        if not a.no_sync:
            core.start_background_sync()
        if not a.no_window:
            threading.Thread(target=lambda: (time.sleep(1.2), open_window(url, profile)), daemon=True).start()
        if app_mode:
            threading.Thread(target=_watchdog, args=(core,), daemon=True).start()
        print(f"Dosya Masası çalışıyor: {url}")
        uvicorn.run(create_app(core), host="127.0.0.1", port=core.cfg.app.port, log_level="warning",
                    log_config=None if to_file else uvicorn.config.LOGGING_CONFIG)
    elif a.cmd == "import":
        def show(st):
            print(f"\r{st['faz']}: okunan {st['okunan']} · zincir {st['islenen_zincir']}/{st['zincir']} · "
                  f"bağlanan {st['bagli']} · yeni dosya {st['yeni_dosya']} · dosyasız {st['dosyasiz']}   ",
                  end="", flush=True)
        st = core.desk.import_archive(a.path, use_llm=not a.no_llm, progress=show)
        print("\n" + json.dumps(st, ensure_ascii=False, indent=2))
    elif a.cmd == "sync":
        print(json.dumps(core.sync_now(), ensure_ascii=False, indent=2))
    elif a.cmd == "login":
        print(json.dumps(core.login(a.which), ensure_ascii=False, indent=2))
    elif a.cmd == "status":
        print(json.dumps(core.status(), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    sys.exit(main())
