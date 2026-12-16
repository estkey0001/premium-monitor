# Phase 1 事実調査: 収集基盤（GitHub Actions + Mac mini）設計用

調査日: 2026-12-15。読み取り専用。各サイトへのアクセスは robots.txt・規約・お知らせの各1回の閲覧のみ（curl は正直な UA `premium-monitor-research/1.0 (read-only check)` で robots.txt 6本を各1回、キタムラ規約ページ1回）。回避行為・商品ページ取得・ログインはしていない。取れなかったものは「未確認」。

## 0. 先に結論（重要な事実）

- 「手元では取れる」は一律ではない。この Mac から正直な UA で取った結果は、k-tai-iosys.com / net-chuko.com / netoff / dospara は robots.txt が 200、**mapcamera.com は robots.txt すら 403（Akamai の Access Denied、Reference #18.a46e2317...）**。Actions でも同じ URL が 403。つまりマップカメラは Actions 固有の問題ではない可能性が高い（UA・TLS・ボット判定など。IP と断定しない）。
- **じゃんぱらは 2026-11-25 から Web サイトのサービスを一時停止中**（不正アクセス、2026-12-04 に個人情報漏えいのおそれの告知）。www.janpara.co.jp は robots.txt も含め `/error_res.html`（メンテナンス告知）に飛ばされた。Actions の 429 の前に、そもそも停止中の可能性がある。取得を増やす・別手段で取り直すのは不適切。
- 7社とも、公式 API・CSV・アフィリエイト商品フィード・提携窓口は、公式サイト上で**確認できなかった**（「無い」とは断定しない。問い合わせ窓口に確認が必要）。
- 規約に「スクレイピング」を明示禁止する条文は、確認できた範囲では無かった。ただし「営利目的の利用」「複製・転載」「サーバー負荷」「第三者開示」の条項があり、**公開 LP への価格の再掲載は許諾なしに安全とは言えない**。法的判断は専門家確認が必要。

## 1. 利用規約（自動取得・内部利用・第三者提供/再掲載）

| 店 | 規約URL（確認した原文） | 要点 |
|---|---|---|
| イオシス | https://k-tai-iosys.com/helps/site/terms.php（買取利用規約） | スクレイピング/ロボット/価格再掲載の直接条項は「なし」。第6条3項: サービス利用で得た情報（条件・価格・取引履歴・Web表示内容）の第三者開示を禁止。第23条: 無断の複製・転載・二次利用の禁止。第9条12号: 営利目的の利用の禁止。第9条3号: サービスの円滑な提供を阻害するおそれのある行為。適用範囲は買取サービス（第1条）。閲覧だけの規約は未確認。 |
| キタムラ | https://www.net-chuko.com/ec/page/guide/kiyaku（中古サービス利用規約）、https://www.kitamura.co.jp/policy/store_agreement.html（店舗規約） | 店舗規約（第1〜9条）に自動取得・転載の条項は「なし」（第1条: 閲覧・利用で同意とみなす、第2条: 複数アカウント禁止）。中古サービス利用規約は本文を取得できず（JS 描画で2.4KBのみ）、検索結果の二次情報では「転売・再販目的の利用不可」。**中古サービス利用規約の本文は未確認。** 「サイトのご利用について」ページも未確認。 |
| マップカメラ | https://www.mapcamera.com/kiyaku/terms_kaitori.html（買取）ほか /kiyaku/ 配下 | **取得できず（403）**。検索結果でも自動収集を扱う条文は見つからなかったが、二次情報のみで未確認。 |
| じゃんぱら | 利用規約ページは見つからず（https://about.janpara.co.jp/ にはプライバシー・古物表記のみ） | 規約**未確認**。サイトは停止中（上記）。お知らせ https://about.janpara.co.jp/985/ は PDF で本文を読み取れず（概要は www.janpara.co.jp/error_res.html の本文から）。 |
| ネットオフ | https://www.netoff.co.jp/use/ | 自動取得/価格再掲載の直接条項は「なし」。第11条(2): サービスに支障をきたすおそれのある行為、(9): 営利目的の利用、(10): 不適当と判断する行為の禁止。第45条1項: 権利者の許諾なく、著作権の私的複製等の範囲外で情報を使うことの禁止。 |
| ドスパラ | https://www.dospara.co.jp/5info/cts_immunity.html（免責事項・著作権） | 自動取得の条項は「なし」。書面の事前承諾なしの複製・配布・再出版・ダウンロード・表示等を禁止。個人使用かつ非商業目的のみ許可。 |
| ハードオフ | https://takuhai-kaitori.hardoff.co.jp/terms（宅配買取）、オフモール https://netmall.hardoff.co.jp/member/CMmMemberEntry.jsp（サイト利用規約） | 宅配買取規約の第10条1項(2)(3): 外部ツールの利用・作成・頒布、サーバーへの過度な負担。(22): 他ユーザー情報の収集。第6条3項: 本サービスの複製・改変禁止。「スクレイピング」の語は無し。ハードオフ公式サイト（www.hardoff.co.jp）自体の閲覧規約は未確認（フッターに規約リンクが見当たらず）。 |

