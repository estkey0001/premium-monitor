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


def test_ps5_pro_old_model_row_is_not_linked_to_the_current_model():
    """ページにあるのは旧型番 CFI-7000B01 の行（115,000円）だけ。商品マスターの現行型番 CFI-7100B01 には紐づけず、未取得にする。"""
    assert "CFI-7000B01" in GAME and "CFI-7100B01" not in GAME
    c = IosysCsvCollector()
    assert c._parse_price(GAME, "ps5_pro", "") is None and c.last_failure_reason == "product_not_listed"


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


# ── ゲーム機: 型番と「未使用品買取価格」を確認できた行だけを採用する ───────────────────────

def _tbl(*rows):
    return "<table>" + "".join(f"<tr><th>{n}</th><td>{v}</td></tr>" for n, v in rows) + "</table>"


NEW_BODY = ("Nintendo Switch 2 日本語・国内専用 BEE-S-KB6CA", "未使用品買取価格 41,000円 中古買取価格 38,000円 ～ 27,000円")
NEW_SET = ("Nintendo Switch 2 日本語・国内専用 マリオカートワールドセット BEE-S-KB6PA", "未使用品買取価格 43,000円 中古買取価格 38,000円 ～ 27,000円")
NEW_PS5 = ("SONY PlayStation5 Pro 本体 CFI-7100B01 2TB", "未使用品買取価格 120,000円 中古買取価格 100,000円 ～ 70,000円")


def test_game_rows_adopted_only_with_model_code_and_new_unopened_price():
    c = IosysCsvCollector()
    assert c._parse_price(_tbl(NEW_BODY, NEW_SET), "switch2", "") == 41000
    assert c._parse_price(_tbl(NEW_BODY, NEW_SET), "switch2_mk", "") == 43000
    assert c._parse_price(_tbl(NEW_PS5), "ps5_pro", "") == 120000          # 現行型番の行があれば採用


def test_used_price_only_row_is_not_adopted():
    used_only = ("Nintendo Switch 2 日本語・国内専用 BEE-S-KB6CA", "中古買取価格 38,000円 ～ 27,000円")
    c = IosysCsvCollector()
    assert c._parse_price(_tbl(used_only), "switch2", "") is None and c.last_failure_reason == "price_not_found"
    # 未使用品の価格が別の商品の行にしか無いときも、中古だけの本体の行から価格を取らない
    assert c._parse_price(_tbl(used_only, NEW_SET), "switch2", "") is None


def test_neighbouring_products_price_is_not_taken_when_the_row_has_no_model_code():
    no_code = ("Nintendo Switch 2 日本語・国内専用", "未使用品買取価格 99,000円")      # 型番が無い行
    c = IosysCsvCollector()
    assert c._parse_price(_tbl(no_code, NEW_SET), "switch2", "") is None
    # 平文（行の構造が無い）ページでは、型番の近くの金額を拾わない
    flat = "<p>Nintendo Switch 2 BEE-S-KB6CA 未使用品買取価格 41,000円</p><p>BEE-S-KB6PA 未使用品買取価格 43,000円</p>"
    assert c._parse_price(flat, "switch2", "") is None and c._parse_price(flat, "switch2_mk", "") is None


def test_set_row_never_becomes_the_body_price_even_if_it_carries_the_body_code():
    mixed = ("Nintendo Switch 2 日本語・国内専用 マリオカートワールドセット BEE-S-KB6CA BEE-S-KB6PA", "未使用品買取価格 43,000円")
    assert IosysCsvCollector()._parse_price(_tbl(mixed), "switch2", "") is None


def test_only_old_ps5_pro_model_gives_no_price_and_conflicting_rows_are_not_adopted():
    old = ("SONY PlayStation5 Pro 本体 CFI-7000B01 2TB", "未使用品買取価格 115,000円")
    c = IosysCsvCollector()
    assert c._parse_price(_tbl(old), "ps5_pro", "") is None
    other = (NEW_PS5[0], "未使用品買取価格 118,000円")
    assert c._parse_price(_tbl(NEW_PS5, other), "ps5_pro", "") is None      # 同じ型番で金額が食い違う: 採用しない


# ── iPhone: 「複数の版が一致」は行数ではなく異なる版の数で判定する ──────────────────────

def _r(variant, price, model="PRO", cap="256GB"):
    return {"variant": variant, "model": model, "capacity": cap, "new_unopened": price, "excluded": [], "text": variant}


def test_duplicate_rows_of_the_same_variant_are_mid_not_high():
    got = select_iphone_price([_r("国内版", 166000), _r("国内版", 166000)], "PRO", "256GB")
    assert got["new_unopened"] == 166000 and got["corroborated"] is False and got["variants_agreeing"] == ["国内版"]
    html = "<table>" + "".join("<tr><th>国内版SIMフリー iPhone17 Pro 256GB</th><td>未使用品買取価格 166,000円</td></tr>" for _ in range(3)) + "</table>"
    c = IosysCsvCollector()
    assert c._parse_price(html, "iphone17pro256", "") == 166000 and c.last_confidence == "mid"


def test_two_different_eligible_variants_with_same_price_are_high():
    got = select_iphone_price([_r("国内版", 166000), _r("au版", 166000), _r("au版", 166000)], "PRO", "256GB")
    assert got["corroborated"] is True and got["variants_agreeing"] == ["国内版", "au版"]


