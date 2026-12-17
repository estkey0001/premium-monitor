# -*- coding: utf-8 -*-
"""公式直販ページ（Canon オンラインショップ・ニコンダイレクト）の HTML から、商品の識別・税込価格・在庫の根拠を読む。

2026-12-16 に通常のブラウザ表示で構造を確認した（保存済みの抜粋は tests/fixtures/retail/）:
- Canon: 同じボタンが2つ。実際の submit（`display:none` の p 内）と、disabled の灰色のボタン（選択必須項目〔長期保証〕を
  選ぶまで押せない）。どちらも在庫の根拠ではない。構造化データの Offer に availability は無い → 在庫は unknown
- ニコン: 在庫欄（`#spec_stock_msg`）は表示後も空。空は在庫の根拠ではない → unknown

設定値（URL・カタログの型番・JAN）は観測ではない。ここは「ページに書かれていた識別子」（observed）だけを返す。
- Canon: ページの hidden input name="goods" の値（商品コード）。URL から取った値は使わない
- ニコン: JAN は #spec_goods
価格は、ページに書かれた税込の根拠（価格の表示の「(税込)」・構造化データ・価格の食い違いなし）がそろったものだけ price_tax_included に入れる。
そろわなければ None とし、理由を problems に残す（参考扱い。採用しない）。
判定は availability_classifier.classify_detail に渡す。
"""
from __future__ import annotations

import re

from src.market import jsonld_offers as jo


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()


def _buttons(html: str) -> list:
    """<button> を {"text","disabled","hidden"} で返す。hidden は直前の p の style=display:none。"""
    out = []
    for m in re.finditer(r"(<p[^>]*>)?\s*<button([^>]*)>(.*?)</button>", html or "", re.S | re.I):
        wrap, attrs, inner = m.group(1) or "", m.group(2), _text(m.group(3))
        out.append({"text": inner, "disabled": bool(re.search(r"\bdisabled\b", attrs, re.I)),
                    "hidden": bool(re.search(r"display\s*:\s*none", wrap, re.I) or re.search(r"display\s*:\s*none", attrs, re.I))})
    return out


def _yen(s: str):
    return int(s.replace(",", "")) if s else None


def parse_canon_store(html: str, url: str = "") -> dict:
    """Canon オンラインショップの商品ページ。"""
    problems = []
    goods = re.findall(r'<input[^>]*name="goods"[^>]*value="([0-9A-Za-z]+)"', html or "")
    observed_model = goods[0] if len(set(goods)) == 1 else None
    if not goods:
        problems.append("observed_model_missing")
    elif len(set(goods)) > 1:
        problems.append("multiple_goods_codes")
    prods = jo.extract_products(html)
    ld_price = None
    if len(prods) != 1:
        problems.append("product_count_not_one" if prods else "no_product_jsonld")
    else:
        offer = jo.single_offer(prods[0])
        if offer is None:
            problems.append("no_target_offer")
        else:
            ld_price = offer["price"]
            # Offer の URL が、ページが観測した商品コードの商品ページか（別商品の Offer を取り違えない）
            if observed_model and offer["url"] and f"/g{observed_model}" not in offer["url"]:
                problems.append("offer_url_other_product")
                ld_price = None
    shown = re.findall(r"<dd><b>([\d,]+)</b><span>円\(税込\)</span></dd>", html or "") or \
            re.findall(r"通常価格</dt>\s*<dd>\s*([\d,]+)円\(税込\)", html or "")
    shown_price = _yen(shown[0]) if shown and len(set(shown)) == 1 else None
    price, basis = None, "none"
    if ld_price and shown_price and ld_price == shown_price:
        price, basis = ld_price, "explicit_tax_included_text"
    elif ld_price and shown_price:
        problems.append("price_conflict_jsonld_vs_visible")
    elif ld_price and not shown_price:
        problems.append("tax_basis_missing")
    elif shown_price and not ld_price:
        problems.append("jsonld_price_missing")
    return {"observed": {"model_number": observed_model}, "price_tax_included": price, "price_tax_basis": basis,
            "problems": problems, "schema_availability": None, "short_texts": [], "buttons": _buttons(html)}


def parse_nikon_direct(html: str, url: str = "") -> dict:
    problems = []
    jan = re.findall(r'id="spec_goods"[^>]*>\s*([0-9]{8,14})\s*<', html or "")
    prices = re.findall(r"ニコンダイレクト販売価格</p>\s*([\d,]+)円", html or "")
    net = re.findall(r'class="block-goods-price--net-price net-price">\s*([\d,]+)円', html or "")
    msg = re.search(r'id="spec_stock_msg"[^>]*>(.*?)</dd>', html or "", re.S)
    stock_text = _text(msg.group(1)) if msg else ""
    price, basis = None, "none"
    if len(set(prices)) != 1:
        problems.append("price_not_found" if not prices else "multiple_prices")
    else:
        p = _yen(prices[0])
        n = _yen(net[0]) if net else None
        if n and round(n * 1.10) == p:
            price, basis = p, "net_price_ratio_1.10"          # 税抜（net-price）の1.10倍と一致。「税込」の文字は無い
        else:
            problems.append("tax_basis_missing")
    return {"observed": {"jan": jan[0] if len(set(jan)) == 1 else None}, "price_tax_included": price, "price_tax_basis": basis,
            "problems": problems, "schema_availability": None, "short_texts": [stock_text] if stock_text else [],
            "buttons": [b for b in _buttons(html) if "かご" in b["text"] or "カート" in b["text"]]}
