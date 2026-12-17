# -*- coding: utf-8 -*-
"""市場からの新商品・利益候補の発見（商品マスターとは別管理。ネットワークに出ない純粋な関数＋取得の統合）。

入力（発見の素材）:
- 買取の一覧（買取店の商品一覧。マスターに無い商品の行も含む）。取得は公開許可台帳の fetch_allowed が承認された取得元だけ
- 公式の発表・予約・抽選・再販の URL（frontier: RSS・サイトマップ・一覧。人が規約を確認して enabled にした取得元だけ）
- 公式価格の参照（config/product_master_candidates.yaml。人が公式ページで確認した価格のみ）

守ること:
- 発見した商品は **商品マスター（config/products.yaml）に入れない**。非公開の候補として別管理（.private/discovery/product_candidates_market.json）
- 既存商品かどうかは、JAN・型番・「機種名＋容量」で判定する。名前が似ているだけでは同一にしない（容量・機種が違えば別商品）
- 公式価格が確認できない候補は利益を計算しない（参考）。経費が不明なら利益を確定しない。購入可否が不明なら実行可能にしない
- 複数の取得元の価格は取得元ごとに保持し、高い方へ寄せない。保存は台帳の can_store が承認された取得元の価格だけ
- 候補は消さない（一度見えなくなっても first_seen を保つ）。再観測で時刻だけを新しくしない（価格が同じなら checked_at を進めない）
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from src.market import profit_classes as pc
from src.market import reverse_lookup as rl

MAX_AGE_HOURS = 24.0
_STRIP = re.compile(r"(SIM\s*フリー|SIMフリー|simfree|未開封|新品|国内版|\s+)", re.I)
_CAP = re.compile(r"\d{2,4}\s*(GB|TB)", re.I)
_SIGNAL = ("発売", "予約", "抽選", "再販", "再入荷", "発表", "先行")


def line_key(name: str) -> str:
    """機種名＋容量（色・SIM・新品などを除く）。名前だけの照合用。容量が無ければ空（推測しない）。"""
    n = rl._nfkc(name)
    cap = _CAP.search(n)
    if not cap:
        return ""
    series = _STRIP.sub("", _CAP.sub("", n))
    for c in rl._COLORS:
        series = series.replace(c, "")
    return series.strip().lower() + "|" + cap.group(0).replace(" ", "").upper()


def master_index(products: list) -> dict:
    """商品マスターから、既知の識別子の集合を作る。"""
    idx = {"jan": set(), "model": set(), "line": set()}
    for p in products or []:
        norm = rl.normalize(p.get("name", ""), model_number=p.get("model_number") or "", jan=p.get("jan") or "")
        if norm["jan"]:
            idx["jan"].add(norm["jan"])
        if norm["model_number"]:
            idx["model"].add(norm["model_number"])
        k = line_key(p.get("name", ""))
        if k:
            idx["line"].add(k)
    return idx


def is_known(item: dict, idx: dict) -> bool:
    norm = rl.normalize(item.get("name", ""), model_number=item.get("model_number", ""), jan=item.get("jan", ""))
    if norm["jan"] and norm["jan"] in idx["jan"]:
        return True
    if norm["model_number"] and norm["model_number"] in idx["model"]:
        return True
    k = line_key(item.get("name", ""))
    return bool(k) and k in idx["line"]


def from_rudeya(observations: list) -> list:
    """買取ルデヤの観測 → 発見の素材。"""
    return [{"kind": "buyback_list", "source_id": o["source_id"], "name": f"{o['name']} {o['storage']}", "model_number": o.get("model_number", ""),
             "color": o.get("color", ""), "price": o["price"], "url": o["url"], "observed_at": o["fetched_at"],
             "condition": o.get("condition") or pc.COND_UNKNOWN, "evidence": o.get("evidence", "reference")} for o in observations]


def from_leads(leads: list) -> list:
    """frontier の Lead（公式の一覧に新しく現れた URL）→ 発表の素材（価格なし）。"""
    return [{"kind": "announcement", "source_id": getattr(l, "host", ""), "name": "", "url": l.url, "observed_at": l.first_seen_at,
             "reason": l.decision_reason, "lastmod": l.lastmod} for l in leads]


def official_refs(candidates_yaml: dict) -> dict:
    """人が公式ページで確認した価格の参照 {line_key: {price, url, verified_on, name}}。確認日の無いものは使わない。"""
    out = {}
    for c in (candidates_yaml or {}).get("candidates") or []:
        k = line_key(c.get("name", ""))
        p = c.get("price_tax_included")
        if k and isinstance(p, int) and p > 0 and c.get("verified_on") and c.get("url"):
            out[k] = {"price": p, "url": c["url"], "verified_on": str(c["verified_on"]), "name": c["name"]}
    return out


def discover(items: list, idx: dict, refs: dict, now: datetime, *, costs_total=None, storable=lambda sid: True,
             max_age_hours: float = MAX_AGE_HOURS) -> dict:
    """発見の素材 → 未登録の候補。{candidates, announcements, known_skipped, stale_skipped}。"""
    cands: dict = {}
    anns, known, stale = [], 0, 0
    for it in items:
        if it.get("kind") == "announcement":
            anns.append({"url": it["url"], "source": it.get("source_id"), "first_seen_at": it.get("observed_at"), "reason": it.get("reason"),
                         "status": "発表のみ（商品名・価格は未抽出。人が確認）"})
            continue
        if is_known(it, idx):
            known += 1
            continue
        at = pc.parse_dt(it.get("observed_at"))
        if at is None or at > now + timedelta(minutes=5) or (now - at).total_seconds() / 3600 > max_age_hours or not pc._money(it.get("price")):
            stale += 1                                    # 期限切れ・未来・不正・価格なし
            continue
        norm = rl.normalize(it["name"], model_number=it.get("model_number", ""), jan=it.get("jan", ""))
        key = rl.identity_key(norm) or line_key(it["name"])
        if not key:
            stale += 1                                    # 識別できない行は候補にしない（名前の類似で作らない）
            continue
        c = cands.setdefault(key, {"key": key, "line_key": line_key(it["name"]), "name": it["name"], "model_numbers": set(), "buybacks": {}})
        if norm["model_number"]:
            c["model_numbers"].add(norm["model_number"])
        sid = it["source_id"]
        b = {"price": it["price"], "url": it["url"], "checked_at": it["observed_at"], "condition": it.get("condition") or pc.COND_UNKNOWN,
             "evidence": it.get("evidence", "reference"), "color": it.get("color", "")}
        # 取得元ごとに保持。同じ取得元の複数行（色違い）は最も低い価格（保守的）
        if sid not in c["buybacks"] or b["price"] < c["buybacks"][sid]["price"]:
            c["buybacks"][sid] = b
    out = [_finish(c, refs, costs_total, storable) for c in cands.values()]
    out.sort(key=lambda c: (-(c["net_estimated"] if c["net_estimated"] is not None else -10 ** 9), c["key"]))
    return {"candidates": out, "announcements": anns, "known_skipped": known, "stale_skipped": stale}


def _finish(c: dict, refs: dict, costs_total, storable) -> dict:
    new_like = {s: b for s, b in c["buybacks"].items() if str(b["condition"]).startswith(("new", "未開封"))}
    best = max(new_like.values(), key=lambda b: b["price"]) if new_like else None
    ref = refs.get(c["line_key"])
    net = (best["price"] - ref["price"] - costs_total) if (best and ref and costs_total is not None) else None
    strong = {s for s, b in new_like.items() if b["evidence"] in ("item", "list_row_unique")}
    if ref is None:
        status, reason = "参考", "公式価格が未確認（利益を計算しない）"
    elif best is None:
        status, reason = "参考", "新品系の買取価格が未確認"
    elif net is not None and net < 0:
        status, reason = "除外", "赤字"
    elif net is not None and net >= 5000:
        status, reason = "監視候補", "利益見込みあり。購入可否・在庫・購入条件は未確認（実行可能ではない）"
    else:
        status, reason = "参考", "利益が基準未満"
    rec = {"key": c["key"], "line_key": c["line_key"], "name": c["name"], "model_numbers": sorted(c["model_numbers"]), "status": status, "status_reason": reason,
           "official_reference": ref, "best_buyback": best["price"] if best else None, "net_estimated": net,
           "independent_sources": len(strong), "tier_if_purchasable": rl_tier(net),
           "purchasable_now": None, "executable": False, "registered_in_master": False}
    # 保存してよい取得元の価格だけを残す（台帳の can_store）。許可の無い取得元は価格・URL を落とす
    rec["buybacks"] = {s: b for s, b in c["buybacks"].items() if storable(s)}
    rec["buybacks_suppressed"] = [s for s in c["buybacks"] if not storable(s)]
    return rec


def rl_tier(net) -> str:
    return rl.tier_for(net)


def merge_state(prev: dict, found: dict, now: datetime) -> dict:
    """前回の候補に今回の発見を足す。候補は消さない。first_seen を保ち、価格が同じなら checked_at を進めない。"""
    stamp = now.isoformat(timespec="seconds")
    cands = {c["key"]: c for c in (prev or {}).get("candidates", [])}
    for c in found["candidates"]:
        old = cands.get(c["key"])
        c["first_seen_at"] = (old or {}).get("first_seen_at") or stamp
        c["last_seen_at"] = stamp
        if old:
            for s, b in c["buybacks"].items():
                ob = (old.get("buybacks") or {}).get(s)
                if ob and ob["price"] == b["price"]:
                    b["checked_at"] = ob["checked_at"]            # 同じ価格なら観測時刻を進めない
        cands[c["key"]] = c
    anns = {a["url"]: a for a in (prev or {}).get("announcements", [])}
    for a in found["announcements"]:
        anns.setdefault(a["url"], {**a, "first_seen_at": a.get("first_seen_at") or stamp})
    return {"schema": "product_candidates_market/1", "updated_at": stamp, "candidates": list(cands.values()), "announcements": list(anns.values())}
