# -*- coding: utf-8 -*-
"""ネットオフ（mobilebuy）の掲載価格の種類の分類（オフライン専用。実サイトの自動取得は有効にしない）。

公式ページの調査（2026-12-15）: 一覧は「容量 未開封品 N 円買取」の表記で、キャンペーン（全品5%UP はクーポン・自宅集荷・
自分で箱を用意が必須）を含むかは明記が無く、価格の有効期限・減額基準・未開封品の定義の記載もない。規約に取得・保存の
許可の記載は無い。そのため掲載価格は「条件付き参考価格」にとどめ、利益計算（確定の売値）には使わない。

種類: normal（通常買取・条件が確認できたものだけ）/ unopened（未開封品の掲載価格）/ campaign_included（キャンペーン込み）/
      coupon_included（クーポン込み）/ upper_limit（「上限」表記）/ unknown（条件不明）
"""
from __future__ import annotations

import re
import unicodedata

NORMAL, UNOPENED, CAMPAIGN, COUPON, UPPER, UNKNOWN = (
    "normal", "unopened", "campaign_included", "coupon_included", "upper_limit", "unknown")
# 利益計算の売値に使ってよい種類。掲載価格からは NORMAL を確認できないので、今は常に空に近い（条件を確認できたときだけ足す）
PROFIT_USABLE_KINDS = {NORMAL}
CONDITIONAL_REFERENCE_KINDS = {UNOPENED, UPPER}

_PRICE = re.compile(r"(?P<gb>\d+\s*(?:GB|TB))\s*(?P<label>上限|未開封品|未使用品)?\s*(?P<price>\d{1,3}(?:,\d{3})+)\s*円\s*買取")


def classify_label(label: str | None, *, campaign_note: bool = False, coupon_note: bool = False) -> str:
    """表記のラベルと、同じ行・ページの注記から価格の種類を決める。"""
    if coupon_note:
        return COUPON
    if campaign_note:
        return CAMPAIGN
    if label == "上限":
        return UPPER
    if label == "未開封品":
        return UNOPENED
    return UNKNOWN


def parse_listing(text: str) -> list[dict]:
    """ページのテキストから掲載価格を種類つきで返す。価格の条件は確認できないので usable_for_profit は常に False。"""
    s = unicodedata.normalize("NFKC", text or "")
    out = []
    for m in _PRICE.finditer(s):
        kind = classify_label(m.group("label"))
        out.append({"capacity": m.group("gb").replace(" ", ""), "price": int(m.group("price").replace(",", "")),
                    "kind": kind, "usable_for_profit": kind in PROFIT_USABLE_KINDS,
                    "conditional_reference": kind in CONDITIONAL_REFERENCE_KINDS,
                    "conditions_unconfirmed": ["campaign_included_unknown", "validity_period_unknown",
                                               "deduction_rules_unknown"]})
    return out
