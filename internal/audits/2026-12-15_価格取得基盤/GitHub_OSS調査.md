# Phase 3 OSS 調査（価格監視・在庫監視システムへの応用）

調査日: 2026-12-15 / 方法: GitHub API（gh api）で実在・所有者・ライセンス・最終コミットを確認し、各リポジトリを浅くクローン（`research/repos/<名前>/src`）して実ソースとテストを読んだ。**取得したコードは一切実行していない**（読むだけ）。PyPI の JSON でホイール・依存・対応 Python を確認。現行システム（`pmd`）は読み取りのみ。

## 0. 先に結論（取り込む価値のある小さな部品・優先順）

| 順位 | 部品 | 種類 | 依存 |
|---|---|---|---|
| 1 | robots.txt 判定を **Protego（0.7.0 固定）** に差し替える（`src/collectors/robots_checker.py` の判定部分のみ） | 依存1つ追加（純Python・13KB・依存0） | 追加 |
| 2 | **価格文字列の厳格パーサー**（数字の連結を禁止し、価格が複数あれば `price_ambiguous` で止める）。price-parser のテスト事例の設計を参考に自作 | 自作（依存追加なし） | なし |
| 3 | **JSON-LD の寛容な抽出**（CDATA・コメントの枠、無効なエスケープの修復、`offers` の走査）。extruct の `jsonld.py` の考え方を自作（BSD-3 なので帰属表示つきで一部流用も可） | 自作 | なし |

次点（今回は見送り、メモ）: URL 正規化の一本化（クエリの並べ替え・追跡パラメータ除去。w3lib の `canonicalize_url` の考え方）／`pydantic` の `Field(gt=0)`・`Literal` による取得結果モデルの検証強化。

---

## 1. 現行システムを読んで確認した事実（重複判断の根拠）

- `src/collectors/polite.py` + `robots_checker.py` + `rate_limiter.py`: robots 判定は標準ライブラリ `urllib.robotparser.RobotFileParser`。同一ドメイン間隔は最低60秒、`ShopCutoff` が実行内の連続失敗で取得元を打ち切る。5xx・到達不能は「禁止扱い」（RFC 9309）。
- **事実1（実測）**: 標準ライブラリの robotparser は `*` と `$` のワイルドカードを解釈しない。Python 3.13.5 で `Disallow: /*/private` と `Disallow: /*.pdf$` を与え、`/x/private`・`/f.pdf` が **許可（True）と判定された**（本来は禁止）。= 取りすぎる方向の誤り。
- **事実2（実測、現行ロジックを同じ正規表現で再現）**: `src/pipeline/normalizer.py` の `parse_price` は「数字とカンマ以外を全部捨てて連結」する。`"189,800円（税込） 送料無料 3日以内発送"` → **1898003**、`"¥189,800 ポイント10%還元"` → **18980010**、`"通常 198,000円 → 189,800円"` → **198000189800**。いずれも「100円〜1億円」の範囲検査をすり抜けうる（最初の2つ）か、桁違いで落ちる。呼び出し元は46か所。同ファイルの `parse_price_multiple` は `¥…`／`…円` の形だけを拾うので安全側。
- **事実3**: `normalize_url` が `src/tcg/lottery/pipeline.py:147` と `src/collectors/tcg/runcache.py:30` に同一内容で2つある。クエリの並べ替えも追跡パラメータ除去もしない。
- **事実4**: `src/models/observation.py` の pydantic モデルは `price: int`（下限なし）、`status`/`price_type` は `str`（`Literal` でない）。`field_validator`・`ConfigDict` は使っていない。
- **事実5**: `src/pipeline/normalizer.py::extract_json_ld` は正規表現＋`json.loads`で、失敗したブロックは黙って捨てる（`continue`）。`@graph`・`offers` の走査はしていない。
- **事実6**: 価格の異常値は `src/tcg/market_prices.py::_outlier_split`（中央値の0.4〜3.0倍、`premium.OUTLIER_LOW/HIGH_RATIO`）と `quality_checker._check_price_anomalies`（0円・10億円以上）。同一商品・同一取得元の**前回値との変化率**の検査は見当たらない（`api_runtime.py` に待ち時間つきの遮断機能はある）。
- **事実7**: `src/collectors/base.py` の再試行は固定間隔 `[30,60,120]` 秒で `Retry-After` を見ない（`api/api_runtime.py::retry_with_backoff` / `parse_retry_after` は見る）。429 は再試行対象。
- 商品名の照合: `src/research/tcg_refresh.py::normalize_product`（NFKC＋括弧除去）、`src/collectors/camera_rudeya.py::identity_ok`（JAN 一致＋含む語／除く語）、`src/discovery/engine/extract/evidence.py::jan_ok`（EAN-13 のチェックデジット）。**JAN を主キーにして語で絞る設計で、類似度は使っていない**（この方針を維持すべき）。
- Playwright は9か所で `p.chromium.launch(headless=True)`。リソースの遮断（`page.route`）は未使用。
- キャッシュ: 実行内の `runcache`（同一 URL を2回取らない）のみ。HTTP の ETag／If-Modified-Since は未使用。
- 依存: `lxml>=5,<6`、`requests`、`beautifulsoup4`、`pydantic>=2.5,<3`、`playwright>=1.40,<2`。CI は Python 3.11（`requirements` の表記は 3.10+）。

---

## 2. 指定候補の評価

各項目の「参照 SHA」は `git rev-parse HEAD`（浅いクローンの先頭）。ライセンスは LICENSE ファイルの冒頭を確認。

