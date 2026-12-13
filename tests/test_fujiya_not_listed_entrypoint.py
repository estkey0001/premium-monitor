"""フジヤの「別モデルしか載っていない」が、収集コマンドの入口（main）から product_not_listed と記録される回帰テスト。

根拠: Daily LP Update Run 49008031357（コミット ca823964）の生成データ。Playwright で取る店は requests を使わないので
共通変数 html が None のまま失敗理由の分岐に入り、`html is None` の枝が先に当たって、別モデルしか無い機種（Q3・M11）が
price_not_found と記録された。店ごとの打ち切りの数に入るため、2件続くと後ろの機種が飛ばされる。
ネットワークは使わない。差し替えるのは Playwright の応答（_fetch_with_playwright）だけで、main の分岐・打ち切りは本物を通す。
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
RUN = json.loads((ROOT / "tests" / "fixtures" / "fujiya_camera_buyback_run49008031357.json").read_text(encoding="utf-8"))
ROWS = {r["product_alias"]: r for r in RUN["rows"]}


def _candidates(alias: str) -> list:
    """実データの候補（item は70文字で切られている）を Playwright の selector_candidates の形に戻す。"""
    return [{"price": c["price"], "item_text": c["item"], "near_buyback": c["near_buyback"]}
            for c in ROWS[alias]["all_price_candidates"]]


def _pw_response(alias: str, **over) -> dict:
    base = {"html": "<html>rendered</html>", "screenshot_saved": False, "rendered_html_size": 360000,
            "selector_waited": True, "reason": "", "strategy": "playwright", "extracted_price": None,
            "body_text_preview": "", "matched_selectors": [], "selector_candidates": _candidates(alias),
            "iframe_count": 0, "shadow_dom_detected": False, "dom_ready_state": "complete",
            "hit_count": ROWS[alias]["hit_count"], "has_buyback_context": True, "sales_price_sample": None,
            "buyback_link_candidates": [], "buyback_page_url": None}
    base.update(over)
    return base


def _run(monkeypatch, tmp_path, aliases, responder):
    """main を入口として実行する（フジヤだけ・Playwright の応答だけ差し替え・出力は tmp）。"""
    calls = []

    def fake_pw(url, shop_id, alias, dbg_dir, shot_dir=None, timeout_ms=25000):
        calls.append(alias)
        return responder(alias)

    fujiya = [s for s in ucb.CAMERA_SHOPS if s[0] == "src_fujiya"]
    monkeypatch.setattr(ucb, "CAMERA_SHOPS", fujiya)
    monkeypatch.setattr(ucb, "CAMERA_ALIASES", list(aliases))
    monkeypatch.setattr(ucb, "_fetch_with_playwright", fake_pw)
    monkeypatch.setattr(ucb, "ROOT", tmp_path)
    monkeypatch.setattr(ucb, "STATUS_PATH", tmp_path / "camera_buyback_status.json")

    def no_db(*a, **k):
        raise RuntimeError("テストでは DB を使わない")
    monkeypatch.setattr("src.db.database.Database", no_db)
    monkeypatch.setattr(sys, "argv", ["update_camera_buyback.py", "--playwright"])
    assert ucb.main() == 0
    status = json.loads((tmp_path / "camera_buyback_status.json").read_text(encoding="utf-8"))
    return {r["product_alias"]: r for r in status["detail"]}, status, calls


def test_two_other_model_only_rows_are_not_listed_and_the_following_model_is_fetched(monkeypatch, tmp_path):
    """Run 49008031357 の Q3・M11（別の版しか載っていない）を2件続け、後ろに取得できる Z9 を置く。"""
    assert [ROWS[a]["reason"] for a in ("q3", "m11")] == ["price_not_found", "price_not_found"]   # 実データの記録
    assert ROWS["z9"]["status"] == "OK" and ROWS["z9"]["price"] == 324000
    rows, status, calls = _run(monkeypatch, tmp_path, ["q3", "m11", "z9"], lambda a: _pw_response(a))
    # 修正前: Q3・M11 が price_not_found の2件続きで打ち切られ、Z9 は取りに行かれない（skipped に入る）
    assert "src_fujiya" not in status["shop_cutoffs"], status["shop_cutoffs"]          # 打ち切りは起きない
    assert calls[-1] == "z9"                                       # 後続の機種まで取りに行った
    assert rows["z9"]["status"] == "OK" and rows["z9"]["price"] == 324000
    assert rows["q3"]["reason"] == "product_not_listed" and rows["m11"]["reason"] == "product_not_listed"
    assert rows["q3"]["price"] == 0 and rows["m11"]["price"] == 0 and not rows["q3"]["used_for_save"]   # 別の版の価格は採用しない
    assert {x["reason"] for x in status["failure_reasons"]} == {"product_not_listed"}


def test_the_four_real_failures_in_order_then_a_model_with_a_price(monkeypatch, tmp_path):
    rows, status, _ = _run(monkeypatch, tmp_path, ["gr3", "r6ii", "q3", "m11", "z9"], lambda a: _pw_response(a))
    assert {a: rows[a]["reason"] for a in ("gr3", "r6ii", "q3", "m11")} == {a: "product_not_listed" for a in ("gr3", "r6ii", "q3", "m11")}
    assert rows["z9"]["status"] == "OK" and status["shop_cutoffs"] == {}


def test_listed_but_price_unreadable_stays_price_not_found_and_cuts_off(monkeypatch, tmp_path):
    """機種は載っているが現金の段が読めない（下取の段だけ）→ price_not_found のまま。2回続けば打ち切る。"""
    def resp(alias):
        text = f"{alias.upper()} ボディ Nikon 下取は10%UP 新品同様 ￥356,400 良品 ￥350,000"
        return _pw_response("z9", selector_candidates=[{"price": 356400, "item_text": text, "near_buyback": True}])
    rows, status, calls = _run(monkeypatch, tmp_path, ["z9", "z8", "zf"], resp)
    assert rows["z9"]["reason"] == "price_not_found" and rows["z8"]["reason"] == "price_not_found"
    assert status["shop_cutoffs"]["src_fujiya"]["reason"] == "price_not_found"
    assert status["shop_cutoffs"]["src_fujiya"]["skipped"] == ["zf"] and list(dict.fromkeys(calls)) == ["z9", "z8"]   # 機種ごとに検索語を最大2つ試す


@pytest.mark.parametrize("reason", ["site_blocked", "rate_limited_429", "robots_disallowed", "robots_unreachable"])
def test_blocks_and_429_and_robots_keep_their_reason_even_with_other_model_candidates(monkeypatch, tmp_path, reason):
    rows, status, _ = _run(monkeypatch, tmp_path, ["q3", "m11"],
                           lambda a: _pw_response(a, reason=reason, html=None))
    assert rows["q3"]["reason"] == reason
    assert status["shop_cutoffs"]["src_fujiya"]["reason"] == reason          # 遮断は即打ち切り


def test_sales_price_only_page_keeps_sales_catalog_reason(monkeypatch, tmp_path):
    rows, _, _ = _run(monkeypatch, tmp_path, ["q3"],
                      lambda a: _pw_response(a, has_buyback_context=False, sales_price_sample=999000,
                                             selector_candidates=[{"price": 999000, "item_text": "ライカ Q3 販売価格", "near_buyback": False}]))
    assert rows["q3"]["reason"] == "sales_catalog_no_buyback"


def test_playwright_failure_without_html_is_not_classified_as_not_listed(monkeypatch, tmp_path):
    """Playwright が取れていない（html なし・理由なし）なら、別モデルの候補が残っていても掲載なしにしない。"""
    rows, _, _ = _run(monkeypatch, tmp_path, ["q3"], lambda a: _pw_response(a, html=None))
    assert rows["q3"]["reason"] == "price_not_found"
