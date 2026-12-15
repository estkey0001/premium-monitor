# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

from src.collectors import buyback_rudeya_items as br

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)


def rows(*items):
    return "<html><body>" + "".join(
        f"<div>新品</div><div>{n}</div><div>買取価格</div><div>{p}</div>" for n, p in items) + "</body></html>"


HTML = rows(("iPhone 17 Pro 256GB シルバー MG854J/A 未開封 SIMフリー", "178,000円"),
            ("iPhone 17 Pro 256GB コズミックオレンジ MG864J/A 未開封 SIMフリー", "175,000円"),
            ("iPhone Air 256GB ライトゴールド MG294J/A 未開封 SIMフリー", "135,500円"),
            ("iPhone 16 Pro Max 256GB desert 金 Apple MYWJ3J/A 未開封 SIMフリー", "150,000円"),     # 形式が違う行は読まない
            ("iPhone 17 256GB ブラック MG674J/A 未開封 SIMフリー", "価格はお問い合わせ"),            # 価格が読めない行は読まない
            ("iPhone 17 256GB ホワイト MG684J/A 中古 SIMフリー", "100,000円"))                       # 中古・未開封でない行は読まない


def test_商品単位_型番_容量_色_条件を読む_読めない行は推測しない():
    items = br.parse_items(HTML)
    assert [i["model_number"] for i in items] == ["MG854J/A", "MG864J/A", "MG294J/A"]
    assert items[0] == {"name": "iPhone 17 Pro", "storage": "256GB", "color": "シルバー", "model_number": "MG854J/A",
                        "condition": "new_unopened", "sim_free": True, "price": 178000}


def test_サイトの更新日時_取得日時_価格保証を別々に持つ_更新日時が無ければNoneのまま():
    obs = br.observations(br.parse_items(HTML), NOW)
    o = obs[0]
    assert o["site_updated_at"] is None and o["fetched_at"] == NOW.isoformat(timespec="seconds")
    assert o["valid_until"] == (NOW + timedelta(hours=24)).isoformat(timespec="seconds")
    assert "期限の日時の記載なし" in o["price_guarantee"] and o["price_type"] == "BUYBACK_CASH" and o["region"] == "domestic"


def test_週次の取得で24時間を超えた価格は現在の利益確定に使わない():
    o = br.observations(br.parse_items(HTML), NOW)[0]
    assert br.is_current(o, NOW + timedelta(hours=23)) and not br.is_current(o, NOW + timedelta(hours=25))
    assert not br.is_current({}, NOW)


def test_色で価格が違う容量の実行可能価格は最も低い色():
    obs = br.observations(br.parse_items(HTML), NOW)
    assert br.executable_price_by_storage(obs, "iPhone 17 Pro", "256GB") == 175000
    assert br.executable_price_by_storage(obs, "iPhone 17 Pro", "512GB") is None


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


def test_独立した2社目は運営会社が判明し商品単位で根拠があり_同じ運営会社でない行だけ数える():
    a = {"source_id": "kaitori_shouten", "url": "https://x/1", "model_number": "MG854J/A", "price": 178000}
    b = {"source_id": "src_kaitori_rudeya", "operator": br.OPERATOR, "url": br.URL, "model_number": "MG854J/A", "price": 178000}
    c = {"source_id": "kaitori_itchome", "url": "https://1-chome.com/", "name": "iPhone 17 Pro", "price": 178000}     # 運営会社不明
    d = {"source_id": "kaitori_shouten", "url": "https://x/2", "model_number": "MG864J/A", "price": 175000}          # 同じ運営会社
    assert br.independent_sources([a])["count"] == 1
    r = br.independent_sources([a, b, c, d])
    assert r["count"] == 2 and r["reasons"]["kaitori_itchome"] == "operator_unknown"
    assert br.independent_sources([a, d])["count"] == 1
    assert br.independent_sources([dict(b, url="")])["reasons"]["src_kaitori_rudeya"] == "no_evidence_url"


def test_一覧ページには更新日時が無いと実ページで確認した_取得日時で代用しない():
    obs = br.observations(br.parse_items(HTML), NOW)
    assert all(o["site_updated_at"] is None for o in obs)