### 2-1. dgtlmoon/changedetection.io
- URL: https://github.com/dgtlmoon/changedetection.io ／ 所有者 dgtlmoon（移管なし）／ SHA `51353b066014ac27e7c05bbc5abdba88c27cde66`（2026-12-14）／ 最新リリース 0.71.3 ／ 保守: 活発（星 3.6万）
- ライセンス: **Apache-2.0**（LICENSE 全文を確認）。コード流用は帰属表示・NOTICE の扱いを守れば可。
- 見たファイル: `changedetectionio/processors/restock_diff/processor.py`（`get_itemprop_availability`、`_deduplicate_prices`、`run_changedetection`）、`restock_diff/__init__.py`（`Restock.parse_currency`、`get_price_change_percent`）、`restock_diff/pure_python_extractor.py`、`processors/base.py::get_raw_document_checksum`、`worker.py`（`consecutive_filter_failures`）、`processors/text_json_diff/processor.py::FilterNotFoundInResponse`。テスト: `tests/restock/test_restock.py`、`tests/test_automatic_follow_ldjson_price.py`（`test_bad_ldjson_is_correctly_ignored`）、`tests/test_filter_failure_notification.py`。
- 実装の要点:
  - HTML 構造変更の検知: 生 HTML の MD5 が前回と同じなら処理を飛ばす（`checksumFromPreviousCheckWasTheSame`）。CSS/XPath の抽出対象が見つからない場合は `FilterNotFoundInResponse` を投げ、**連続失敗の回数が閾値に達したときだけ通知**し、成功で0に戻す。「レイアウトが変わったかも」という警告文をエラーとして残す。
  - 価格抽出: extruct で JSON-LD／microdata／OpenGraph を取り、jsonpath で `price|currency|availability` を拾う。**価格が複数種類あれば例外 `MoreThanOnePriceFound` で止める**（推測しない）。`['$159','159',159]` のような同一値の表記ゆれは `_deduplicate_prices` で束ねてから数える。
  - `parse_currency`: 小数のカンマ（"39,99"）とカンマ区切り千位（"1,299"）の判別、インドの桁区切りなどをテストで固めている（Issue #4493 の回帰対策）。
  - 前回との価格変化率 `get_price_change_percent`（前回値が0・非数なら None）。
  - ETag／If-Modified-Since は**使っていない**（grep で確認。ETag は自前の skin 配信のみ）。
- 適用先: 構造変更検知 → 各コレクターの「パース失敗の連続回数」台帳（現行の `ShopCutoff` は実行内のみ）。価格の複数候補 → `price_ambiguous` の考え方（順位2）。
- 改善見込み: 「0件取得が続いたら構造変更の疑い」を取得元ごとに数えれば、`camera_rudeya.build_rows` の `structure_changed` 判定（機種が全部見つからない）を他のコレクターにも横展開できる。
- 既存実装との重複: 部分的に重複（`structure_changed`・`ShopCutoff`・`parse_price_multiple`）。
- 依存の軽さ: **重い**（Flask 系など依存73、wheel 6MB、Python>=3.11）。パッケージとしては導入しない。
- 判断: **見送り（コードは導入せず、設計だけ参考）**。理由: 大規模アプリ全体で、部品として切り出せない。参考にする設計は「連続失敗の閾値で通知」「複数価格は決めない」「生ドキュメントのハッシュで再処理を省く」。
- 注意: 生ドキュメントのハッシュが同じ＝再処理を省く、は鮮度の偽装にならないよう `observed_at` を更新しないこと（`CLAUDE.md` の鮮度ルール）。

### 2-2. scrapy/scrapy
- URL: https://github.com/scrapy/scrapy ／ SHA `d890731bd74d2da560df5d1e77e7004400fc1e82`（2026-12-03）／ 最新 2.20.0 ／ 保守: 活発
- ライセンス: **BSD-3-Clause**（LICENSE 確認）。
- 見たファイル: `scrapy/extensions/throttle.py`（`AutoThrottle._adjust_delay`）、`scrapy/downloadermiddlewares/httpcache.py`（`RFC2616Policy.is_cached_response_fresh`／`_set_conditional_validators`／`is_cached_response_valid`）、`downloadermiddlewares/retry.py`、`downloadermiddlewares/robotstxt.py`（`_robots_error`）、`scrapy/robotstxt.py`（`ProtegoRobotParser`）。テスト: `tests/test_extension_throttle.py`、`tests/test_downloadermiddleware_httpcache.py`、`tests/test_downloadermiddleware_retry.py`、`tests/test_downloadermiddleware_robotstxt.py`。
- 実装の要点:
  - AutoThrottle: 目標遅延 = 応答遅延 / 目標並列数、新遅延 = `max(target, (旧+target)/2)` を `[最小, 最大]` に収める。**200 以外の応答では遅延を縮めない**（エラーページは小さく速く、縮める方向に誤作動するため）。
  - HTTP キャッシュ: 期限切れなら `Last-Modified`→`If-Modified-Since`、`ETag`→`If-None-Match` を付け、304 なら保存済み応答を使う。**5xx のときは `must-revalidate` が無ければ保存済み応答を使う**。
  - robots.txt の取得に失敗すると**パーサーを None にして許可扱い**（`_robots_error` → `self._parsers[origin] = None`）。これは現行 `polite.py`（到達不能は取得しない）より緩く、**真似してはいけない**。
- 適用先: 「応答が遅い・エラーが出たら間隔を伸ばす（縮めない）」→ `polite_wait`。条件付き GET → 要検討（下の requests-cache 参照）。
- 既存実装との重複: 間隔は固定60秒以上で十分に保守的。AutoThrottle は 60 秒下限を前提にすると発動条件（遅延 > 60 秒×目標並列数）にまず達しない。
- 依存の軽さ: Scrapy 全体は依存41・Python>=3.11・Twisted 前提。**フレームワーク置換になるため導入しない**。
- 判断: **見送り（設計の参考のみ）**。得られる教訓2点は記録: (a) エラー応答で間隔を縮めない、(b) robots 取得失敗で許可に倒さない（現行が正しい）。

