#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Market API fetchers — eBay / 楽天 / Yahoo!ショッピング の公式APIから item を取得。

各 fetcher は list[item] を返す（未設定/無効/失敗時は None）。取得できない項目は
「取得できるふり」をせず null にする。通貨/ポイント/送料は分離保持し元値を上書きしない。
利益ロジックは変更しない（収集・正規化のみ）。
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from typing import Optional

from src.collectors.api.api_runtime import (
    is_configured, retry_with_backoff, HealthTracker, CircuitBreaker,
)

_UA = "PremiumMonitor/1.0 (+market-api)"
_TIMEOUT = 15

# 楽天: 旧 app.rakuten.co.jp は 2026-05-14 に完全停止。現行は openapi.rakuten.co.jp（applicationId + accessKey が必須）。
# 一次資料（公式ページ）で確認できた版は 20260401（2027-01-18 廃止予定）。20260701 は公式ページを取得できず（503）、二次情報のみのため使わない
RAKUTEN_ENDPOINT = "https://openapi.rakuten.co.jp/ichibams/api/IchibaItem/Search/20260401"
YAHOO_SHOPPING_ENDPOINT = "https://shopping.yahooapis.jp/ShoppingWebService/V3/itemSearch"

# 在庫の状態（在庫なし・在庫不明・APIエラーを混ぜない。APIエラーは fetcher が None を返し、health.errors に種類が残る）
STOCK_IN, STOCK_OUT, STOCK_UNKNOWN = "in_stock", "out_of_stock", "unknown"
# 送料の状態（不明を 0 円にしない）
SHIP_FREE, SHIP_CONDITIONAL, SHIP_SEPARATE, SHIP_UNKNOWN = "free", "conditional_free", "separate", "unknown"
# Yahoo shipping.code（公式: 1=設定無し / 2=送料無料 / 3=条件付き送料無料）。送料の金額ではなく送料条件のコード
YAHOO_SHIPPING_CODES = {1: SHIP_UNKNOWN, 2: SHIP_FREE, 3: SHIP_CONDITIONAL}


