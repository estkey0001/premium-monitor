"""フジヤカメラの price_not_found 4件（2026-12-12）の分類。

実データ（exports/camera_buyback_status.json の src_fujiya の行を fixtures に保存したもの）:
price_not_found の4件は GR III・EOS R6 Mark II・ライカ Q3・ライカ M11 で、RICOH GR IIIx と FUJIFILM X100VI は含まれない
（どちらも取得できている）。4件とも検索結果に価格は読めていて、載っているのは別の版（GR III HDF・R6 Mark III・Q3 43 など）だけ。
価格の読み取りの失敗ではなく「その機種は掲載なし」なので product_not_listed にし、店ごとの打ち切りの数に入れない。
別の版の価格は採用しない（誤一致を増やさない）。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("update_camera_buyback", ROOT / "scripts" / "update_camera_buyback.py")
ucb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ucb)
DATA = json.loads((ROOT / "tests" / "fixtures" / "fujiya_camera_buyback_2026-12-12.json").read_text(encoding="utf-8"))
ROWS = {r["product_alias"]: r for r in DATA["rows"]}


def test_the_four_price_not_found_rows_exclude_the_priority_models():
    failed = {a for a, r in ROWS.items() if r["reason"] == "price_not_found"}
    assert failed == {"gr3", "r6ii", "q3", "m11"}
    assert ROWS["gr3x"]["status"] == "OK" and ROWS["x100vi"]["status"] == "OK"        # 優先機種は取れている
    assert ROWS["gr3x"]["price"] == 138000 and ROWS["x100vi"]["price"] == 213000


def test_four_rows_are_classified_as_not_listed_and_prices_stay_unadopted():
    for a in ("gr3", "r6ii", "q3", "m11"):
        sel = {k: ROWS[a][k] for k in ("all_price_candidates", "rejected_candidates", "used_for_save")}
        assert ucb._all_candidates_are_other_models(sel), a
        assert ROWS[a]["price"] == 0 and not ROWS[a]["used_for_save"]              # 別の版の価格は採用しない


def test_ok_rows_and_mixed_rejections_are_not_reclassified():
    for a in ("gr3x", "x100vi", "xt5"):
        sel = {k: ROWS[a][k] for k in ("all_price_candidates", "rejected_candidates", "used_for_save")}
        assert not ucb._all_candidates_are_other_models(sel), a
    near = {"price": 1, "item": "x", "near_buyback": True}
    # 候補が無い・価格の文脈でない・下取だけ、は従来どおり price_not_found
    assert not ucb._all_candidates_are_other_models({"all_price_candidates": [], "rejected_candidates": []})
    assert not ucb._all_candidates_are_other_models({"all_price_candidates": [{**near, "near_buyback": False}],
                                                     "rejected_candidates": [{**near, "near_buyback": False,
                                                                              "rejection_reason": "not_buyback_context"}]})
    assert not ucb._all_candidates_are_other_models({"all_price_candidates": [near, near],
                                                     "rejected_candidates": [{**near, "rejection_reason": "model_mismatch"},
                                                                             {**near, "rejection_reason": "trade_in_or_conditional_only"}]})
    assert not ucb._all_candidates_are_other_models({"all_price_candidates": [near], "rejected_candidates": [
        {**near, "rejection_reason": "model_mismatch"}], "used_for_save": True})


def test_not_listed_does_not_count_toward_the_shop_cutoff_but_price_not_found_does():
    from src.collectors import polite
    c1, c2 = polite.ShopCutoff(), polite.ShopCutoff()
    for _ in range(4):
        c1.record("src_fujiya", False, "product_not_listed")
        c2.record("src_fujiya", False, "price_not_found")
    assert not c1.is_cut("src_fujiya") and c2.is_cut("src_fujiya")      # 変更前の分類だと2件で打ち切られる


# ── 「掲載されていない」と「掲載されているが価格が読めない」の区別 ─────────────────────

NEAR = {"price": 100000, "item": "X", "near_buyback": True}


def test_listed_but_price_unreadable_stays_price_not_found():
    f = ucb._all_candidates_are_other_models
    # 掲載されているが価格が読めない: 候補が1つも無い・価格の文脈でない・現金の段が読めない（下取だけ）・採用の途中で価格が無い
    assert not f({"all_price_candidates": [], "rejected_candidates": []})
    assert not f({"all_price_candidates": [{**NEAR, "near_buyback": False}],
                  "rejected_candidates": [{**NEAR, "near_buyback": False, "rejection_reason": "not_buyback_context"}]})
    assert not f({"all_price_candidates": [NEAR], "rejected_candidates": [
        {**NEAR, "rejection_reason": "trade_in_or_conditional_only"}]})
    assert not f({"all_price_candidates": [NEAR], "rejected_candidates": []})     # 型番が合っているのに採れていない
    assert not f({})                                                                # 何も読めていない


def test_following_models_are_not_stopped_by_not_listed_but_are_stopped_by_unreadable_prices():
    """12/12 の実データでは、掲載なしの2件（Q3・M11）が最後に連続したため、変更前の分類でも打ち切りの理由が price_not_found に
    なっただけで飛ばされた機種は無かった（after_attempts 2・skipped []）。後ろに機種が続けば飛ばされる（下で再現）。"""
    from src.collectors import polite
    real_order = [(r["product_alias"], r["reason"] or "ok") for r in DATA["rows"]]
    assert [a for a, _ in real_order][-2:] == ["q3", "m11"]
    old = polite.ShopCutoff()
    for a, reason in real_order:
        old.record("src_fujiya", reason == "ok", None if reason == "ok" else reason)
    assert old.cut["src_fujiya"]["after_attempts"] == 2 and old.cut["src_fujiya"]["skipped"] == []   # 実際の記録と同じ
    # 掲載なしが2件続いたあとに別の機種が続く順（実データの2件 + 後続の機種）
    seq = [("q3", "product_not_listed", "price_not_found"), ("m11", "product_not_listed", "price_not_found"),
           ("next_model", "ok", "ok")]
    new_c, old_c = polite.ShopCutoff(), polite.ShopCutoff()
    skipped_new, skipped_old = [], []
    for alias, new_r, old_r in seq:
        for cut, skipped, reason in ((new_c, skipped_new, new_r), (old_c, skipped_old, old_r)):
            if cut.is_cut("src_fujiya"):
                skipped.append(alias)
                continue
            cut.record("src_fujiya", reason == "ok", None if reason == "ok" else reason)
    assert skipped_new == [] and not new_c.is_cut("src_fujiya")          # 変更後: 後続の機種を取得する
    assert skipped_old == ["next_model"]                                  # 変更前: 後続の機種が飛ばされる
    # 価格が読めない失敗は、引き続き取得エラーとして数えて打ち切る
    bad = polite.ShopCutoff()
    for a in ("p1", "p2"):
        bad.record("src_fujiya", False, "price_not_found")
    assert bad.is_cut("src_fujiya") and bad.cut["src_fujiya"]["reason"] == "price_not_found"
