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


# --- 抽出と採用の分離 ---------------------------------------------------------
# parse_price_strict は「文字列から通貨記号に隣接する数を取り出す」だけ。
# それが商品本体の価格として採用してよいかは、周辺の語で判定する（parse_product_price）。
REJECT_INSTALLMENT = "installment_amount"     # 分割払いの月額・月々の支払
REJECT_DEPOSIT = "deposit"                    # 頭金
REJECT_RENTAL = "rental_fee"                  # レンタル料金
REJECT_FEE = "fee"                            # 手数料
REJECT_SHIPPING = "shipping"                  # 送料
REJECT_POINTS = "points"                      # ポイント
REJECT_TRADE_IN = "trade_in_bonus"            # 下取り増額分
REJECT_COUPON = "coupon_discount"             # クーポン・値引き額
REJECT_UPLIFT = "campaign_uplift"             # キャンペーン上乗せ額
REJECT_RANGE_PART = "price_range_part"        # 価格帯の片側だけ
LUMP_UNPROVEN = "lump_sum_unproven"           # 分割価格と併記され、一括価格を根拠付きで識別できない
NO_PRODUCT_PRICE = "no_product_price"         # 候補がすべて本体価格ではない

_GAP = r"[^\d¥￥]{0,4}$"
# 数の直前（同じ句の中の短い範囲）にある語で、その数の意味を決める
_BEFORE_RULES = [
    (REJECT_INSTALLMENT, re.compile(r"(月々|月額|毎月|分割|支払い?)" + _GAP)),
    (REJECT_DEPOSIT, re.compile(r"頭金" + _GAP)),
    (REJECT_RENTAL, re.compile(r"レンタル[^\d¥￥]{0,6}$")),
    (REJECT_FEE, re.compile(r"手数料" + _GAP)),
    (REJECT_SHIPPING, re.compile(r"(送料|配送料|梱包料|発送料)" + _GAP)),
    (REJECT_POINTS, re.compile(r"ポイント" + _GAP)),
    (REJECT_TRADE_IN, re.compile(r"増額" + _GAP + r"|下取り?" + _GAP)),
    (REJECT_COUPON, re.compile(r"(クーポン|割引|値引き?|キャッシュバック)" + _GAP)),
    (REJECT_UPLIFT, re.compile(r"(\+|＋|プラス|上乗せ|UP|アップ)\s*$")),
]
# 数の直後すぐにある語
_AFTER_RULES = [
    (REJECT_INSTALLMENT, re.compile(r"^\s*[/／]\s*月(?!々)|^\s*[×x✕]\s*\d+\s*(回|ヶ月|か月|ケ月)|^\s*\d+\s*(回払|回分割|ヶ月|か月|ケ月)")),
    (REJECT_UPLIFT, re.compile(r"^\s*(UP|アップ|上乗せ|増額)", re.I)),
    (REJECT_COUPON, re.compile(r"^\s*(OFF|オフ|引き|値引|割引)", re.I)),
    (REJECT_POINTS, re.compile(r"^\s*(相当|分)\s*の?\s*(ポイント|pt)", re.I)),
]
# 価格帯の片側: 「¥189,800〜」「〜¥210,000」「最大 ¥150,000」。両側に価格があるときは別に曖昧として扱う
_RANGE_AFTER = re.compile(r"^\s*([〜~～]|以上|から|より)")
_RANGE_BEFORE = re.compile(r"([〜~～]|最大|上限|まで|以下)\s*$")
_LUMP_LABEL = re.compile(r"(一括|現金|本体価格|販売価格)[^\d¥￥]{0,6}$")


def _contexts(s: str):
    """(価格, 周辺の語から決めた拒否理由 or None, 一括の根拠あり, 直後の文字列) の一覧。"""
    out = []
    for m in _PATTERN.finditer(s):
        raw = m.group("a") or m.group("b")
        value = int(raw.replace(",", ""))
        before = s[max(0, m.start() - 10):m.start()]
        after = s[m.end():m.end() + 8]
        reason = None
        for why, rx in _BEFORE_RULES:
            if rx.search(before):
                reason = why
                break
        if reason is None:
            for why, rx in _AFTER_RULES:
                if rx.search(after):
                    reason = why
                    break
        if reason is None and (_RANGE_AFTER.search(after) or _RANGE_BEFORE.search(before)):
            reason = REJECT_RANGE_PART
        out.append((value, reason, bool(_LUMP_LABEL.search(before)), after))
    return out


def parse_product_price(text) -> tuple[int | None, str, list]:
    """商品本体の価格として採用してよい1つの価格だけを返す: (価格, 理由, 拒否した候補 [(価格, 理由)])。

    抽出（parse_price_strict）とは別に、周辺の語から「月額・頭金・送料・ポイント・下取り増額・クーポン・
    価格帯の片側・上乗せ額」を本体価格から外す。一括価格と分割価格が併記されるときは、一括の根拠
    （一括・現金・本体価格・販売価格）がある価格だけを採用する。拒否した理由は返り値に残す。
    """
    s = unicodedata.normalize("NFKC", str(text or "")).strip()
    if not s:
        return None, EMPTY, []
    ctx = _contexts(s)
    if not ctx:
        return None, NO_MARKER, []
    rejected = [(v, r) for v, r, _l, _a in ctx if r]
    kept = [(v, lump, a) for v, r, lump, a in ctx if not r]
    if not kept:
        return None, NO_PRODUCT_PRICE, rejected
    values = {v for v, _l, _a in kept}
    if len(values) > 1:
        tax_in = {v for v, _l, a in kept if _TAX_IN.match(a)}
        if len(tax_in) != 1:
            return None, AMBIGUOUS, rejected
        values = tax_in
        kept = [k for k in kept if k[0] in values]
    price = next(iter(values))
    installment_present = any(r in (REJECT_INSTALLMENT, REJECT_DEPOSIT) for _v, r in rejected)
    if installment_present and not any(lump for v, lump, _a in kept if v == price):
        return None, LUMP_UNPROVEN, rejected
    if not PRICE_MIN_JPY <= price <= PRICE_MAX_JPY:
        return None, OUT_OF_RANGE, rejected
    return price, OK, rejected


_BARE_NUMBER = re.compile(r"^[\d,]+$")


def parse_price_guarded(text) -> int | None:
    """既存の取得処理に差し込むための版（価格だけ返す）。理由が要るときは parse_price_guarded_why。"""
    return parse_price_guarded_why(text)[0]


def parse_price_guarded_why(text) -> tuple[int | None, str, list]:
    """(価格, 理由, 拒否した候補)。迷うときは価格 None と理由を返す（推測しない・緩い再取得をしない）。

    - 通貨記号（¥・円）に隣接する数のうち、本体価格と確かめられるものが1つに決まれば、それを返す
    - 通貨記号が無くても、文字列が「数字とカンマだけ」（例 "189,800"）なら、その数を返す
    """
    price, why, rejected = parse_product_price(text)
    if price is not None:
        return price, why, rejected
    if why == NO_MARKER:
        s = unicodedata.normalize("NFKC", str(text or "")).strip()
        if _BARE_NUMBER.match(s) and re.fullmatch(r"\d{1,3}(,\d{3})+|\d+", s):
            v = int(s.replace(",", ""))
            if PRICE_MIN_JPY <= v <= PRICE_MAX_JPY:
                return v, OK, []
    return None, why, rejected
