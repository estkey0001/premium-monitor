# -*- coding: utf-8 -*-
"""商品マスターの価格の意味を分けて扱う。

- retail_price                   現在の公式販売価格（current_official_price_checked_on の日に確認した値）
- previous_registered_price      旧登録価格。発売時定価ではない（未検証）
- announced_price_revision       将来の改定予定価格（effective_on の日から）。適用日前は現在価格として使わない
- 実際に購入可能な価格            購入側の観測（販売店の価格・在庫）。ここでは決めない
"""
from __future__ import annotations

from datetime import date, datetime


def _d(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def current_official_price(product: dict, on) -> dict:
    """on（日付）の時点で現在価格として使える公式価格。
    改定予定は適用日（effective_on）の当日から。前日までは retail_price。適用日以降は改定後の価格だが、
    公式での再確認が済むまで verified=False（確認済みの現在価格として扱わない）。"""
    day = _d(on)
    base = {"price": product.get("retail_price"), "basis": "current_official", "verified": True,
            "checked_on": product.get("current_official_price_checked_on")}
    rev = product.get("announced_price_revision") or {}
    eff, price = _d(rev.get("effective_on")), rev.get("price")
    if day is not None and eff is not None and price and day >= eff:
        return {"price": price, "basis": "announced_revision_in_effect", "verified": False, "effective_on": str(eff),
                "checked_on": None}
    return base
