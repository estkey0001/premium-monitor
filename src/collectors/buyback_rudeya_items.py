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
URL = "https://kaitori-rudeya.com/iphone"            # 一覧ページ（商品単位の根拠にはならない）
_ROW = re.compile(r"^(iPhone (?:\d+e?(?: (?:Pro Max|Pro|Plus))?|Air|Duo)) (\d+(?:GB|TB)) (\S+) ([A-Z0-9]{4,8}J/A) (未開封) (SIMフリー)$")
_YEN = re.compile(r"^([\d,]+)円$")
_ANCHOR = re.compile(r'<a class="product-item" href="([^"]+)">.*?<span class="product-name">([^<]+)</span>.*?<span class="product-price">([^<]+)</span>', re.S)
GUARANTEE = "承認メール時点で価格保証。承認後は価格変更・キャンセル不可（期限の日時の記載なし）"

# 信頼できる店舗マスター: 取得元 → 運営会社と、商品単位のURLの形。入力データが運営会社名を自由に指定しても、ここと照合する。
# 同じ運営会社の複数ブランドは 1 社。運営会社が不明な取得元（買取一丁目など）は載せない（= 数えない）
STORE_MASTER = {
    "src_kaitori_rudeya": {"operator": OPERATOR, "domain": "kaitori-rudeya.com", "item_url": re.compile(r"^https://kaitori-rudeya\.com/product/item/\d+$"),
                         # 一覧の行を根拠にしてよい公式の一覧ページ（HTTPS・ドメイン・パスの完全一致。クエリ・フラグメントは認めない）と、
                         # その一覧が扱う商品の名前の形（別カテゴリの一覧・無関係なページの行を、iPhone の根拠にしない）
                         "list_pages": {"https://kaitori-rudeya.com/iphone": re.compile(r"^iPhone ")}},
    "kaitori_shouten": {"operator": "株式会社エルシーエス", "domain": "www.kaitorishouten-co.jp", "item_url": re.compile(r"^https://www\.kaitorishouten-co\.jp/products/detail/\d+$"),
                       "list_pages": {}},       # 一覧の許可パスは未定義＝一覧の行は根拠にしない（商品詳細URLだけ）
}
MAX_AGE_HOURS = 24


def _lines(html: str) -> list:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S)
    return [x.strip() for x in re.sub(r"<[^>]+>", "\n", t).split("\n") if x.strip()]


def _item(name: str, price_text: str, item_url: Optional[str]) -> Optional[dict]:
    m, y = _ROW.match(name.strip()), _YEN.match(price_text.strip())
    if not (m and y):
        return None
    price = int(y.group(1).replace(",", ""))
    if price <= 0:
        return None
    return {"name": m.group(1), "storage": m.group(2), "color": m.group(3), "model_number": m.group(4), "condition": "new_unopened",
            "sim_free": True, "region": "domestic", "price": price, "item_url": item_url,
            "url_kind": "item" if item_url else "list_row"}


def parse_items(html: str) -> list:
    """商品の行。商品詳細URL（/product/item/N）が行の <a> にあればそれを保持し（url_kind=item）、無い行は一覧内の行（list_row）。
    読めない行（形式が違う・価格が数字でない・中古）は推測せず読まない。"""
    out, seen = [], set()
    for href, name, price in _ANCHOR.findall(html):
        it = _item(name, price, href if STORE_MASTER[SOURCE_ID]["item_url"].match(href) else None)
        if it:
            out.append(it)
            seen.add((it["model_number"], it["price"]))
    t = _lines(html)
    for i in range(len(t) - 3):                          # <a> の構造が変わっても読めた行は、一覧内の行として残す（参考価格）
        if t[i] == "新品" and t[i + 2] == "買取価格":
            it = _item(t[i + 1], t[i + 3], None)
            if it and (it["model_number"], it["price"]) not in seen:
                out.append(it)
    return out


