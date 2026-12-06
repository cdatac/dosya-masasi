#!/bin/bash
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "İlk kurulum yapılıyor..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi
[ -f config.toml ] || cp config.example.toml config.toml
.venv/bin/python -m dosyamasasi serve