注意: 上記は WebFetch の要約モデル経由の抽出が中心（二次的な要約）。条文の法的な最終確認は原文を人が読むこと。

## 2. robots.txt（2026-12-15 取得）

| 店 | 取得結果 | 内容 | 監視パスの可否 |
|---|---|---|---|
| イオシス（収集器が使うのは k-tai-iosys.com） | 200。https://k-tai-iosys.com/robots.txt | `User-agent: *` / **`Crawl-delay: 60`** / `Sitemap: https://k-tai-iosys.com/sitemap.xml`。Disallow なし | robots 上は可。ただし 60秒間隔（既存の polite.py は Crawl-delay の大きい方を使う設計）。なお iosys.co.jp 側の robots は `Disallow: /api/`, `/items?*`（WebFetch で確認）。 |
| キタムラ（net-chuko.com） | 200（この Mac）。**Actions は 403** | `User-agent: *` / `Disallow: /buy/photo.do*?ac=`, `/buy/photo.do*&ac=`, `/buy/detail.do*?ac=`, `/buy/detail.do*&ac=` / Sitemap 6本。Crawl-delay なし | 買取詳細（`/buy/detail.do` の `ac=` 付き）は不可。それ以外のパスは robots 上は可。kitamura.jp / ec.kitamura.jp は未確認（Actions では ec.kitamura.jp の名前解決失敗）。 |
| マップカメラ | **403（Akamai Access Denied）。この Mac でも Actions でも** | 内容を取得できず＝**未確認** | 判断不能。robots が読めない店は「取得しない」が既存方針（robots_unreachable 扱い）。 |
| じゃんぱら | サービス停止告知へリダイレクト（200 だが robots ではない） | **未確認** | 判断不能。 |
| ネットオフ | 200。https://www.netoff.co.jp/robots.txt | baiduspider 等の特定 bot は全禁止。Googlebot は2パスのみ禁止。`*` は `/wp-json/wp/v2/swell-ct-ad-data`, `/wp-json/wp/v2/swell-ct-btn-data`, `/parts/footer.jsp` を禁止。Crawl-delay なし。Sitemap 多数 | 買取検索・商品ページは robots 上は可。 |
| ドスパラ | 200。https://www.dospara.co.jp/robots.txt | `User-Agent: *` のみ（Disallow なし）。Sitemap 6本（sitemap_0〜3, custom, index） | robots 上は可。 |
| ハードオフ | 200（WebFetch）。https://www.hardoff.co.jp/robots.txt | `User-agent: *` / `Disallow: /wp-admin/` / `Allow: /wp-admin/admin-ajax.php` / `Sitemap: https://www.hardoff.co.jp/wp-sitemap.xml` | 一般ページは robots 上は可。 |

## 3. 公式 API・CSV・フィード・提携窓口

7社とも、確認した公式ページ（トップ・フッター・規約・robots/sitemap）に API/CSV/アフィリエイトの商品フィード/提携窓口の記載は**見当たらなかった**。ネットオフのフッターに外部サービスへの誘導リンクはあるが、価格データ提供の窓口ではない。検索でも該当情報なし。第三者の集約 API（kaitorix.app: JAN で38店の買取価格、無料枠 1日30回）はあるが、店の公式ではなく、利用規約・再掲載条件は未確認（本件では採用判断の対象外、参考情報）。
→ 「無い」とは断定せず、各社の法人・提携の問い合わせフォームで「買取価格の公開 LP への掲載可否・データ提供」を照会するのが確実（ユーザー判断事項）。

## 4. Actions と手元で結果が違う要因