def _http(url: str, headers: Optional[dict] = None) -> dict:
    """HTTP GET → {status, data(json), retry_after, exc}。retry_with_backoff 用の形。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA, **(headers or {})})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            body = resp.read().decode("utf-8")
            return {"status": resp.getcode(), "data": json.loads(body), "retry_after": None, "exc": None}
    except urllib.error.HTTPError as e:  # type: ignore
        # 秒数・HTTP-date のどちらも retry_with_backoff（api_runtime.parse_retry_after）が読む
        ra = e.headers.get("Retry-After") if e.headers else None
        # 例外の文字列に URL（認証情報つきのクエリ）が入りうるため、伏せた新しい例外に包んで返す
        return {"status": e.code, "data": None, "retry_after": ra, "exc": RuntimeError(redact_secrets(str(e)))}
    except Exception as e:  # noqa: BLE001
        return {"status": None, "data": None, "retry_after": None, "exc": RuntimeError(redact_secrets(str(e)))}


# ── FX（為替）: 元通貨価格を上書きせず JPY 換算を別保持（Task6）──
def load_fx_rate(currency: str) -> dict:
    """fx_rates.yaml から為替を取得。source/observed_at を保持。取得不能は stale/None。"""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent.parent.parent
    try:
        import yaml
        y = yaml.safe_load((root / "config" / "fx_rates.yaml").read_text(encoding="utf-8")) or {}
        rates = y.get("rates", y) or {}
        rate = rates.get(currency) or rates.get(currency.upper())
        return {"rate": rate, "source": y.get("source", "fx_rates.yaml"),
                "observed_at": y.get("observed_at"), "currency": currency}
    except Exception:
        return {"rate": None, "source": None, "observed_at": None, "currency": currency}


# ─────────────────────────────────────────────────────────────
# eBay（出品の検索）: Finding API は 2025-02-05 に廃止された（Phase 13 で呼ぶコードを削除）
# ─────────────────────────────────────────────────────────────
def ebay_fetch_items(keyword: str, *, health: HealthTracker = None,
                     breaker: CircuitBreaker = None, sleep_fn=None) -> Optional[list]:
    """eBay の出品の候補（今は取得しない。常に None）。

    以前は Finding API（findItemsByKeywords）を呼んでいたが、2025-02-05 に廃止された。EBAY_CLIENT_ID
    （成約の Marketplace Insights API の資格情報）を登録しても、廃止された API へ client id を送らない。
    成約は src/collectors/api/ebay_insights.py（scripts/collect_ebay_sold.py）だけで取る。
    """
    return None


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


# ─────────────────────────────────────────────────────────────
# 取引可能な確定価格に昇格できるか（送料の判定と、費用・条件の充足判定を分ける）
# ─────────────────────────────────────────────────────────────
_SECRET_ENV = ("RAKUTEN_APP_ID", "RAKUTEN_ACCESS_KEY", "RAKUTEN_AFFILIATE_ID", "YAHOO_SHOPPING_APP_ID")
_SECRET_QUERY = re.compile(r"(?i)(accesskey|applicationid|appid|affiliateid)=[^&\s\"']+")


def redact_secrets(text) -> str:
    """文字列から認証情報を伏せる（URL のクエリ・環境変数に入っている値そのもの）。ログ・例外・出力に出す前に通す。"""
    out = _SECRET_QUERY.sub(lambda m: m.group(1) + "=***", str(text))
    for name in _SECRET_ENV:
        v = os.environ.get(name)
        if v and len(v) >= 4:
            out = out.replace(v, "***")
    return out


def trade_readiness(item: dict) -> dict:
    """API の出品1件が「取引可能な確定価格」に足りているか。足りない理由を blockers に全部残す。

    - shipping_known: 送料の金額が分かっている（送料無料と確認できた＝0 円のときだけ。条件付き・送料別・設定無しは不明）
    - profit_cost_complete: 利益計算に必要な、この出品の費用側の入力がそろった
      （送料の金額が分かり、価格が税込と確認できている）。買取先への発送費などの共通費用はここでは見ない
    - trade_confirmed: 上に加えて、在庫あり・新品と確認・販売条件が確認済み（予約・取り寄せ・数量制限などでない）
    在庫不明・税区分不明・新品中古不明・送料不明・販売条件不明のどれかがあれば確定価格にしない（参考価格のまま）。
    販売条件は API の項目から読めないため、sales_terms_known が True の出品（将来の仕様確認後）だけが通る。
    """
    blockers = []
    shipping_known = item.get("shipping_status") == SHIP_FREE and item.get("shipping") == 0
    if not shipping_known:
        blockers.append("shipping_unknown")
    if item.get("price_tax_included") is not True:
        blockers.append("tax_unknown" if item.get("price_tax_included") is None else "price_tax_excluded")
    cost_complete = not blockers
    if item.get("availability") != STOCK_IN:
        blockers.append("stock_unknown" if item.get("availability") in (None, STOCK_UNKNOWN) else "out_of_stock")
    if not (item.get("condition_known") is True and item.get("condition") == "new"):
        blockers.append("condition_unknown" if not item.get("condition_known") else "not_new")
    if item.get("sales_terms_known") is not True:
        blockers.append("sales_terms_unverified")
    return {"shipping_known": shipping_known, "profit_cost_complete": cost_complete,
            "trade_confirmed": not blockers, "trade_blockers": blockers}


# ─────────────────────────────────────────────────────────────
# 楽天市場 API（IchibaItem/Search。公式仕様に合わせる）
# ─────────────────────────────────────────────────────────────
def _stock01(v) -> str:
    """楽天 availability（0=在庫なし, 1=あり）。欠けていれば不明（在庫なしにしない）。"""
    return {0: STOCK_OUT, 1: STOCK_IN}.get(v if isinstance(v, int) and not isinstance(v, bool) else None, STOCK_UNKNOWN)


def parse_rakuten_item(d: dict) -> dict:
    """楽天の 1 商品（formatVersion=2 のフラット形式）を内部形式にする。

    - postageFlag: 0=送料込み → 0 円。1=送料別 → 金額は分からないので None（0 円にしない）。欠けていれば不明
    - pointRate は倍率（例 5=5倍）でポイント数ではない。現金の利益には足さない（points は None のまま、倍率は別に残す）
    - 新品/中古を絞るパラメータは無い。condition は不明として返し、呼び出し側が商品名などで判定する
    """
    pf = d.get("postageFlag")
    ship_status = {0: SHIP_FREE, 1: SHIP_SEPARATE}.get(pf if isinstance(pf, int) and not isinstance(pf, bool) else None, SHIP_UNKNOWN)
    return {
        "title": d.get("itemName"),
        "listed_price": d.get("itemPrice"),
        "price_tax_included": {0: True, 1: False}.get(d.get("taxFlag")),
        "currency": "JPY",
        "shipping": 0 if ship_status == SHIP_FREE else None,
        "shipping_status": ship_status,
        "points": None,
        "point_rate": d.get("pointRate"),
        "coupon": None,
        "shop": d.get("shopName"),
        "availability": _stock01(d.get("availability")),
        "condition": "",
        "condition_known": False,
        "jan": d.get("janCode") or None,
        "url": d.get("itemUrl"),
    }


def rakuten_fetch_items(keyword: str, *, health: HealthTracker = None,
                        breaker: CircuitBreaker = None, sleep_fn=None) -> Optional[list]:
    """楽天市場の商品検索。applicationId と accessKey の両方が無ければ None（取得しない）。

    返る価格は販売中の出品価格で、買取価格・成約価格ではない。availability=1（販売可能のみ）が既定なので、
    在庫なしは返らない（在庫なしと「出品なし」を区別したいときは availability=0 を指定する）。
    Referer は公式の一次資料で要件を確認できていない。アプリ登録の許可ドメインを RAKUTEN_REFERER に設定したときだけ付ける。
    """
    app_id = os.environ.get("RAKUTEN_APP_ID")
    access_key = os.environ.get("RAKUTEN_ACCESS_KEY")
    if not app_id or not access_key or not keyword:
        return None
    params = {"applicationId": app_id, "accessKey": access_key, "keyword": keyword, "hits": 30,
              "sort": "+itemPrice", "format": "json", "formatVersion": 2}
    if os.environ.get("RAKUTEN_AFFILIATE_ID"):
        params["affiliateId"] = os.environ["RAKUTEN_AFFILIATE_ID"]
    headers = {"Referer": os.environ["RAKUTEN_REFERER"]} if os.environ.get("RAKUTEN_REFERER") else None
    url = RAKUTEN_ENDPOINT + "?" + urllib.parse.urlencode(params)
    kw = {} if sleep_fn is None else {"sleep_fn": sleep_fn}
    res = retry_with_backoff(lambda: _http(url, headers), health=health, breaker=breaker, **kw)
    if not res["ok"] or not isinstance(res["data"], dict):
        return None
    items = [parse_rakuten_item(it if isinstance(it, dict) else {}) for it in (res["data"].get("Items") or [])]
    if health:
        health.items_received += len(items)
    return items


# ─────────────────────────────────────────────────────────────
# Yahoo!ショッピング API（商品検索 v3。公式仕様に合わせる）
# ─────────────────────────────────────────────────────────────
def _int_or_none(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def parse_yahoo_item(d: dict) -> dict:
    """Yahoo v3 の 1 商品（hits[]）を内部形式にする。

    - 在庫は inStock（boolean）。`availability` というフィールドは無い。欠けていれば在庫不明（在庫なしにしない）
    - shipping.code は送料条件のコード（1=設定無し / 2=送料無料 / 3=条件付き送料無料）。送料の金額ではない。
      送料無料のときだけ送料 0 円。設定無し・条件付きは金額が分からないので None
    - ポイントは現金ではない。point.amount・bonusAmount 等は 2022-04 / 2025-02 以降 0 固定で、現行値は lyLimited*。
      points_detail に分けて残し、現金の利益には足さない（points は参考値）
    - price は priceLabel.taxable が false のとき税抜。price_tax_included で区別する
    """
    ship = d.get("shipping") if isinstance(d.get("shipping"), dict) else {}
    code = _int_or_none(ship.get("code"))
    ship_status = YAHOO_SHIPPING_CODES.get(code, SHIP_UNKNOWN)
    pt = d.get("point") if isinstance(d.get("point"), dict) else {}
    detail = {k: pt.get(k) for k in ("amount", "bonusAmount", "premiumAmount", "premiumBonusAmount",
                                     "lyLimitedBonusAmount", "lyLimitedPremiumBonusAmount") if pt.get(k) is not None}
    # 現行の期間限定ポイント（lyLimited*）。旧項目は 0 固定なので、正の値があるときだけ参考値にする
    ref_points = sum(v for k, v in detail.items() if isinstance(v, (int, float)) and v > 0) or None
    in_stock = d.get("inStock")
    label = d.get("priceLabel") if isinstance(d.get("priceLabel"), dict) else {}
    cond = str(d.get("condition") or "")
    return {
        "title": d.get("name"),
        "listed_price": d.get("price"),
        "price_tax_included": label.get("taxable") if isinstance(label.get("taxable"), bool) else None,
        "currency": "JPY",
        "shipping": 0 if ship_status == SHIP_FREE else None,
        "shipping_status": ship_status,
        "shipping_code": code,
        "points": ref_points,
        "points_detail": detail,
        "coupon": None,
        "shop": (d.get("seller") or {}).get("name") if isinstance(d.get("seller"), dict) else None,
        "availability": (STOCK_IN if in_stock else STOCK_OUT) if isinstance(in_stock, bool) else STOCK_UNKNOWN,
        "condition": cond,
        "condition_known": cond in ("new", "used"),
        "jan": d.get("janCode") or None,
        "brand": (d.get("brand") or {}).get("name") if isinstance(d.get("brand"), dict) else None,
        "url": d.get("url"),
    }


def yahoo_fetch_items(keyword: str, *, jan: str = "", health: HealthTracker = None,
                      breaker: CircuitBreaker = None, sleep_fn=None) -> Optional[list]:
    """Yahoo!ショッピングの商品検索（V3 itemSearch）。jan を渡すと JAN コード（jan_code）で検索する。

    新品の仕入れ価格を見るので condition=new を指定する。返る価格は「販売中の出品価格」で、買取価格・成約価格ではない。
    APP ID（YAHOO_SHOPPING_APP_ID）が未設定・失敗（401・403・429 など）のときは None（在庫なし・価格0円にしない）。
    出品が 0 件のときは空のリスト（失敗ではない）。
    """
    app_id = os.environ.get("YAHOO_SHOPPING_APP_ID")
    jan = "".join(ch for ch in str(jan or "") if ch.isdigit())
    if not app_id or not (keyword or jan):
        return None
    params = {"appid": app_id, "results": 30, "sort": "+price", "condition": "new"}
    if jan:
        params["jan_code"] = jan
    else:
        params["query"] = keyword
    url = YAHOO_SHOPPING_ENDPOINT + "?" + urllib.parse.urlencode(params)
    kw = {} if sleep_fn is None else {"sleep_fn": sleep_fn}
    res = retry_with_backoff(lambda: _http(url), health=health, breaker=breaker, **kw)
    if not res["ok"] or not isinstance(res["data"], dict):
        return None
    items = [parse_yahoo_item(h if isinstance(h, dict) else {}) for h in (res["data"].get("hits") or [])]
    if health:
        health.items_received += len(items)
    return items


FETCHERS = {"ebay": ebay_fetch_items, "rakuten": rakuten_fetch_items, "yahoo": yahoo_fetch_items}