def observations(items: list, fetched_at: datetime, *, site_updated_at: Optional[str] = None, max_age_hours: float = MAX_AGE_HOURS,
                 guarantee_until: Optional[str] = None) -> list:
    """商品単位の観測。site_updated_at が無ければ None のまま（取得日時で補完しない）。guarantee_until は店が示した期限（無ければ None）。
    根拠の強さ: item_url を持つ → evidence=item。無い行は、一覧内で型番が一意で、機種・容量・色・型番が揃うときだけ list_row_unique、
    それ以外は reference（参考価格。独立した買取先・実行可能価格に使わない）。"""
    stamp = fetched_at.isoformat(timespec="seconds")
    valid_until = (fetched_at + timedelta(hours=max_age_hours)).isoformat(timespec="seconds")
    counts: dict = {}
    for it in items:
        counts[it["model_number"]] = counts.get(it["model_number"], 0) + 1
    out = []
    for it in items:
        if it.get("item_url"):
            ev = "item"
        elif counts[it["model_number"]] == 1 and all(it.get(k) for k in ("name", "storage", "color", "model_number")):
            ev = "list_row_unique"
        else:
            ev = "reference"
        out.append({"source_id": SOURCE_ID, "operator": OPERATOR, "url": it.get("item_url") or URL, "url_kind": it["url_kind"],
                    "evidence": ev, "name": it["name"], "storage": it["storage"], "color": it["color"],
                    "model_number": it["model_number"], "condition": it["condition"], "sim_free": True, "region": "domestic",
                    "price": it["price"], "price_type": "BUYBACK_CASH", "site_updated_at": site_updated_at, "fetched_at": stamp,
                    "valid_until": valid_until, "guarantee_until": guarantee_until, "price_guarantee": GUARANTEE})
    return out


def _dt(v) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def current_reason(obs: dict, now: datetime) -> Optional[str]:
    """利益計算に使えない理由（使えるなら None）。取得日時が未来・不正、有効期限が不正・切れ、価格保証期限切れ、取得から 24 時間超、
    状態が新品未開封でない・SIMフリー/国内版でない、価格が無い、は使わない。"""
    f, v = _dt(obs.get("fetched_at")), _dt(obs.get("valid_until"))
    if f is None or f.tzinfo is None:
        return "fetched_at_invalid"
    if v is None or v.tzinfo is None:
        return "valid_until_invalid"
    if f > now:
        return "fetched_at_in_future"
    if v - f > timedelta(hours=MAX_AGE_HOURS):
        return "valid_until_beyond_policy"                      # 取得日時から 24 時間を超える有効期限は認めない（サイトが期限を示していないため）
    if obs.get("guarantee_until") is not None:
        g = _dt(obs["guarantee_until"])
        if g is None or g.tzinfo is None:
            return "guarantee_until_invalid"
        if now > g:
            return "guarantee_expired"
    if now > v:
        return "expired"
    if now - f > timedelta(hours=MAX_AGE_HOURS):
        return "older_than_24h"
    if obs.get("condition") != "new_unopened" or obs.get("sim_free") is not True or obs.get("region") != "domestic":
        return "condition_unknown"
    if not (isinstance(obs.get("price"), int) and not isinstance(obs.get("price"), bool) and obs["price"] > 0):
        return "no_price"
    return None


def is_current(obs: dict, now: datetime) -> bool:
    return current_reason(obs, now) is None


def evidence_reason(obs: dict) -> Optional[str]:
    """商品単位の根拠として使えない理由（使えるなら None）。
    item: 根拠URLが、その取得元の店舗マスターの商品詳細URLの形（ドメイン・パス）に合うこと。
    list_row_unique: 一覧URLのドメインが店舗マスターのドメインと一致し、一覧内で型番が一意（観測を作る時点で確認済み）。
    reference・その他は商品単位の根拠にならない。取得元が店舗マスターに無い観測も使わない。"""
    from urllib.parse import urlparse
    m = STORE_MASTER.get(str(obs.get("source_id") or ""))
    if not m:
        return "operator_unknown"
    url, ev = str(obs.get("url") or ""), obs.get("evidence")
    if ev == "item":
        return None if m["item_url"].match(url) else "item_url_not_matching_store"
    if ev == "list_row_unique":
        u = urlparse(url)
        if u.scheme != "https" or (u.hostname or "").lower() != m["domain"]:
            return "list_url_domain_mismatch"
        if m["item_url"].match(url):
            return "list_url_is_item_page"                      # 商品詳細ページは一覧の行の根拠ではない（evidence=item で扱う）
        if u.query or u.fragment or url not in m["list_pages"]:
            return "list_url_path_not_allowed"                  # トップページ・無関係なページ・別カテゴリは許可パスにない
        if not m["list_pages"][url].match(str(obs.get("name") or "")):
            return "list_category_mismatch"                     # 別カテゴリの行
        return None
    return "no_item_level_evidence"