### 4-1. 実際の Actions ログ（Daily LP Update Run 49369072143、2026-12-14 19:09Z 開始、結論 success、所要 1h50m、`gh run view --log` 保存済み）

収集器の UA は正直な `PremiumMonitor/1.0 (+https://github.com/estkey0001/premium-monitor)`（src/collectors/polite.py:20。ブラウザは名乗らない）。

| 店 | ログの事実（行は取得したログ内） |
|---|---|
| イオシス | `[イオシス] HTTP error https://k-tai-iosys.com/pricelist/smartphone/iphone/: 403 Client Error: Forbidden` → `[iosys] http_403 のため、この実行では以後の取得をやめる`。全行 FAILED [http_403]。「3日連続失敗（required）: iosys, mobile_ichiban, netoff」 |
| じゃんぱら | `[じゃんぱら] HTTP 429 — 再試行しない` → `[janpara] rate_limited_429 のため以後の取得をやめる`。全行 FAILED [rate_limited_429]。※サイト自体が 11/25 から停止告知中。 |
| ネットオフ | HTTP は成功（エラーなし）だが `Price not found`（iphone17pro256/512, pm256/512 すべて）→ [price_not_found]。**ブロックではなく、HTML は取れているが抽出できていない**（セレクタ・JS 描画・ページ構造の可能性。未調査）。 |
| ドスパラ | `HTTP error https://www.dospara.co.jp/kaitori/web/search?keyword=...: 404`（Switch2・PS5 Pro）。**URL が存在しない**（ブロックではない）。 |
| ハードオフ | `HTTP error https://www.hardoff.co.jp/search/?keyword=...: 404`。2回続いたため打ち切り（`http_404 が2回続いた`）。**URL が存在しない**（ブロックではない）。 |
| マップカメラ | `GET /robots.txt HTTP/1.1" 403 385` → `[src_mapcamera] site_blocked`。抽選ページも `[camera_retailers] HTTP 403: https://www.mapcamera.com/ec/shop/lottery`。 |
| キタムラ | `www.net-chuko.com GET /robots.txt 403 None` → `[src_kitamura] site_blocked`。`ec.kitamura.jp` は `Failed to resolve`（名前解決失敗）で抽選ページ取得不可。 |
| 全体 | `Collector Quality: OK=19/66 取得失敗率 65.2%・行の失敗 42・1件も取れなかった店 12`。geo_mobile は robots.txt の ConnectTimeout、2ndstreet/geo は 403、surugaya は site_blocked。 |

注: 上記のうちカメラ買取のキタムラ/マップカメラ価格は、LP 上では `buyback_surge` の記録（例: キタムラ/マップカメラ/じゃんぱら）が出ているが、同日のログ上は site_blocked のため、価格の取得元（手動 CSV・過去値）は別途確認が必要（本調査では未追跡。鮮度偽装の観点で要確認）。

### 4-2. 差異要因の候補（IP起因と断定しない）

1. 接続元の評判・種別（データセンター/クラウド ASN、共有 IP の過去の大量アクセス）: 候補。キタムラは「この Mac は 200、Actions は 403」と整合。
2. WAF/Bot 判定（Akamai 等）による UA・TLS フィンガープリント・ヘッダ（Accept-Language 等）・Cookie の有無: マップカメラは**この Mac でも正直な UA の curl は 403**。通常のブラウザなら通る可能性があるが、**UA 偽装での回避は行わない**ため、これが真因かは確認できない。
3. ブラウザ有無・JS 要否: ネットオフの price_not_found は JS 描画の可能性。キタムラ規約ページは JS 描画で curl では本文が取れなかった。Playwright 利用箇所と requests 利用箇所で結果が違う可能性。
4. URL・リダイレクト: ドスパラ/ハードオフは URL 自体が 404（収集器側の URL が古い/誤り）。イオシスは k-tai-iosys.com と iosys.co.jp でドメインが別。ec.kitamura.jp は名前解決失敗（ホスト名変更/廃止の可能性）。じゃんぱらは停止告知ページへのリダイレクト。
5. レート制限: じゃんぱらの 429、イオシスは Crawl-delay 60 に対する間隔。既存のレートリミッタはドメインごとに待機（ログに 57秒待機等）。
6. 時間帯・負荷: 実行は JST 04:12 頃（UTC 19:12）。時間帯依存は未検証。
7. サービス側事情: じゃんぱら停止、ハードオフ「不正ログイン増加に伴うセキュリティ強化」告知（2026-11-25、https://www.hardoff.co.jp/news/info/n5155/ 。ボット対策の記載はなし）。業界全体で不正アクセス対策が強化されている可能性（推測）。
8. 取得側の問題: DNS 失敗・ConnectTimeout（geomobile.jp, mugiwara-store, biccamera, yodobashi 等）は、ブロックではなく接続自体の失敗。ランナーのネットワーク由来の可能性（未検証）。