### 2-3. scrapy-plugins/scrapy-playwright
- URL: https://github.com/scrapy-plugins/scrapy-playwright ／ SHA `dd0fd4596ef2fe84bb916438d0059485455b2ec0`（2026-12-08）／ 0.0.48 ／ 保守: 継続（Scrapy 前提）
- ライセンス: **BSD-3-Clause**（Copyright 2020 Eugenio Lacuesta）。
- 見たファイル: `scrapy_playwright/handler.py`（`PLAYWRIGHT_ABORT_REQUEST` の読み込み〜`_make_request_handler` 内の `abort_request` → `route.abort()` と統計 `playwright/request_count/aborted`）、`scrapy_playwright/headers.py`、`tests/tests_asyncio/test_playwright_requests.py`。
- 実装の要点: ページ内の各リクエストを述語関数で判定し、画像・フォント・メディア等を `route.abort()` で止める。遮断した件数を統計に残す。ブラウザごとの context を再利用する。
- 適用先: 現行の9か所の `p.chromium.launch(headless=True)`（`buyback_janpara.py` など）。**ページの副リソース（画像・フォント・メディア）を止めるだけ**で、相手サーバーへの負荷と取得時間を減らせる（`polite.py` の方針に反しない。むしろ礼儀正しい）。
- 既存実装との重複: なし（未実装）。
- 依存の軽さ: scrapy 依存になるため**導入しない**。同等の処理は playwright-python の `page.route("**/*", handler)`＋`route.abort()`、`request.resource_type`（`playwright/_impl/network.py` の `resource_type`、`abort`）で数行で書ける。
- 判断: **見送り（アイデアのみ採用候補）**。「リソース遮断の共通ヘルパー」を `polite.py` 近くに置く案は、今回の3つには入れない（効果は取得時間の短縮で、正確性の改善ではないため）。
- 注意: 遮断の対象は画像等の副リソースに限る。ログイン・CAPTCHA・ボット対策に関わるスクリプトの遮断や UA／指紋の改変は**禁止**。

### 2-4. scrapy/protego
- URL: https://github.com/scrapy/protego ／ SHA `637906185b2a54bb5cb2695d1cabf5188d83461e`（master、2026-12-01）／ GitHub タグ 0.7.0（PyPI 0.7.0 は 2026-09-21）／ 保守: 継続
- ライセンス: **BSD-3-Clause**（LICENSE 確認）。
- 見たファイル: `src/protego/_protego.py`（`Protego.parse`、`_get_matching_rule_set`、`can_fetch`、`crawl_delay`、`request_rate`、`sitemaps`）、`_urlpattern.py`（`*`・`$` を含む `_URLPattern`、優先度＝パターン長）、`_ruleset.py`（`applies_to`＝ユーザーエージェントの境界つき部分一致、`finalize_rules` で長い規則を優先し同じ長さなら allow 優先）。テスト: `tests/test_on_google_spec.py`（`test_path_matching`、`test_record_precedence`、`test_user_agent_boundary_matching`）、`tests/test_protego.py`（`test_crawl_delay`、`test_allowed_wildcards`、`test_wildcard_rule_in_a_rule_set_with_plain_rules`）。
- 実装の要点: Google の仕様（RFC 9309 相当）に沿い、**ワイルドカード `*`／行末 `$`、最長一致、Allow 優先、UA 名の境界つきマッチ**を実装。Crawl-delay・Request-rate・Sitemap も取れる。**HTTP の状態（4xx/5xx）の扱いは持たない**（本文を渡すだけ）。
- 適用先: `src/collectors/robots_checker.py`（`_fetch_parser` で本文を取った後の `parser.parse` と `can_fetch`、`get_crawl_delay`）。HTTP 状態の分類（loaded／not_found／unknown）と `polite.robots_block_reason` は**現行のまま維持**。UA は `ROBOTS_AGENT` の名前部分（`PremiumMonitor`）を渡す。
- 導入による改善: 事実1のとおり、標準ライブラリは `Disallow: /*.pdf$` 等を無視して**許可側に誤る**。公開サイトに対する規約遵守（`CLAUDE.md` の絶対禁止事項）の正確さが上がる。
- 既存実装との重複: 部分的に重複するが、現行は欠陥あり（ワイルドカード未対応）。
- 依存の軽さ: **純Python、ホイール 13KB、依存 0**。PyPI 0.7.0 は Python>=3.10。**注意: GitHub の master は 2026-10-20 に Python 3.10 を切り捨てた（`pyproject.toml` が >=3.11）ため、`protego==0.7.0` に固定**する。CI は 3.11 なのでどちらでも動くが、`requirements.txt` は 3.10+ 表記と整合させる。
- 判断: **採用（順位1）**。ライブラリのまま使うので転載の問題は無い（BSD-3 の著作権表示は配布物に含める）。
- 実装メモ（作業時）: 既存の robots 判定テストに「`/*/private`・`/*.pdf$`・`Allow` と `Disallow` の長さ競合・`PremiumMonitor/1.0` 向けの規則」を追加して、差し替え前後で期待値が変わることを確認する。

