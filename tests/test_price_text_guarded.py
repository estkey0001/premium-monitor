# -*- coding: utf-8 -*-
"""価格パーサーの限定適用: 変更前後の正解・誤取得・未取得の件数比較と、実際の収集入口を通した回帰テスト。"""
import logging

import pytest

from src.collectors.buyback import iosys as iosys_mod
from src.market.price_text import parse_price_guarded
from src.models.product import ProductModel
from src.pipeline.normalizer import Normalizer

# (文字列, 正解)。正解 None は「1つの価格に決められない」文字列（決めずに None を返すのが正しい）
CORPUS = [
    ("¥189,800（税込）", 189800), ("189,800円", 189800), ("189,800", 189800), ("￥189800", 189800),
    ("189,800円 送料無料 3日以内発送", 189800),
    ("¥189,800 ポイント10%還元", 189800),
    ("税込 189,800円 (ポイント 5% 還元)", 189800),
    ("iPhone 17 Pro 256GB ¥179,800", 179800),
    ("SONY α7 IV ILCE-7M4 ¥338,800", 338800),
    ("月々 ¥8,200 24回払い", None),
    ("一括 ¥196,800 / 月々 ¥8,200 24回", 196800),
    ("¥196,800 月々¥8,200", None),
    ("頭金 ¥20,000", None), ("送料 ¥800", None), ("クーポン ¥1,000 OFF", None), ("¥189,800〜", None),
    ("+¥2,000 UP", None),
    ("通常 ¥200,000 → 特価 ¥189,800", None),
    ("A ランク ¥100,000 / B ランク ¥90,000", None),
    ("¥189,800〜¥210,000", None),
    ("最大 ¥150,000 / 下取り増額 ¥10,000", None),
    ("SONY α7 IV ¥338,800 (税抜 ¥308,000)", None),
    ("¥1,234,5", None), ("1,98,000円", None), ("", None), ("在庫なし", None),
]


def _score(fn):
    ok = wrong = missed = 0
    for text, truth in CORPUS:
        got = fn(text)
        if truth is None:
            wrong += got is not None
            ok += got is None
        elif got == truth:
            ok += 1
        elif got is None:
            missed += 1
        else:
            wrong += 1
    return ok, wrong, missed


def test_変更前後で誤取得が減り_取りこぼしが増えない(caplog):
    caplog.set_level(logging.ERROR)
    old = _score(Normalizer.parse_price)
    new = _score(parse_price_guarded)
    print("変更前(正解,誤取得,未取得)=", old, "変更後=", new)
    assert new[1] == 0 and new[1] < old[1]            # 誤取得は 0
    assert new[2] <= old[2]                            # 取れていたものを取りこぼさない
    assert new[0] > old[0]


@pytest.mark.parametrize("text,expected", [
    ("189,800円 送料無料 3日以内発送", 189800), ("189,800", 189800), ("通常 ¥200,000 → 特価 ¥189,800", None),
    ("¥189,800〜¥210,000", None), ("", None), (None, None), ("0円", None),
])
def test_guarded_の個別(text, expected):
    assert parse_price_guarded(text) == expected


def _collector(monkeypatch, html):
    c = object.__new__(iosys_mod.IosysCollector)
    c.logger = logging.getLogger("t")
    monkeypatch.setattr(iosys_mod.IosysCollector, "fetch_page", lambda self, url: html, raising=False)
    return c


PRODUCT = ProductModel(id="p", genre="iphone", name="iPhone 17 Pro 256GB", keywords=["iPhone"])


def _legacy_fetch_buyback(html, product):
    """変更前の _fetch_buyback（Normalizer.parse_price + ページ全体の正規表現フォールバック）の写し。比較用。"""
    import re
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for el in soup.select("[class*='price'], [class*='kaitori']"):
        text = el.get_text()
        if any(kw.lower() in text.lower() for kw in product.keywords):
            price = Normalizer.parse_price(text)
            if price and 1000 < price < 500000:
                return price
    m = re.search(r"買取[^¥￥\d]*[¥￥]?\s*([\d,]+)", soup.get_text())
    if m:
        price = Normalizer.parse_price(m.group(1))
        if price and 1000 < price < 500000:
            return price
    return None


