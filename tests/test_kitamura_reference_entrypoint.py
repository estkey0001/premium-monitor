"""キタムラ（net-chuko.com の「買取り価格相場」）の取得を、収集コマンドの入口（main）から確かめる回帰テスト。

根拠:
- Run 49141473128（コミット 4ab161b2）: 旧URLが「指定されたページが見つかりませんでした」を返し、試行2件・未試行18件
- 2026-12-14 に通常のブラウザで読んだ描画済みの一覧（tests/fixtures/kitamura_item_list_2026-12-14.json）
差し替えるのは Playwright の応答（_fetch_with_playwright）と DB だけ。分岐・打ち切り・集計は本物を通す。ネットワークは使わない。

キタムラの表示は「買取り最高値」（上限の目安・状態ランク未指定）。参考値として取得ログに残すだけで、通常の買取価格として
保存・利益計算・ランキング・通知に使わない。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("update_camera_buyback", ROOT / "scripts" / "update_camera_buyback.py")
ucb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ucb)
KITA = json.loads((ROOT / "tests" / "fixtures" / "kitamura_item_list_2026-12-14.json").read_text(encoding="utf-8"))
RUN = json.loads((ROOT / "tests" / "fixtures" / "camera_run49141473128_rows.json").read_text(encoding="utf-8"))
FUJIYA = json.loads((ROOT / "tests" / "fixtures" / "fujiya_camera_buyback_run49008031357.json").read_text(encoding="utf-8"))


def _kit_response(key: str, **over) -> dict:
    page = KITA[key]
    kit = {"state": page["state"], "items": page["items"], "total_text": page["total_text"], "url": page["url"]}
    base = {"html": "<html>rendered</html>", "screenshot_saved": False, "rendered_html_size": 550000, "selector_waited": True,
            "reason": "", "strategy": "kitamura_render", "extracted_price": None, "body_text_preview": "",
            "matched_selectors": [], "selector_candidates": [], "iframe_count": 0, "shadow_dom_detected": False,
            "dom_ready_state": "complete", "hit_count": None, "has_buyback_context": False, "sales_price_sample": None,
            "buyback_link_candidates": [], "buyback_page_url": None, "kitamura": kit, "final_url": page["url"]}
    if page["state"] == "page_not_found":
        base["reason"] = "search_route_not_found"          # _fetch_with_playwright が画面の表示から付ける理由
    base.update(over)
    return base


class FakeRepo:
    inserted: list = []

    def __init__(self, db):
        pass

    def insert_buyback_price(self, bp):
        FakeRepo.inserted.append(bp)


def _run(monkeypatch, tmp_path, aliases, responder, shops=("src_kitamura",)):
    calls = []
    FakeRepo.inserted = []

    def fake_pw(url, shop_id, alias, dbg_dir, shot_dir=None, timeout_ms=25000):
        calls.append((shop_id, alias, url))
        return responder(shop_id, alias)

    monkeypatch.setattr(ucb, "CAMERA_SHOPS", [s for s in ucb.CAMERA_SHOPS if s[0] in shops])
    monkeypatch.setattr(ucb, "CAMERA_ALIASES", list(aliases))
    monkeypatch.setattr(ucb, "_fetch_with_playwright", fake_pw)
    monkeypatch.setattr(ucb, "ROOT", tmp_path)
    monkeypatch.setattr(ucb, "STATUS_PATH", tmp_path / "camera_buyback_status.json")
    monkeypatch.setattr("src.db.database.Database", lambda *a, **k: object())
    monkeypatch.setattr("src.db.repository.Repository", FakeRepo)
    monkeypatch.setattr(sys, "argv", ["update_camera_buyback.py", "--playwright"])
    assert ucb.main() == 0
    status = json.loads((tmp_path / "camera_buyback_status.json").read_text(encoding="utf-8"))
    rows = {(r["shop_id"], r["product_alias"]): r for r in status["detail"]}
    return rows, status, calls


def _by_alias(page_by_alias):
    return lambda shop, alias: _kit_response(page_by_alias[alias])


# ── 価格取得（参考値）────────────────────────────────────────────────────────

def test_search_url_is_the_official_online_estimate_result_page_and_uses_the_brand_free_query(monkeypatch, tmp_path):
    _, _, calls = _run(monkeypatch, tmp_path, ["gr3x", "x100vi"], _by_alias({"gr3x": "gr3x", "x100vi": "x100vi"}))
    assert [c[2] for c in calls] == ["https://www.net-chuko.com/ec/sell/item-list?query=GR%20IIIx",
                                      "https://www.net-chuko.com/ec/sell/item-list?query=X100VI"]


def test_gr3x_reference_is_the_plain_model_only_and_is_a_reference_not_a_buyback_price(monkeypatch, tmp_path):
    rows, status, _ = _run(monkeypatch, tmp_path, ["gr3x"], _by_alias({"gr3x": "gr3x"}))
    r = rows[("src_kitamura", "gr3x")]
    assert r["status"] == "REFERENCE" and r["price"] == 0 and r["extracted_price"] is None and not r["used_for_save"]
    ref = r["reference_price"]
    assert ref["amount"] == 108990 and ref["price_kind"] == "buyback_max_reference"
    assert ref["source_url"] == KITA["gr3x"]["url"] and ref["observed_at"] and ref["condition"] is None
    assert ref["matched_items"] == ["リコー GR IIIx"]              # Urban Edition・HDF・限定キットを混ぜない
    rej = {c["item"]: c["rejection_reason"] for c in r["rejected_candidates"]}
    assert set(rej) == {"リコー GR IIIx Urban Edition", "リコー GR IIIx HDF", "リコー GR IIIx Urban Edition Special Limited Kit"}
    assert set(rej.values()) == {"model_mismatch"}
    assert status["summary"]["ok"] == 0 and status["summary"]["reference"] == 1       # ok（通常の取得成功）に数えない


def test_x100vi_with_conflicting_amounts_is_not_adopted_and_the_max_is_not_taken(monkeypatch, tmp_path):
    rows, _, _ = _run(monkeypatch, tmp_path, ["x100vi"], _by_alias({"x100vi": "x100vi"}))
    r = rows[("src_kitamura", "x100vi")]
    assert r["status"] == "FAILED" and r["reason"] == "ambiguous_rows" and r["reference_price"] is None
    assert not r["used_for_save"] and r["matched_item"] == ""
    # 色・版の金額が 197,000 / 203,790 / 215,000 に分かれる。最高値（215,000）を採らない。90周年限定版は候補に入れない
    cands = {c["item"]: c["rejection_reason"] for c in r["rejected_candidates"]}
    assert cands["フジフイルム X100VI 90周年 Limited Edition"] == "model_mismatch"
    assert {c["price"] for c in r["all_price_candidates"]} >= {197000, 203790, 215000}


def test_same_amount_duplicate_rows_collapse_to_one_reference(monkeypatch, tmp_path):
    items = [i for i in KITA["x100vi"]["items"] if i["name"] in ("フジフイルム X100VI JP ブラック", "フジフイルム X100VI ブラック")]
    KITA["_dup"] = {**KITA["x100vi"], "items": items}
    try:
        rows, _, _ = _run(monkeypatch, tmp_path, ["x100vi"], lambda s, a: _kit_response("_dup"))
    finally:
        KITA.pop("_dup")
    assert rows[("src_kitamura", "x100vi")]["reference_price"]["amount"] == 197000


def test_reference_is_never_saved_as_a_buyback_price_but_other_shops_still_are(monkeypatch, tmp_path):
    """キタムラの参考値は DB（買取価格・利益計算・ランキング・通知の元）に入らない。フジヤの通常の取得は従来どおり保存される。"""
    fj = {c["alias"]: c for c in []}
    fj_cands = [{"price": c["price"], "item_text": c["item"], "near_buyback": c["near_buyback"]}
                for c in {r["product_alias"]: r for r in FUJIYA["rows"]}["gr3x"]["all_price_candidates"]]

    def responder(shop, alias):
        if shop == "src_kitamura":
            return _kit_response("gr3x")
        return {"html": "<html>fujiya</html>", "screenshot_saved": False, "rendered_html_size": 300000, "selector_waited": True,
                "reason": "", "strategy": "playwright", "extracted_price": None, "body_text_preview": "", "matched_selectors": [],
                "selector_candidates": fj_cands, "iframe_count": 0, "shadow_dom_detected": False, "dom_ready_state": "complete",
                "hit_count": 10, "has_buyback_context": True, "sales_price_sample": None, "buyback_link_candidates": [],
                "buyback_page_url": None}

    rows, _, _ = _run(monkeypatch, tmp_path, ["gr3x"], responder, shops=("src_fujiya", "src_kitamura"))
    assert rows[("src_kitamura", "gr3x")]["status"] == "REFERENCE"
    saved = {(b.shop_id, b.buyback_price) for b in FakeRepo.inserted}
    assert saved == {("src_fujiya", 138000)}                       # キタムラの 108,990円は保存されない
    assert all(b.shop_id != "src_kitamura" for b in FakeRepo.inserted)


# ── 失敗の区別と後続機種の継続 ────────────────────────────────────────────────

def test_no_results_and_conflicts_are_model_specific_and_do_not_stop_the_following_models(monkeypatch, tmp_path):
    pages = {"x100vi": "x100vi", "xt5": "no_results", "gfx100rf": "no_results", "gr3x": "gr3x"}
    rows, status, calls = _run(monkeypatch, tmp_path, ["x100vi", "xt5", "gfx100rf", "gr3x"], _by_alias(pages))
    assert rows[("src_kitamura", "x100vi")]["reason"] == "ambiguous_rows"
    assert rows[("src_kitamura", "xt5")]["reason"] == "product_not_listed"
    assert rows[("src_kitamura", "gfx100rf")]["reason"] == "product_not_listed"
    assert rows[("src_kitamura", "gr3x")]["status"] == "REFERENCE"           # 3件続けて機種固有の失敗でも、後続を取る
    assert [c[1] for c in calls] == ["x100vi", "xt5", "gfx100rf", "gr3x"] and status["shop_cutoffs"] == {}


def test_page_not_found_on_the_common_search_route_cuts_off_the_rest_without_counting_unattempted_rows(monkeypatch, tmp_path):
    """旧URL（Run 49141473128）の再現: 共通の検索ルートの不存在 → 1回で打ち切り。未試行の行は理由別の集計に入れない。"""
    pages = {a: "page_not_found" for a in ("x100vi", "gr3x", "xt5")}
    rows, status, calls = _run(monkeypatch, tmp_path, ["x100vi", "gr3x", "xt5"], _by_alias(pages))
    assert [c[1] for c in calls] == ["x100vi"]
    assert rows[("src_kitamura", "x100vi")]["reason"] == "search_route_not_found"
    assert status["shop_cutoffs"]["src_kitamura"] == {"reason": "search_route_not_found", "after_attempts": 1,
                                                       "skipped": ["gr3x", "xt5"]}
    assert rows[("src_kitamura", "gr3x")]["skipped_by_cutoff"] and rows[("src_kitamura", "xt5")]["skipped_by_cutoff"]
    assert {x["reason"]: x["count"] for x in status["failure_reasons"]} == {"search_route_not_found": 1}   # 未試行は数えない
    d = status["shop_diagnostics"]["src_kitamura"]
    assert (d["jobs"], d["attempted"], d["skipped_by_cutoff"]) == (3, 1, 2)
    assert d["top_reason"] == {"search_route_not_found": 1}
    assert (status["summary"]["attempted"], status["summary"]["skipped_by_cutoff"]) == (1, 2)


def test_unreadable_page_is_price_not_found_and_counts_toward_the_cutoff(monkeypatch, tmp_path):
    """結果も明示的な表示も出ない（画面の状態が読めない）→ 価格の読み取りの失敗。2回続けば打ち切る。"""
    unreadable = lambda s, a: _kit_response("no_results", kitamura={"state": "unknown", "items": [], "total_text": "", "url": "u"})
    rows, status, _ = _run(monkeypatch, tmp_path, ["x100vi", "gr3x", "xt5"], unreadable)
    assert rows[("src_kitamura", "x100vi")]["reason"] == "price_not_found" and rows[("src_kitamura", "gr3x")]["reason"] == "price_not_found"
    assert status["shop_cutoffs"]["src_kitamura"]["reason"] == "price_not_found"
    assert status["shop_cutoffs"]["src_kitamura"]["skipped"] == ["xt5"]


@pytest.mark.parametrize("reason", ["site_blocked", "rate_limited_429", "robots_disallowed", "robots_unreachable"])
def test_blocks_429_and_robots_keep_their_reason_and_cut_off_immediately(monkeypatch, tmp_path, reason):
    rows, status, calls = _run(monkeypatch, tmp_path, ["x100vi", "gr3x"],
                               lambda s, a: _kit_response("x100vi", reason=reason, html=None))
    assert rows[("src_kitamura", "x100vi")]["reason"] == reason and [c[1] for c in calls] == ["x100vi"]
    assert status["shop_cutoffs"]["src_kitamura"]["reason"] == reason and status["shop_cutoffs"]["src_kitamura"]["skipped"] == ["gr3x"]


def test_unlisted_model_with_other_versions_only_is_not_listed(monkeypatch, tmp_path):
    """一覧に別の版（HDF・限定）しか無い機種は、価格を採用せず product_not_listed。"""
    items = [i for i in KITA["gr3x"]["items"] if i["name"] != "リコー GR IIIx"]
    KITA["_other"] = {**KITA["gr3x"], "items": items}
    try:
        rows, status, _ = _run(monkeypatch, tmp_path, ["gr3x", "x100vi"],
                               lambda s, a: _kit_response("_other" if a == "gr3x" else "gr3x"))
    finally:
        KITA.pop("_other")
    r = rows[("src_kitamura", "gr3x")]
    assert r["reason"] == "product_not_listed" and r["reference_price"] is None and status["shop_cutoffs"] == {}


# ── 集計（実データ）──────────────────────────────────────────────────────────

def test_run_49141473128_recount_has_two_attempted_and_eighteen_skipped_for_kitamura():
    """Run 49141473128 の再集計: キタムラは試行2件・未試行18件。理由別の集計に未試行を入れない。"""
    rows = RUN["rows"]
    kita = [r for r in rows if r["shop_id"] == "src_kitamura"]
    assert len(kita) == 20 and sum(1 for r in kita if r["skipped_by_cutoff"]) == 18
    summ = ucb._summarize_results(rows)
    assert summ["attempted_by_shop"]["src_kitamura"] == 2 and summ["skipped_by_shop"]["src_kitamura"] == 18
    assert summ["skipped_by_shop"]["src_mapcamera"] == 19 and summ["attempted_by_shop"]["src_mapcamera"] == 1
    assert dict(summ["reasons"]) == {"site_blocked": 1, "product_not_listed": 4, "price_not_found": 2}
    assert summ["attempted"] == 23 and summ["skipped_by_cutoff"] == 37
    # 従来の集計（未試行も数える）は price_not_found 20・site_blocked 20 だった
    old = {}
    for r in rows:
        if r["status"] == "FAILED" and r["reason"]:
            old[r["reason"]] = old.get(r["reason"], 0) + 1
    assert old["price_not_found"] == 20 and old["site_blocked"] == 20


# ── 読み取りの単体（下取り・販売価格を金額として読まない）──────────────────────────

def test_only_the_buyback_max_amount_is_read_not_trade_in_bonus_or_other_amounts():
    rows = ucb._kitamura_parse_items([
        {"name": "A", "price_text": "【 買取り最高値 】108,990円"},
        {"name": "B", "price_text": "下取りならさらに10％UP 120,000円"},            # 買取り最高値の表記が無い
        {"name": "C", "price_text": "【 買取り最高値 】5円"},                          # 範囲外
        {"name": "", "price_text": "【 買取り最高値 】100,000円"},                     # 名前なし
        "not-a-dict",
    ])
    assert rows == [{"name": "A", "amount": 108990}]


def test_state_reasons_separate_route_missing_no_results_and_unreadable():
    f = ucb._kitamura_state_reason
    assert f({"state": "page_not_found"}) == "search_route_not_found"
    assert f({"state": "no_results"}) == "product_not_listed"
    assert f({"state": "results"}) == ""
    assert f({"state": "unknown"}) == "price_not_found" and f({}) == "price_not_found"


def test_kitamura_reference_constants_state_that_it_is_not_a_normal_buyback_price():
    assert ucb.KITAMURA_PRICE_KIND == "buyback_max_reference"
    assert "利益計算" in ucb.KITAMURA_PRICE_NOTE and "通常の買取価格として保存せず" in ucb.KITAMURA_PRICE_NOTE
