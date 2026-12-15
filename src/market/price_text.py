# -*- coding: utf-8 -*-
"""価格の文字列から、確定できる1つの価格だけを取り出す（厳格版）。

既存の src/pipeline/normalizer.parse_price は数字とカンマ以外を捨てて連結するため、
「189,800円（税込） 送料無料 3日以内発送」は 1898003、「¥189,800 ポイント10%還元」は 18980010、
「通常 198,000円 → 189,800円」は 198000189800 になる（呼び出し元が多いので、既存の関数は変えない）。
ここでは通貨記号（¥・￥・円）に隣接する数だけを候補にし、異なる価格が複数あれば決めない（price_ambiguous）。
price-parser（BSD-3）のテスト事例の考え方を参考にした自作で、依存は増やさない。
"""
from __future__ import annotations

import re
import unicodedata

PRICE_MIN_JPY = 100
PRICE_MAX_JPY = 100_000_000

OK = "ok"
NO_MARKER = "no_currency_marker"
AMBIGUOUS = "price_ambiguous"
OUT_OF_RANGE = "price_out_of_range"
EMPTY = "empty"

_NUM = r"\d{1,3}(?:,\d{3})+|\d+"
# 「¥189,800」「189,800円」。数の途中に別の数字・カンマが続くもの（1,98,000 など）は拾わない
_PATTERN = re.compile(rf"(?:[¥￥]\s*(?P<a>{_NUM})(?![\d,])|(?<![\d,])(?P<b>{_NUM})\s*円)")
_TAX_IN = re.compile(r"^\s*[（(]?\s*税込")


def parse_price_strict(text) -> tuple[int | None, str]:
    """(価格, 理由) を返す。確定できなければ (None, 理由)。0 や空は価格にしない。"""
    s = unicodedata.normalize("NFKC", str(text or "")).strip()
    if not s:
        return None, EMPTY
    found = []
    for m in _PATTERN.finditer(s):
        raw = m.group("a") or m.group("b")
        found.append((int(raw.replace(",", "")), s[m.end():m.end() + 6]))
    if not found:
        return None, NO_MARKER
    values = {v for v, _t in found}
    if len(values) > 1:
        # 税込と税抜が並ぶ表記は、税込と明示された価格がちょうど1つのときだけ決める
        tax_in = {v for v, tail in found if _TAX_IN.match(tail)}
        if len(tax_in) != 1:
            return None, AMBIGUOUS
        values = tax_in
    price = next(iter(values))
    if not PRICE_MIN_JPY <= price <= PRICE_MAX_JPY:
        return None, OUT_OF_RANGE
    return price, OK
