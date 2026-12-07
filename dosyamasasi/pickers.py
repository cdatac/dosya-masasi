"""İşletim sisteminin klasör seçme penceresi.

Uygulama yerel bir sunucu olarak çalıştığı için tarayıcı penceresi tam klasör yolunu veremez; seçim
penceresini sunucu açar. Windows'ta PowerShell ile Windows'un kendi klasör seçicisi (her zaman
öne getirilen), diğer sistemlerde tkinter kullanılır.
"""
from __future__ import annotations

import subprocess
import sys
import threading

_lock = threading.Lock()          # aynı anda tek pencere

_PS = r"""
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true; $owner.ShowInTaskbar = $false; $owner.WindowState = 'Minimized'
$owner.Show(); $owner.Hide()
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = $env:DM_TITLE
$d.ShowNewFolderButton = $true
if ($env:DM_INITIAL -and (Test-Path -LiteralPath $env:DM_INITIAL)) { $d.SelectedPath = $env:DM_INITIAL }
if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }
$owner.Dispose()
"""


def pick_folder(title: str = "Klasör seçin", initial: str = "") -> str | None:
    """Seçilen klasörün tam yolu; vazgeçilirse None."""
    with _lock:
        if sys.platform == "win32":
            import os
            env = {**os.environ, "DM_TITLE": title[:200], "DM_INITIAL": initial or ""}
            r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command", _PS],
                               capture_output=True, env=env, timeout=900,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            path = r.stdout.decode("utf-8", errors="replace").strip().splitlines()
            if r.returncode != 0 and not path:
                raise RuntimeError("Klasör seçme penceresi açılamadı: " + r.stderr.decode("utf-8", "replace")[-300:])
            return path[-1].strip() if path else None
        try:
            import tkinter
            from tkinter import filedialog
        except ImportError as e:
            raise RuntimeError("Bu sistemde klasör seçme penceresi yok; yolu elle yazın") from e
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            p = filedialog.askdirectory(title=title, initialdir=initial or None, mustexist=False, parent=root)
        finally:
            root.destroy()
        return p or None
