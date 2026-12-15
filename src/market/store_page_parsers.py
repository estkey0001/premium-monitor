# -*- coding: utf-8 -*-
"""公式直販ページ（Canon オンラインショップ・ニコンダイレクト）の HTML から、商品の識別・税込価格・在庫の根拠を読む。

2026-12-16 に通常のブラウザ表示（Playwright 等は使わず、ブラウザペインでの表示）で構造を確認した:
- Canon: 同じボタンが2つある。実際の submit（`display:none` の p 内）と、disabled の灰色のボタン（選択必須項目〔長期保証〕を
  選ぶまで押せない）。どちらも在庫の根拠ではない。構造化データ（JSON-LD）の Offer に availability は無い → 在庫は unknown
- ニコン: 在庫欄（`#spec_stock_msg`）は表示後も空。空は在庫の根拠ではない → unknown。文言が入ったときだけ短い要素として判定に渡す。
  買い物かごのボタンは有効だが、在庫の根拠にしない（availability_classifier が cart_button_only とする）
ここは「読む」だけ。判定は availability_classifier.classify_detail に渡す。
"""
from __future__ import annotations

import re

from src.market import jsonld_offers as jo


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()


def _buttons(html: str) -> list:
    """<button> を {"text","disabled","hidden"} で返す。hidden は祖先の p・div の style=display:none（直近の1つ前まで）。"""
    out = []
    for m in re.finditer(r"(<p[^>]*>)?\s*<button([^>]*)>(.*?)</button>", html or "", re.S | re.I):
        wrap, attrs, inner = m.group(1) or "", m.group(2), _text(m.group(3))
        out.append({"text": inner, "disabled": bool(re.search(r"\bdisabled\b", attrs, re.I)),
                    "hidden": bool(re.search(r"display\s*:\s*none", wrap, re.I) or re.search(r"display\s*:\s*none", attrs, re.I))})
    return out


def parse_canon_store(html: str, url: str = "") -> dict:
    """Canon オンラインショップの商品ページ。{"identifiers","price_tax_included","schema_availability","short_texts","buttons"}"""
    m = re.search(r"/g/g([0-9A-Za-z]+)", url or "")
    ids = [m.group(1)] if m else []
    prods = jo.extract_products(html)
    offer = jo.single_offer(prods[0]) if len(prods) == 1 else None
    return {"identifiers": ids, "price_tax_included": offer["price"] if offer else None,
            "schema_availability": (offer or {}).get("availability") or None, "short_texts": [], "buttons": _buttons(html),
            "observed": {"model_number": ids[0]} if ids else {}}


def parse_nikon_direct(html: str, url: str = "") -> dict:
    jan = re.search(r'id="spec_goods"[^>]*>\s*([0-9]{8,14})\s*<', html or "")
    price = re.search(r"ニコンダイレクト販売価格</p>\s*([0-9,]+)円", html or "")
    msg = re.search(r'id="spec_stock_msg"[^>]*>(.*?)</dd>', html or "", re.S)
    stock_text = _text(msg.group(1)) if msg else ""
    return {"identifiers": [jan.group(1)] if jan else [],
            "price_tax_included": int(price.group(1).replace(",", "")) if price else None,
            "schema_availability": None, "short_texts": [stock_text] if stock_text else [],
            "buttons": [b for b in _buttons(html) if "かご" in b["text"] or "カート" in b["text"]],
            "observed": {"jan": jan.group(1)} if jan else {}}
