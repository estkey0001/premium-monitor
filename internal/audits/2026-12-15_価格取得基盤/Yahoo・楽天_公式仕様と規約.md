# Yahoo!ショッピング 商品検索API v3 / 楽天市場商品検索API 仕様・規約調査（読み取り専用）

調査日: 2026-12-15。認証情報の登録・本番APIの呼び出しは一切していない。

## 0. 確認範囲の要約（どこまで確認したか）

| 対象 | URL | 取得結果 |
|---|---|---|
| Yahoo 商品検索v3 | https://developer.yahoo.co.jp/webapi/shopping/v3/itemsearch.html | WebFetch 成功（原文を要約抽出） |
| Yahoo エラー | https://developer.yahoo.co.jp/appendix/errors.html | 成功 |
| Yahoo ガイドライン / クレジット / 利用制限 | /guideline/, /attribution/, /appendix/rate.html | 成功 |
| Yahoo 商用利用 | https://support.yahoo-net.jp/PccDeveloper/s/article/H000011080 | 成功 |
| LINEヤフー共通利用規約 | https://www.lycorp.co.jp/ja/company/terms/ | 成功（第2章がソフトウェア/API規則） |
| Yahoo アフィリエイト | /webapi/shopping/affiliate.html | 成功 |
| 楽天 公式ドキュメント webservice.rakuten.co.jp 全般 | 全URL | curl・WebFetchとも HTTP 503（Akamai "アクセスが集中"）。2026-12-15時点で取得不可 |
| 楽天（代替1: Wayback Machine, 公式ページのアーカイブ） | web.archive.org/web/20260615194942id_/…/documentation/ichiba-item-search | HTTP 200。英語版。version 2026-04-01 のページ（2026-06-15時点） |
| 楽天（アーカイブ）規約・クレジット・導入 | /guide/rule (2026-10-24), /guide/credit (2026-10-05), /guide (2025-11-26) | HTTP 200（英語版。冒頭に「英訳は参考、日本語原文が正」と明記） |
| 楽天 公式ブログ（Tumblr） | https://rakuten-webservice.tumblr.com/ | HTTP 200（ライブ取得。公式お知らせの原文） |
| 楽天 日本語版ドキュメント/移行ガイド/FAQ | webservice.faq.rakuten.net（403 Cloudflare）、移行ガイド | **未確認**（FAQは403。Wayback の faq スナップショットは存在表示のみで未取得） |

重要な留意: 楽天の API 仕様ページはアーカイブ由来（2026-06-15 時点）。ブログ告知によると 2026-07-07 に新バージョン `IchibaItem/Search/20260701` が公開済みだが、そのバージョンの仕様ページ本体は取得できず、下記の仕様は 20260401 版のもの。20260701 の差分はブログ記載の「ジャンル情報の XML 構造変更」のみが確認できた範囲。

---

## 1. Yahoo!ショッピング 商品検索API v3

### 1.1 エンドポイント・基本
- `https://shopping.yahooapis.jp/ShoppingWebService/V3/itemSearch`（GET、応答はJSONのみ）
- 例: `...itemSearch?appid=<Client ID>&query=nike`
- 認証: `appid` に Client ID（アプリケーションID）。OAuth不要。（なお 2026-01-30 に `access_token` パラメータでのAPI要求は不可になった旨の更新履歴あり。ショッピング系 changelog 記載。商品検索は appid 方式）
- 旧 v1 エンドポイント（/shopping/v1/itemsearch.html）は別ページに残存。現行は v3。