def test_conflicting_eligible_prices_are_not_adopted_including_same_variant_duplicates():
    assert select_iphone_price([_r("国内版", 166000), _r("au版", 150000)], "PRO", "256GB") is None
    assert select_iphone_price([_r("国内版", 166000), _r("国内版", 160000)], "PRO", "256GB") is None
    # 採用対象でない版（SoftBank版・海外版）は、同額でも「複数の版が一致」に数えない
    got = select_iphone_price([_r("国内版", 166000), _r("SoftBank版", 166000), _r("海外版", 166000)], "PRO", "256GB")
    assert got["corroborated"] is False and got["variants_agreeing"] == ["国内版"]


# ── ゲーム機の失敗理由: 掲載なし（product_not_listed）と、掲載はあるが価格が読めない（price_not_found）──────────

def _fetch(monkeypatch, html, alias):
    """通常の取得（fetch）を通して、返る価格と失敗理由を見る。通信はしない（取得済みの HTML を渡す）。"""
    c = IosysCsvCollector()
    monkeypatch.setattr(c, "_polite_fetch", lambda url: html)
    got = c.fetch(alias, "x")
    return (got or {}).get("buyback_price"), c.last_failure_reason


OLD_PS5 = ("SONY PlayStation5 Pro 本体 CFI-7000B01 2TB", "未使用品買取価格 115,000円 中古買取価格 100,000円 ～ 70,000円")


def test_failure_reasons_are_distinguished_and_no_wrong_price_is_returned(monkeypatch):
    # 1) 旧型番しか無い: 現行型番の行が無い → 掲載なし
    assert _fetch(monkeypatch, _tbl(OLD_PS5), "ps5_pro") == (None, "product_not_listed")
    # 2) 現行型番の行はあるが、未使用品価格欄が読めない（欠落・解析不能）→ 価格取得失敗
    missing = (NEW_PS5[0], "中古買取価格 100,000円 ～ 70,000円")                      # 未使用品の欄が無い
    garbled = (NEW_PS5[0], "未使用品買取価格 お問い合わせ 中古買取価格 100,000円")        # 金額が読めない
    empty = (NEW_PS5[0], "")                                                         # 価格欄が空
    for row in (missing, garbled, empty):
        assert _fetch(monkeypatch, _tbl(row), "ps5_pro") == (None, "price_not_found")
    # 同じ型番の行で金額が矛盾する、価格欄のある行と無い行が混ざる → 価格取得失敗（どれも採らない）
    assert _fetch(monkeypatch, _tbl(NEW_PS5, (NEW_PS5[0], "未使用品買取価格 118,000円")), "ps5_pro") == (None, "price_not_found")
    assert _fetch(monkeypatch, _tbl(NEW_PS5, missing), "ps5_pro") == (None, "price_not_found")
    # 3) 中古価格だけの行からは採用しない（中古の価格を未使用品の価格として返さない）
    used_only = (NEW_BODY[0], "中古買取価格 38,000円 ～ 27,000円")
    assert _fetch(monkeypatch, _tbl(used_only), "switch2") == (None, "price_not_found")
    # 4) 対象でない商品の行しか無い（別の商品の価格が近くにある）→ 掲載なし。隣の価格は採らない
    assert _fetch(monkeypatch, _tbl(NEW_SET), "switch2") == (None, "product_not_listed")
    assert _fetch(monkeypatch, _tbl(NEW_BODY), "switch2_mk") == (None, "product_not_listed")
    # 平文に型番だけがあるページ（行の構造なし）は、掲載なしではなく価格取得失敗
    flat = "<p>PlayStation5 Pro CFI-7100B01 未使用品買取価格 120,000円</p>"
    assert _fetch(monkeypatch, flat, "ps5_pro") == (None, "price_not_found")


def test_normal_switch2_body_and_mario_kart_set_are_adopted_separately_through_fetch(monkeypatch):
    both = _tbl(NEW_BODY, NEW_SET)
    assert _fetch(monkeypatch, both, "switch2") == (41000, None)
    assert _fetch(monkeypatch, both, "switch2_mk") == (43000, None)
    assert _fetch(monkeypatch, _tbl(NEW_SET, NEW_BODY), "switch2") == (41000, None)     # 行の順が逆でも
    assert _fetch(monkeypatch, GAME, "switch2") == (41000, None)                          # 実データの抜粋
    assert _fetch(monkeypatch, GAME, "switch2_mk") == (43000, None)
    assert _fetch(monkeypatch, GAME, "ps5_pro") == (None, "product_not_listed")           # 実データには旧型番だけ


def test_not_listed_does_not_stop_following_products_but_unreadable_price_counts_as_a_failure():
    from src.collectors import polite
    cut = polite.ShopCutoff()
    for _ in range(5):
        cut.record("iosys", False, "product_not_listed")
    assert not cut.is_cut("iosys")                              # 掲載なしは打ち切りに数えない
    for _ in range(2):
        cut.record("iosys", False, "price_not_found")
    assert cut.is_cut("iosys") and cut.cut["iosys"]["reason"] == "price_not_found"   # 価格が読めない失敗は数える
