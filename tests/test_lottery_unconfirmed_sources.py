# -*- coding: utf-8 -*-
"""自動確認できなかった販売元の判定（一覧 200・詳細 403 は BLOCKED）と、抽選ページの案内。

外部サイトにはアクセスしない（requests.get を差し替えるモックだけ）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tests.test_tcg_lottery import fake_net  # noqa: E402,F401  （モックの取得）
from src.collectors.tcg.lottery.pokemon_official import PcoLotteryAdapter  # noqa: E402
from src.tcg.lottery.pipeline import carry_last_success  # noqa: E402
from src.tcg.lottery.registry import (  # noqa: E402
    ST_SOURCE_BLOCKED, ST_SOURCE_FAILED, SOURCE_BY_ID, source_state, unconfirmed_sources,
)

NEWS = "https://www.pokemon-card.com/info/"
PCO = "https://www.pokemoncenter-online.com/news/"


def _index(*ids):
    links = "".join(
        f'<a class="List_item_inner" href="{PCO}?id={i}">その他 ポケモンセンターオンラインでの商品の抽選受け付けについて (外部リンク) 2026.9.29</a>'
        for i in ids)
    return f"<html>{links}</html>"


_DETAIL_OK = ("<html><body>トップページ\n<p>ポケモンセンターオンラインでの抽選販売について</p><p>2026年09月29日（火）</p>"
              "<p>【抽選販売を実施する商品】</p><p>・ポケモンカードゲーム 拡張パック「XX」BOX</p>"
              "<p>・抽選応募受付期間</p><p>10月2日（金）12時00分～10月5日（月）16時59分</p></body></html>")


def test_list_200_all_details_403_is_blocked(fake_net):
    """一覧 200・告知詳細 403: 最終判定は BLOCKED。last_success は進めない。一覧の成功はページ単位の記録に残る。"""
    fake_net[NEWS] = (200, _index(1, 2))
    fake_net[PCO] = (403, "Forbidden")
    a = PcoLotteryAdapter()
    a.collect()
    assert a.health["status"] == "BLOCKED"
    assert a.health["blocked"] is True
    assert a.health["last_success"] is None
    pages = a.health["funnel"]["pages"]
    assert any(p["page_type"] == "listing" and p["http_status"] == 200 for p in pages)      # 一覧の成功は残る
    assert sum(1 for p in pages if p["http_status"] == 403) == 2
    assert a.health["funnel"]["detail_pages_blocked"] == 2
    # 告知の存在は残す（取得済みの情報を落とさない）
    assert len(a.announcements) == 2
    assert source_state(SOURCE_BY_ID["POKEMON_CENTER_ONLINE"], a.health, 0) == ST_SOURCE_BLOCKED


def test_normal_zero_when_no_detail_needed_is_not_blocked(fake_net):
    """一覧を確認でき、詳細を読む必要が無い正常な 0 件は OK_NO_EVENTS のまま。last_success は進む。"""
    fake_net[NEWS] = (200, '<html><a href="https://www.pokemoncenter-online.com/news/?id=9">その他 新商品の発売について (外部リンク) 2026.9.29</a></html>')
    a = PcoLotteryAdapter()
    a.collect()
    assert a.health["status"] == "OK_NO_EVENTS"
    assert a.health["last_success"] is not None
    assert not a.health["blocked"]
    assert a.health["funnel"]["detail_pages_requested"] == 0


def test_partial_detail_success_keeps_events_and_is_not_blocked(fake_net):
    """一部の詳細だけ読めた: 取得済みの抽選は落とさない。BLOCKED にしない（blocked の印は残る）。"""
    fake_net[NEWS] = (200, _index(1, 2))
    fake_net[PCO + "?id=1"] = (200, _DETAIL_OK)
    fake_net[PCO + "?id=2"] = (403, "Forbidden")
    a = PcoLotteryAdapter()
    evs = a.collect()
    assert len(evs) == 1 and evs[0]["application_end"] == "2026-10-05T16:59:00+09:00"
    assert a.health["status"] != "BLOCKED"
    assert a.health["last_success"] is not None
    assert a.health["blocked"] is True                      # 遮断された告知があった事実は残す（state は SOURCE_BLOCKED のまま）
    assert a.health["funnel"]["detail_pages_blocked"] == 1


def test_connection_failure_stays_failed(fake_net, monkeypatch):
    """接続失敗は既存の失敗状態（FAILED）。BLOCKED にしない。"""
    import requests

    def boom(url, *a, **k):
        raise requests.exceptions.ConnectionError("down")
    monkeypatch.setattr(requests, "get", boom)
    a = PcoLotteryAdapter()
    a.collect()
    assert a.health["status"] == "FAILED"
    assert a.health["last_success"] is None


def _patch_detail_failures(monkeypatch, behaviours):
    """一覧は 200。詳細は URL ごとに 403 / 接続失敗 / 200 を返す（外部アクセスなし）。"""
    import requests
    from tests.test_tcg_lottery import _Resp

    def fake_get(url, *a, **k):
        if url.startswith(NEWS):
            return _Resp(url, _index(*behaviours), 200)
        b = behaviours[int(url.rsplit("=", 1)[1])]
        if b == "timeout":
            raise requests.exceptions.ReadTimeout("slow")
        if b == "conn":
            raise requests.exceptions.ConnectionError("down")
        if b == 403:
            return _Resp(url, "Forbidden", 403)
        return _Resp(url, _DETAIL_OK, 200)
    monkeypatch.setattr(requests, "get", fake_get)


def test_list_200_all_details_timeout_or_connection_failure_is_failed(fake_net, monkeypatch):
    """一覧 200・詳細がすべてタイムアウト／接続失敗: FAILED（OK_NO_EVENTS にしない）。last_success は進めない。"""
    _patch_detail_failures(monkeypatch, {1: "timeout", 2: "conn"})
    a = PcoLotteryAdapter()
    a.collect()
    assert a.health["status"] == "FAILED"
    assert not a.health.get("blocked")
    assert a.health["last_success"] is None
    f = a.health["funnel"]
    assert f["detail_pages_failed"] == 2 and f["detail_pages_blocked"] == 0
    assert any(p["page_type"] == "listing" and p["http_status"] == 200 for p in f["pages"])     # 一覧の成功は残る
    assert source_state(SOURCE_BY_ID["POKEMON_CENTER_ONLINE"], a.health, 0) == ST_SOURCE_FAILED
    assert "接続失敗" in a.health["status_reason"] and "抽選なし" in a.health["status_reason"]


def test_list_200_details_403_and_connection_failure_mixed_is_not_ok_no_events(fake_net, monkeypatch):
    """403 と接続失敗が混在して詳細を 1 件も確認できない: OK_NO_EVENTS にならない（遮断を含むので BLOCKED）。"""
    _patch_detail_failures(monkeypatch, {1: 403, 2: "conn"})
    a = PcoLotteryAdapter()
    a.collect()
    assert a.health["status"] == "BLOCKED" and a.health["status"] != "OK_NO_EVENTS"
    assert a.health["last_success"] is None
    assert a.health["funnel"]["detail_pages_blocked"] == 1 and a.health["funnel"]["detail_pages_failed"] == 1
    assert source_state(SOURCE_BY_ID["POKEMON_CENTER_ONLINE"], a.health, 0) == ST_SOURCE_BLOCKED


def test_partial_success_with_connection_failure_keeps_events(fake_net, monkeypatch):
    """一部の詳細だけ取得成功（残りは接続失敗）: 取得済みの抽選を保持し、FAILED にしない。last_success は進む。"""
    _patch_detail_failures(monkeypatch, {1: 200, 2: "conn"})
    a = PcoLotteryAdapter()
    evs = a.collect()
    assert len(evs) == 1
    assert a.health["status"] not in ("FAILED", "BLOCKED")
    assert a.health["last_success"] is not None


def test_failed_detail_source_is_counted_in_notice_when_p0_p1(fake_net, monkeypatch):
    """詳細の接続失敗（state=SOURCE_FAILED）の P0・P1 は案内の集計に入る。P2 は入らない。"""
    _patch_detail_failures(monkeypatch, {1: "timeout"})
    a = PcoLotteryAdapter()
    a.collect()
    state = source_state(SOURCE_BY_ID["POKEMON_CENTER_ONLINE"], a.health, 0)
    assert state == ST_SOURCE_FAILED
    row = {"source_id": "POKEMON_CENTER_ONLINE", "retailer": "ポケモンセンターオンライン", "state": state, "priority": "P0"}
    assert [r["source_id"] for r in unconfirmed_sources([row])] == ["POKEMON_CENTER_ONLINE"]
    assert unconfirmed_sources([{**row, "priority": "P2"}]) == []


# ── 前回の成功日時の引き継ぎ ──────────────────────────────────────────────
def test_carry_last_success_keeps_valid_previous_only():
    rows = [{"source_id": "A", "blocked": True, "last_success": None, "health": "BLOCKED"},
            {"source_id": "B", "blocked": True, "last_success": None, "health": "BLOCKED"},
            {"source_id": "C", "blocked": False, "last_success": "2026-12-01T00:00:00+09:00", "health": "HEALTHY"}]
    prev = [{"source_id": "A", "blocked": False, "last_success": "2026-11-20T00:00:00+09:00"},
            {"source_id": "B", "blocked": True, "last_success": "2026-11-30T23:41:00+09:00"},   # 遮断中の実行の値は引き継がない
            {"source_id": "C", "blocked": False, "last_success": "2026-11-01T00:00:00+09:00"}]
    carry_last_success(rows, prev)
    assert rows[0]["last_success"] == "2026-11-20T00:00:00+09:00"
    assert rows[1]["last_success"] is None
    assert rows[2]["last_success"] == "2026-12-01T00:00:00+09:00"          # 今回成功した行は触らない
    rows2 = [{"source_id": "F", "last_success": None, "health": "FAILED"}]
    carry_last_success(rows2, [{"source_id": "F", "blocked": False, "health": "FAILED", "last_success": "2026-11-30T23:41:00+09:00"}])
    assert rows2[0]["last_success"] is None                                 # 失敗した実行の値は引き継がない
    carry_last_success(rows, None)                                          # 前回が無くても落ちない


# ── 案内の集計 ────────────────────────────────────────────────────────────
def _row(sid, state, priority="P1", **kw):
    return {"source_id": sid, "retailer": sid, "state": state, "priority": priority, **kw}


def test_unconfirmed_sources_counts_only_blocked_or_unreachable_p0_p1():
    rows = [_row("PCO", "SOURCE_BLOCKED", "P0"), _row("GEO", "SOURCE_BLOCKED"), _row("YAMADA", "SOURCE_UNREACHABLE"),
            _row("GEO", "SOURCE_BLOCKED"),                                          # 重複
            _row("FAILED1", "SOURCE_FAILED"),                                       # 取得失敗（詳細の接続失敗など）も含める
            _row("RAKUTEN", "SOURCE_UNREACHABLE", "P2"),                           # P2 は含めない
            _row("TSUTAYA", "SOURCE_NOT_MONITORED"),                               # 未監視
            _row("LAWSON", "NO_ACTIVE_LOTTERY"),                                   # 正常な 0 件
            _row("AMAZON", "SOURCE_BLOCKED", policy_excluded=True),                # 規約等で対象外
            _row("OK", "ACTIVE_LOTTERY"), "x", None]
    got = unconfirmed_sources(rows)
    assert [r["source_id"] for r in got] == ["PCO", "GEO", "YAMADA", "FAILED1"]
    assert unconfirmed_sources([]) == [] and unconfirmed_sources(None) == []


def _lot_html(sources):
    from src.content.tcg_hub_page import render_pages_from_json
    pages = render_pages_from_json({"generated_at": "2026-12-01T00:00:00+09:00", "items": []}, {}, {},
                                   lottery_sources={"sources": sources})
    return pages["tcg-lottery.html"]


def test_notice_shows_only_when_needed_and_count_matches_data():
    srcs = [_row("PCO", "SOURCE_BLOCKED", "P0", retailer="ポケモンセンターオンライン"),
            _row("GEO", "SOURCE_BLOCKED", retailer="ゲオ"), _row("YAMADA", "SOURCE_UNREACHABLE", retailer="ヤマダデンキ"),
            _row("LAWSON", "NO_ACTIVE_LOTTERY", retailer="ローソン")]
    html = _lot_html(srcs)
    assert "ポケモンセンターオンラインなど3件の監視元は、今回自動確認できませんでした。" in html
    assert 'data-lt-unconfirmed="3"' in html and 'href="./?page=admin"' in html
    assert html.count('data-lt-unconfirmed') == 1
    # 1 件だけのときは「など」を付けない
    one = _lot_html(srcs[:1])
    assert "ポケモンセンターオンラインは、今回自動確認できませんでした。" in one and "など" not in one.split("data-lt-unconfirmed")[1].split("</p>")[0]
    # 該当が 0 件（正常な 0 件・未監視・対象外だけ）なら出さない。監視元データが無くても出さない
    assert "data-lt-unconfirmed" not in _lot_html([srcs[3], _row("T", "SOURCE_NOT_MONITORED")])
    assert "data-lt-unconfirmed" not in _lot_html([])
    from src.content.tcg_hub_page import render_pages_from_json
    assert "data-lt-unconfirmed" not in render_pages_from_json({"generated_at": "2026-12-01T00:00:00+09:00", "items": []}, {}, {})["tcg-lottery.html"]


# ── 新UI（index.html の ?page=lottery）の案内。tcg-lottery.html と同じ集計・同じ文言 ──────────────
def test_new_ui_lottery_page_notice_matches_tcg_lottery_page():
    from src.content.ui import lottery_page

    class _Cat:
        lottery_views = []
        product_ids = set()

        def count(self, *a, **k):
            return 0

    class _Model:
        vms = []
        states = {}
    srcs = [_row("PCO", "SOURCE_BLOCKED", "P0", retailer="ポケモンセンターオンライン"),
            _row("GEO", "SOURCE_FAILED", retailer="ゲオ"), _row("YAMADA", "SOURCE_UNREACHABLE", retailer="ヤマダデンキ"),
            _row("LAWSON", "NO_ACTIVE_LOTTERY", retailer="ローソン"), _row("T", "SOURCE_NOT_MONITORED"),
            _row("R", "SOURCE_UNREACHABLE", "P2")]
    new_ui = lottery_page.render(_Cat(), _Model(), lottery_sources=srcs)
    old_ui = _lot_html(srcs)
    text = "ポケモンセンターオンラインなど3件の監視元は、今回自動確認できませんでした。"
    assert text in new_ui and text in old_ui
    assert 'data-nu-unconfirmed="3"' in new_ui and 'data-lt-unconfirmed="3"' in old_ui
    assert 'href="?page=admin"' in new_ui
    # 該当 0 件・データ無しでは出さない
    assert "data-nu-unconfirmed" not in lottery_page.render(_Cat(), _Model(), lottery_sources=srcs[3:5])
    assert "data-nu-unconfirmed" not in lottery_page.render(_Cat(), _Model())


def test_new_ui_root_shows_notice_on_public_lottery_page_end_to_end():
    """公開トップの「抽選・予約」（?page=lottery）を実際に描画し、tcg_report の監視元から案内が出る。件数は tcg-lottery.html と一致。"""
    import json
    from tests.test_new_ui import _page, _report, _root
    srcs = json.loads((PROJECT_ROOT / "exports/tcg/lottery_sources.json").read_text(encoding="utf-8"))["sources"]
    report = {**_report(), "lottery_sources": srcs}
    page = _page(_root(tcg_report=report), "lottery")
    n = len(unconfirmed_sources(srcs))
    assert n >= 1 and f'data-nu-unconfirmed="{n}"' in page
    old = _lot_html(srcs)
    assert f'data-lt-unconfirmed="{n}"' in old
    # 監視元が無い tcg_report では出さない
    assert "data-nu-unconfirmed" not in _page(_root(), "lottery")


# ── last_success の連続失敗（前回の lottery_sources.json を読み継ぐ実際の処理を通す） ─────────────
def _run_cycle(monkeypatch, tmp_path, fake_net, mode):
    """PCO の収集（モック）→ run_lottery_pipeline（前回の JSON を scripts の読み込みで渡す）→ lottery_sources.json を書く。
    返り値: PCO の行。"""
    import json
    import scripts.collect_tcg_events as cte
    from src.collectors.tcg.lottery.base import LotteryAdapter
    from src.tcg.lottery.pipeline import run_lottery_pipeline
    monkeypatch.setattr(cte, "EXPORT_DIR", tmp_path)
    LotteryAdapter.clear_cache()
    import requests
    from tests.test_tcg_lottery import _Resp

    def fake_get(url, *a, **k):                                   # 毎回、モードどおりの応答に差し替える（前の回の差し替えを残さない）
        if url.startswith(NEWS):
            return _Resp(url, _index(1, 2), 200)
        if mode == "failed":
            raise requests.exceptions.ConnectionError("down")
        return _Resp(url, _DETAIL_OK, 200) if mode == "ok" else _Resp(url, "Forbidden", 403)
    monkeypatch.setattr(requests, "get", fake_get)
    a = PcoLotteryAdapter()
    ev = a.collect()
    out = run_lottery_pipeline([], [], collected=(ev, {"POKEMON_CENTER_ONLINE": a.health}, a.announcements),
                               previous_sources=cte._previous_lottery_sources())
    (tmp_path / "lottery_sources.json").write_text(json.dumps({"generated_at": "2026-12-01T00:00:00+09:00", "sources": out["sources"]}, ensure_ascii=False), encoding="utf-8")
    return next(r for r in out["sources"] if r["source_id"] == "POKEMON_CENTER_ONLINE")


def test_last_success_survives_consecutive_failures_then_updates_on_recovery(fake_net, monkeypatch, tmp_path):
    """正常(T1) → BLOCKED → FAILED: 失敗状態は最新、last_success は両方の失敗後も T1。次に正常取得すると新しい成功時刻に更新。"""
    r1 = _run_cycle(monkeypatch, tmp_path, fake_net, "ok")
    t1 = r1["last_success"]
    assert t1 and r1["health"] in ("HEALTHY", "OK_NO_EVENTS") and not r1["blocked"]
    r2 = _run_cycle(monkeypatch, tmp_path, fake_net, "blocked")
    assert r2["health"] == "BLOCKED" and r2["state"] == "SOURCE_BLOCKED" and r2["last_success"] == t1
    r3 = _run_cycle(monkeypatch, tmp_path, fake_net, "failed")
    assert r3["health"] == "FAILED" and r3["state"] == "SOURCE_FAILED" and r3["last_success"] == t1
    r4 = _run_cycle(monkeypatch, tmp_path, fake_net, "blocked")                 # さらに続けても保持
    assert r4["health"] == "BLOCKED" and r4["last_success"] == t1
    import time
    time.sleep(0.01)
    r5 = _run_cycle(monkeypatch, tmp_path, fake_net, "ok")
    assert r5["health"] != "BLOCKED" and r5["last_success"] and r5["last_success"] > t1
    assert not r5.get("last_success_carried")                                    # 今回成功した値に引き継ぎの印は付けない


def test_legacy_wrongly_recorded_success_is_not_carried_and_never_valid_stays_empty(fake_net, monkeypatch, tmp_path):
    """d18d816d の旧形式（遮断なのに last_success が記録され、引き継ぎの印が無い）は引き継がない。連続失敗後も空のまま。"""
    import json
    legacy = {"sources": [{"source_id": "POKEMON_CENTER_ONLINE", "blocked": True, "health": "OK_NO_EVENTS",
                           "state": "SOURCE_BLOCKED", "last_success": "2026-11-30T23:41:00+09:00"}]}
    (tmp_path / "lottery_sources.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    r1 = _run_cycle(monkeypatch, tmp_path, fake_net, "blocked")
    assert r1["health"] == "BLOCKED" and r1["last_success"] is None
    r2 = _run_cycle(monkeypatch, tmp_path, fake_net, "failed")
    assert r2["health"] == "FAILED" and r2["last_success"] is None
    r3 = _run_cycle(monkeypatch, tmp_path, fake_net, "blocked")
    assert r3["last_success"] is None


# ── 抽選処理・TCG 収集全体の例外で、過去の有効な last_success を失わない ───────────────────────
def _write_cycle(monkeypatch, tmp_path, fake_net, mode):
    """mode: ok / blocked / failed = 通常の実行（_run_cycle）。pipeline_exc = 抽選パイプラインの例外。run_exc = TCG 収集全体の例外。
    例外の回は、実際の書き出し（build_exports / _write_empty_payload）と、次回の読み戻し（_previous_lottery_sources）を通す。"""
    import json
    import scripts.collect_tcg_events as cte
    monkeypatch.setattr(cte, "EXPORT_DIR", tmp_path)
    if mode in ("ok", "blocked", "failed"):
        return _run_cycle(monkeypatch, tmp_path, fake_net, mode)
    if mode == "pipeline_exc":
        import src.tcg.lottery.pipeline as pl
        with monkeypatch.context() as m:                          # この回だけ例外にする（次の回に残さない）
            m.setattr(pl, "run_lottery_pipeline", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
            lot = cte.run_lottery([], [], collected=([], {}, []))
        assert lot["pipeline_ok"] is False
        cte.build_exports([], [], [], [], lot)
    else:
        cte._write_empty_payload("RuntimeError: boom")
    d = json.loads((tmp_path / "lottery_sources.json").read_text(encoding="utf-8"))
    assert d["pipeline_ok"] is False and d["error"]
    return d


def _pco(d_or_row):
    rows = d_or_row["sources"] if "sources" in d_or_row else [d_or_row]
    return next(r for r in rows if r["source_id"] == "POKEMON_CENTER_ONLINE")


@pytest.mark.parametrize("exc_mode", ["pipeline_exc", "run_exc"])
def test_last_success_survives_whole_pipeline_exception(fake_net, monkeypatch, tmp_path, exc_mode):
    """正常(T1) → 処理全体が例外 → 次回 BLOCKED → FAILED → 正常: T1 が残り、正常取得で新しい時刻に更新される。"""
    t1 = _pco(_write_cycle(monkeypatch, tmp_path, fake_net, "ok"))["last_success"]
    assert t1
    d = _write_cycle(monkeypatch, tmp_path, fake_net, exc_mode)
    row = _pco(d)
    # 今回の取得結果と誤認されない: 取得失敗として出し、前回の確認時刻・件数・ページを残さず、前回の生成時刻を持つ
    assert row["last_success"] == t1 and row["last_success_carried"] is True
    assert row["health"] == "FAILED" and row["state"] == "SOURCE_FAILED" and not row["blocked"]
    assert row["last_checked"] is None and row["pages"] == [] and row["accepted_lotteries"] == 0
    assert row["carried_from_previous"] is True and row["previous_generated_at"]
    assert d["coverage"]["configured_sources"] == len(d["sources"]) and d["coverage"]["healthy_sources"] == 0
    r3 = _write_cycle(monkeypatch, tmp_path, fake_net, "blocked")
    assert r3["health"] == "BLOCKED" and r3["last_success"] == t1
    assert _write_cycle(monkeypatch, tmp_path, fake_net, exc_mode) and True
    r4 = _write_cycle(monkeypatch, tmp_path, fake_net, "failed")
    assert r4["health"] == "FAILED" and r4["last_success"] == t1
    import time
    time.sleep(0.01)
    r5 = _write_cycle(monkeypatch, tmp_path, fake_net, "ok")
    assert r5["last_success"] > t1 and not r5.get("last_success_carried") and r5["health"] != "FAILED"


@pytest.mark.parametrize("exc_mode", ["pipeline_exc", "run_exc"])
def test_legacy_wrong_success_not_carried_through_exception(fake_net, monkeypatch, tmp_path, exc_mode):
    """旧実装の誤記録（遮断行に last_success・印なし）は、例外の回を挟んでも引き継がない。有効な成功が無ければ空のまま。"""
    import json
    legacy = {"generated_at": "2026-11-30T23:41:00+09:00", "sources": [
        {"source_id": "POKEMON_CENTER_ONLINE", "adapter": "pco_lottery", "blocked": True, "health": "OK_NO_EVENTS",
         "state": "SOURCE_BLOCKED", "priority": "P0", "last_success": "2026-11-30T23:41:00+09:00"}]}
    (tmp_path / "lottery_sources.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    row = _pco(_write_cycle(monkeypatch, tmp_path, fake_net, exc_mode))
    assert row["last_success"] is None and not row.get("last_success_carried")
    assert _pco(_write_cycle(monkeypatch, tmp_path, fake_net, "blocked"))["last_success"] is None
    assert _pco(_write_cycle(monkeypatch, tmp_path, fake_net, exc_mode))["last_success"] is None


def test_carried_rows_without_source_id_or_names_do_not_break_export(monkeypatch, tmp_path):
    """取得元を特定できない行は履歴に使わない。retailer・priority が欠けた行でも、失敗時の書き出し（Markdown 含む）は落ちない。"""
    import json
    import scripts.collect_tcg_events as cte
    monkeypatch.setattr(cte, "EXPORT_DIR", tmp_path)
    (tmp_path / "lottery_sources.json").write_text(json.dumps({"sources": [{"retailer": "x"}, {"source_id": "A", "adapter": "a"}]}), encoding="utf-8")
    assert [r["source_id"] for r in cte._carried_sources("e")] == ["A"]
    cte.build_exports([], [], [], [], cte.empty_lottery_payload("boom"))
    assert (tmp_path / "latest.md").exists()


@pytest.mark.parametrize("body", ["[]", '"x"', "null", "123", '{"sources": {"a": 1}}', '{"sources": "x"}', '{"sources": null}',
                                  "{not json", ""])
def test_previous_lottery_sources_tolerates_bad_json(monkeypatch, tmp_path, body):
    """ルートが辞書でない・sources が配列でない・壊れた JSON は、履歴なしとして続ける（例外にしない）。"""
    import scripts.collect_tcg_events as cte
    monkeypatch.setattr(cte, "EXPORT_DIR", tmp_path)
    (tmp_path / "lottery_sources.json").write_text(body, encoding="utf-8")
    assert cte._previous_lottery_sources() == [] and cte._carried_sources("x") == []
    # 配列の中の辞書でない要素は読み飛ばす
    (tmp_path / "lottery_sources.json").write_text('{"sources": [1, "a", null, {"source_id": "A", "last_success": "T"}]}', encoding="utf-8")
    assert [r["source_id"] for r in cte._previous_lottery_sources()] == ["A"]


def test_no_previous_file_means_no_history(monkeypatch, tmp_path):
    import scripts.collect_tcg_events as cte
    monkeypatch.setattr(cte, "EXPORT_DIR", tmp_path)
    assert cte._previous_lottery_sources() == [] and cte._carried_sources("x") == []
    cte._write_empty_payload("boom")                                          # 前回が無くても従来どおり空で書ける
    import json
    d = json.loads((tmp_path / "lottery_sources.json").read_text(encoding="utf-8"))
    assert d["sources"] == [] and d["pipeline_ok"] is False