### 2-5. microsoft/playwright-python
- URL: https://github.com/microsoft/playwright-python ／ SHA `8473978e6b031c94b8b969933c1ad61a1cb42f39`（2026-12-14）／ v1.66.0 ／ 保守: 非常に活発
- ライセンス: **Apache-2.0**（LICENSE 確認）。
- 見たファイル: `playwright/_impl/network.py`（`Request.resource_type`、`Route.abort`）、`playwright/_impl/page.py`（`route`／`route_from_har`）、`playwright/_impl/errors.py`（`Error`／`TimeoutError`）。テスト: `tests/async/page/test_page_route.py`、`tests/async/page/test_page_event_network.py`（`resource_type`・失敗リクエスト）。
- 適用先: 失敗原因の分類（`TimeoutError` と `Error` の区別、`request.failure` の文字列から DNS 失敗・接続拒否を判定）。現行の `playwright_error` 1種に丸める分類を細分化できる。リソース遮断は 2-3 参照。
- 既存実装との重複: すでに依存済み（`playwright>=1.40,<2`）。新規導入なし。
- 依存の軽さ: ホイール約 50MB（ブラウザ本体は別途）。既存。
- 判断: **採用済み（追加の導入なし）**。小改善（失敗の細分類・副リソース遮断）は別件で検討。

### 2-6. scrapinghub/extruct
- URL: https://github.com/scrapinghub/extruct ／ SHA `d24f5414fd32c874989492ebd04cb1deb6d7d04e`（master、2026-10-15）／ **PyPI の最新は 0.18.0（2024-11-08）**で、master の `VERSION` も 0.18.0 のまま ／ 保守: 低頻度だが生きている
- ライセンス: **BSD-3-Clause**（LICENSE 確認）。
- 見たファイル: `extruct/jsonld.py`（`_repair_escapes`、`_strip_framing`、`_repair_quotes`、`_iter_jsonld`、`JsonLdExtractor`）、`extruct/_extruct.py::extract`（`syntaxes=['json-ld','microdata','opengraph',…]`、`errors='strict'|'log'|'ignore'`）、`extruct/uniform.py`。テスト: `tests/test_jsonld.py`（`test_jsonld_with_comments`、`test_jsonld_with_cdata_section`、`test_jsonld_with_invalid_escapes`、`test_jsonld_with_unescaped_quotes`、`test_framing_does_not_touch_slashes_in_values`）。
- 実装の要点: JSON-LD のスクリプトを lxml で取り出し、HTML コメント・CDATA・JS の行コメントの「枠」を端の行だけ剥がし、JS 由来の無効なエスケープ（`\'`、`\x27`）を直し、値の中の引用符の未エスケープまで回復して `json.loads`。値の中の `//` は壊さない（テストあり）。
- **注意**: 上記の修復群は 2026-09-27 のコミット（`dc3bf7d` 等）で入ったもので、**PyPI 0.18.0 より新しい（未リリース）**。`pip install extruct` では手に入らない可能性が高い（0.18.0 のソースは未確認）。
- 適用先: `src/pipeline/normalizer.py::extract_json_ld`（事実5）。失敗ブロックを黙って捨てず、「JSON-LD はあるが読めない」を理由つきで記録し、修復を試みる。
- 既存実装との重複: 基本抽出は重複。修復と `offers` 走査が不足。
- 依存の軽さ: **重い**（lxml、lxml-html-clean、rdflib、pyrdfa3、mf2py、w3lib、html-text、jstyleson。依存9）。しかも `lxml>=5,<6` という現行の固定と衝突しないか要確認。
- 判断: **部分採用（順位3）**＝依存は入れず、`jsonld.py` の考え方を自作で取り込む（枠の除去と無効エスケープの修復のみ、約40行）。BSD-3 なので帰属表示つきで一部の転載も可能だが、そのまま写さず自作を推奨。
- 注意: 修復で値が変わりうるので、修復を使ったときは `quality` に `jsonld_repaired` を残し、価格が複数あるときは確定しない。

### 2-7. adbar/trafilatura
- URL: https://github.com/adbar/trafilatura ／ SHA `ed0043ef4ac09a1a22c27d0fe3a9968b93be1983`（2026-12-14）／ v2.4.0 ／ 保守: 活発
- ライセンス: **Apache-2.0**（LICENSE 確認。HISTORY に「License changed to Apache 2.0」とあり、古い版は GPL の可能性があるため古い版のコードは参照しない）。
- 見たファイル: `trafilatura/deduplication.py`（`Simhash`、`generate_bow_hash`、`LRUCache`、`duplicate_test`）、`json_metadata.py`（`extract_json`、`normalize_json`）、`spider.py`（標準 robotparser 使用）。テスト: `tests/deduplication_tests.py`（`test_simhash`、`test_dedup`）。
- 実装の要点: 本文（記事）抽出が主目的。重複判定は Charikar の simhash（64bit）と LRU。メタデータは JSON-LD・OpenGraph から。
- 適用先: 商品ページの価格・在庫にはほぼ無関係（記事本文向け）。simhash は「ほぼ同じ告知文の重複排除」に転用できるが、現行は URL・名前・日時の完全一致で足りている。
- 依存の軽さ: **重い**（依存42、courlan・htmldate・urllib3 など）。**`lxml>=6.1.3` を要求し、現行の `lxml>=5,<6` と衝突する**。
- 判断: **見送り**。理由: 用途が違い、依存の衝突がある。
- 参考: 2-6 と同じ理由で JSON-LD の寛容な読みは extruct の考え方で足りる。

