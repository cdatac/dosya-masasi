"""Yazılım sağlayıcısı aracı: bir büro için Claude kullanıcı profili oluşturur ve uprof_… kimliğini yazar.

Yalnızca Claude'u bürolara kendi Anthropic hesabınız üzerinden sunuyorsanız gerekir (Enterprise Frontier
Safeguards ile "müşteriye ZDR" modeli). Büro Claude'u kendi Google Cloud, Bedrock ya da Claude API hesabıyla
kullanıyorsa profil gerekmez.

Profil büronun adını taşımak zorunda değildir; Anthropic yalnızca opak bir kimlik verir. Çıkan kimlik büronun
Dosya Masası ayarlarında “Claude kullanıcı profili kimliği” alanına girilir.

Kullanım:
    set ANTHROPIC_API_KEY=sk-ant-…      (ya da ANTHROPIC_AUTH_TOKEN)
    python scripts/claude_kullanici_profili.py --referans buro-0007 --ulke TR
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import requests

API = "https://api.anthropic.com/v1/user_profiles"
VERSION = "2026-10-21"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Büro için Claude kullanıcı profili oluştur")
    ap.add_argument("--referans", required=True, help="Sizin müşteri kodunuz (ör. buro-0007); büro adı gerekmez")
    ap.add_argument("--ulke", default="TR", help="İki harfli ülke kodu (varsayılan TR)")
    ap.add_argument("--erisim", default="passthrough", choices=["passthrough", "application"],
                    help="Anthropic belgelerindeki access_type (müşteriye sunulan kullanım: passthrough)")
    a = ap.parse_args(argv)
    key, token = os.environ.get("ANTHROPIC_API_KEY"), os.environ.get("ANTHROPIC_AUTH_TOKEN")
    if not key and not token:
        print("ANTHROPIC_API_KEY ya da ANTHROPIC_AUTH_TOKEN tanımlı değil", file=sys.stderr)
        return 2
    headers = {"anthropic-version": VERSION, "content-type": "application/json"}
    headers.update({"x-api-key": key} if key else {"Authorization": f"Bearer {token}"})
    body = {"access_type": a.erisim, "external_user_details": {"reference_id": a.referans, "country": a.ulke}}
    r = requests.post(API, headers=headers, json=body, timeout=60)
    if r.status_code >= 400:
        print(f"Hata {r.status_code}: {r.text[:500]}", file=sys.stderr)
        return 1
    data = r.json()
    print(data.get("id", json.dumps(data, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
