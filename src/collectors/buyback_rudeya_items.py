# -*- coding: utf-8 -*-
"""買取ルデヤの iPhone 一覧（https://kaitori-rudeya.com/iphone）を、商品（型番）単位で読む。

読むもの: 「新品 / 機種名 容量 色 型番 未開封 SIMフリー / 買取価格 / 〇〇円」の行。型番（Apple の部品番号）・容量・色が行ごとにある。
守ること:
- 3つの時刻を別々に持つ: site_updated_at（ページに書かれた更新日時。一覧ページには無い → None）・fetched_at（当システムの取得日時）・
  price_guarantee（価格保証。ページ記載は「承認メール時点で価格保証、承認後は価格変更・キャンセル不可」で、期限の日時は書かれていない）
- サイトの更新日時が無いので、価格の有効期限は取得日時 + max_age_hours（既定 24 時間）とする。取得が週次しかできない場合、取得から 24 時間を
  超えた価格は現在の利益確定に使わない（is_current）
- 色ごとに価格が違う。同じ容量で複数の色があるときの実行可能価格は、最も低い色の価格（保守的）。型番ごとの行も残す
- 公開許可台帳（publication_guard）で fetch_allowed が承認されるまで、自動取得はしない（fetch_shop は台帳なしで fetched しない）。
  この module のパーサーは、渡された HTML を読むだけ（検証用データで動く）
- 販売・出品価格を買取価格に流用しない（このページは買取価格の表）
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Callable, Optional

SOURCE_ID = "src_kaitori_rudeya"
OPERATOR = "株式会社ノア商社"
URL = "https://kaitori-rudeya.com/iphone"
_NAME = re.compile(r"^(iPhone [A-Za-z0-9 ]+?|AirPods Pro 3|Nintendo Switch 2[^ ]*) ?(\d+(?:GB|TB))? ?(\S+)? ?([A-Z0-9]{5,}J/A)? ?(未開封)? ?(SIMフリー)?$")
_ROW = re.compile(r"^(iPhone (?:\d+e?(?: (?:Pro Max|Pro|Plus))?|Air|Duo)) (\d+(?:GB|TB)) (\S+) ([A-Z0-9]{4,8}J/A) (未開封) (SIMフリー)$")
_YEN = re.compile(r"^([\d,]+)円$")
GUARANTEE = "承認メール時点で価格保証。承認後は価格変更・キャンセル不可（期限の日時の記載なし）"


def _lines(html: str) -> list:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S)
    return [x.strip() for x in re.sub(r"<[^>]+>", "\n", t).split("\n") if x.strip()]


def parse_items(html: str) -> list:
    """[{"name","storage","color","model_number","condition","sim_free","price"}]。読めた行だけ（推測しない）。"""
    t, out = _lines(html), []
    for i in range(len(t) - 3):
        if t[i] != "新品" or t[i + 2] != "買取価格":
            continue
        m, y = _ROW.match(t[i + 1]), _YEN.match(t[i + 3])
        if not (m and y):
            continue
        price = int(y.group(1).replace(",", ""))
        if price <= 0:
            continue
        out.append({"name": m.group(1), "storage": m.group(2), "color": m.group(3), "model_number": m.group(4),
                    "condition": "new_unopened", "sim_free": True, "price": price})
    return out


def observations(items: list, fetched_at: datetime, *, site_updated_at: Optional[str] = None, max_age_hours: float = 24) -> list:
    """商品（型番）単位の観測。価格の有効期限は取得日時 + max_age_hours。site_updated_at が無ければ None のまま（取得日時で代用しない）。"""
    stamp = fetched_at.isoformat(timespec="seconds")
    valid_until = (fetched_at + timedelta(hours=max_age_hours)).isoformat(timespec="seconds")
    return [{"source_id": SOURCE_ID, "operator": OPERATOR, "url": URL, "name": it["name"], "storage": it["storage"], "color": it["color"],
             "model_number": it["model_number"], "condition": it["condition"], "sim_free": True, "region": "domestic",
             "price": it["price"], "price_type": "BUYBACK_CASH", "site_updated_at": site_updated_at, "fetched_at": stamp,
             "valid_until": valid_until, "price_guarantee": GUARANTEE} for it in items]


def is_current(obs: dict, now: datetime) -> bool:
    """現在の利益確定に使える価格か。取得から有効期限（valid_until）を超えたら使わない。"""
    try:
        return now <= datetime.fromisoformat(obs["valid_until"])
    except (KeyError, ValueError):
        return False


def executable_price_by_storage(obs_list: list, name: str, storage: str) -> Optional[int]:
    """同じ機種・容量で色が複数あるとき、最も低い色の価格（保守的）。"""
    ps = [o["price"] for o in obs_list if o["name"] == name and o["storage"] == storage]
    return min(ps) if ps else None


def fetch_shop(*, fetch: Optional[Callable] = None, now: datetime, ledger=None, max_age_hours: float = 24) -> dict:
    """台帳で fetch_allowed が承認された場合だけ取得する。承認がなければ取得しない（自動実行を有効化しない）。"""
    from src.market import publication_guard as pg
    if not pg.can_fetch(ledger, "src_kaitori_rudeya", now):
        return {"ok": False, "error": "fetch_not_permitted", "observations": []}
    body, why = (fetch or (lambda u: (None, "no_fetch")))(URL)
    if not body:
        return {"ok": False, "error": why or "fetch_failed", "observations": []}
    items = parse_items(body)
    if not items:
        return {"ok": False, "error": "no_rows_parsed", "observations": []}
    return {"ok": True, "error": None, "observations": observations(items, now, max_age_hours=max_age_hours)}


# ---- 独立した2社目の判定 -----------------------------------------------------------------------------------------
OPERATORS = {"kaitori_shouten": "株式会社エルシーエス", "src_kaitori_rudeya": OPERATOR, "kaitori_itchome": None}


def independent_sources(rows: list) -> dict:
    """{"count": 独立した買取先の数, "reasons": {source: 理由}}。次の全てを満たした行だけ数える:
    運営会社が判明している／商品ページ（商品単位のURL）である／型番または商品名の根拠がある／価格が正。
    運営会社が不明（買取一丁目など）・一覧URLだけ・同じ運営会社は数えない。"""
    seen, reasons = {}, {}
    for r in rows:
        sid = str(r.get("source_id") or "")
        op = r.get("operator") or OPERATORS.get(sid)
        if not op:
            reasons[sid] = "operator_unknown"
        elif not (r.get("model_number") or r.get("name")):
            reasons[sid] = "product_not_identified"
        elif not r.get("url"):
            reasons[sid] = "no_evidence_url"
        elif not (isinstance(r.get("price"), int) and r["price"] > 0):
            reasons[sid] = "no_price"
        elif op in seen:
            reasons[sid] = f"same_operator_as:{seen[op]}"
        else:
            seen[op] = sid
    return {"count": len(seen), "reasons": reasons}
