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


PRICE_FIELDS = ("price", "price_tax_included", "price_observed_at", "url", "source_url", "shipping_jpy", "shipping_basis",
                "stock_checked_at", "last_checked_at", "observed_at")


def public_row(row: dict, ledger, source_id: str, now: datetime | None = None) -> dict | None:
    """公開リポジトリに入れてよい形の行。個別価格の公開が許可されていなければ価格・URL・時刻を落とす。
    保存の許可すら無い取得元は None（公開側に何も出さない）。"""
    if not can_store(ledger, source_id, now):
        return None
    if can_publish_price(ledger, source_id, now):
        return dict(row)
    keep_url = ("url", "source_url")        # 根拠URL（参照リンク）は載せてよいが、価格・時刻・送料は載せない
    return {k: v for k, v in row.items() if k not in PRICE_FIELDS or k in keep_url}