### 1.2 リクエストパラメータ（原文の表）
| パラメータ | 必須 | 型 | 既定 | 内容 |
|---|---|---|---|---|
| appid | 必須 | string | - | Client ID |
| affiliate_type | 任意 | string | - | `vc`（バリューコマース） |
| affiliate_id | 任意 | string | - | バリューコマースのアフィリエイトID |
| query | 任意 | string | - | UTF-8エンコードしたキーワード（最大長・必須条件の記載なし。必須マークは appid のみ） |
| jan_code | 任意 | string | - | JANコード（例 4905524535815） |
| image_size | 任意 | int | - | 76,106,132,146,300,600 |
| genre_category_id | 任意 | int | - | カンマ区切りで複数（OR） |
| brand_id | 任意 | int | - | カンマ区切りで複数（OR） |
| seller_id | 任意 | string | - | ストアID |
| price_from / price_to | 任意 | int | - | 下限/上限（境界を含む） |
| affiliate_rate_from / _to | 任意 | float | - | アフィリエイト料率の範囲 |
| preorder | 任意 | boolean | - | true で予約商品のみ |
| results | 任意 | int | 20 | 返却数。**最大値の記載なし**（例は50） |
| start | 任意 | int | 1 | 先頭位置。**start＋results の合計は1,000が上限** |
| in_stock | 任意 | boolean | - | true=在庫ありのみ / false=在庫なしのみ |
| is_discounted | 任意 | boolean | - | true でセール対象のみ |
| shipping | 任意 | string | - | `free` / `conditional_free`（複数はOR） |
| payment | 任意 | string | - | 1 クレカ/2 銀行振込/4 代引/8 郵便振替/16 Yahoo!ウォレット登録クレカ/32 モバイルSuica/64 コンビニ/128 ペイジー/256 ドコモ/512 au PAY/1024 SB・YM/4096 PayPay/8192 ゆっくり払い/16384 PayPayあと払い |
| user_rank | 任意 | string | guest | diamond/platinum/gold/silver/bronze/guest（ポイント額に影響） |
| sale_start_from/to, sale_end_from/to | 任意 | int | 0 / now+7d / now / - | 販売開始・終了のUNIX時間 |
| delivery_area / delivery_day / delivery_deadline | 任意 | - | - | 3つすべて指定時のみ絞り込み（day: 0きょうつく,1あすつく,2翌々日） |
| sort | 任意 | string | `-score` | `-score`(おすすめ) / `+price` / `-price` / `-review_count`。UTF-8エンコード必須 |
| condition | 任意 | string | なし | `new`=新品 / `used`=中古 |
| is_cross_border_agency | 任意 | boolean | - | 海外向け購入代行の扱い（2026-02 追加） |
- 取り出せなかった点: `query` と `jan_code` のどちらか必須かの記載は原文に無い（未確認＝挙動は要実測）。1リクエストの results 上限数値も原文に無い（未確認）。

### 1.3 レスポンスフィールド
トップレベル: `totalResultsAvailable`(int 総ヒット数), `totalResultsReturned`(int 返却件数), `firstResultsPosition`(int 先頭順位。※サンプルJSON表記は `firstResultPosition` で原文内に表記ゆれあり), `request/query`, `hits[]`。

hits[]:
| フィールド | 型 | 意味・値 |
|---|---|---|
| index | int | 結果順 |
| name | string | 商品名 |
| description / headLine | string | 説明 / キャッチコピー |
| inStock | boolean | 在庫あり=true（`availability` というフィールドは**無い**） |
| url | string | 商品URL（affiliate指定時はアフィリエイトURLに置換される） |
| code | string | 商品コード（seller_managed_item_id） |
| condition | string | `new` / `used` |
| price | int | 価格（base price。税込/税抜は priceLabel.taxable で判定） |
| taxExcludePrice | int | 税抜価格 |
| premiumPrice / taxExcludePremiumPrice | int | プレミアム会員価格（税込/税抜） |
| premiumDiscountType | string | `normal`（プレミアム会員価格と通常価格から算出）/ `original`（メーカー希望小売価格から算出）/ `sale`（セール価格と通常価格から算出） |
| premiumDiscountRate | int | プレミアム割引率 |
| priceLabel.taxable | boolean | 税込かどうか |
| priceLabel.defaultPrice / taxExcludeDefaultPrice | int | 通常価格（税込/税抜） |
| priceLabel.discountedPrice / taxExcludeDiscountedPrice | int | セール価格（税込/税抜） |
| priceLabel.fixedPrice | int | 定価（メーカー希望小売価格） |
| priceLabel.premiumPrice / taxExcludePremiumPrice | int | プレミアム価格 |
| priceLabel.periodStart / periodEnd | int | セール期間（タイムスタンプ） |
| janCode | string | JANコード |
| releaseDate | string | 発売日 |
| payment | string | 支払いコード（サンプル `"1 4 16 4096"` 空白区切り） |
| imageId / image.small(76px) / image.medium(146px) / exImage.url,width,height | - | 画像（exImage は image_size 指定サイズ） |
| review.rate / count / url | float/int/string | レビュー（ロハコは h-lohaco 形式URLが返る） |
| affiliateRate | float | アフィリエイト料率（0.1刻み） |
| genreCategory.id/name/depth, parentGenreCategories[] | - | ジャンル |
| brand.id/name, parentBrands[] | - | ブランド |
| delivery.area / deadLine / day | - | 配送（day: 0きょうつく,1あすつく） |
| premiumPriceStatus | boolean | サンプルJSONにのみ登場（表に記載なし） |