def duplicate_list_models(obs_list: list) -> set:
    """同じ一覧ページ・同じ取得時刻の中で、同じ型番が複数行ある（一意でない）ときの (url, fetched_at, model_number)。どの行も根拠にしない。"""
    seen: dict = {}
    for o in obs_list:
        if o.get("evidence") == "list_row_unique":
            k = (o.get("url"), o.get("fetched_at"), o.get("model_number"))
            seen[k] = seen.get(k, 0) + 1
    return {k for k, n in seen.items() if n > 1}


def _strong(obs: dict) -> bool:
    """商品単位の根拠がある観測（商品詳細URL、または一覧内で一意に特定できる行）。参考価格は含まない。根拠URLのドメインも照合する。"""
    return evidence_reason(obs) is None


def conflicting_item_urls(obs_list: list) -> set:
    """同じ商品詳細URLが、違う型番の観測に付いている（URL と商品の対応が崩れている）ときの URL の集合。どの商品の根拠にも使わない。"""
    seen: dict = {}
    for o in obs_list:
        if o.get("evidence") == "item":
            seen.setdefault(o.get("url"), set()).add(o.get("model_number"))
    return {u for u, ms in seen.items() if len(ms) > 1}


def match_target(obs: dict, target: dict) -> Optional[str]:
    """観測が対象商品と一致するか。一致しなければ理由。型番・容量は必須、色は target にあるときだけ照合、国内版・SIMフリー・新品未開封・価格種別も照合。"""
    if target.get("product_id") and obs.get("product_id") and obs["product_id"] != target["product_id"]:
        return "product_id_mismatch"
    if not target.get("model_number") or obs.get("model_number") != target["model_number"]:
        return "model_number_mismatch"
    if target.get("storage") and obs.get("storage") != target["storage"]:
        return "storage_mismatch"
    if target.get("name") and obs.get("name") != target["name"]:
        return "name_mismatch"
    if target.get("color") and obs.get("color") != target["color"]:
        return "color_mismatch"
    if obs.get("price_type") != "BUYBACK_CASH":
        return "price_type_mismatch"
    return None


def executable_price(obs_list: list, target: dict, now: datetime) -> Optional[dict]:
    """対象商品の、いま利益計算に使える買取価格の観測（最も低い価格＝保守的）。色を指定しなければ、同じ型番の中で最も低い色。
    期限切れ・状態不明・型番不一致・参考価格（商品単位の根拠が不十分）は使わない。"""
    bad = conflicting_item_urls(obs_list)
    dup = duplicate_list_models(obs_list)
    ok = [o for o in obs_list if match_target(o, target) is None and is_current(o, now) and _strong(o) and o.get("url") not in bad
          and (o.get("url"), o.get("fetched_at"), o.get("model_number")) not in dup]
    return min(ok, key=lambda o: o["price"]) if ok else None


def executable_price_by_storage(obs_list: list, name: str, storage: str, now: datetime, model_numbers=None) -> Optional[int]:
    """同じ機種・容量の中で最も低い色の価格。model_numbers を渡せばその型番だけ。期限切れなどは使わない。"""
    bad = conflicting_item_urls(obs_list)
    dup = duplicate_list_models(obs_list)
    ps = [o["price"] for o in obs_list if o.get("name") == name and o.get("storage") == storage and is_current(o, now) and _strong(o)
          and o.get("url") not in bad and (o.get("url"), o.get("fetched_at"), o.get("model_number")) not in dup and (model_numbers is None or o.get("model_number") in model_numbers)]
    return min(ps) if ps else None