### 2-8. RapidFuzz/RapidFuzz
- URL: https://github.com/rapidfuzz/RapidFuzz ／ 現在の所有者は小文字の `rapidfuzz`（大文字の `RapidFuzz/RapidFuzz` からも解決される）／ SHA `876a7c52e5c60dc414cf45570983c3d445780bc7`（2026-12-15）／ v3.14.7 ／ 保守: 非常に活発
- ライセンス: **MIT**（LICENSE 確認。Copyright © Max Bachmann、Adam Cohen）。
- 見たファイル: `src/rapidfuzz/fuzz_py.py`（`ratio`、`partial_ratio`、`token_sort_ratio`、`token_set_ratio`）、`process_py.py`（`extractOne`、`extract`、`score_cutoff`）、`utils_py.py::default_process`、`distance/Indel_py.py`。テスト: `tests/test_fuzz.py`（`test_scorer_at_exact_score_cutoff`、`test_none_string`）、`tests/test_pure_python_fallback.py`。
- 実装の要点: C++ 実装と純Python のフォールバックの両方。`score_cutoff` で早期に打ち切り、`process.extractOne` で候補一覧から最良を返す。
- **類似度での確定は不可（実測）**: 標準ライブラリの `difflib` で近い指標を計算すると、`iPhone 15 Pro 256GB ブラックチタニウム` と `… 512GB …` が **93.1**、`ポケモンカード 拡張パック 151 BOX` と `… 151 パック` が **85.7**、`EOS R6 Mark II ボディ` と `… レンズキット` が **76.9**。**容量・単位・キット違いでも高得点**になるため、類似度だけで別機種を自動確定してはならない（今回の指示どおり）。
- 適用先: 「**人が確認するための候補提示**」のみ。例: `src/discovery/` や `src/research/candidates.py` で、JAN 一致が取れない新商品の候補に「近い既存商品 上位3件」を添える（確定はしない。`identity_ok` の JAN＋語の判定が正）。
- 既存実装との重複: 類似度は使っていないので重複なし。ただし**現行の方針（JAN 主キー）を弱めるなら導入しない**。
- 依存の軽さ: Python 3.11 以上の最新版のホイールは macOS arm64 で約 1.3MB（Linux も 1.4〜2.7MB）、依存 0。純Python のフォールバックあり。**最新 3.14.7 は Python>=3.11 のため、3.10 を維持するなら旧版に固定**。
- 判断: **見送り（今回は入れない）**。理由: 確定に使えず、候補提示だけなら標準の `difflib` で当面足りる。将来、候補の件数が増えたときに導入を再検討。

### 2-9. pydantic/pydantic
- URL: https://github.com/pydantic/pydantic ／ SHA `42b926def1c5980216035d0144c5f365fbd8791b`（2026-12-14）／ v2.14.4 ／ 保守: 非常に活発
- ライセンス: **MIT**（LICENSE 確認）。
- 見たファイル: `pydantic/functional_validators.py`（`field_validator`、`model_validator`、`AfterValidator`）、`pydantic/config.py`（`strict`、`extra`）。テスト: `tests/test_strict.py`、`tests/test_validators.py`（クローン済み）。
- 適用先（事実4）: `src/models/observation.py` の `ObservationModel`・`PriceHistoryModel`・`CollectorLogModel`。`price: int = Field(gt=0, lt=100_000_000)`、`observation_type`／`price_type`／`status` を `Literal[...]`、`model_config = ConfigDict(extra='forbid')`、`field_validator` で JAN のチェックデジット・通貨の整合を検査。**取り込み前の入口で不正値を落とせる**。
- 既存実装との重複: 依存済み。バリデーションの使い方が浅い。
- 依存の軽さ: 既存（ホイール約0.5MB＋`pydantic-core`）。
- 判断: **採用済み（使い方の強化は小改善として別件）**。注意: `extra='forbid'` や `Literal` を後付けすると、既存のデータや呼び出しを壊すので、書き込み経路を洗ってから段階的に入れる。

### 2-10. jd/tenacity
- URL: https://github.com/jd/tenacity ／ SHA `72a0d432ffbd14ef7f5d8d41798a3c296db53cfd`（2026-12-01）／ 9.2.1 ／ 保守: 継続
- ライセンス: **Apache-2.0**（LICENSE 確認）。
- 見たファイル: `tenacity/wait.py`（`wait_exponential_jitter`、`wait_exception`＝`Retry-After` を読む例がドキュメントにある）、`stop.py`（`stop_after_attempt`、`stop_after_delay`）、`retry.py`、`before_sleep.py`。テスト: `tests/test_tenacity.py`。
- 適用先: `src/collectors/base.py` の再試行（固定 `[30,60,120]` 秒）。
- 既存実装との重複: **重複**。`api/api_runtime.py::retry_with_backoff`（最大4回・`Retry-After` 優先）と `parse_retry_after` が既にあり、`base.py` は `NON_RETRYABLE_STATUS` を持つ。
- 依存の軽さ: 純Python、ホイール 30KB、Python>=3.10、依存は実質0（メタデータ上は dev 用のみ）。
- 判断: **見送り**。理由: 既存の仕組みと同じ機能で、取得ごとに「再試行しない理由」を現行が細かく分けている。改善するなら `base.py` が `Retry-After` を読む・429 を固定間隔で再試行しない、という現行コード内の小修正で足りる。

---

## 3. 追加で調べた候補

