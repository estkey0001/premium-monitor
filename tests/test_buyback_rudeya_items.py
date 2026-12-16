# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

from src.collectors import buyback_rudeya_items as br
from src.market import profit_classes as pc

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)
DEFAULTS = {"shipping_jpy": 1000, "transfer_fee_jpy": 300, "transport_jpy": 500, "insurance_jpy": 0}


def anchor(n, name, price, item=True):
    href = f"https://kaitori-rudeya.com/product/item/{n}" if item else "https://kaitori-rudeya.com/iphone"
    return (f'<a class="product-item" href="{href}"><span class="product-badge">新品</span><span class="product-name">{name}</span>'
            f'<span class="product-price">{price}</span></a>')


def page(*a):
    return "<html><body>" + "".join(a) + "</body></html>"


PRO_S = "iPhone 17 Pro 256GB シルバー MG854J/A 未開封 SIMフリー"
PRO_O = "iPhone 17 Pro 256GB コズミックオレンジ MG864J/A 未開封 SIMフリー"
AIR = "iPhone Air 256GB ライトゴールド MG294J/A 未開封 SIMフリー"
T = {"product_id": "p1", "name": "iPhone 17 Pro", "storage": "256GB", "model_number": "MG854J/A", "color": "シルバー"}
T_ANY = {"product_id": "p1", "name": "iPhone 17 Pro", "storage": "256GB", "model_number": "MG854J/A"}
HTML = page(anchor(6259, PRO_S, "178,000円"), anchor(6260, PRO_O, "175,000円"), anchor(1, AIR, "135,500円"),
            anchor(2, "iPhone 16 Pro Max 256GB desert 金 Apple MYWJ3J/A 未開封 SIMフリー", "150,000円"),     # 形式が違う行は読まない
            anchor(3, "iPhone 17 256GB ブラック MG674J/A 未開封 SIMフリー", "価格はお問い合わせ"),
            anchor(4, "iPhone 17 256GB ホワイト MG684J/A 中古 SIMフリー", "100,000円"))


def obs(html=HTML, at=NOW, **kw):
    return br.observations(br.parse_items(html), at, **kw)


def shouten(model="MG854J/A", price=176000, n=1, **kw):
    r = {"source_id": "kaitori_shouten", "url": f"https://www.kaitorishouten-co.jp/products/detail/{n}", "name": "iPhone 17 Pro",
         "storage": "256GB", "color": "シルバー", "model_number": model, "condition": "new_unopened", "sim_free": True, "region": "domestic",
         "price": price, "price_type": "BUYBACK_CASH", "fetched_at": NOW.isoformat(), "valid_until": (NOW + timedelta(hours=24)).isoformat(),
         "evidence": "item"}
    r.update(kw)
    return r


def rudeya(**kw):
    o = [x for x in obs() if x["model_number"] == "MG854J/A"][0]
    o.update(kw)
    return o


# ---- 読み取り ----------------------------------------------------------------------------------------------------
def test_商品別の詳細URLを保持し_読めない行は読まない():
    items = br.parse_items(HTML)
    assert [i["model_number"] for i in items] == ["MG854J/A", "MG864J/A", "MG294J/A"]
    assert items[0]["item_url"] == "https://kaitori-rudeya.com/product/item/6259" and items[0]["url_kind"] == "item"
    o = obs()
    assert o[0]["url"].endswith("/product/item/6259") and o[1]["url"].endswith("/product/item/6260") and o[0]["evidence"] == "item"
    assert o[0]["site_updated_at"] is None and o[0]["guarantee_until"] is None                   # 更新日時を取得日時で補完しない


def test_一覧の行だけの商品は一意なときだけ根拠あり_重複や不足は参考価格():
    lst = "<div>新品</div><div>%s</div><div>買取価格</div><div>178,000円</div>"
    only = obs("<html>" + lst % PRO_S + "</html>")
    assert only[0]["url_kind"] == "list_row" and only[0]["url"] == br.URL and only[0]["evidence"] == "list_row_unique"
    dup = obs("<html>" + lst % PRO_S + lst % PRO_S + "</html>")
    assert {o["evidence"] for o in dup} == {"reference"}                                         # 型番が一覧に2回 → 特定できない
    assert br.executable_price(dup, T, NOW) is None and br.sell_row_for(dup, T, NOW) is None


