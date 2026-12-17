# -*- coding: utf-8 -*-
"""未登録商品の候補（商品マスターとは別管理）。信号（discovery_inputs）→ 正規化 → 既存商品との照合 → 候補。

守ること:
- 候補を商品マスターへ自動で昇格させない（approval_state は常に unapproved から始まり、人が変える。AI は変えない）
- 同一性は JAN → (ブランド, MPN) → 型番 → 機種名＋容量 の順で決める。名前の類似だけでは同一にしない
- 別容量・別色・別型番・限定版・セット・付属品・国内版/海外版は別の候補（variant_key）。同じ家族（family_key）として結び付けるだけ
- 取得元の保存許可が無い信号は、名前・価格・URL を保存しない（候補の識別子と取得元・カテゴリだけ）
- 同じ商品の複数サイトからの発見は 1 候補にまとめ、取得元ごとの観測を保持する（重複の数を数える）
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

from src.market import product_discovery as pd
from src.market import reverse_lookup as rl

CATEGORY_RULES = (
    ("pokemon_card", r"ポケモンカード|ポケカ|拡張パック.*ポケ|pokemon card"),
    ("onepiece_card", r"ONE\s*PIECE.*(カード|ブースター)|ワンピース.*カード|ブースターパック.*(OP|ST)\d"),
    ("lens", r"交換レンズ|レンズ|\b\d{2,3}(-\d{2,3})?mm\s*F\d|RF\d|XF\d|Zマウント.*レンズ|NIKKOR|SEL\d"),
    ("iphone", r"iPhone"),
    ("android", r"Pixel|Galaxy|Xperia|AQUOS|arrows|Android|OPPO|Xiaomi"),
    ("apple", r"iPad|MacBook|Mac\s?(mini|Studio|Pro)|AirPods|Apple\s?Watch|Vision\s?Pro|iMac"),
    ("game_console", r"Switch|PlayStation|PS5|PS4|Xbox|ROG\s?Ally|Steam\s?Deck"),
    ("game_accessory", r"コントローラー|DualSense|Joy-?Con|ヘッドセット|ゲーミング.*(マウス|キーボード)"),
    ("camera", r"カメラ|ミラーレス|一眼|EOS|α\s?\d|Nikon\s?Z\s?\d|\bZ\s?(?:5|6|7|8|9|30|50|f|fc)\b|GR\s?(III|IV)|X100|OM-\d|LUMIX|PEN\b|FUJIFILM|RICOH"),
)
TAGS = (("collab", r"コラボ|collaboration"), ("limited", r"限定|数量限定|Limited"), ("lottery", r"抽選"), ("eol", r"生産終了|販売終了|終売"))
_REGION = (("overseas", r"海外版|グローバル|香港|US版|並行輸入"), ("domestic", r"国内版|日本版|国内正規"))
_COND = (("new_unopened", r"未開封"), ("new", r"新品"), ("used", r"中古|ジャンク|展示品|開封済"))
_EDITION = (("accessory", r"付属品|ケース|ストラップ|充電器|ケーブル|保護フィルム"), ("limited", r"限定版|限定モデル|アニバーサリー|Limited Edition|特別版"),
            ("set", r"セット|キット|バンドル|同梱|ダブルズーム"), ("body", r"ボディ|本体のみ|body"))
_STAGE = ("jan", "mpn", "model", "line")


def _first(rules, text, default):
    for k, rx in rules:
        if re.search(rx, text, re.I):
            return k
    return default


def classify(name: str, brand: str = "") -> dict:
    t = f"{brand} {name}"
    return {"category": _first(CATEGORY_RULES, t, "other"), "tags": [k for k, rx in TAGS if re.search(rx, t, re.I)]}


def attributes(sig: dict) -> dict:
    n = rl.normalize(sig.get("name", ""), model_number=sig.get("model_number", ""), jan=sig.get("jan", ""))
    t = sig.get("name", "")
    return {"capacity": n["capacity"], "color": n["color"], "model_number": n["model_number"] or sig.get("mpn", ""), "jan": n["jan"],
            "region": _first(_REGION, t, "unknown"), "condition": sig.get("condition") or _first(_COND, t, "unknown"),
            "edition": _first(_EDITION, t, "standard")}


def family_key(sig: dict, attr: dict) -> str:
    if attr["jan"]:
        return "jan:" + attr["jan"]
    if sig.get("mpn"):
        return "mpn:" + (sig.get("brand", "").lower() + "|" + sig["mpn"]).lower()
    if attr["model_number"]:
        return "mn:" + attr["model_number"].lower()
    line = pd.line_key(sig.get("name", ""))
    return "line:" + line.split("|")[0] if line else ""


def variant_key(fam: str, attr: dict) -> str:
    return "|".join((fam, attr["capacity"], attr["color"], attr["region"], attr["edition"], attr["model_number"] if not fam.startswith(("jan:", "mn:")) else ""))


def candidate_id(vkey: str) -> str:
    return "cand_" + hashlib.sha1(vkey.encode("utf-8")).hexdigest()[:12]


def match_master(sig: dict, attr: dict, idx: dict) -> dict:
    """既存商品との一致結果: known（JAN・型番・機種名＋容量が一致）/ variant_of_known（同じ機種名で容量などが違う）/ unregistered。"""
    if attr["jan"] and attr["jan"] in idx["jan"]:
        return {"result": "known", "by": "jan"}
    if attr["model_number"] and attr["model_number"] in idx["model"]:
        return {"result": "known", "by": "model_number"}
    k = pd.line_key(sig.get("name", ""))
    if k and k in idx["line"]:
        return {"result": "known", "by": "name_capacity"}
    series = {x.split("|")[0] for x in idx["line"]}
    if k and k.split("|")[0] in series:
        return {"result": "variant_of_known", "by": "series_other_capacity"}
    return {"result": "unregistered", "by": ""}


def missing_info(c: dict) -> list:
    m = []
    if not (c["jan"] or c["mpn"] or c["model_number"]):
        m.append("識別子（JAN・MPN・型番）")
    if c["category"] in ("iphone", "android", "apple", "game_console") and not c["capacity"]:
        m.append("容量")
    if c["official_price"] is None:
        m.append("公式価格")
    if not c["release_date"] and not c["scheduled_date"]:
        m.append("発売日")
    if c["region"] == "unknown":
        m.append("国内版・海外版")
    if c["condition"] == "unknown":
        m.append("新品・中古の区別")
    return m


def build(signals: list, idx: dict, now: datetime, *, source_kinds: dict | None = None, storable=lambda s: True, allowed=lambda s: True) -> dict:
    """信号 → 候補。source_kinds: {取得元: official|retail|buyback|feed|manual}。allowed(source) が偽の取得元（許可失効・未承認）の信号は使わない。"""
    source_kinds = source_kinds or {}
    cands, anns, dropped, dup = {}, [], {"not_allowed": 0, "no_name": 0, "no_identity": 0, "known": 0, "unmatched_announcement": 0}, 0
    now_s = now.isoformat(timespec="seconds")
    for s in signals:
        if not allowed(s.get("source_id", "")):
            dropped["not_allowed"] += 1
            continue
        if s.get("signal_type", "").startswith("announcement"):
            if s["signal_type"] == "announcement":
                anns.append({"title": s["name"], "url": s["url"], "source_id": s["source_id"], "words": s.get("availability", ""),
                             "release_date": s.get("release_date", ""), "discovered_at": now_s, "status": "発表のみ（商品名・価格は未抽出。人が確認）"})
            else:
                dropped["unmatched_announcement"] += 1
            continue
        if s.get("signal_type") == "url_only" or not s.get("name"):
            dropped["no_name"] += 1
            continue
        attr = attributes(s)
        fam = family_key(s, attr)
        if not fam:
            dropped["no_identity"] += 1                                 # 名前の類似だけでは候補にしない
            continue
        m = match_master(s, attr, idx)
        if m["result"] == "known":
            dropped["known"] += 1
            continue
        vk = variant_key(fam, attr)
        cid = candidate_id(vk)
        cat = classify(s["name"], s.get("brand", ""))
        kind = source_kinds.get(s["source_id"], "retail")
        c = cands.get(cid)
        if c is None:
            c = cands[cid] = {"candidate_id": cid, "family_key": fam, "variant_key": vk, "name": s["name"], "brand": s.get("brand", ""), "maker": s.get("brand", ""),
                              "category": cat["category"], "tags": cat["tags"], "jan": attr["jan"], "mpn": s.get("mpn", ""), "model_number": attr["model_number"],
                              "capacity": attr["capacity"], "color": attr["color"], "region": attr["region"], "condition": attr["condition"],
                              "edition": attr["edition"], "release_date": s.get("release_date", ""), "scheduled_date": "", "official_price": None,
                              "price_revision": None, "sources": {}, "evidence_urls": [], "discovered_at": now_s, "last_confirmed_at": now_s,
                              "master_match": m, "approval_state": "unapproved", "human_confirmed": False, "registered_in_master": False}
        else:
            dup += 1                                                    # 同じ商品が別の取得元・別の行にも出た
            for f in ("jan", "mpn", "model_number", "release_date", "brand"):
                if not c[f] and (s.get(f) or attr.get(f)):
                    c[f] = s.get(f) or attr.get(f)
        if kind == "official" and s.get("price"):
            c["official_price"] = s["price"] if c["official_price"] is None else min(c["official_price"], s["price"])
        c["sources"].setdefault(s["source_id"], {"kind": kind, "price": s.get("price"), "price_range": s.get("price_range"), "availability": s.get("availability", ""),
                                                  "url": s.get("url", ""), "checked_at": s.get("observed_at") or now_s, "via": s.get("via")})
        if s.get("url") and s["url"] not in c["evidence_urls"]:
            c["evidence_urls"].append(s["url"])
        if s.get("observed_at"):
            c["last_confirmed_at"] = max(c["last_confirmed_at"], s["observed_at"])
        c.setdefault("_storable_sources", set())
        if storable(s["source_id"]):
            c["_storable_sources"].add(s["source_id"])
    out = []
    for c in cands.values():
        c["missing_info"] = missing_info(c)
        r = restrict(c)
        if "restricted" not in r:
            ps = [v["price"] for v in r["sources"].values() if v["kind"] == "official" and v.get("price")]
            r["official_price"] = min(ps) if ps else None             # 保存してよい取得元の公式価格だけから決め直す
            r["missing_info"] = missing_info(r)
        out.append(r)
    return {"candidates": out, "announcements": anns, "duplicates_removed": dup, "dropped": dropped}


def restrict(c: dict) -> dict:
    """保存してよい取得元（台帳の can_store）の信号だけを残す。保存してよい取得元が 1 つも無い候補は、名前・価格・URL・識別子を保存しない。"""
    ok = c.pop("_storable_sources", set())
    if ok:
        c["sources"] = {s: v for s, v in c["sources"].items() if s in ok}
        c["evidence_urls"] = [v["url"] for v in c["sources"].values() if v.get("url")]
        return c
    keep = {k: c[k] for k in ("candidate_id", "family_key", "variant_key", "category", "tags", "discovered_at", "last_confirmed_at", "master_match",
                              "approval_state", "human_confirmed", "registered_in_master", "missing_info")}
    keep["sources"] = {s: {"kind": v["kind"]} for s, v in c["sources"].items()}
    keep["restricted"] = "取得元の保存許可が無いため、名前・価格・URL・識別子を保存しない"
    return keep