hits[].point（ポイント。重要: 多くが固定0）:
| フィールド | 状態 |
|---|---|
| amount / times | Tポイント基本。2022-04-01 から 0 固定。将来提供停止予定 |
| bonusAmount / bonusTimes | PayPayポイントのストアポイント。**2025-02-01 から 0 固定**。代替 `lyLimitedBonusAmount` / `lyLimitedBonusTimes`（PayPayポイント期間限定）を使う |
| premiumAmount / premiumTimes | 2022-04-01 から 0 固定 |
| premiumBonusAmount / premiumBonusTimes | 2025-02-01 から 0 固定。代替 `lyLimitedPremiumBonusAmount` / `lyLimitedPremiumBonusTimes` |
| lyLimitedBonusAmount / Times / lyLimitedPremiumBonusAmount / Times | 現行値（ポイント数・倍率） |
→ **システムが point.amount / bonusAmount を使っているなら 0 固定の可能性が高い。lyLimited* に切替が必要。**

shipping: `shipping.code`(int) = **1: 設定無し / 2: 送料無料 / 3: 条件付き送料無料**、`shipping.name`(string)。

seller: `sellerId`, `name`, `url`（ロハコは store.shopping.yahoo.co.jp/rd-lohaco/ が返りリダイレクト）, `isBestSeller`(bool), `review.rate/count`, `imageId`, `payment`（2021-09-09 提供終了予定）。`isPMallSeller` は 2022-10-31 削除。

サンプル（nike, 1件）の要点: totalResultsAvailable 513766 / name「＜NIKE（ナイキ）＞WOMENS AIR RIFT」/ seller zozo / price 10450 / priceLabel.defaultPrice 10450 / shipping.code 1 / condition new / payment "1 4 16 4096"。

### 1.4 エラー・レート制限
- 共通エラー本文（errors.html）: `{"Error": {"Message": "error message"}}`
- HTTPコード: 400 パラメータ不正 / 401 認可なし / 403 アクセス不可・**利用制限超過・Client ID削除時** / 404 / 500 / 503。商品検索ページには 429 は「一時的に制限されている場合」と記載。
- 利用制限（商品検索ページ原文）: **約1クエリ/秒**。短時間に同一URLへ大量アクセスで一定時間利用不可。2022-05-20 の変更で更新済み（詳細は別ページ、未取得）。
- 注意: ショッピングFAQ記載の「5rps／1日50,000リクエスト」は**商品データ登録系（ストア運用API）の話**で、商品検索の上限とは確認できていない（混同しないこと）。
- 全体: 1 Yahoo! JAPAN ID につきアプリ最大10個。**1年以上未使用のアプリは削除されうる**（rate.html）。

---

## 2. 楽天市場 商品検索API（IchibaItem/Search）

