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
    ("月々 ¥8,200 24回払い", 8200),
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
HTML_MIXED = ("<div class='kaitori-price'>iPhone 17 Pro 256GB 買取 189,800円 送料無料 3日以内発送 ポイント10%還元</div>")
HTML_CLEAN = "<div class='kaitori-price'>iPhone 17 Pro 256GB 買取 ¥166,000</div>"
HTML_AMBIG = "<div class='kaitori-price'>iPhone 17 Pro 通常 ¥200,000 → 特価 ¥189,800</div>"


def _run(monkeypatch, html, legacy):
    c = _collector(monkeypatch, html)
    if legacy:
        monkeypatch.setattr(iosys_mod, "parse_price_guarded", Normalizer.parse_price)
    return c._fetch_buyback("https://example.invalid/x", PRODUCT)


HTML_UP = "<div class='kaitori-price'>iPhone Pro 買取 15,000円 5%UP</div>"


def test_入口_数字が混ざる文を連結して読まない_変更前は誤取得(monkeypatch):
    # 変更前は 15,000 と 5 を連結して 150005（範囲内なので採用される誤取得）。変更後は 15,000
    assert _run(monkeypatch, HTML_UP, legacy=False) == 15000
    monkeypatch.undo()
    assert _run(monkeypatch, HTML_UP, legacy=True) == 150005


def test_入口_送料ポイントが混ざる文は変更前後とも正しい値(monkeypatch):
    # 連結すると範囲外になり、既存のフォールバック（買取の正規表現）が拾うため、結果は同じ（回帰なし）
    new = _run(monkeypatch, HTML_MIXED, legacy=False)
    monkeypatch.undo()
    assert new == _run(monkeypatch, HTML_MIXED, legacy=True) == 189800


def test_入口_きれいな表記は変更前後で同じ結果(monkeypatch):
    new = _run(monkeypatch, HTML_CLEAN, legacy=False)
    monkeypatch.undo()
    old = _run(monkeypatch, HTML_CLEAN, legacy=True)
    assert new == old == 166000


def test_入口_複数価格は決めない(monkeypatch):
    assert _run(monkeypatch, HTML_AMBIG, legacy=False) is None
