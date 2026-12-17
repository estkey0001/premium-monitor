# -*- coding: utf-8 -*-
"""発見の入口（RSS・Atom・サイトマップ・サイトマップインデックス・商品一覧・JSON-LD・CSV・手動 URL・API）。合成の本文だけで動く。"""
import time

from src.market import discovery_inputs as di

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>
<item><title>新型カメラ 2027年2月6日 発売決定</title><link>https://maker.example/news/1</link><pubDate>2026-12-10</pubDate></item>
<item><title>会社概要の更新</title><link>https://maker.example/news/2</link></item>
<item><title>予約・抽選販売のお知らせ</title><link>https://maker.example/news/3</link></item><item><title>リンク無し</title></item></channel></rss>"""
ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>限定モデル 再販のお知らせ</title>
<link rel="alternate" href="https://maker.example/a/1"/><updated>2026-12-11T09:00:00Z</updated></entry>
<entry><title>名前だけ</title></entry></feed>"""
SITEMAP = """<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://maker.example/product/101</loc><lastmod>2026-12-01</lastmod></url><url><loc>https://maker.example/about</loc></url>
<url><loc>https://maker.example/goods/202</loc></url></urlset>"""
INDEX = """<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>https://maker.example/s1.xml</loc></sitemap>
<sitemap><loc>https://maker.example/s2.xml</loc></sitemap></sitemapindex>"""
LD = """<html><head><script type="application/ld+json">{"@context":"https://schema.org","@graph":[
{"@type":"Product","name":"テストカメラ A","brand":{"@type":"Brand","name":"テスト社"},"mpn":"MPN-1","sku":"SKU-1","gtin13":"4901234567894",
 "offers":{"@type":"Offer","price":"123,000","priceCurrency":"JPY","availability":"https://schema.org/InStock","itemCondition":"https://schema.org/NewCondition","url":"/p/a","priceValidUntil":"2027-01-31"}},
{"@type":"Product","name":"テストカメラ B","offers":[{"@type":"Offer","price":99800,"priceCurrency":"JPY"},{"@type":"Offer","price":"abc"}]},
{"@type":"Product","name":"テスト範囲商品","offers":{"@type":"AggregateOffer","lowPrice":"80000","highPrice":"95000","priceCurrency":"JPY"}},
{"@type":"BreadcrumbList","itemListElement":[]}]}</script>
<script type="application/ld+json">{ 壊れた JSON </script>
<script type="application/ld+json">{"@type":"ItemList","itemListElement":[{"@type":"ListItem","item":{"@type":"Product","name":"リスト内の商品","offers":{"price":5000}}}]}</script>
</head><body>
<script type="application/ld+json">[{"@type":["Product","Thing"],"name":"配列の型","gtin":"4901234567894","offers":{"price":123000}}]</script></body></html>"""
LIST = """<ul><li class="product-item"><a href="/item/1"><span>テスト商品 一号 256GB</span><span class="price">¥12,800</span></a></li>
<div class="goods-card"><a href="https://maker.example/item/2">テスト商品 二号</a><p>価格 34,500円 発売日 2027年3月1日</p></div>
<li class="product-item"><a href="/item/3">価格なしの商品</a>
<li class="other"><a href="/x">無関係</a></li>"""
CSV = "商品名,型番,JAN,購入価格,購入先URL,商品状態,確認日時,発売日\nテスト機 一,T-1,4901234567894,\"12,000\",https://shop.example/1,新品,2026-12-17T10:00:00+09:00,2027-01-05\n,X,,,,,,\nテスト機 二,T-2,,abc,https://shop.example/2,中古,,\n"


def test_RSSとAtomは発表の信号にする_商品名や価格を推測しない():
    r = di.parse_feed(RSS, source_id="maker")
    assert [s["signal_type"] for s in r] == ["announcement", "announcement_unmatched", "announcement"] and r[0]["release_date"] == "" or r[0]["release_date"] == "2026-12-10"
    assert r[0]["price"] is None and r[0]["url"] == "https://maker.example/news/1" and "発売" in r[0]["availability"]
    a = di.parse_feed(ATOM, source_id="maker")
    assert len(a) == 1 and a[0]["url"] == "https://maker.example/a/1" and a[0]["signal_type"] == "announcement"


def test_サイトマップとインデックス():
    p = di.parse_sitemap(SITEMAP)
    assert p["is_index"] is False and len(p["urls"]) == 3
    assert [s["url"] for s in di.sitemap_signals(p, source_id="m")] == ["https://maker.example/product/101", "https://maker.example/goods/202"]
    i = di.parse_sitemap(INDEX)
    assert i["is_index"] is True and i["sitemaps"] == ["https://maker.example/s1.xml", "https://maker.example/s2.xml"] and i["urls"] == []