def test_一覧ページに型番があるだけで他商品の価格を採用しない():
    o = obs()
    assert br.executable_price(o, dict(T, model_number="MG864J/A", color="コズミックオレンジ"), NOW)["price"] == 175000
    assert br.executable_price(o, dict(T, model_number="MG854J/A"), NOW)["price"] == 178000
    assert br.executable_price(o, dict(T, model_number="MG000J/A"), NOW) is None


# ---- 価格の有効期限 ----------------------------------------------------------------------------------------------
def test_期限の判定_未来_不正_切れ_保証切れ_状態不明は使わない():
    ok = rudeya()
    assert br.is_current(ok, NOW + timedelta(hours=23))
    cases = {
        "fetched_at_in_future": dict(fetched_at=(NOW + timedelta(hours=1)).isoformat()),
        "fetched_at_invalid": dict(fetched_at="not-a-date"),
        "valid_until_invalid": dict(valid_until="xx"),
        "expired": dict(valid_until=(NOW - timedelta(minutes=1)).isoformat()),
        "guarantee_expired": dict(guarantee_until=(NOW - timedelta(minutes=1)).isoformat()),
        "guarantee_until_invalid": dict(guarantee_until="zz"),
        "condition_unknown": dict(condition="unknown"),
        "no_price": dict(price=0),
    }
    for why, kw in cases.items():
        assert br.current_reason(rudeya(**kw), NOW) == why, why
    assert br.current_reason(ok, NOW + timedelta(hours=25)) in ("expired", "older_than_24h")
    # 取得日時から 24 時間を超える有効期限は、サイトが期限を示していないので認めない（取得日時と有効期限の整合）
    longer = rudeya(valid_until=(NOW + timedelta(days=7)).isoformat())
    assert br.current_reason(longer, NOW + timedelta(hours=1)) == "valid_until_beyond_policy"
    assert br.current_reason(longer, NOW + timedelta(hours=25)) == "valid_until_beyond_policy"
    # 保証期限が24時間より短ければ、そちらが先に効く
    short = rudeya(guarantee_until=(NOW + timedelta(hours=3)).isoformat())
    assert br.is_current(short, NOW + timedelta(hours=2)) and not br.is_current(short, NOW + timedelta(hours=4))


def test_色違い_容量違い_型番違いは実行可能価格にしない():
    o = obs()
    assert br.executable_price_by_storage(o, "iPhone 17 Pro", "256GB", NOW) == 175000          # 色により違う → 最も低い色
    assert br.executable_price_by_storage(o, "iPhone 17 Pro", "512GB", NOW) is None             # 容量違い
    assert br.executable_price(o, dict(T, color="ブラック"), NOW) is None                         # 色違い
    assert br.executable_price(o, dict(T, storage="512GB"), NOW) is None
    assert br.executable_price_by_storage(o, "iPhone 17 Pro", "256GB", NOW + timedelta(hours=30)) is None
    assert br.executable_price_by_storage(o, "iPhone 17 Pro", "256GB", NOW - timedelta(hours=1)) is None     # 取得日時が未来


