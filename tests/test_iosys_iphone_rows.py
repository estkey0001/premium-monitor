"""イオシスの iPhone 17 Pro / Pro Max・Switch 2 の読み取り（現行ページの実データの抜粋で確かめる）。

実データの抜粋は tests/fixtures/iosys/（2026-12-12 に取得した現行ページの該当行）。この取得は手元の1回の通常の
アクセスで、GitHub Actions からは従来どおり 403 になりうる（その場合は価格にせず http_403 として記録する）。
売値（販売ページの価格）は使わない。買取の未使用品の価格だけを読む。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from src.collectors.buyback_iosys import (
    IosysCsvCollector, parse_iphone_rows, select_iphone_price,
)

FX = Path(__file__).parent / "fixtures" / "iosys"
IPHONE = (FX / "iphone17_pro_rows.html").read_text(encoding="utf-8")
GAME = (FX / "game_rows.html").read_text(encoding="utf-8")
C = IosysCsvCollector()


@pytest.mark.parametrize("alias,expected", [
    ("iphone17pro256", 166000), ("iphone17pro512", 190000),
    ("iphone17pm256", 170000), ("iphone17pm512", 190000),
])
def test_real_page_gives_domestic_simfree_price_for_each_model_and_capacity(alias, expected):
    assert C._parse_price(IPHONE, alias, "") == expected      # 変更前は SoftBank 版の 132,800 / 152,000 / 136,000 / 152,000


def test_pro_and_pro_max_are_never_mixed_even_when_the_page_breaks_lines_inside_the_name():
    rows = parse_iphone_rows(IPHONE)
    assert {r["model"] for r in rows} == {"PRO", "PROMAX"}
    # 実データには「iPhone17 Pro\n   MAX 256GB」のように Pro と MAX の間で改行される行がある（Pro Max として読む）
    assert "Pro\n" in IPHONE and any(r["model"] == "PROMAX" and r["variant"] == "国内版" for r in rows)
    pro = select_iphone_price(rows, "PRO", "256GB")
    pm = select_iphone_price(rows, "PROMAX", "256GB")
    assert pro["new_unopened"] == 166000 and pm["new_unopened"] == 170000 and "MAX" not in pro["text"].upper()
    assert select_iphone_price(rows, "PRO", "256GB") != pm


def test_capacity_is_never_mixed():
    rows = parse_iphone_rows(IPHONE)
    assert select_iphone_price(rows, "PRO", "256GB")["new_unopened"] != select_iphone_price(rows, "PRO", "512GB")["new_unopened"]
    assert select_iphone_price(rows, "PRO", "2TB") is None          # 掲載の無い容量は価格にしない


def test_softbank_and_overseas_variants_are_not_adopted():
    rows = parse_iphone_rows(IPHONE)
    only_other = [r for r in rows if r["variant"] in ("SoftBank版", "海外版")]
    assert only_other and select_iphone_price(only_other, "PRO", "256GB") is None
    assert C._parse_price("<table>" + "".join(
        f"<tr><td>{r['text']}</td></tr>" for r in only_other) + "</table>", "iphone17pro256", "") is None


def _row(text):
    return f"<table><tr><td>{text}</td></tr></table>"


@pytest.mark.parametrize("name", [
    "国内版SIMフリー iPhone17 Pro 256GB 付属品のみ 未使用品買取価格 3,000円",        # 付属品のみ
    "国内版SIMフリー iPhone17 Pro 256GB ジャンク 未使用品買取価格 30,000円",
    "国内版SIMフリー iPhone17 Pro 256GB 箱のみ 未使用品買取価格 1,000円",
])
def test_accessories_only_and_junk_rows_are_not_new_unopened_prices(name):
    assert C._parse_price(_row(name), "iphone17pro256", "") is None


def test_used_price_is_never_returned_as_the_buyback_price():
    html = _row("国内版SIMフリー iPhone17 Pro 256GB 中古買取価格 138,000円 ～ 110,000円 申込みは こちら")
    assert C._parse_price(html, "iphone17pro256", "") is None       # 未使用品の価格が無ければ、中古の価格を流用しない


def test_no_loose_fallback_when_structure_is_missing():
    # 構造を読めないページでは、ページのどこかの「円」を拾わない
    assert C._parse_price("<p>iPhone17 Pro 256GB 166,000円</p>", "iphone17pro256", "") is None


def test_switch2_body_and_mario_kart_set_are_separate():
    assert C._parse_price(GAME, "switch2", "") == 41000              # 日本語・国内専用 BEE-S-KB6CA
    assert C._parse_price(GAME, "switch2_mk", "") == 43000           # マリオカートワールドセット BEE-S-KB6PA
    # 行の順が入れ替わっても、本体の行にセットの価格を取らない
    from bs4 import BeautifulSoup
    rows = [str(tr) for tr in BeautifulSoup(GAME, "html.parser").find_all("tr")]
    assert len(rows) == 4
    flipped = "<table>" + "".join(reversed(rows)) + "</table>"
    assert C._parse_price(flipped, "switch2", "") == 41000
    assert C._parse_price(flipped, "switch2_mk", "") == 43000


def test_ps5_pro_still_read_and_not_confused_with_switch():
    assert C._parse_price(GAME, "ps5_pro", "") == 115000


# ── 変更前後がちょうど25%差になる理由（実データの根拠）──────────────────────────────

TARGETS = [("PRO", "256GB"), ("PRO", "512GB"), ("PROMAX", "256GB"), ("PROMAX", "512GB")]


def _by_variant(model, cap):
    return {r["variant"]: r for r in parse_iphone_rows(IPHONE) if r["model"] == model and r["capacity"] == cap}


@pytest.mark.parametrize("model,cap", TARGETS)
def test_softbank_is_exactly_80_percent_of_domestic_so_old_and_new_differ_by_exactly_25_percent(model, cap):
    v = _by_variant(model, cap)
    dom, sb = v["国内版"], v["SoftBank版"]
    assert sb["new_unopened"] * 5 == dom["new_unopened"] * 4          # SoftBank 版 = 国内版 × 0.8（未使用品）
    assert sb["used_high"] * 5 == dom["used_high"] * 4 and sb["used_low"] * 5 == dom["used_low"] * 4   # 中古も同じ率
    assert dom["new_unopened"] / sb["new_unopened"] == 1.25           # 修正前後の差
    # 国内の SIM フリーの4つの版は同額（キャリア版の差ではない）。海外版はさらに低い
    assert len({v[x]["new_unopened"] for x in ("国内版", "docomo版", "au版", "Rakuten版")}) == 1
    assert v["海外版"]["new_unopened"] < sb["new_unopened"]


def test_adopted_value_is_a_listed_new_unopened_unit_price_with_corroboration():
    for model, cap in TARGETS:
        row = select_iphone_price(parse_iphone_rows(IPHONE), model, cap)
        assert row["corroborated"] and set(row["variants_agreeing"]) == {"国内版", "docomo版", "au版", "Rakuten版"}
        assert "未使用品買取価格" in row["text"] and "上限" not in row["text"] and "最大" not in row["text"]
        assert row["used_high"] < row["new_unopened"]                  # 中古の範囲の値ではなく、未使用品の価格を採っている
    assert C._parse_price(IPHONE, "iphone17pro256", "") == 166000 and C.last_confidence == "high"


def test_conflicting_domestic_variants_are_not_adopted_and_single_variant_is_mid_confidence():
    two = [{"variant": "国内版", "model": "PRO", "capacity": "256GB", "new_unopened": 166000, "excluded": [], "text": "a"},
           {"variant": "au版", "model": "PRO", "capacity": "256GB", "new_unopened": 150000, "excluded": [], "text": "b"}]
    assert select_iphone_price(two, "PRO", "256GB") is None            # 版どうしで金額が食い違う: 根拠が取れないので採用しない
    one = select_iphone_price(two[:1], "PRO", "256GB")
    assert one["corroborated"] is False
    html = "<table><tr><th><span class='carrer'>国内版SIMフリー</span> iPhone17 Pro 256GB</th><td>未使用品買取価格 166,000円</td></tr></table>"
    c = IosysCsvCollector()
    assert c._parse_price(html, "iphone17pro256", "") == 166000 and c.last_confidence == "mid"


def test_switch2_body_and_mario_kart_set_are_distinct_rows_with_distinct_model_codes():
    from bs4 import BeautifulSoup
    rows = {" ".join(tr.get_text(" ", strip=True).split()) for tr in BeautifulSoup(GAME, "html.parser").find_all("tr")}
    body = [r for r in rows if "BEE-S-KB6CA" in r]
    mk = [r for r in rows if "BEE-S-KB6PA" in r]
    assert len(body) == 1 and len(mk) == 1 and "マリオカート" not in body[0] and "マリオカート" in mk[0]
    assert "41,000円" in body[0] and "43,000円" in mk[0]
