# PyInstaller tanımı — Windows ve macOS için aynı dosya.
#   pyinstaller --noconfirm packaging/dosyamasasi.spec
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH).parent
icon = str(root / "packaging" / ("icon.ico" if sys.platform == "win32" else "icon.icns"))

a = Analysis(
    [str(root / "run_server.py")],
    pathex=[str(root)],
    datas=[(str(root / "dosyamasasi" / "static"), "dosyamasasi/static"),
           (str(root / "dosyamasasi" / "bildirim" / "legal_registry.json"), "dosyamasasi/bildirim"),
           (str(root / "dosyamasasi" / "bildirim" / "resmi_bildirim_formu_RG-2026-02-11.docx"), "dosyamasasi/bildirim"),
           (str(root / "config.example.toml"), ".")] + collect_data_files("docx"),
    hiddenimports=collect_submodules("uvicorn") + collect_submodules("keyring.backends"),
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="DosyaMasasi", console=False, icon=icon,
          disable_windowed_traceback=False)
coll = COLLECT(exe, a.binaries, a.datas, name="DosyaMasasi")

if sys.platform == "darwin":
    app = BUNDLE(coll, name="DosyaMasasi.app", icon=icon, bundle_identifier="tr.av.dosyamasasi",
                 info_plist={"CFBundleDisplayName": "Dosya Masası", "CFBundleName": "Dosya Masası",
                             "CFBundleShortVersionString": "0.2.0", "NSHighResolutionCapable": True,
                             "LSApplicationCategoryType": "public.app-category.productivity"})