def test_JSON_LD_複数商品_Offer_AggregateOffer_壊れたブロック_graph_配列():
    s = di.parse_jsonld(LD, base_url="https://maker.example/", source_id="m")
    by = {x["name"]: x for x in s}
    a = by["テストカメラ A"]
    assert (a["jan"], a["mpn"], a["sku"], a["price"], a["brand"], a["condition"], a["availability"]) == ("4901234567894", "MPN-1", "SKU-1", 123000, "テスト社", "new", "InStock")
    assert a["url"] == "https://maker.example/p/a" and a["price_valid_until"] == "2027-01-31"
    b = [x for x in s if x["name"] == "テストカメラ B"]
    assert sorted(x["price"] for x in b if x["price"]) == [99800] and any(x["price"] is None for x in b)      # 数値でない価格は読まない
    r = by["テスト範囲商品"]
    assert r["price"] is None and r["price_range"] == {"low": 80000, "high": 95000}                              # 範囲は価格を決めない
    assert "リスト内の商品" in by and by["リスト内の商品"]["price"] == 5000                                         # ItemList 内
    assert by["配列の型"]["jan"] == "4901234567894"                                                               # 型が配列・本文末尾のブロック


def test_商品一覧_壊れたHTMLでも読めた分だけ():
    s = di.parse_product_list(LIST, base_url="https://maker.example/", source_id="m")
    by = {x["name"]: x for x in s}
    assert by["テスト商品 一号 256GB"]["price"] == 12800 and by["テスト商品 一号 256GB"]["url"] == "https://maker.example/item/1"
    two = next(x for x in s if x["url"].endswith("/item/2"))
    assert two["price"] == 34500 and two["release_date"] == "2027-03-01"
    assert not any("無関係" in x["name"] for x in s)


def test_CSV_日本語の列名_名前の無い行と不正な価格():
    s = di.parse_csv(CSV, source_id="manual")
    assert [x["name"] for x in s] == ["テスト機 一", "テスト機 二"]
    assert s[0]["price"] == 12000 and s[0]["jan"] == "4901234567894" and s[0]["release_date"] == "2027-01-05" and s[0]["observed_at"].startswith("2026-12-17")
    assert s[1]["price"] is None and s[1]["condition"] == "中古"


def test_手動URLとAPI():
    m = di.from_manual_urls(["https://a.example/p/1", "  ", "javascript:alert(1)", "ftp://x"])
    assert [x["url"] for x in m] == ["https://a.example/p/1"] and m[0]["signal_type"] == "url_only"
    a = di.parse_api_json({"data": {"items": [{"title": "API商品", "cost": "1,500", "ean": "4901234567894"}, {"title": ""}]}}, items_path="data.items",
                          mapping={"name": "title", "price": "cost", "jan": "ean"}, source_id="api")
    assert len(a) == 1 and a[0]["price"] == 1500 and a[0]["jan"] == "4901234567894"


def test_XMLの外部実体_壊れたXML_巨大入力は読まない():
    xxe = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><rss><channel><item><title>&x;</title><link>https://a</link></item></channel></rss>'
    assert di.parse_feed(xxe) == [] and di.parse_sitemap(xxe)["urls"] == []
    assert di.parse_feed("<rss><channel><item>") == [] and di.parse_sitemap("<<<")["urls"] == []
    assert di.parse_feed("x" * (di.MAX_BYTES + 1)) == []


def test_処理速度_1万行のサイトマップとCSV():
    big = "<urlset>" + "".join(f"<url><loc>https://m.example/product/{i}</loc></url>" for i in range(10000)) + "</urlset>"
    t = time.time()
    assert len(di.parse_sitemap(big)["urls"]) == 10000
    rows = "商品名,JAN,購入価格\n" + "".join(f"商品{i},4901234567894,{1000+i}\n" for i in range(10000))
    assert len(di.parse_csv(rows)) == 10000
    assert time.time() - t < 5


def test_対応形式の一覧():
    assert len(di.FORMATS) == 10 and {"rss", "atom", "xml_sitemap", "sitemap_index", "product_list", "jsonld_product", "jsonld_offer", "csv", "manual_url", "official_api_json"} == set(di.FORMATS)


def test_全角の価格_RFC822日付_JANのチェックディジット():
    from src.market import discovery_inputs as di
    assert di._price("１２，８００円") == 12800 and di._price("¥20,800") == 20800 and di._price("価格未定") is None
    assert di._date("Thu, 17 Dec 2026 09:00:00 +0900") == "2026-12-17" and di._date("2026-12-17") == "2026-12-17" and di._date("不明") == ""
    assert di.valid_jan("4901234567894") and not di.valid_jan("4901234567895") and not di.valid_jan("123")