def fetch_shop(*, fetch: Optional[Callable] = None, now: datetime, ledger=None, max_age_hours: float = MAX_AGE_HOURS) -> dict:
    """台帳で fetch_allowed が承認された場合だけ取得する。承認がなければ取得しない（自動実行を有効化しない）。"""
    from src.market import publication_guard as pg
    if not pg.can_fetch(ledger, SOURCE_ID, now):
        return {"ok": False, "error": "fetch_not_permitted", "observations": []}
    if not pg.url_matches_source(ledger, SOURCE_ID, URL):         # 取得先が、台帳の公式ドメインと一致するときだけ取りに行く
        return {"ok": False, "error": "url_not_in_ledger_domains", "observations": []}
    body, why = (fetch or (lambda u: (None, "no_fetch")))(URL)
    if not body:
        return {"ok": False, "error": why or "fetch_failed", "observations": []}
    items = parse_items(body)
    if not items:
        return {"ok": False, "error": "no_rows_parsed", "observations": []}
    from src.market import publication_guard as pg2
    return {"ok": True, "error": None, "observations": observations(items, now, max_age_hours=max_age_hours),
            "storable": pg2.can_store(ledger, SOURCE_ID, now)}              # 取得の許可と保存の許可は別。取得できても保存してよいとは限らない


def persist(path, result: dict, ledger, now: datetime) -> dict:
    """観測を永続保存する。保存の許可（取得・内部利用・保存）が無ければ何も書かない（価格・URL・商品を残さず、件数だけ返す）。"""
    import json
    from pathlib import Path

    from src.market import publication_guard as pg
    obs = result.get("observations") or []
    if not pg.can_store(ledger, SOURCE_ID, now):
        return {"stored": 0, "suppressed_not_storable": len(obs)}
    n0 = len(obs)
    obs = [o for o in obs if o.get("source_id") == SOURCE_ID and pg.url_matches_source(ledger, SOURCE_ID, str(o.get("url") or ""))]
    if len(obs) != n0:
        return {"stored": 0, "suppressed_not_storable": n0, "error": "url_not_in_ledger_domains"}       # 取得元と URL が食い違う観測は保存しない（全体を止める）
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"schema": "buyback_rudeya/1", "observations": obs}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return {"stored": len(obs), "suppressed_not_storable": 0}


# ---- 独立した買取先 -----------------------------------------------------------------------------------------------
def independent_sources(rows: list, target: dict, now: datetime) -> dict:
    """同一商品（target）について独立した買取先を数える。{"count", "sources": [source_id], "reasons": {"source_id#i": 理由}}。
    数える条件（すべて）: 取得元が店舗マスターにある／行の運営会社がマスターと一致（自由入力を信用しない）／対象と一致（型番・容量・色・
    商品ID・価格種別）／国内版・SIMフリー・新品未開封／取得日時と有効期限・価格保証期限が有効／商品単位の根拠（店舗マスターの
    商品詳細URLの形に合う URL、または一覧内で一意に特定できる行）。同じ運営会社は、ブランドが違っても 1 社。"""
    seen: dict = {}
    reasons: dict = {}
    bad = conflicting_item_urls(rows)
    dup = duplicate_list_models(rows)
    for i, r in enumerate(rows):
        sid, key = str(r.get("source_id") or ""), None
        key = f"{sid}#{i}"
        m = STORE_MASTER.get(sid)
        why = None
        if not m:
            why = "operator_unknown"
        elif r.get("operator") and r["operator"] != m["operator"]:
            why = "operator_mismatch"
        else:
            why = match_target(r, target) or current_reason(r, now)
            if not why:
                why = (evidence_reason(r) or ("item_url_conflict" if r.get("url") in bad else None)
                       or ("list_model_duplicated" if (r.get("url"), r.get("fetched_at"), r.get("model_number")) in dup else None))
        if why:
            reasons[key] = why
        elif m["operator"] in seen:
            reasons[key] = f"same_operator_as:{seen[m['operator']]}"
        else:
            seen[m["operator"]] = sid
    return {"count": len(seen), "sources": list(seen.values()), "reasons": reasons}


def sell_row_for(obs_list: list, target: dict, now: datetime) -> Optional[dict]:
    """通常の価格選択（profit_classes.classify の sell_row）に渡す行。使える観測が無ければ None（参考価格は渡さない）。"""
    o = executable_price(obs_list, target, now)
    if not o:
        return None
    ind = independent_sources(obs_list, target, now)
    return {"product_id": target.get("product_id"), "price": o["price"], "source_name": "買取ルデヤ", "store": "買取ルデヤ",
            "observed_at": o["fetched_at"], "condition": o["condition"], "item_url": o["url"], "source_url": o["url"],
            "model_number": o["model_number"], "independent_sources": ind["count"]}