def _new(monkeypatch, html):
    c = _collector(monkeypatch, html)
    price = c._fetch_buyback("https://example.invalid/x", PRODUCT)
    return price, c.last_buyback_rejects


def _div(text):
    return f"<div class='kaitori-price'>{text}</div>"


# (名前, HTML, 正解) 正解 None は取らないのが正しい
ENTRY_CASES = [
    ("月額のみ", _div("iPhone 17 Pro 月々 ¥8,200 24回払い"), None),
    ("一括と月額の併記", _div("iPhone 17 Pro 一括 ¥196,800 / 月々 ¥8,200 24回"), 196800),
    ("根拠のない併記", _div("iPhone 17 Pro ¥196,800 月々¥8,200"), None),
    ("別商品の買取価格のみ", "<div class='kaitori-price'>Galaxy S25 買取 ¥120,000</div><p>iPhone の買取は準備中</p><p>買取 ¥120,000</p>", None),
    ("複数商品の価格混在", _div("iPhone 17 Pro ¥166,000 / iPhone 16 ¥120,000"), None),
    ("価格帯", _div("iPhone 17 Pro 買取 ¥160,000〜¥170,000"), None),
    ("価格帯の片側", _div("iPhone 17 Pro 買取 ¥160,000〜"), None),
    ("対象商品の価格だけ欠落", "<div class='kaitori-price'>iPhone 17 Pro 買取 価格調整中</div><div class='price'>Pixel 10 ¥90,000</div><p>買取 ¥90,000</p>", None),
    ("きれいな表記", _div("iPhone 17 Pro 256GB 買取 ¥166,000"), 166000),
    ("送料ポイント併記", _div("iPhone 17 Pro 買取 189,800円 送料無料 3日以内発送 ポイント10%還元"), 189800),
    ("上乗せ表記", _div("iPhone Pro 買取 15,000円 5%UP"), 15000),
    ("頭金と送料だけ", _div("iPhone 17 Pro 頭金 ¥20,000 送料 ¥800"), None),
]


@pytest.mark.parametrize("name,html,truth", ENTRY_CASES, ids=[c[0] for c in ENTRY_CASES])
def test_入口_通常の収集関数を通して_誤取得しない(monkeypatch, name, html, truth):
    got, rejects = _new(monkeypatch, html)
    assert got == truth
    if truth is None and "価格調整中" not in html and "別商品" not in name:
        assert rejects, "拒否した理由が残っていない"   # 理由を保持する


def test_入口_厳格版が拒否した後に_ページ全体の正規表現で再採用しない(monkeypatch):
    html = _div("iPhone 17 Pro 一括 ¥196,800 / 月々 ¥8,200 24回払い")
    html2 = _div("iPhone 17 Pro 月々 ¥8,200 24回払い") + "<p>別機種 買取 ¥165,000</p>"
    assert _new(monkeypatch, html2)[0] is None             # 要素は拒否 → ページ全体の「買取 ¥165,000」を再採用しない
    assert _legacy_fetch_buyback(html2, PRODUCT) == 165000  # 変更前は別の行の金額を再採用していた
    assert _new(monkeypatch, html)[0] == 196800


def test_入口_変更前後の比較_誤取得は減り_正常な取得は維持される(monkeypatch):
    wrong_old = wrong_new = ok_old = ok_new = 0
    for name, html, truth in ENTRY_CASES:
        old = _legacy_fetch_buyback(html, PRODUCT)
        new = _new(monkeypatch, html)[0]
        if truth is None:
            wrong_old += old is not None
            wrong_new += new is not None
        else:
            ok_old += old == truth
            ok_new += new == truth
    print("誤取得 変更前", wrong_old, "変更後", wrong_new, "/ 正解 変更前", ok_old, "変更後", ok_new)
    assert wrong_new == 0 and wrong_new < wrong_old
    assert ok_new >= ok_old