def test_台帳の承認が無ければ取得しない_承認されても取得失敗は観測にしない():
    called = []
    r = br.fetch_shop(fetch=lambda u: called.append(u) or (HTML, ""), now=NOW, ledger=None)
    assert r["error"] == "fetch_not_permitted" and called == [] and r["observations"] == []
    led = {"schema": "publication_ledger/1", "sources": [{
        "source_id": "src_kaitori_rudeya", "official_domains": ["kaitori-rudeya.com"], "fetch_allowed": True, "internal_use_allowed": True,
        "storage_allowed": True, "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
        "evidence_urls": ["https://kaitori-rudeya.com/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
        "expires_at": "2027-06-01T00:00:00+09:00", "approval_status": "approved"}]}
    ok = br.fetch_shop(fetch=lambda u: (HTML, ""), now=NOW, ledger=led)
    assert ok["ok"] and len(ok["observations"]) == 3
    bad = br.fetch_shop(fetch=lambda u: (None, "site_blocked"), now=NOW, ledger=led)
    assert not bad["ok"] and bad["observations"] == [] and bad["error"] == "site_blocked"


# ---- 独立した買取先 ----------------------------------------------------------------------------------------------
def test_有効な同一商品で別会社2社は独立した2社():
    r = br.independent_sources([rudeya(), shouten()], T, NOW)
    assert r["count"] == 2 and r["sources"] == ["src_kaitori_rudeya", "kaitori_shouten"]


def test_別商品2件_別会社2社は2社と数えない():
    other = shouten(model="MG864J/A", color="コズミックオレンジ", price=175000)
    r = br.independent_sources([rudeya(), other], T, NOW)
    assert r["count"] == 1 and r["reasons"]["kaitori_shouten#1"] == "model_number_mismatch"


def test_同一商品_同じ運営会社は1社_自由入力の運営会社名を信用しない():
    r = br.independent_sources([shouten(n=1), shouten(n=2, price=177000)], T, NOW)
    assert r["count"] == 1 and r["reasons"]["kaitori_shouten#1"].startswith("same_operator_as")
    forged = shouten(operator="株式会社ノア商社")                              # 店舗マスターと違う運営会社名を名乗る
    assert br.independent_sources([forged], T, NOW)["reasons"]["kaitori_shouten#0"] == "operator_mismatch"
    unknown = shouten(source_id="kaitori_itchome", operator="独立した会社")
    assert br.independent_sources([unknown], T, NOW)["reasons"]["kaitori_itchome#0"] == "operator_unknown"


def test_同一商品_別会社_片方が期限切れなら1社():
    old = shouten(fetched_at=(NOW - timedelta(hours=30)).isoformat(), valid_until=(NOW - timedelta(hours=6)).isoformat())
    r = br.independent_sources([rudeya(), old], T, NOW)
    assert r["count"] == 1 and r["reasons"]["kaitori_shouten#1"] == "expired"


def test_一覧URLのみで商品特定不能なら数えない_型番不一致_未来日時_保証切れも数えない():
    lst = shouten(url="https://www.kaitorishouten-co.jp/kaden", evidence="reference")
    assert br.independent_sources([rudeya(), lst], T, NOW)["reasons"]["kaitori_shouten#1"] == "no_item_level_evidence"
    for why, kw in {"model_number_mismatch": dict(model="MG000J/A"), "fetched_at_in_future": dict(fetched_at=(NOW + timedelta(hours=2)).isoformat()),
                    "guarantee_expired": dict(guarantee_until=(NOW - timedelta(hours=1)).isoformat()),
                    "color_mismatch": dict(color="ブラック"), "storage_mismatch": dict(storage="512GB"),
                    "price_type_mismatch": dict(price_type="SELL")}.items():
        assert br.independent_sources([rudeya(), shouten(**kw)], T, NOW)["reasons"]["kaitori_shouten#1"] == why, why
    lst_only = br.independent_sources([rudeya(url=br.URL, url_kind="list_row", evidence="reference")], T, NOW)
    assert lst_only["count"] == 0


# ---- 通常の価格選択処理（pick_sell_row → classify）まで通す ------------------------------------------------------------
def _classify(sell_rows, buy_price=150000):
    buy = {"product_id": "p1", "price": buy_price, "state": "IN_STOCK", "store": "公式", "source_url": "https://s.example/p", "key": "official:p1:src_a",
           "membership_required": False, "condition": "new_unopened", "last_checked_at": (NOW - timedelta(hours=1)).isoformat(),
           "price_observed_at": (NOW - timedelta(hours=1)).isoformat()}
    brow, bnow = pc.pick_buy_row([buy], NOW, 24)
    srow, sfresh = pc.pick_sell_row(sell_rows, NOW, 24)
    return pc.classify(buy_row=brow, buy_now=bnow, sell_row=srow, sell_fresh=sfresh, availability="", retail_ended=False,
                       costs=pc.build_costs(buy_shipping=0, buy_shipping_basis="official:test", defaults=DEFAULTS), now=NOW, hours=24)


def test_有効な同一商品は通常の価格選択を通り利益区分になる():
    row = br.sell_row_for(obs(), T, NOW)
    assert row["price"] == 178000 and row["independent_sources"] == 1
    r = _classify([row])
    assert r["class"] == "C" and r["net_profit"] == 178000 - 150000 - 1800


def test_期限切れ_参考価格_型番不一致は価格選択に渡らず情報不足():
    o = obs()
    assert br.sell_row_for(o, T, NOW + timedelta(hours=30)) is None
    assert br.sell_row_for(o, dict(T, model_number="MG000J/A"), NOW) is None
    r = _classify([r for r in [br.sell_row_for(o, T, NOW + timedelta(hours=30))] if r])
    assert r["class"] == "D" and r["net_state"] == pc.NOT_COMPUTABLE


# ---- 根拠URLのドメイン照合・URLと商品の対応・取得許可と保存許可の分離 -------------------------------------------
def _list_row(**kw):
    o = obs(page(anchor(5, PRO_S, "178,000円", item=False)))[0]
    o.update(kw)
    return o


def test_list_row_uniqueでも_一覧URLのドメインが店舗マスターと違えば使わない():
    ok = _list_row()
    assert ok["evidence"] == "list_row_unique" and br.executable_price([ok], T, NOW)["price"] == 178000
    other = _list_row(url="https://evil.example/iphone")
    assert br.executable_price([other], T, NOW) is None
    assert br.independent_sources([other], T, NOW)["reasons"]["src_kaitori_rudeya#0"] == "list_url_domain_mismatch"


def test_商品詳細URLが店舗マスターの形でなければ使わない_別ドメイン_別パス():
    for bad in ("https://evil.example/product/item/1", "https://kaitori-rudeya.com/other/1", "https://kaitori-rudeya.com.evil.example/product/item/1"):
        o = obs()[0]
        o["url"] = bad
        assert br.executable_price([o], T, NOW) is None, bad
        assert br.independent_sources([o], T, NOW)["count"] == 0


def test_同じ商品詳細URLが違う型番に付いていれば_どちらも使わない():
    a, b = obs()[0], obs()[1]                         # シルバー MG854J/A と オレンジ MG864J/A
    b["url"] = a["url"]                               # URL と商品の対応が崩れた
    assert br.conflicting_item_urls([a, b]) == {a["url"]}
    assert br.executable_price([a, b], T, NOW) is None
    assert br.independent_sources([a, b], T, NOW)["count"] == 0


def test_取得日時と有効期限の整合_24時間を超える有効期限は認めない():
    o = obs()[0]
    assert br.is_current(o, NOW)
    o2 = dict(o, valid_until=(NOW + timedelta(hours=48)).isoformat())
    assert br.current_reason(o2, NOW) == "valid_until_beyond_policy" and br.executable_price([o2], T, NOW) is None


def _ledger(**kw):
    e = {"source_id": br.SOURCE_ID, "official_domains": ["kaitori-rudeya.com"], "fetch_allowed": True, "internal_use_allowed": True,
         "storage_allowed": True, "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
         "evidence_urls": ["https://kaitori-rudeya.com/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
         "expires_at": "2099-01-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return {"schema": "publication_ledger/1", "sources": [e]}


def test_取得の許可と保存の許可は別_取得できても保存の許可が無ければ何も書かない(tmp_path):
    fetch = lambda u: (HTML, "")                                         # noqa: E731
    r = br.fetch_shop(fetch=fetch, now=NOW, ledger=_ledger(storage_allowed=False))
    assert r["ok"] and r["storable"] is False and r["observations"]       # 取得して内部で使うことはできる
    out = tmp_path / "rudeya.json"
    assert br.persist(out, r, _ledger(storage_allowed=False), NOW) == {"stored": 0, "suppressed_not_storable": len(r["observations"])}
    assert not out.exists()                                                # 価格・URL・商品をファイルに残さない
    r2 = br.fetch_shop(fetch=fetch, now=NOW, ledger=_ledger())
    assert r2["storable"] is True and br.persist(out, r2, _ledger(), NOW)["stored"] == len(r2["observations"]) and out.exists()


def test_取得の許可が無ければ取得しない_保存の許可だけあっても同じ(tmp_path):
    called = []
    r = br.fetch_shop(fetch=lambda u: called.append(u) or (HTML, ""), now=NOW, ledger=_ledger(fetch_allowed=False))
    assert not r["ok"] and r["error"] == "fetch_not_permitted" and called == []
    assert br.persist(tmp_path / "x.json", {"observations": obs()}, _ledger(fetch_allowed=False), NOW)["stored"] == 0


# ---- 一覧の行の根拠URL: 公式の一覧ページの許可パスだけ ----
import pytest  # noqa: E402


@pytest.mark.parametrize("url,reason", [
    ("https://kaitori-rudeya.com/", "list_url_path_not_allowed"),                         # トップページ
    ("https://kaitori-rudeya.com/about", "list_url_path_not_allowed"),                    # 同一ドメインの無関係なページ
    ("https://kaitori-rudeya.com/camera", "list_url_path_not_allowed"),                   # 別カテゴリの一覧
    ("https://kaitori-rudeya.com/iphone?page=2", "list_url_path_not_allowed"),            # クエリつき（許可パスの完全一致ではない）
    ("https://kaitori-rudeya.com/iphone#x", "list_url_path_not_allowed"),
    ("https://kaitori-rudeya.com/product/item/6259", "list_url_is_item_page"),            # 商品詳細ページは一覧の行の根拠ではない
    ("http://kaitori-rudeya.com/iphone", "list_url_domain_mismatch"),                     # HTTPS でない
    ("https://evil.example/iphone", "list_url_domain_mismatch"),
    ("https://kaitori-rudeya.com.evil.example/iphone", "list_url_domain_mismatch"),
])
def test_一覧の行は_許可された公式の一覧ページ以外では根拠にしない(url, reason):
    o = _list_row(url=url)
    assert br.evidence_reason(o) == reason and br.executable_price([o], T, NOW) is None
    assert br.independent_sources([o], T, NOW)["count"] == 0


def test_正規の一覧ページの行は使え_別カテゴリの行は使わない():
    ok = _list_row()
    assert br.evidence_reason(ok) is None
    assert br.evidence_reason(_list_row(name="Canon EOS R5 Mark II")) == "list_category_mismatch"      # iPhone の一覧に無い名前


def test_別型番へ同じ商品詳細URLが付くと_どちらも使わない_一覧内の型番の重複も使わない():
    a, b = obs(page(anchor(7, PRO_S, "178,000円"), anchor(7, PRO_O, "175,000円")))[:2]
    assert br.executable_price([a, b], T, NOW) is None
    l1 = _list_row()
    l2 = dict(l1, price=177000)                                                          # 同じ一覧・同じ取得時刻で同じ型番が2行
    assert br.executable_price([l1, l2], T, NOW) is None
    assert br.independent_sources([l1, l2], T, NOW)["reasons"]["src_kaitori_rudeya#0"] == "list_model_duplicated"
    assert br.executable_price_by_storage([l1, l2], "iPhone 17 Pro", "256GB", NOW) is None


def test_台帳の公式ドメインと取得先が違えば_取得も保存もしない(tmp_path):
    led = _ledger(official_domains=["other.example"])
    called = []
    r = br.fetch_shop(fetch=lambda u: called.append(u) or (HTML, ""), now=NOW, ledger=led)
    assert not called and r["error"] == "url_not_in_ledger_domains"
    out = tmp_path / "o.json"
    res = br.persist(out, {"observations": obs()}, led, NOW)
    assert res["stored"] == 0 and not out.exists()
    mixed = obs() + [dict(obs()[0], url="https://evil.example/product/item/1")]
    assert br.persist(out, {"observations": mixed}, _ledger(), NOW)["stored"] == 0 and not out.exists()    # 食い違う観測があれば全体を保存しない