### 3-1. scrapinghub/price-parser
- URL: https://github.com/scrapinghub/price-parser ／ SHA `80bd24fd0daf79ea0917b0ee78eec8a8b4ce9d6d`（2026-11-02）／ 0.5.1（PyPI 2026-03-19）／ 保守: 低頻度
- ライセンス: **BSD-3-Clause**（LICENSE 確認）。
- 見たファイル: `price_parser/parser.py`（`Price.fromstring`、`extract_price_text`、`extract_currency_symbol`、`parse_number`）、`_currencies.py`（JPY は `¥`・`円`）、テスト `tests/test_price_parsing.py`（`Example(None, "3,500円", "円", "3,500", 3500)` など約 1,400 行の事例）。
- 実装の要点: 価格文字列から通貨記号と数値を分離。小数点・桁区切りを推定。`extract_price_text` の docstring に「複数あれば先頭を返す（FIXME: 通貨記号に近いものを返すべき）」とある。
- 限界（実ソースで確認）: **最初の数値を取るだけで曖昧さを検出しない**。`"通常 198,000円 → 189,800円"` は先頭の 198,000（取り消し線の旧価格）を返すはず。つまり事実2の別の誤り方をする。
- 適用先: `src/pipeline/normalizer.py::parse_price`（事実2）。このライブラリそのものより、**事例集（テストの表）**が有用。
- 依存の軽さ: 純Python、ホイール 15KB、`attrs` のみ、Python>=3.9。
- 判断: **部分採用（順位2の参考）**。依存は入れず、`parse_price_strict`（自作）を作り、price-parser のテスト事例のうち日本円の形（`3,500円`、`¥`、全角、`税込`）を参考に自作の回帰テストにする。BSD-3 なので事例の転載も帰属表示つきで可能だが、自作を推奨。
- 設計案: ①通貨マーカー（`¥`／`￥`／`円`）に隣接する数値だけを候補にする ②候補が1種類ならそれを返す ③2種類以上なら `None`＋理由 `price_ambiguous`（打ち切り集計 `CUTOFF_*` には数えず、商品ごとの事情として扱う） ④マーカーが無い裸の数値は、呼び出し元が「価格のセル」と明示したときだけ許可。

### 3-2. requests-cache／psf/cachecontrol（HTTP キャッシュ・ETag）
- requests-cache: https://github.com/requests-cache/requests-cache ／ SHA `8323423b5b124dbd1b17ab6e4c7c13194d974ded`（2026-12-13）／ 1.3.3 ／ **BSD-2-Clause**（LICENSE 確認）。見たファイル: `requests_cache/policy/actions.py`（`CacheActions._update_validation_headers` が `If-None-Match` を付ける、`update_revalidated_response`）、`models/response.py`（`from_cache`、`revalidated`、`is_expired`）、`backends/`（SQLite が既定）、`cache_keys.py`。テスト: `tests/unit/test_session.py`、`tests/unit/test_cache_keys.py`。依存 6（attrs、cattrs、platformdirs、requests、url-normalize、urllib3）、ホイール 71KB、Python>=3.8。
- cachecontrol: https://github.com/psf/cachecontrol ／ SHA `f713a579a4ea60f3acdc9efaf4f0940a8ec53ca7`（2026-11-30）／ 0.15.0 ／ ライセンス: GitHub 上は NOASSERTION だが LICENSE.txt は **Apache-2.0** の全文（Eric Larson）。見たファイル: `controller.py::conditional_headers`（`ETag`→`If-None-Match`、`Last-Modified`→`If-Modified-Since`）、`heuristics.py`（`ExpiresAfter`、`LastModified`）。依存: requests・msgpack、ホイール 22KB。
- 適用先: 取得の礼儀（帯域・負荷の削減）。条件付き GET で 304 が返れば本文の再取得を避けられる。
- **重大な注意（鮮度のルール）**: キャッシュや 304 は「**新しい観測ではない**」。`from_cache`／304 のときに `observed_at` を現在時刻にしてはならない。確認日（`verified_at`）だけを更新し、値の証拠を残す（`CLAUDE.md` のデータの鮮度）。また robots 判定・`polite_wait` は**キャッシュより前**に通す（キャッシュヒットでも robots の禁止を覆さない）。価格サイトの多くは動的で ETag を返さないため、効果は限定的な見込み（実測はしていない）。
- 既存実装との重複: 実行内の `runcache` がある。HTTP の再検証は未実装。
- 判断: **見送り（今回は入れない）**。理由: 効果が不確かで、鮮度の誤表示リスクが先に立つ。導入するなら requests-cache より、`polite.py` の中に If-None-Match を1個だけ付ける小さな自作（約30行）から。

### 3-3. scrapy/w3lib（URL 正規化）
- URL: https://github.com/scrapy/w3lib ／ SHA `54f6222a3138669a355be62ddec343b25dd28676`（2026-12-01）／ 2.6.0 ／ **BSD-3-Clause**（LICENSE 確認）。
- 見たファイル: `w3lib/url.py::canonicalize_url`（ホスト小文字、クエリを鍵・値で並べ替え、`%2f`→`%2F`、空値の扱い、フラグメント除去、ドットセグメント解決）。テスト: `tests/test_url.py::test_canonicalize_url*`。
- 適用先: 事実3。2か所に重複する `normalize_url`（`tcg/lottery/pipeline.py`、`collectors/tcg/runcache.py`）を1つにまとめ、クエリの並べ替えと追跡パラメータ（`utm_*`、`gclid`、`fbclid`）の除去を足す。同じ商品の URL の重複排除に直結。
- 依存の軽さ: ホイール 40KB だが **Python>=3.11 かつ `frostwork` という新しい依存**を要求（2.6.0）。標準ライブラリ `urllib.parse` で15行ほどで書けるため導入不要。
- 判断: **見送り（考え方のみ。次点として記録）**。

### 3-4. danielfm/pybreaker（サイト別の停止と再開）
- URL: https://github.com/danielfm/pybreaker ／ SHA `2b0b965fcfc7705ca9a776c614ea6cb3ec3fe783`（2026-09-25）／ 1.4.1（PyPI 2025-09-21）／ **BSD-3-Clause**（LICENSE 確認）。
- 見たファイル: `src/pybreaker/__init__.py`（`CircuitBreaker`、状態 `STATE_CLOSED/OPEN/HALF_OPEN`、`fail_max`、`reset_timeout`、`excluded_exceptions`、`add_listener`）。テスト 65 件。
- 実装の要点: 失敗が `fail_max` に達すると open、`reset_timeout` 後に half-open で**1回だけ試し**、成功で close。保存先は差し替え可能（メモリ／Redis）。
- 既存実装との重複: **重複**。`api/api_runtime.py`（`cooldown_sec`、`opened_at`）と `polite.ShopCutoff`。ただし `ShopCutoff` は実行内のみ。実行をまたぐ「停止→一定時間後に1回だけ試す」台帳は HTML コレクターには無い（`api_runtime` のみ）。
- 判断: **見送り**。half-open（再開の試し1回）の考え方だけ、将来の「取得元の台帳」の設計に使う。

