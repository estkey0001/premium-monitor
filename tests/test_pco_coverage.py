# -*- coding: utf-8 -*-
"""PCO（ポケモンセンターオンライン、P0）の抽選の見落としを「現在の抽選なし」と表示しない。

背景: 公式告知 id=20261127（12月1日 14:00〜12月7日 16:59 の抽選販売。応募枠は本人認証済み・本人未認証の2つ）は、
ポケモンカード公式ニュース一覧に載らず、2026-12-06 の収集は PCO を NO_ACTIVE_LOTTERY / OK_NO_EVENTS と判定した。
一覧の取得成功だけでは抽選の有無を判定できず、対象期間の告知を網羅できる確認経路も無いので、受付中の確認済み抽選が0件なら未確認（SOURCE_UNVERIFIED）にする。
個別の告知 URL の確認記録・確認の日時・自由記述では、PCO 全体を判定済み（VERIFIED）にしない。

外部サイトにはアクセスしない（requests.get を差し替えるモックと、一時フォルダの CSV だけ）。
期間・時刻は公式画像（告知の「各種の期間詳細」の表）から転記した固定値。
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tests.test_tcg_lottery import fake_net  # noqa: E402,F401  （モックの取得）
from src.collectors.tcg.lottery.pokemon_official import PcoLotteryAdapter  # noqa: E402
from src.tcg.lottery import manual, pipeline  # noqa: E402
from src.tcg.lottery import coverage  # noqa: E402
from src.tcg.lottery.coverage import COMPREHENSIVE_ROUTES, coverage_status  # noqa: E402
from src.tcg.lottery.registry import (  # noqa: E402
    ST_ACTIVE_LOTTERY, ST_NO_ACTIVE_LOTTERY, ST_SOURCE_UNVERIFIED, unconfirmed_notice, unconfirmed_sources,
)
from src.tcg.models import JST  # noqa: E402

NEWS = "https://www.pokemon-card.com/info/"
PCO = "https://www.pokemoncenter-online.com/news/"
URL_1127 = PCO + "?id=20261127"
NOW_DURING = datetime(2026, 12, 3, 12, 0, tzinfo=JST)       # 応募受付の期間内（固定）
NOW_AFTER = datetime(2026, 12, 25, 12, 0, tzinfo=JST)       # 全商品の購入期間（〜12/22）の終了後（固定）。応募終了〜購入期間中は既存の判定で受付中に数える

# 公式画像（20261127_1.jpg）の表: 3商品とも応募 12/1 14:00〜12/7 16:59。結果発表・注文期間は商品ごとに違う
PRODUCTS = [
    ("ポケモンカードゲーム MEGA 拡張パック「30th CELEBRATION」BOX",
     "2026-12-16T15:00:00+09:00", "2026-12-21T16:59:00+09:00"),
    ("ポケモンカードゲーム MEGA「30th CELEBRATION プレミアムデッキセット エーフィ・ブラッキー」",
     "2026-12-16T17:00:00+09:00", "2026-12-21T16:59:00+09:00"),
    ("ポケモンカードゲーム MEGA「30th CELEBRATION FUTURISTIC BOX」",
     "2026-12-17T15:00:00+09:00", "2026-12-22T16:59:00+09:00"),
]
START, END = "2026-12-01T14:00:00+09:00", "2026-12-07T16:59:00+09:00"
SLOTS = ("応募枠はプレイヤーズクラブの本人認証済み枠（支払いはクレジットカード・コンビニ決済）と、"
         "本人未認証枠（クレジットカード決済のみ）の2つ。応募は1つの抽選につきおひとり様1回")


def _a(href_id, title, date):
    return f'<a class="List_item_inner" href="{PCO}?id={href_id}">その他 {title} (外部リンク) {date}</a>'


# 2026-12-06 の実データと同じ: 一覧に載る PCO のリンクは古い 2 件だけ（id=20261127 は載らない）
INDEX_WITHOUT_1127 = ("<html>" + _a(20260821, "【第二回】ポケモンセンターオンラインでの30周年商品の抽選受け付けについて", "2026.8.21")
                      + _a(20260929, "ポケモンカードゲームの追加抽選販売について", "2026.9.29") + "</html>")
INDEX_WITH_1127 = ("<html>" + _a(20261127, "12月1日（火）～12月7日（月）ポケモンカードゲーム30周年記念商品の抽選販売について", "2026.11.27")
                   + "</html>")
# 本文は応募枠の説明だけで、期間は画像（テキストに日程が無い）
DETAIL_1127_IMAGE_ONLY = ("<html><title>12月1日（火）～12月7日（月）ポケモンカードゲーム30周年記念商品の抽選販売について｜【公式】ポケモンセンターオンライン</title>"
                          "<body>トップページ\n<p>12月1日（火）～12月7日（月）ポケモンカードゲーム30周年記念商品の抽選販売について</p>"
                          "<p>2026年11月27日（金）</p><p>【各種の期間詳細】</p><p>【応募枠の違いについて】</p>"
                          "<p>■プレイヤーズクラブ：本人認証済み枠</p><p>■プレイヤーズクラブ：本人未認証枠</p></body></html>")


@pytest.fixture
def env(monkeypatch, tmp_path):
    """手動登録 CSV を一時フォルダに差し替える（実データを読まない・書かない）。"""
    mcsv = tmp_path / "manual.csv"
    _write_manual(mcsv, [])
    monkeypatch.setattr(pipeline, "load_manual_lotteries", lambda: manual.load_manual_lotteries(mcsv))
    return {"manual": mcsv, "write_manual": lambda rows: _write_manual(mcsv, rows)}


def _write_manual(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=manual.CSV_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in manual.CSV_COLUMNS})


def _manual_rows():
    return [{"tcg": "POKEMON", "product": p, "retailer": "POKEMON_CENTER_ONLINE", "retailer_name": "ポケモンセンターオンライン",
             "event_type": "LOTTERY", "store_specific": "false", "application_start": START, "application_end": END,
             "winner_announcement_at": ann, "purchase_start": ann, "purchase_end": buy_end, "eligibility": SLOTS,
             "human_confirmed": "false", "source_url": URL_1127, "verified_at": "2026-12-02T10:00:00+09:00",
             "verified_by": "テスト（公式告知の画像の表を転記）"} for p, ann, buy_end in PRODUCTS]


def _run(fake_net, now, index=INDEX_WITHOUT_1127, detail=None, detail_status=200):
    """アダプタ → パイプラインを通す（時刻は固定）。戻り: (PCO の行, パイプラインの結果)。"""
    fake_net[NEWS] = (200, index)
    # 2026-12-06 の実データと同じ: 古い告知の本文は 20260929 が 200（日程は画像だけ）、20260821 が 500
    fake_net[PCO + "?id=20260929"] = (200, "<html><body>トップページ\n<p>ポケモンカードゲームの追加抽選販売について</p><p>2026年09月29日（火）</p></body></html>")
    fake_net[PCO + "?id=20260821"] = (500, "error")
    if detail is not None:
        fake_net[URL_1127] = (detail_status, detail)
    a = PcoLotteryAdapter()
    events = a.collect()
    res = pipeline.run_lottery_pipeline([], [], now=now, collected=(events, {"POKEMON_CENTER_ONLINE": a.health}, a.announcements))
    return next(r for r in res["sources"] if r["source_id"] == "POKEMON_CENTER_ONLINE"), res, a


# ── 1. 一覧の取得成功・候補なし・確認範囲不足 ───────────────────────────────────────────────
def test_list_ok_no_candidates_is_unverified_not_no_active(fake_net, env):
    """2026-12-06 の再現: 一覧は読めて抽選候補は 0 件。それでも「現在の抽選なし」にしない（未確認）。"""
    row, res, a = _run(fake_net, NOW_DURING)
    assert a.health["status"] == "OK_NO_EVENTS" and a.health["list_fetch_ok"] is True
    assert row["list_fetch_ok"] is True and row["index_pco_links"] == 2
    # 一覧の 2 件の古い告知（発見はした）は日程が画像だけ・本文取得失敗だが、表示期間を過ぎているので未解決には数えない
    assert row["announcements_found"] == 2 and row["unresolved_announcements"] == 0 and row["status_determined"] is False
    assert row["coverage"] == "PARTIAL" and "id=20261127" in row["coverage_reason"]
    assert row["state"] == ST_SOURCE_UNVERIFIED and row["state"] != ST_NO_ACTIVE_LOTTERY
    assert row["active_lotteries"] == 0
    assert [r["source_id"] for r in unconfirmed_sources(res["sources"])][:1] == ["POKEMON_CENTER_ONLINE"]   # P0 なので先頭
    assert "ポケモンセンターオンライン" in unconfirmed_notice(res["sources"])[1]


def test_list_index_facts_are_recorded(fake_net, env):
    """一覧に載った PCO のリンクの数と最新の日付が残る（一覧が古いままだと分かる）。"""
    row, _, _ = _run(fake_net, NOW_DURING)
    assert row["index_newest_pco_listed"].startswith("2026-09-29")


def test_other_sources_are_not_affected(fake_net, env):
    """確認範囲の制限は PCO だけ。他の取得元の state の判定（正常な 0 件など）は変えない。"""
    from src.tcg.lottery.registry import SOURCE_BY_ID, source_state
    healthy = {"status": "OK_NO_EVENTS"}
    assert source_state(SOURCE_BY_ID["LAWSON"], healthy, 0) == ST_NO_ACTIVE_LOTTERY
    assert coverage_status("LAWSON") is None
    row, res, _ = _run(fake_net, NOW_DURING)
    assert all(r["state"] != ST_SOURCE_UNVERIFIED for r in res["sources"] if r["source_id"] != "POKEMON_CENTER_ONLINE")
    assert "coverage" not in next(r for r in res["sources"] if r["source_id"] == "LAWSON")


# ── 2. 告知あり・日程未確認 / 本文取得失敗 ───────────────────────────────────────────────────
def test_announcement_found_but_dates_unconfirmed_is_unverified(fake_net, env):
    """告知 20261127 を一覧で発見し、本文は読めたが日程は画像だけ。日程未確認の告知がある間は未確認（受付中に数えない）。"""
    row, res, a = _run(fake_net, NOW_DURING, index=INDEX_WITH_1127, detail=DETAIL_1127_IMAGE_ONLY)
    assert row["coverage"] == "PARTIAL"
    assert row["state"] == ST_SOURCE_UNVERIFIED and row["status_determined"] is False
    assert row["active_lotteries"] == 0
    # 公開する抽選にも、日程未確認として残る（受付中には数えない）
    mine = [e for e in res["lotteries"] if e.get("retailer") == "POKEMON_CENTER_ONLINE" and URL_1127 in (e.get("source_urls") or [e.get("source_url")])]
    assert len(mine) == 1 and mine[0]["status"] == "UNKNOWN" and mine[0]["announcement_only"] is True


def test_announcement_found_body_fetch_fails_is_blocked_and_unconfirmed(fake_net, env):
    """告知は発見したが本文の取得に失敗（HTTP 403）: 既存の判定（BLOCKED）のまま未確認に数える。告知の存在は残す。"""
    row, res, a = _run(fake_net, NOW_DURING, index=INDEX_WITH_1127, detail="Forbidden", detail_status=403)
    assert row["state"] == "SOURCE_BLOCKED"
    assert row["announcements_found"] == 1 and len(a.announcements) == 1
    assert "POKEMON_CENTER_ONLINE" in [r["source_id"] for r in unconfirmed_sources(res["sources"])]


# ── 3. 手動確認済みの受付中・受付終了 ─────────────────────────────────────────────────────────
def test_manual_open_lottery_is_shown_and_keeps_both_application_slots(fake_net, env):
    """人が公式画像から転記した受付中の抽選は表示する。応募枠の違い（本人認証済み・未認証）は公式の条件どおり保持する。"""
    env["write_manual"](_manual_rows())
    row, res, _ = _run(fake_net, NOW_DURING)
    assert row["state"] == ST_ACTIVE_LOTTERY and row["active_lotteries"] == 3
    assert row["status_determined"] is False and row["coverage"] == "PARTIAL"      # 判定の範囲は別（他の告知は未確認のまま）
    mine = [e for e in res["lotteries"] if e.get("retailer") == "POKEMON_CENTER_ONLINE" and e.get("application_end") == END]
    assert len(mine) == 3
    for e in mine:
        assert e["application_start"] == START and e["status"] == "OPEN"
        text = " ".join(str(e.get(k) or "") for k in ("eligibility_text", "eligibility", "conditions"))
        assert "本人認証済み枠" in text and "本人未認証枠" in text and "クレジットカード決済のみ" in text
    assert "POKEMON_CENTER_ONLINE" not in [r["source_id"] for r in unconfirmed_sources(res["sources"])]


def test_manual_ended_lottery_does_not_become_no_active(fake_net, env):
    """受付・購入の全期間が終了した後（12/25）: 受付中は 0 件。確認範囲が足りないままなので「現在の抽選なし」にせず未確認。"""
    env["write_manual"](_manual_rows())
    row, res, _ = _run(fake_net, NOW_AFTER)
    assert row["active_lotteries"] == 0 and row["state"] == ST_SOURCE_UNVERIFIED


# ── 4. 同一告知を自動取得と手動登録の両方で見つけた場合に二重計上しない ──────────────────────────
def test_same_announcement_found_by_auto_and_manual_is_not_double_counted(fake_net, env):
    env["write_manual"](_manual_rows())
    auto_detail = ("<html><title>12月1日（火）～12月7日（月）ポケモンカードゲーム30周年記念商品の抽選販売について｜【公式】ポケモンセンターオンライン</title>"
                   "<body>トップページ\n<p>2026年11月27日（金）</p><p>【抽選販売を実施する商品】</p>"
                   f"<p>・{PRODUCTS[0][0]}</p><p>・抽選応募受付期間</p><p>12月1日（火）14時00分～12月7日（月）16時59分</p></body></html>")
    row, res, a = _run(fake_net, NOW_DURING, index=INDEX_WITH_1127, detail=auto_detail)
    mine = [e for e in res["lotteries"] if e.get("retailer") == "POKEMON_CENTER_ONLINE" and e.get("application_end") == END]
    names = [e.get("product_name") for e in mine]
    assert len(mine) == 3 and len(set(names)) == 3          # 自動と手動で見つけた BOX は1件にまとまる（4件にならない）
    box = [e for e in mine if "「30th CELEBRATION」BOX" in (e.get("product_name") or "")]
    assert len(box) == 1 and box[0].get("merged_count", 1) >= 2
    assert row["active_lotteries"] == 3


# ── 5. 個別告知の確認記録・確認の日時・自由記述では、PCO 全体を判定済みにしない ───────────────────────
def _ended_row_with_1127_url():
    """告知 id=20261127 の URL を持つ、直近（12/3 09:00）に人が確認した記録。ただし受付中の抽選ではない（別の終了済みの抽選）。"""
    r = _manual_rows()[0]
    return {**r, "application_start": "2026-10-02T12:00:00+09:00", "application_end": "2026-10-05T16:59:00+09:00",
            "winner_announcement_at": "2026-10-14T15:00:00+09:00", "purchase_start": "2026-10-14T15:00:00+09:00",
            "purchase_end": "2026-10-20T16:59:00+09:00", "verified_at": "2026-12-03T09:00:00+09:00"}


def test_recent_individual_announcement_record_does_not_allow_no_active_lottery(fake_net, env):
    """個別告知 id=20261127 の URL を持つ直近の確認記録があり、一覧では当該告知を発見できなかった。
    受付期間中（12/3）でも、受付中の確認済み抽選が 0 件なら NO_ACTIVE_LOTTERY にしない（SOURCE_UNVERIFIED のまま）。"""
    env["write_manual"]([_ended_row_with_1127_url()])
    row, res, a = _run(fake_net, NOW_DURING)             # 一覧は INDEX_WITHOUT_1127（20261127 を発見できない）
    assert a.health["list_fetch_ok"] is True and not any(URL_1127 in x["source_url"] for x in a.announcements)
    assert row["active_lotteries"] == 0
    assert row["state"] == ST_SOURCE_UNVERIFIED and row["state"] != ST_NO_ACTIVE_LOTTERY
    assert row["coverage"] == "PARTIAL" and row["status_determined"] is False
    assert "POKEMON_CENTER_ONLINE" in [r["source_id"] for r in unconfirmed_sources(res["sources"])]


def test_no_human_check_path_can_verify_pco():
    """確認の日時・自由記述・経過日数などの条件で VERIFIED になる経路は無い。網羅できる確認経路は未登録（空）。"""
    assert COMPREHENSIVE_ROUTES == {}
    assert not hasattr(coverage, "load_coverage_checks") and not hasattr(coverage, "CHECK_VALID_DAYS")
    assert not (PROJECT_ROOT / "data" / "tcg_source_checks.csv").exists()           # 確認記録で判定する入口を同梱しない
    got = coverage_status("POKEMON_CENTER_ONLINE")
    assert got["coverage"] == "PARTIAL" and "網羅" in got["reason"]
    assert coverage_status("LAWSON") is None                                          # 制限が無い取得元は対象外
    import inspect
    assert list(inspect.signature(coverage_status).parameters) == ["source_id"]        # 日時や記録を受け取って判定を変える引数が無い


def test_pipeline_ignores_check_records_even_if_present(fake_net, env, tmp_path):
    """旧形式の確認記録（source_id・checked_at・evidence_url・scope）の CSV が手元にあっても、判定は変わらない。"""
    rec = tmp_path / "tcg_source_checks.csv"
    rec.write_text("source_id,checked_at,checked_by,evidence_url,scope\n"
                   f"POKEMON_CENTER_ONLINE,2026-12-03T09:00:00+09:00,テスト,{URL_1127},12月の抽選の公式告知を網羅して確認\n", encoding="utf-8")
    assert rec.exists()                                   # 旧形式の記録は手元にある（コードはこれを読まない）
    row, _, _ = _run(fake_net, NOW_DURING)
    assert row["state"] == ST_SOURCE_UNVERIFIED and row["status_determined"] is False


# ── 6. 旧ページ・新UI・公開JSONの一致 ───────────────────────────────────────────────────────
def test_old_page_new_ui_and_public_json_agree_on_pco_and_count(fake_net, env):
    from src.content import tcg_hub_page
    from src.content.ui import lottery_page
    row, res, _ = _run(fake_net, NOW_DURING)
    # 公開 JSON と同じ形の行（lottery_sources.json の sources）。PCO だけが未確認、ほかは取得していないので 0 件の扱い
    srcs = [{**r, "state": r["state"]} for r in res["sources"]]
    n, text = unconfirmed_notice(srcs)
    assert n >= 1 and text.startswith("ポケモンセンターオンライン")
    old = tcg_hub_page.render_pages_from_json({"generated_at": "2026-12-03T12:00:00+09:00", "items": []}, {}, {},
                                              lottery_sources={"sources": srcs})["tcg-lottery.html"]

    class _Cat:
        lottery_views = []
        product_ids = set()

        def count(self, *a, **k):
            return 0

    class _Model:
        vms = []
        states = {}
    new = lottery_page.render(_Cat(), _Model(), lottery_sources=srcs)
    assert f'data-lt-unconfirmed="{n}"' in old and f'data-nu-unconfirmed="{n}"' in new
    assert text in old and text in new
    pco = next(r for r in srcs if r["source_id"] == "POKEMON_CENTER_ONLINE")
    assert pco["state"] == ST_SOURCE_UNVERIFIED and "抽選なし" not in pco["state_label"].replace("抽選なしとは言えない", "")


def test_research_collector_does_not_treat_unverified_pco_as_read(tmp_path):
    """調査側の「自動収集が読んだ取得元」に、確認範囲不足の PCO を「イベント無し」として入れない。"""
    import json
    from src.research.tcg_refresh import collector_source_results
    p = tmp_path / "lottery_sources.json"
    base = {"retailer": "PCO", "adapter": "pco_lottery", "health": "OK_NO_EVENTS", "last_success": "2026-12-03T10:00:00+09:00",
            "last_checked": "2026-12-03T10:00:00+09:00", "official_url": "https://www.pokemoncenter-online.com/"}
    p.write_text(json.dumps({"sources": [{**base, "source_id": "A", "state": "SOURCE_UNVERIFIED"},
                                         {**base, "source_id": "B", "state": "NO_ACTIVE_LOTTERY"}]}), encoding="utf-8")
    got = collector_source_results(p, research_date="2026-12-03")
    assert [("A" in g["source"], "B" in g["source"]) for g in got] == [(False, True)]