### 2.1 バージョン・エンドポイント・期限
- 公式ドキュメント（アーカイブ 2026-06-15）: version 2026-04-01  
  `https://openapi.rakuten.co.jp/ichibams/api/IchibaItem/Search/20260401?[parameter]=[value]…`
- 公式ブログ（2026-07-07）: 新版 `IchibaItem/Search/20260701` 公開。旧 `20260401` は **2027-01-18 に廃止**。→ **現行は 20260701（仕様ページ本体は未取得）**。
- 2026-02-10 公式告知「API移行」: ドメイン app.rakuten.co.jp → openapi.rakuten.co.jp、新認証、旧API廃止。移行期間 2026-02-10〜**2026-05-13**、**2026-05-14 から旧ドメイン(app.rakuten.co.jp)・旧バージョンは完全停止**（既に停止済み）。旧版廃止後は 400 `{"error":"wrong_parameter","error_description":"API Configuration not found"}`。
- 旧版の廃止（2026-05-13）: IchibaItem/Search の 20120723〜20170706 等。2026-08-17: 20220601 等も廃止（タグ廃止、属性導入）。
- パスは `/services/api/`（旧）→ `/ichibams/api/`（新）。

### 2.2 認証・ヘッダ
- 必須: `applicationId`（クエリ）＋ `accessKey`（**ヘッダ または クエリ**。applicationId と併用必須）。ドキュメント表: Access Key【NEW】。
- 2026-02-10 告知では「新しい applicationId と applicationSecret を再登録で生成」とあるが、API仕様ページは **accessKey** を要求（呼称差。アーカイブ原文のまま）。
- **Referer/Origin 要件: 公式一次資料では未確認**。二次情報（技術ブログ）によると Referer なしだと `HTTP_REFERRER_MISSING`、403 は値誤りや許可ドメイン設定違反の可能性。要確認事項として扱う（アプリ登録時の「許可ドメイン」設定との関係を実登録画面で確認）。
- 任意: `affiliateId`, `format`(json/xml), `callback`, `elements`(カンマ区切りで出力項目指定), `formatVersion`(1 or 2。2で items[0].itemName のフラット形式)。

### 2.3 入力パラメータ（20260401 版）
keyword（UTF-8, 最大128バイト、空白区切りAND、1文字不可）/ shopCode / itemCode（"shop:1234"形式）/ genreId（long, 既定0）— **keyword・genreId・itemCode・shopCode のいずれか必須**。  
hits（1〜30, 既定30）/ page（1〜100, 既定1）→ **最大 30×100=3,000 件**。  
sort: `+affiliateRate` `-affiliateRate` `+reviewCount` `-reviewCount` `+reviewAverage` `-reviewAverage` `+itemPrice` `-itemPrice` `+updateTimestamp` `-updateTimestamp` `standard`（既定 standard、UTF-8エンコード）。  
minPrice / maxPrice（0超〜999,999,999未満）/ availability（0全商品,1販売可能のみ=**既定1**）/ field（0広い,1限定=既定1）/ carrier（0PC,1mobile,2スマホ）/ imageFlag（0/1）/ orFlag（0 AND,1 OR）/ **NGKeyword**（除外語, keyword同形式）/ purchaseType（0通常,1定期,2頒布会）/ shipOverseasFlag・shipOverseasArea / asurakuFlag・asurakuArea（2024-07-01 以降常に0）/ pointRateFlag, pointRate(2〜10) / **postageFlag**（0全商品,1送料込み・無料のみ）/ creditCardFlag / giftFlag / hasReviewFlag / maxAffiliateRate・minAffiliateRate / hasMovieFlag / pamphletFlag / appointDeliveryDateFlag / elements / genreInformationFlag / attributeFlag（要 genreId≠0）。
- **新品/中古の絞り込みパラメータは見当たらない**（原文に condition/used の指定なし。「共同出品・オークション・フリマ・C2Cは対象外」との記載のみ）。中古の扱いは未確認（商品名・ジャンルでの判別が必要と推測。要実測）。

