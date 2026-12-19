# -*- coding: utf-8 -*-
"""商品状態の正規化。**空・欠落・不明な文字列を「新品」に補完しない。** あいまいな前方一致（startswith("new")）で、未知の状態まで採用しない。

7 区分: 新品未開封 / 新品だが開封状態不明 / 未使用品 / 中古品 / 展示品 / 整備済み品 / 状態不明。
買取側が新品未開封を求めるときは、購入側も「新品未開封」と確認できたものだけを組み合わせる（「新品」とだけ書かれたものは開封状態不明）。
新品と中古が混ざった表記（例: 新品・中古）は、どちらとも決められないので状態不明。
"""
from __future__ import annotations

import re
import unicodedata

NEW_UNOPENED = "new_unopened"
NEW_OPEN_UNKNOWN = "new_open_unknown"
UNUSED = "unused"
USED = "used"
DISPLAY = "display"
REFURBISHED = "refurbished"
UNKNOWN = "unknown"
ALL = (NEW_UNOPENED, NEW_OPEN_UNKNOWN, UNUSED, USED, DISPLAY, REFURBISHED, UNKNOWN)

_RULES = (          # (区分, 完全一致の語, 接頭辞つきの語（区切り記号の前まで）)
    (NEW_UNOPENED, {"新品未開封", "未開封", "未開封新品", "新品・未開封", "sealed", "brand_new_sealed", "factory_sealed"}, ("new_unopened",)),
    (NEW_OPEN_UNKNOWN, {"new", "新品", "brand_new", "brand new"}, ()),
    (UNUSED, {"未使用", "未使用品", "unused", "like_new_unused"}, ()),
    (DISPLAY, {"展示品", "展示", "展示処分品", "display", "demo", "open_box"}, ()),
    (REFURBISHED, {"整備済み品", "整備済", "整備済み", "再生品", "refurbished", "reconditioned"}, ()),
    (USED, {"中古", "中古品", "used"}, ("used_", "used-")),
)


def normalize(value) -> str:
    """状態の文字列 → 7 区分。空・None・非文字列・未知の語・複数の区分にまたがる表記は UNKNOWN。"""
    if not isinstance(value, str):
        return UNKNOWN
    s = unicodedata.normalize("NFKC", value).strip().lower()
    if not s:
        return UNKNOWN
    hit = set()
    for kind, exact, prefixes in _RULES:
        if s in exact or any(s.startswith(p) for p in prefixes):
            hit.add(kind)
    if len(hit) == 1:
        return next(iter(hit))
    if len(hit) > 1:
        return UNKNOWN
    parts = [p for p in re.split(r"[・/／,、;；\s]+", s) if p]            # 「新品・中古」のような混在: 部分ごとに見て、1 区分に決まるときだけ
    kinds = {normalize(p) if p != s else UNKNOWN for p in parts}
    kinds.discard(UNKNOWN)
    return next(iter(kinds)) if len(kinds) == 1 and len(parts) == 1 else UNKNOWN


def is_buyback_target(condition) -> bool:
    """買取の対象として使える状態（新品未開封だけ）。"""
    return normalize(condition) == NEW_UNOPENED


def purchase_satisfies(buyback_condition, offer_condition) -> bool:
    """買取側の要求（新品未開封）を、購入側が満たすと確認できるか。購入側が「新品」とだけ・未記載・不明なら満たさない。"""
    return normalize(buyback_condition) == NEW_UNOPENED and normalize(offer_condition) == NEW_UNOPENED
