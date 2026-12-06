"""PyInstaller / Tauri yan süreç giriş noktası: python run_server.py serve"""
import sys

from dosyamasasi.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