### 2.4 レスポンス（items[]。formatVersion=1 なら items[].item.*）
全体: count / page / first / last / hits / carrier / pageCount（最大100）。  
商品: itemName（通常名は catchcopy+itemName）/ catchcopy / itemCode / **itemPrice** / itemCaption / itemUrl（affiliateId指定時はaffiliateUrlと同一）/ itemPriceBaseField(item_price_min1〜3) / itemPriceMax1〜3・itemPriceMin1〜3 / affiliateUrl / imageFlag / smallImageUrls(64px, 最大3) / mediumImageUrls(128px, 最大3) / **availability**(0在庫なし,1あり) / **taxFlag**(0税込,1税別) / **postageFlag**(0送料込み,1送料別) / creditCardFlag / shopOfTheYearFlag / shipOverseasFlag・Area / asurakuFlag・ClosingTime・Area / affiliateRate / startTime・endTime（期間限定セール時のみ "YYYY-MM-DD HH:MM"）/ reviewCount / reviewAverage / **pointRate**（倍率。例5=5倍）/ **pointRateStartTime** / **pointRateEndTime**（※いずれも24時間以内に終了しない商品別ポイント倍率のみ。ショップ倍率は非対応）/ giftFlag / attributeIds / **shopName** / shopCode / shopUrl / shopAffiliateUrl / genreId / （genreInformationFlag時）ancestors, genre, children / （attributeFlag時）attributes。
- 20260701 版でジャンル情報のXML構造変更（ancestors/genre/siblings/children/attributes）。JSONの詳細差分は未確認。

### 2.5 エラー形式・レート制限
- 形式: HTTPステータス＋本文 `{"error": "...", "error_description": "..."}`（xmlなら `<root><error>…`）
  - 400 `wrong_parameter`（例: "specify valid applicationId", "keyword parameter is not valid"）
  - 404 `not_found` / 429 `too_many_requests`（"number of allowed requests has been exceeded for this API. please try again soon."）/ 500 `system_error` / 503 `service_unavailable`（"XXX/XXX is under maintenance"）
- レート制限: 公式ドキュメントは数値を明記せず。「同一URLへの短時間の大量アクセスで一定時間応答しなくなる」とのみ。**1秒1リクエストは公式一次資料では未確認**（二次情報で言われる値）。緩和申請制度あり: 大規模アフィリエイトサイト向け、審査2〜3週間、月間PV等を申請（2012年ブログ告知。現行運用は未確認）。

---

## 3. 規約・クレジット表示

### 3.1 Yahoo!（LINEヤフー）
- ガイドライン https://developer.yahoo.co.jp/guideline/ : 特約（2023-10-01制定）= クレジット表示ガイドライン・配置ルールの順守、アプリケーションID等を付すこと（IDは当社に送信される）。LINEヤフー共通利用規約（第2章 ソフトウェア規則）とプライバシーポリシーも適用。
- 共通利用規約 https://www.lycorp.co.jp/ja/company/terms/ 第2章: APIはソフトウェアに含まれる。第2章3(3) 対価を受ける目的での利用を禁止、(4) 販売・賃貸・使用許諾は事前承認、(5) 合理的に必要な数を超える利用・乱用の禁止、2: 利用制約（アクセス回数等）・提供終了あり。第1章14: 提供目的を超える利用不可、15(11): 営利目的の行為は承認なき限り禁止。API専用の「データ保存・キャッシュ期間」規定は**見つからず（未確認）**。
- **商用利用** https://support.yahoo-net.jp/PccDeveloper/s/article/H000011080 : 原則「利用者自身の便宜をはかる非商用目的のみ」。ただし商用サイト・企業利用を一律禁止ではなく、**該当APIの問い合わせ窓口への相談が必要**（Yahoo! JAPAN IDでログインして問い合わせ）。
  → プレ値速報を広告・アフィリエイト等で収益化するなら、事前に問い合わせて可否確認が必要。