## 5. Mac mini 構成の比較（設計のみ。登録・設定は未実施）

前提: Mac mini は個人情報・他プロジェクトが同居。リポジトリ estkey0001/premium-monitor は **PUBLIC**（確認済み）。

GitHub 公式ドキュメントの原文:
- https://docs.github.com/en/actions/reference/security/secure-use : 「self-hosted runners should almost never be used for public repositories」。公開リポジトリは誰でも PR を出せ、フォークの PR 経由で runner 上に危険なコードが実行されうる。self-hosted runner は GitHub-hosted のような使い捨ての保証が無く、永続的に侵害されうる。JIT/ephemeral runner はジョブ1回で削除できるが、ハード再利用で環境情報が漏れうる。runner group で到達範囲を制限、`GITHUB_TOKEN` は読み取り専用を既定にし、runner マシン上の機密を最小化せよ。
- https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners : 「We recommend that you only use self-hosted runners with private repositories.」

| 案 | 権限分離 | 外部コード実行リスク | 運用コスト | 障害時 |
|---|---|---|---|---|
| A: launchd のローカル定時実行（自分のユーザー） | 弱い（自分のホームの鍵・Cookie・他プロジェクトに到達可能） | 自分で管理したコードのみなら小。依存パッケージ・取得 HTML のパーサ脆弱性は残る | 低（plist + スクリプト） | Mac のスリープ/停止で実行漏れ。launchd は復帰後に実行（StartCalendarInterval）。通知は自前 |
| A': launchd + **専用の標準ユーザー**（管理者権限なし、FileVault、専用ディレクトリ、専用 venv） | 中〜強（ホーム・他ユーザーのファイルに触れない。macOS のユーザー分離） | 小〜中 | 低〜中（初回設定、ユーザー切替の運用） | 同上。LaunchDaemon でログアウト中も動かせる |
| B: 隔離環境（コンテナ/VM。例: Linux VM、Docker Desktop） | 強（ホスト非共有、ネットワーク制限可） | 最小 | 中〜高（VM 保守、Playwright 用イメージ、更新） | VM 停止に注意。ホスト側の監視が必要。Apple シリコンでは Linux VM/コンテナが可能（具体製品は未検証） |
| C: self-hosted runner（Actions のジョブをMac miniで実行） | runner を専用ユーザー/VM にしても公式が非推奨 | **公開リポジトリでは高**（フォークPR・ワークフロー改変経由の実行）。private でも runner の永続侵害リスク | 中（runner 更新・登録・ラベル管理） | Mac が落ちるとジョブが待機。timeout で保留 |
| D: その他（Actions の cron は維持し、Mac は「取得専用ワーカー」だけ） | A'/B と同じ | 同じ | 低〜中 | Actions 側は既存の鮮度ゲートで劣化表示、Mac 側の結果が無ければ「取得できず」とする |

推奨: **A'（専用ユーザーの launchd）を最小構成、余裕があれば B（VM）に昇格**。**C は公開リポジトリのままでは採用しない**（採るなら収集専用の非公開リポジトリ + 専用 runner group + ephemeral/JIT + 専用 VM）。

## 6. 結果の受け渡し比較

前提: 公開リポジトリに生 HTML・Cookie・認証情報・公開許可の無い価格データを置かない。

| 方式 | 内容 | 長所 | 短所/リスク |
|---|---|---|---|
| 非公開リポジトリ（収集専用） + deploy key | Mac mini から push（書き込み許可の deploy key は**そのリポジトリ1つ**限定） | 履歴・差分が残る、権限がリポジトリ単位、無料 | 鍵は Mac に保存（専用ユーザーのみ読める権限）。鍵漏洩時は当該リポジトリのみ |
| 非公開リポジトリ + fine-grained PAT | 対象リポジトリのみ・Contents:write のみ・有効期限付き | 権限の細分化、期限管理 | トークンの更新運用。公開リポジトリ側に PAT を置くと漏洩面が増える |
| 認証付き API/ストレージ（S3 等） | 署名付き URL、読み取り専用トークンを Actions Secret へ | 公開リポジトリと完全分離 | 外部サービス契約が必要（本件は未実施・設計のみ） |
| 公開リポジトリへ直接 push | — | 簡単 | **不可**（生データ・許諾の無い価格が公開される） |

