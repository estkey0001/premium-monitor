# -*- coding: utf-8 -*-
"""ページの JSON-LD（schema.org の Product / Offer）から、商品の識別子・価格・在庫の表記を読む。標準ライブラリだけ。

extruct（BSD-3）や price-parser（MIT）は依存を増やすので入れない。必要な範囲（ld+json の Product と Offer/AggregateOffer）
だけを小さく自作した。コードは転載していない。

ここは「読む」だけ。在庫の判定は availability_classifier、本体価格として採ってよいかは price_text が行う。
- 複数の Product がある（関連商品の欄など）ときは、対象商品の識別子（型番・JAN・SKU）に一致する Product だけを返す
- 価格は数値（または数字の文字列）だけ。通貨が JPY でなければ採らない
- 価格が複数ある Offer（AggregateOffer の lowPrice/highPrice）は、価格を採らない（価格帯）
"""
from __future__ import annotations

import json
import re

_LD = re.compile(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)


def _blocks(html: str):
    for m in _LD.finditer(html or ""):
        raw = m.group(1).strip()
        try:
            yield json.loads(raw)
        except ValueError:
            continue


def _walk(node):
    if isinstance(node, list):
        for x in node:
            yield from _walk(x)
    elif isinstance(node, dict):
        yield node
        for k in ("@graph", "itemListElement", "mainEntity", "hasVariant"):
            if k in node:
                yield from _walk(node[k])


def _types(n) -> set:
    t = n.get("@type")
    return {str(x).lower() for x in (t if isinstance(t, list) else [t])}


def _price(v):
    if isinstance(v, bool) or v in (None, ""):
        return None
    try:
        f = float(str(v).replace(",", ""))
    except ValueError:
        return None
    return int(f) if f > 0 and f == int(f) else None


def _offers(prod: dict) -> list[dict]:
    o = prod.get("offers")
    return [x for x in (o if isinstance(o, list) else [o]) if isinstance(x, dict)]


def _ids(prod: dict) -> set:
    out = set()
    for k in ("sku", "mpn", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "productID"):
        v = prod.get(k)
        if v:
            out.add(re.sub(r"[\s-]", "", str(v)).upper())
    return out


def extract_products(html: str) -> list[dict]:
    """ページ内の Product を {name, ids, offers:[{price, currency, availability, condition, url, aggregate}]} で返す。"""
    out = []
    for blk in _blocks(html):
        for n in _walk(blk):
            if "product" not in _types(n):
                continue
            offers = []
            for o in _offers(n):
                aggregate = "aggregateoffer" in _types(o) or "lowprice" in {k.lower() for k in o}
                offers.append({
                    "price": None if aggregate else _price(o.get("price")),
                    "currency": str(o.get("priceCurrency") or "").upper(),
                    "availability": str(o.get("availability") or ""),
                    "condition": str(o.get("itemCondition") or ""),
                    "url": str(o.get("url") or ""),
                    "aggregate": aggregate,
                })
            out.append({"name": str(n.get("name") or ""), "ids": sorted(_ids(n)), "offers": offers})
    return out


def pick_product(products: list[dict], identifiers) -> dict | None:
    """対象の識別子（型番・JAN・SKU のどれか）に一致する Product を1件。一致が無い・複数で食い違うなら None。"""
    want = {re.sub(r"[\s-]", "", str(i)).upper() for i in identifiers or [] if i}
    hit = [p for p in products if want & set(p["ids"])]
    if len(hit) == 1:
        return hit[0]
    if len(hit) > 1 and len({json.dumps(p["offers"], sort_keys=True) for p in hit}) == 1:
        return hit[0]
    return None


def single_offer(prod: dict | None) -> dict | None:
    """Product の Offer を1件に絞る。JPY でない・価格帯・複数で食い違うものは None。"""
    if not prod:
        return None
    ok = [o for o in prod["offers"] if o["currency"] == "JPY" and not o["aggregate"] and o["price"]]
    if not ok:
        return None
    if len({(o["price"], o["availability"], o["condition"]) for o in ok}) > 1:
        return None
    return ok[0]
