"""Türkçeye uyarlanmış hafif BM25 (harici bağımlılık yok).

Türkçe eklemeli bir dil olduğu için kelimeler ilk 6 harfe kırpılır
("savunmamızda" → "savunm"); bu basit kök bulma aday seçimi için yeterli.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from .mailparse import tr_lower

STOP = set("""
ve veya ile ama fakat ancak için gibi daha çok bir bu şu o da de ki mi mı mu mü ne
olan olarak olup ise ilgili hakkında üzere kadar sonra önce her tüm biz siz onlar
size bize sayın saygılarımızla saygılarımla iyi çalışmalar merhaba teşekkürler rica
ederiz ederim konu ek ekte ekli the and for with from this that are you your
""".split())

_WORD = re.compile(r"[0-9a-zçğıöşüâîû]+", re.IGNORECASE)


def tokens(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(tr_lower(text or "")):
        if len(w) < 2 or w in STOP:
            continue
        out.append(w[:6] if not w.isdigit() else w)
    return out


class BM25:
    def __init__(self, docs: list[tuple[object, str]], k1: float = 1.4, b: float = 0.75):
        self.ids = [d[0] for d in docs]
        self.tfs = [Counter(tokens(d[1])) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 1.0
        df: Counter = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.k1, self.b = k1, b

    def search(self, query: str, k: int = 5) -> list[tuple[object, float]]:
        q = set(tokens(query))
        scores = []
        for i, tf in enumerate(self.tfs):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if not f:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * self.lens[i] / (self.avg or 1))
                s += self.idf.get(t, 0) * f * (self.k1 + 1) / denom
            if s > 0:
                scores.append((self.ids[i], s))
        scores.sort(key=lambda x: -x[1])
        return scores[:k]