- クレジット表示 https://developer.yahoo.co.jp/attribution/ : 全APIで必須（A和文リンク/B英文リンク/C和文テキスト/D英文テキスト）。リンク先 https://developer.yahoo.co.jp/sitemap/ 。標準HTML:  
  `<!-- Begin Yahoo! JAPAN Web Services Attribution Snippet --><span style="margin:15px 15px 15px 15px"><a href="https://developer.yahoo.co.jp/sitemap/">Webサービス by Yahoo! JAPAN</a></span><!-- End ... -->`  
  位置: アプリ（サイト）の下部。HTML・色の改変禁止、自サイト以外に掲示不可、サイト内で最も目立つ要素にしない、提携・推奨を示唆しない。違反はAPI停止の可能性。
- アフィリエイト: バリューコマース登録が必要（affiliate_type=vc, affiliate_id）。affiliate指定時、レスポンスのURLがアフィリエイトURLに置換。任意か否かの明記は無し。
- 禁止（要旨）: 過度な利用、リバースエンジニアリング、承認なき営利利用、目的外利用。価格データの再配信・キャッシュ可否は明文なし（未確認）。

### 3.2 楽天（アーカイブ英訳。日本語原文が正で英訳は法的効力なし）
規約 https://webservice.rakuten.co.jp/guide/rule （第20条）:
- 第2条 利用者は楽天会員であること。第4条 登録情報は正確に。当社は登録を拒否できる。
- 第3条/第10条(4)(5) アフィリエイト目的や対象商品リンクは **Rakuten Affiliate 経由で作る**。Rakuten Affiliate 以外での収益化・他アフィリエイトプログラム利用は禁止（明示許可除く）。
- 第5条 App IDは他人に知られないよう管理。
- 第7条 当社は利用範囲・アクセス回数・更新頻度・表示等を制限できる。使用料は別途定める場合あり（現状は無料。要最新確認）。
- 第8条(4) **アプリ内のAPI使用箇所に楽天市場等の楽天サイトへのリンクを設け、楽天サイト以外へのリンクを置かない**。
- 第10条 禁止: 誤認させる内容、**楽天グループとの協力関係を表示/示唆するコンテンツ**、(6)競合サービスの提供、(7)取得情報（商品情報含む）を当社が別途定める目的以外に使用・複製・改変、(9)**取得情報を不特定多数と共有できる場所に保存**、(10)特定の人のみがアクセスできる環境での利用（明示許可除く）。
- 第13条 クレジット表示: 当社が求める場合、別途定める方法で表示。
- 第14/15条 仕様変更・提供停止は随時、責任を負わない。第16条 正確性・完全性の保証なし。第18条 規約は随時変更。
- クレジット https://webservice.rakuten.co.jp/guide/credit : **API を使うすべてのアプリでバッジ表示が必須**。小バナー 221x21 / 大バナー311x30 / テキスト "Supported by Rakuten Developers"。HTMLは改変不可、サイト内の任意の場所（ただしユーザーが楽天ウェブサービスによる提供と分かる形）。スニペット例（テキスト）: `<a href="https://developers.rakuten.com/" target="_blank">Supported by Rakuten Developers</a>`。違反でAPI停止あり。
- **価格データの保存・キャッシュ期間: 規約英訳には数値の明記なし（未確認）**。ただし第10条(7)(9)により「別途定める目的外の複製・改変」「不特定多数が共有できる場所への保存」が禁止。公開LPに価格を載せる場合は適法か要問い合わせ。
- 公開サイトへの掲載自体（アフィリエイトサイト用途）は想定用途。ただし「収益化は Rakuten Affiliate のみ」。

---

## 4. 利用申請（アプリID/Access Key取得）

### 4.1 Yahoo
- 手順: Yahoo! JAPAN ID を取得 → ログイン → デベロッパーネットワークでアプリケーション登録（本番環境用を指定）→ Client ID 発行（https://developer.yahoo.co.jp/start/ , ダッシュボード https://e.developer.yahoo.co.jp/dashboard/ ）。
- 費用: ページ上に記載なし（API使用料の記載は確認できず＝無料と推測だが未確認）。審査: 導入ページに審査プロセスの記載なし。登録可能数: 1IDあたり最大10アプリ。
- 登録フォームの必須項目（アプリ名・URL・種別）は取得ページでは確認できず（要実画面確認）。