注: deploy key / fine-grained PAT の権限仕様は一般知識によるもので、今回 docs.github.com の原文では**再確認していない**（導入時に確認が必要）。

### 推奨する受け渡し設計
1. Mac mini（専用ユーザー）が取得→**生 HTML・生レスポンスは Mac 内のみに保存**（保持期間を短くし、公開リポジトリ・Actions へ出さない）。
2. 抽出後の「正規化済み価格行」（店・商品・価格・取得時刻・確認 URL・取得結果の状態）を非公開リポジトリへ。
3. 公開 LP には**集計だけ**（例: 最高買取店名・レンジ・中央値・件数・取得日）を、各店の許諾範囲が確認できた項目に限って渡す。許諾が無い店は「リンクのみ」。
4. 取得時刻は実際の観測時刻（`observed_at`）を保つ。取得失敗は成功扱いにしない（CLAUDE.md のデータ鮮度ルールどおり）。タイムスタンプだけの更新は不可。
5. Actions 側は、非公開リポジトリの集計 JSON を読み取り専用の鍵で取得し、LP を生成する。Mac 側が止まったら鮮度警告バーを出す。

## 7. 推奨構成・ステップ・リスク・ユーザー判断

### 推奨構成
- Actions: 現状維持（公式サイト・API・抽選・LP 生成）。アクセス遮断されるサイトは Actions では取らない（回避しない）。
- Mac mini: 専用標準ユーザー + launchd の定時ジョブ（頻度は各店の Crawl-delay・規約に従い、1日1〜数回）。取得は `src/collectors/polite.py` 経由（robots・間隔・正直な UA）。取得できない店（マップカメラ等）は取らずに「取得不可」と表示するか、手動確認（`verified_at` 方式）。
- 受け渡し: 収集専用の非公開リポジトリ（deploy key、書き込みはその1つのみ）。公開リポジトリには集計だけ。

### ステップ（案、いずれも未実施）
1. 各社への許諾照会の文面を用意（ユーザーが送る）。
2. 取得 URL の修正（ドスパラ・ハードオフの 404、イオシスの正しいドメイン、ネットオフの抽出失敗の原因確認）。
3. Mac mini に専用ユーザー・専用ディレクトリ・専用 venv・非公開リポジトリ・deploy key を用意。
4. launchd の plist を設計し、手動で1回だけ試運転して観測。
5. 受け渡しスキーマ（正規化行・集計）と公開 LP の取り込み。deploy-check に鮮度・公開許可の検査を追加。
6. 2週間の観測後に頻度・対象を見直し。

### リスク
- 規約: スクレイピング明示禁止は無いが、営利目的・複製・第三者開示・サーバー負荷の条項あり。公開 LP での再掲載は許諾が必要になりうる（法的判断は専門家）。
- じゃんぱらは停止中・個人情報漏えい告知中。復旧後も再開時期は未定。
- マップカメラは robots.txt すら取れず、同店の取得は現状できない。回避はしない。
- 公開リポジトリで self-hosted runner を使うと、公式が警告するとおりフォーク PR 経由のコード実行リスクがある。
- Mac mini の共有環境に鍵・Cookie・個人情報が同居すること。
- 過去値の LP 表示が鮮度偽装にならないか（4-1 の注）。

### ユーザーが判断すべきこと
1. 公開 LP に載せる価格データの範囲（店名・価格をそのまま載せるか、集計だけか、リンクのみか）。各社へ許諾の照会をするか。
2. Mac mini の構成（A' 専用ユーザー か B 仮想環境 か）。C（self-hosted runner）は公開リポジトリでは不採用でよいか。
3. 収集専用の非公開リポジトリを作るか（外部サービス契約は不要、GitHub のみ）。
4. じゃんぱら・マップカメラ・キタムラ（Actions で 403）の扱い: 取らない／手動確認／許諾照会後に再検討。
5. 取得頻度の上限（イオシスは Crawl-delay 60 秒）。
