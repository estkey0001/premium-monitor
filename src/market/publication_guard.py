# -*- coding: utf-8 -*-
"""取得したデータの公開範囲の判定（取得・内部利用・保存・個別価格の公開・集計の公開・根拠URLの掲載は独立して判定する）。

公開許可台帳（data/publication_ledger.json。形は PR #13 の publication_ledger/1）に載り、承認済み・期限内の取得元だけが、
許可された範囲で扱える。台帳が無い・不正・取得元が未登録・未承認・期限切れは、すべて「非公開」（既定は拒否）。
承認（approval_status=approved）は人が根拠URLの規約を確認して行う。AI の調査では approved にしない。

データの区分（上ほど強い許可。上位の許可は下位の許可を含まない＝それぞれ独立に確認する）:
  PRIVATE_RAW        非公開の原本（生HTML・Cookie等）。どの取得元でも公開リポジトリに入れない。.private/ にだけ置く
  INTERNAL           内部利用だけできる（計算に使う）。保存・公開はしない
  STORABLE           （予約。保存だけできる区分は EVIDENCE_URL_ONLY に含める）
  EVIDENCE_URL_ONLY  根拠URLの掲載だけできる（価格は出さない）
  AGGREGATE_ONLY     集計値だけ公開できる（台帳の aggregate_kinds の種類だけ）
  PRICE_PUBLIC       個別の価格を公開できる
公開用の出力（public_row）は、PRICE_PUBLIC の取得元だけ価格・URLを出す。それ以外は価格・URL・時刻を落とす。
PR #13（scripts/local_collector_handoff.py）の台帳の検証と許可の判定を使う。#13 が前提（依存）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
LEDGER_PATH = ROOT / "data" / "publication_ledger.json"

PRIVATE_RAW, INTERNAL, STORABLE, EVIDENCE_URL_ONLY, AGGREGATE_ONLY, PRICE_PUBLIC = (
    "private_raw", "internal", "storable", "evidence_url_only", "aggregate_only", "price_public")


def _handoff():
    sd = str(ROOT / "scripts")
    if sd not in sys.path:
        sys.path.insert(0, sd)
    import local_collector_handoff as h
    return h


def load_ledger(path: Path = LEDGER_PATH):
    """台帳を読む。無い・壊れている場合は None（= すべて非公開）。"""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if not _handoff().validate_ledger(d) else None


def permissions(ledger, source_id: str, now: datetime | None = None) -> dict:
    """取得元の許可を独立に返す。{flag: bool}。台帳なし・未登録などは全部 False。"""
    h = _handoff()
    if ledger is None:
        return {f: False for f in h.LEDGER_FLAGS}
    return {f: h.permission(ledger, source_id, f, now)[0] for f in h.LEDGER_FLAGS}


def classify_source(ledger, source_id: str, now: datetime | None = None) -> str:
    """その取得元のデータが公開できる最大の区分。許可は上位が下位を含むとは限らないので、明示された順に見る。"""
    p = permissions(ledger, source_id, now)
    if not (p["fetch_allowed"] and p["internal_use_allowed"]):
        return PRIVATE_RAW
    if p["price_republish_allowed"] and p["storage_allowed"]:
        return PRICE_PUBLIC
    if p["aggregate_publish_allowed"] and p["storage_allowed"]:
        return AGGREGATE_ONLY
    if p["storage_allowed"]:
        return EVIDENCE_URL_ONLY      # 保存はできるが価格の公開は許可されていない。根拠URL（参照リンク）の掲載だけ
    return INTERNAL


def can_fetch(ledger, source_id: str, now: datetime | None = None) -> bool:
    p = permissions(ledger, source_id, now)
    return p["fetch_allowed"] and p["internal_use_allowed"]


def can_store(ledger, source_id: str, now: datetime | None = None) -> bool:
    p = permissions(ledger, source_id, now)
    return p["fetch_allowed"] and p["internal_use_allowed"] and p["storage_allowed"]


def can_publish_price(ledger, source_id: str, now: datetime | None = None) -> bool:
    return can_store(ledger, source_id, now) and permissions(ledger, source_id, now)["price_republish_allowed"]


def can_use_internally(ledger, source_id: str, now: datetime | None = None) -> bool:
    """内部の計算（利益判定）に使ってよいか。取得と内部利用の両方の許可が有効なときだけ。保存や公開の許可とは別。"""
    p = permissions(ledger, source_id, now)
    return p["fetch_allowed"] and p["internal_use_allowed"]


def sources_for_url(ledger, url: str) -> list:
    """URL のドメインが公式ドメインに含まれる台帳の取得元の一覧（source_id）。台帳なし・一致なしは空。"""
    if ledger is None:
        return []
    h = _handoff()
    return [e["source_id"] for e in ledger.get("sources") or [] if h._domain_ok(url, e.get("official_domains") or [])]


def url_matches_source(ledger, source_id: str, url: str) -> bool:
    """URL が、その取得元の台帳の公式ドメインに属するか（取得元の名前と URL の食い違いを許さない）。"""
    return source_id in sources_for_url(ledger, url)


def _flag(ledger, source_id: str, flag: str, now=None) -> bool:
    return _handoff().permission(ledger, source_id, flag, now)[0] if ledger is not None else False


def can_publish_stock(ledger, source_id: str, now: datetime | None = None) -> bool:
    """在庫の状態・商品情報（価格以外）を公開してよいか。保存の許可に加え、台帳の stock_publish_allowed が必要（既定 false）。"""
    return can_store(ledger, source_id, now) and _flag(ledger, source_id, "stock_publish_allowed", now)


def url_publishable(ledger, source_id: str, url: str, now: datetime | None = None) -> bool:
    """URL を公開してよいか。保存の許可・台帳の evidence_url_publish_allowed（既定 false）・URL が台帳の公式ドメイン、の全部が要る。
    台帳に根拠URL（evidence_urls）があるだけでは、URL の公開許可とみなさない。"""
    if not url or not can_store(ledger, source_id, now) or not url_matches_source(ledger, source_id, url):
        return False
    return _flag(ledger, source_id, "evidence_url_publish_allowed", now)


# 公開側に出してよい項目は、ここに列挙したものだけ（除外方式にしない。列挙にない項目は元の行にあっても出さない）。
# 在庫・商品情報の公開（stock_publish_allowed）か個別価格の公開（price_republish_allowed）の、どちらかが許可された取得元だけ行が出る。
# 内部保存だけ・集計だけ・未登録・未承認・期限切れは、行そのものを出さない（集計は別の経路で、許可された集計だけを出す）。
# 公開してよい項目は「許可の種類ごと」に分ける（ある許可が別の種類の項目を開けない）。
# 商品識別情報（価格・在庫のどちらかの公開許可があるときだけ）
PUBLIC_IDENT_FIELDS = ("key", "product_id", "product_name", "category", "store_id", "store", "source_type", "event_type",
                       "variant", "identity_status", "model_number", "jan") + tuple(
    f"{p}_{k}" for p in ("expected", "observed") for k in ("model_number", "jan", "capacity", "color"))
# 価格情報（個別価格の公開許可 price_republish_allowed）
PUBLIC_PRICE_FIELDS = ("price", "price_tax_included", "price_tax_basis", "price_observed_at",
                       "attempted_at", "attempt_ok", "shipping_jpy", "shipping_basis")
# 在庫・購入条件・商品状態（在庫・商品情報の公開許可 stock_publish_allowed）
PUBLIC_STOCK_FIELDS = ("state", "stock_state", "stock_checked_at", "observed_at", "last_checked_at", "stock_evidence",
                       "condition", "purchase_limit", "membership_required")
PUBLIC_BASE_FIELDS = PUBLIC_IDENT_FIELDS  # 後方互換（識別情報だけ）
PUBLIC_URL_FIELDS = ("url", "source_url")
# 後方互換（価格・時刻の項目の一覧）
PRICE_FIELDS = PUBLIC_PRICE_FIELDS + ("stock_checked_at",)


def public_row(row: dict, ledger, source_id: str, now: datetime | None = None) -> dict | None:
    """公開リポジトリに入れてよい形の行（公開してよい項目を明示的に選ぶ）。
    保存の許可が無い、または在庫・商品情報も個別価格も公開が許可されていない取得元は None（何も出さない）。
    価格・時刻・送料は個別価格の公開が許可された取得元だけ。URL は URL の公開許可があるときだけ。"""
    if not can_store(ledger, source_id, now):
        return None
    price_ok = can_publish_price(ledger, source_id, now)
    if not (price_ok or can_publish_stock(ledger, source_id, now)):
        return None
    stock_ok = can_publish_stock(ledger, source_id, now)
    allowed = (list(PUBLIC_IDENT_FIELDS) + (list(PUBLIC_PRICE_FIELDS) if price_ok else [])
               + (list(PUBLIC_STOCK_FIELDS) if stock_ok else []))
    out = {k: row[k] for k in allowed if k in row}
    for k in PUBLIC_URL_FIELDS:
        if k in row and url_publishable(ledger, source_id, row[k], now):
            out[k] = row[k]
    return out