### 3-5. jez500/pricebuddy（価格追跡アプリ。**GPL-3.0・転載不可**）
- URL: https://github.com/jez500/pricebuddy ／ SHA `2fb448ddfd6b963b550da1fc924f7a4c8aa5619e`（2026-12-14）／ **GPL-3.0**（LICENSE 全文確認）／ PHP（Laravel）。
- 見たファイル（読むだけ）: `app/Services/SchemaOrgService.php`／`MetaExtractionService.php`（構造化データ優先）、`AiConfigHealer.php`（抽出設定が壊れたら修復、`COOLDOWN_HOURS = 24`）、`Insights/DailyBestSeriesBuilder.php::isOutlier`（中央値の下限・上限の倍率）、`Insights/DropEventCalculator.php`（下落3%以上のイベント）。
- 学べる点: ストアごとの抽出方式（CSS／正規表現／JSON）、構造化データを先に試す順序、修復の冷却時間。外れ値は中央値の倍率で現行（`premium.py` の 0.4〜3.0 倍）と同じ方式。
- 判断: **参考のみ。コードの転載・翻案は不可**（GPL-3.0 はコピーレフトで、本リポジトリの PUBLIC 配布に混ぜられない）。
- 同系: `clucraft/PriceGhost`（星 1.2k）はライセンス表示なし＝**全権利留保**として扱い、転載不可。`achannarasappa/ticker`・`OpenStock`（AGPL）は株価系で無関係かつコピーレフト。

### 3-6. python-stdnum（JAN／EAN）と jaconv／neologdn（日本語の正規化）
- python-stdnum: https://github.com/arthurdejong/python-stdnum ／ SHA `52f8b9a1ac68ea821567e4b1f22036e454b68f44`（2026-12-13）／ 2.2 ／ **LGPL-2.1**（COPYING 全文確認）。見たファイル: `stdnum/ean.py`（`calc_check_digit`、`validate`＝桁数 8／12／13／14 を受け、`InvalidFormat`／`InvalidLength`／`InvalidChecksum` を投げ分ける）、`tests/test_ean.doctest`。**LGPL はコピーレフトなのでコードの転載は不可**。ライブラリとして依存するのは可能だが、ホイール 1.2MB（全国別のデータ入り）で、現行の `jan_ok`（13桁のみ）と同じ式。判断: **見送り**。学ぶ点は「失敗理由を3種に分ける」「8桁・12桁・14桁も扱う」だけで、アルゴリズム（GS1 の標準の式）は自作済み。
- jaconv: https://github.com/ikegami-yukino/jaconv ／ SHA `4a1ea0b7a88602ac525c138b519bdd9d3e545449`（2026-02-08）／ 0.5.0 ／ **MIT**。`jaconv/jaconv.py::normalize`（`〜`→`ー`、各種ダッシュ→`-`、`－`→`ー`、その後 NFKC）、`hira2kata`、`han2zen`。依存 0、ホイール 20KB。
- neologdn: https://github.com/ikegami-yukino/neologdn ／ SHA `4970f512a2a49166208f22fa41b8d0a4dc5636f8`（2026-05-06）／ 0.5.6 ／ **Apache-2.0**。`neologdn.pyx::normalize`（ハイフン類→`-`、長音類→`ー`、チルダ除去、日本語間の空白除去、連続の圧縮）、テスト `test_neologdn.py`。Cython、macOS ホイールあり（約 0.05〜0.09MB）。
- **型番に危険**（実ソースで確認）: jaconv と neologdn は全角ハイフン `－`（U+FF0D）を長音 `ー` に変換する（jaconv の `replace('－','ー')`、neologdn の `CHOONPUS` に `－` を含む）。`ＥＯＳ－１Ｄ` のような**型番のハイフンが長音に化ける**。neologdn はチルダも既定で削除する。**型番・JAN に適用してはならない**。商品名の「表示用の比較」だけに限り、型番トークンは先に切り出して別処理にする必要がある。
- 現行との重複: `normalize_product` が NFKC を使っている（`－` は NFKC で `-` になるので型番に安全）。不足は U+2010〜2015・U+2212（`−`）などの**NFKC が `-` に畳まないダッシュ**と、ひらがな↔カタカナの畳み込みだけ。
- 判断: **両方とも見送り**。必要なら自前の小さな表（ダッシュ類→`-`、ひらがな→カタカナ）で足りる。

### 3-7. Great Expectations／whylogs／pandera（データ品質）
- Great Expectations: `great-expectations/great_expectations` は **fivetran/great_expectations へ移管**（API で確認）。**Apache-2.0**、最新 1.25.0。依存は pandas・numpy・scipy・altair・jinja2 ほか多数。
- whylogs: https://github.com/whylabs/whylogs ／ **Apache-2.0** ／ 最終 push **2025-01-10**。**事実上停止**。
- pandera: https://github.com/unionai-oss/pandera ／ SHA `2ddbfadd3eefdcc361a96bca37cf6c802a36f6ed`（2026-12-11）／ v0.36.0 ／ **MIT**（LICENSE.txt 確認）。見たファイル: `pandera/api/checks.py`（`Check.in_range`、`isin`、`str_matches`、`unique_values_eq`）。コアの依存は packaging・pydantic・typeguard・typing_extensions・typing_inspect だが、検査対象は DataFrame（pandas／polars 等のエクストラ）。
- 現行との重複: `scripts/check_collector_quality.py`、`generate_data_quality_report.py`、`audit_timestamp_only_updates.py`、`quality_checker.py` が既にある。DataFrame を使っていない構成に pandas 系を足すのは過剰。
- 判断: **3つとも見送り**。参考にする設計は「宣言的な検査（範囲・列挙・正規表現）を表で持つ」「**全違反をまとめて報告**する（pandera の `lazy=True`）」。これは自作の `quality_checker` に既にある形。

