# -*- coding: utf-8 -*-
"""楽天ウェブサービス。製品情報（識別用: JAN・型番）と、商品検索（実販売価格）を別の経路として分ける。

- 製品検索の経路: 商品の識別だけ（名前・メーカー・JAN）。価格を持たない。
- 商品検索の経路: 実際に売られている価格。`item_condition` は API が示さないので **unknown**（新品に補完しない）。
  送料は不明（0 円にしない）。ポイントは現金の利益に加算しない。
接続先・必須パラメータ（applicationId・accessKey・Referer）は 2026 年に変わったとの二次情報があり、公式の API 仕様は未確認。
このためエンドポイントは呼び出し側が設定として渡す（ここでは固定しない）。認証情報は環境変数から読み、出力しない。
規約の保存・公開の条項が未確認のため、台帳が承認するまで実行しない。
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from src.market.sources.base import require_env

SOURCE_ID = "rakuten_ichiba"
OFFICIAL_URLS = {"item_search_doc": "https://webservice.rakuten.co.jp/documentation/ichiba-item-search", "rules": "https://webservice.rakuten.co.jp/guide/rule",
                 "top": "https://webservice.rakuten.co.jp/"}
ENV_APP_ID, ENV_ACCESS_KEY, ENV_REFERER = "RAKUTEN_APPLICATION_ID", "RAKUTEN_ACCESS_KEY", "RAKUTEN_REFERER"


def build_request(endpoint: str, keyword: str, *, hits: int = 30, extra: dict | None = None) -> tuple:
    """(url, headers)。認証情報は環境変数から。無ければ MissingCredential（値は出さない）。"""
    if not endpoint.startswith("https://") or not keyword.strip():
        raise ValueError("endpoint は https、keyword は必須")
    q = {"applicationId": require_env(ENV_APP_ID), "accessKey": require_env(ENV_ACCESS_KEY), "keyword": keyword, "hits": max(1, min(int(hits), 30)),
         "format": "json", **(extra or {})}
    return endpoint + "?" + urlencode(q), {"Referer": require_env(ENV_REFERER)}


def redact_url(url: str) -> str:
    """ログ・例外に出す URL から認証情報を消す。"""
    return re.sub(r"(applicationId|accessKey)=[^&]*", r"\1=REDACTED", url)


def _items(body: str) -> list:
    try:
        data = json.loads(body)
    except ValueError:
        return []
    items = data.get("Items") if isinstance(data, dict) else None
    out = []
    for it in items or []:
        out.append(it.get("Item") if isinstance(it, dict) and isinstance(it.get("Item"), dict) else it)
    return [i for i in out if isinstance(i, dict)]


def parse_products(body: str) -> list:
    """製品（識別だけ）。JAN は 8 または 13 桁の数字のときだけ採る。価格は持たない。"""
    out = []
    for i in _items(body):
        name = str(i.get("productName") or i.get("itemName") or "").strip()
        jan = str(i.get("jan") or i.get("janCode") or "")
        if not name:
            continue
        out.append({"name": name, "maker": str(i.get("makerName") or i.get("brandName") or ""), "jan": jan if re.fullmatch(r"\d{8}|\d{13}", jan) else "",
                    "model_number": str(i.get("productNo") or i.get("modelNumber") or ""), "source_id": SOURCE_ID, "kind": "product_identity"})
    return out


def parse_offers(body: str) -> list:
    """販売の提示（価格つき）。状態は unknown、送料は unknown（None）。価格が整数でなければ捨てる（0 円にしない）。"""
    out = []
    for i in _items(body):
        price = i.get("itemPrice")
        if isinstance(price, str) and price.isdigit():
            price = int(price)
        name = str(i.get("itemName") or "").strip()
        if not name or not isinstance(price, int) or isinstance(price, bool) or price <= 0:
            continue
        jan = str(i.get("jan") or i.get("janCode") or "")
        avail = i.get("availability")
        out.append({"name": name, "price": price, "url": str(i.get("itemUrl") or ""), "shop": str(i.get("shopName") or ""),
                    "jan": jan if re.fullmatch(r"\d{8}|\d{13}", jan) else "", "item_condition": "unknown", "shipping_yen": None,
                    "stock_state": "IN_STOCK" if avail == 1 else "OUT_OF_STOCK" if avail == 0 else "UNKNOWN", "points_counted": False,
                    "source_id": SOURCE_ID, "kind": "retail_offer"})
    return out