### 4.2 楽天
- 手順: 楽天会員ログイン → https://webservice.rakuten.co.jp/app/create でアプリ新規登録（必須: アプリ名、アプリURL。任意: 許可コールバックドメイン等）→ applicationId と accessKey 取得。2026-02-10 以降は新認証で再登録が必須。1デベロッパー最大5アプリ（2025-11時点の英語ガイド）。アフィリエイトIDは1デベロッパーにつき1つ。
- 費用: 規約第7条で別途定める場合ありとの記載のみ。現行の無料/有料は未確認（これまで無料）。審査: 通常の登録に審査の記載なし（規約第4条で登録拒否の権利あり）。
- **重大: 公式ブログ（2026-11-09付）によると、UIポータル（管理画面）はメンテナンスで停止中、復旧時期未定。「アプリの新規作成」「アプリ情報の確認・更新」ができない。既存登録済みアプリは引き続きAPI利用可。** 2026-12-15 時点で復旧告知はブログ上に見当たらない（ブログ最新ページ確認）。→ 新規登録は現状できない可能性が高い。ライブの管理画面は503で確認不可。

---

## 5. ユーザーが判断すべき事項
1. **収益化の有無**: Yahoo は原則非商用で、商用は事前問い合わせ。楽天は収益化手段が Rakuten Affiliate に限定。プレ値速報で広告・アフィリエイト（他社含む）を載せるかで可否が変わる。
2. **公開LPへの価格掲載**: 両社とも価格データの保存期間・再掲載の明文が確認できず（楽天は不特定多数との共有保存を禁止）。公開PUBLICリポジトリ・GitHub Pages に価格を含むデータをコミットしてよいか、問い合わせるか、リンクのみ・非保存（表示時取得）にするか。リポジトリが PUBLIC のため特に注意。
3. **クレジット表示**: 両社とも必須（Yahoo: ページ下部に定型HTML、楽天: バッジ/テキスト）。LP全274ページへの掲載方法。
4. **楽天の新規登録待ち**: ポータル停止中。復旧待つか Yahoo のみ先行か。
5. **楽天 20260701 版への対応**: 20260401 は 2027-01-18 廃止。実装は 20260701 前提で、仕様ページ復旧後に差分確認。
6. **Referer/Origin と許可ドメイン**: 楽天で必要かを登録時に実機確認（一次資料未確認）。サーバ（GitHub Actions）からの呼び出しにReferer付与が要るか。
7. **ポイント系データの使い方**: Yahoo の point.amount/bonusAmount は0固定。lyLimited* を使う。楽天は商品別ポイント倍率のみ（24時間以内終了は出ない）。
8. **中古/新品**: Yahoo は condition=used/new で分離可。楽天は絞り込みパラメータ無し（未確認）で、新品価格の混在・誤判定リスクがある。
9. **レート**: Yahoo は約1クエリ/秒、楽天は数値非公表。polite.py 方針に従い、公式API経由のみ、1リクエスト/秒以下に抑える運用が安全（公式の API 利用は CLAUDE.md の許可範囲）。

## 6. 未確認項目一覧
- 楽天 20260701 版の仕様ページ全文、日本語原文の規約・移行ガイド、FAQ（403/503）
- 楽天の Referer/Origin 要件（一次資料）、数値のレート制限、中古/新品の扱い、無料/有料の現行規定
- Yahoo: results の最大値、query/jan_code の必須条件、商品検索API単体の429条件、データ保存/キャッシュ期間の規定、費用、登録フォームの必須項目、第2章以外の API 特約の有無
- 取得方法の注記: 楽天の仕様・規約・クレジットは Wayback Machine（web.archive.org/…id_/…）由来。楽天の告知は公式ブログのライブ取得。