---

## 4. 技術観点ごとの整理

| 観点 | 参考にできる実装（ファイル／関数） | 現行の対応 | 結論 |
|---|---|---|---|
| HTML 構造変更の検知 | changedetection: `FilterNotFoundInResponse`＋`consecutive_filter_failures`、生ドキュメントのハッシュ | `camera_rudeya.build_rows` の `structure_changed` のみ | 連続0件の台帳を横展開する余地（自作） |
| 価格抽出の異常検知 | changedetection: `get_price_change_percent`、`MoreThanOnePriceFound`／pricebuddy（GPL、参考のみ） | 中央値の倍率（取得元をまたぐ）のみ | **前回値との変化率の検査**が無い。大きな変動は2回連続で確認してから採用（自作・次点） |
| JSON-LD／microdata | extruct `jsonld.py`（未リリースの修復）、changedetection `pure_python_extractor.py` | 正規表現＋`json.loads`、失敗は黙って捨てる | 順位3 |
| 商品名の正規化 | jaconv／neologdn（型番に危険） | NFKC＋括弧除去 | 現行維持。ダッシュ類の畳み込みだけ自作で追加検討 |
| 型番／JAN／容量／色／版の照合 | python-stdnum `ean.validate`（LGPL） | JAN 一致＋含む語／除く語（`identity_ok`） | 現行が正しい。類似度では確定しない |
| 同一商品の重複排除 | w3lib `canonicalize_url`、trafilatura `Simhash` | `normalize_url` が2か所に重複 | URL 正規化の一本化（次点） |
| 価格の異常値検出 | 中央値の倍率（pricebuddy と現行が同方式） | 同左 | 現行維持 |
| 取得結果のキャッシュ | scrapy `RFC2616Policy`、requests-cache、cachecontrol | 実行内の `runcache` のみ | 304 は観測日時を更新しない規則とセットで将来検討 |
| アクセス間隔 | scrapy `AutoThrottle._adjust_delay` | 60秒下限＋`Crawl-delay` | 「エラーで縮めない」だけ参考 |
| サイト別の停止と再開 | pybreaker（half-open）、scrapy `RETRY_HTTP_CODES` | `ShopCutoff`（実行内）、`api_runtime`（待ち時間あり） | 実行またぐ台帳は将来の設計課題 |
| 失敗原因の分類 | playwright-python `TimeoutError`／`Error`／`request.failure` | `CUTOFF_*`・`status_reason` | `playwright_error` の細分化余地 |
| データ品質の検査 | pandera／GE（重い） | `quality_checker` 他 | 現行維持 |

---

## 5. 採用不可として分類のみ（今回の禁止事項に該当）

- ブラウザ偽装・UA ローテーション・プロキシ切替・指紋の偽装・CAPTCHA 回避・アクセス遮断の回避を含むコードやオプション（例: Scrapy 周辺の UA 回転ミドルウェア、`RANDOMIZE_DOWNLOAD_DELAY` を回避目的で使うこと、changedetection.io のプロキシ・ブラウザ手順の一部）は**参照も採用もしない**。changedetection.io には `proxy_list` や Browser Steps があるが、本件では見ていない・使わない。
- GPL／AGPL／ライセンス表示なしのコード: **pricebuddy（GPL-3.0）**、**PriceGhost（表示なし）**、OpenStock／lago（AGPL）。**転載不可**。
- LGPL-2.1: **python-stdnum**。ライブラリとして使うのは可能だが、**ソースの転載・翻案は不可**。
- 古い trafilatura（Apache-2.0 へ変更される前の GPL 時代の版）のコードは参照不可。

## 6. 調査の限界・未確認

- 取得したコードは**実行していない**。上のワイルドカードの実測は標準ライブラリ（Python 3.13.5、`-I`）のみ、価格連結の実測は現行の正規表現を再現しただけ（`parse_price` の関数そのものは import していない）。Protego・price-parser の実際の出力は実行確認していない（ソースとテストの表から判断）。
- extruct の PyPI 0.18.0 に JSON-LD の修復が含まれないことは、コミット日（2026-09-27 ＞ リリース 2024-11-08）からの推定で、0.18.0 のソースそのものは未確認。
- requests-cache／cachecontrol の効果（ETag を返す取得元の割合）は、実サイトに当てていないので不明。
- 取得先: GitHub（gh api・git clone の浅い取得）と PyPI の JSON のみ。実在確認したリポジトリはすべて存在（大文字小文字のみ変わった `RapidFuzz/RapidFuzz`→`rapidfuzz/RapidFuzz`、`great-expectations/great_expectations`→`fivetran/great_expectations` を除き所有者は変更なし）。

## 7. 実装に回すときの優先順（再掲）

1. Protego 0.7.0 固定で `robots_checker` のパース部分を差し替え、テストを足す（`requirements.txt` に1行、公開リポジトリのため帰属表示は配布物に含まれる）。
2. `parse_price_strict`（自作）: 通貨マーカー隣接の候補のみ・複数異価格は `price_ambiguous`。まず新規関数と回帰テストを作り、呼び出し46か所は影響の大きい取得元から段階的に移行（一括置換はしない）。
3. `extract_json_ld` の寛容化（自作）: 枠の除去・無効エスケープの修復・`@graph`／`offers` の走査・失敗の理由の記録。修復を使った値は確定扱いにしない。
