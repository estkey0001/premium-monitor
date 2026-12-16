# Secrets と外部 API の設定

通知・海外価格・公式 API の有効化手順。`CLAUDE.md` から移した。

## 通知 Secrets 設定（Discord / Telegram）

Daily LP Update ワークフローの結果通知を有効にするには、GitHub リポジトリの
Settings → Secrets and variables → Actions に以下のシークレットを設定してください。

| Secret 名 | 説明 | 必須 |
|-----------|------|------|
| `DISCORD_WEBHOOK_URL` | Discord webhook URL | どちらか一方でOK |
| `TELEGRAM_BOT_TOKEN` | Telegram Bot Token | どちらか一方でOK |
| `TELEGRAM_CHAT_ID` | Telegram Chat ID | TELEGRAM_BOT_TOKEN と対で必要 |

- どちらか一方だけでも通知可能
- 未設定の場合は自動でスキップ（エラーにならない）
- 通知スクリプト: `scripts/notify_workflow_result.py`（`--dry-run` オプションで動作確認可能）
- Secrets を渡すのは送信の手順だけ。Discord は「Notify workflow result」（ワークフローの結果の通知）、Telegram は
  「Send notifications」（今すぐ行動の通知）だけ。収集・LP の生成・通知のイベントの生成・Pages・テストには渡さない
  （deploy-check #857・#858・#859 が検査する。Phase 21〜23）
- Phase 22 から、ワークフローの結果の通知は Telegram に送らない（Telegram の Secrets は「Send notifications」だけに渡す）

### Telegram の接続の試験（canary。Phase 22）

商品の通知とは別に、Telegram に「[TEST] … 接続テスト」の1件だけを送って接続を確かめる。送るのは次が**すべて**そろったときだけ
（`python -m src.cli notification gate` では商品の通知の関門だけを表示する）。

| 条件 | 設定する場所 |
|---|---|
| Telegram の設定 | Secrets: `TELEGRAM_BOT_TOKEN`・`TELEGRAM_CHAT_ID`（「Send notifications」の手順にだけ渡る） |
| 本番の送信の許可 | Variables: `NOTIFICATION_REAL_SEND=true` |
| dry-run を外す | Variables: `NOTIFICATION_DRY_RUN=false`（商品の通知は `PRODUCT_REAL_SEND_ENABLED` が無ければ送らない） |
| 配信先 | Variables: `NOTIFICATION_PROVIDERS=telegram`（Discord を含めると関門は閉じる） |
| 接続の試験の旗 | Variables: `TELEGRAM_CANARY=true` |
| 手動の実行 | Actions → Daily LP Update → Run workflow（定時の実行では送らない） |

- 送るのは1回の実行で1件だけ。同じ試験の ID（`TELEGRAM_CANARY_ID`。既定 `telegram_canary_v1`）では二度と送らない
  （届いた・不明・失敗のどれでも。試し直すときは新しい ID を変数に設定する）
- 送る前に SENDING を main に保存する。送った後に止まったら次の実行で「届いたか不明」になり、送り直さない
- 送った後は `TELEGRAM_CANARY` を false（または削除）に戻す

### 今すぐ行動の通知（ACTIONABLE_NOW）の本番の送信（Phase 23・限定運用）

今すぐ行動の通知は outbox（`src/notifiers/outbox.py`）から送る。本番の送信は、次が**すべて**そろった**手動の実行**だけで動く
（`python -m src.cli notification gate` で各条件の可否だけを確かめられる。値は出さない）。既定はすべて閉じている。

| 条件 | 設定する場所 | 既定 |
|---|---|---|
| 商品の通知の本番の送信 | Variables: `PRODUCT_REAL_SEND_ENABLED=true`（ワークフローは手動の実行のときだけ読む。定時の実行では常に false） | false |
| 限定モード | Variables: `PRODUCT_NOTIFICATION_LIMITED_MODE`（false にすると関門が閉じる = 全開放しない） | true |
| 本番の送信の許可 | Variables: `NOTIFICATION_REAL_SEND=true` | false |
| dry-run を外す | Variables: `NOTIFICATION_DRY_RUN=false` | true |
| 配信先 | Variables: `NOTIFICATION_PROVIDERS=telegram`（Telegram だけ。Discord を含めると閉じる） | 未設定 |
| 配信先の設定（形を検査する） | Secrets: `TELEGRAM_BOT_TOKEN`・`TELEGRAM_CHAT_ID`（「Send notifications」の手順にだけ渡す） | — |
| 手動の実行 | Actions → Daily LP Update → Run workflow（`GITHUB_EVENT_NAME=workflow_dispatch`） | — |

- 1回の実行で送る商品の通知は**最大1件**（`adapters.PRODUCT_SEND_LIMIT_PER_RUN`。コードで固定し、変数では増やせない）。
  候補が複数あれば既存の順位（診断の行の並び）の先頭だけを送り、残りは READY（`limited_send_hold`）のまま次の実行に回す
- 送るのは「行動できない → できる」の移り変わりの、確定の利益・公式の購入/申込のページ・在庫の確認が新しい（抽選などは締切の前）
  ものだけ。送る直前に確かめ直す。テスト用の偽の候補は作らない
- 定時の実行（dry-run）は本番の記録を送らない（期限切れ・行動できなくなったものだけを整理する）
- 送信の手順の関門が閉じていたら、この実行の SENDING を READY に戻す（送信の要求の前なので届いたか不明にしない）
- 送った後は `PRODUCT_REAL_SEND_ENABLED` を false（または削除）・`NOTIFICATION_REAL_SEND=false`・`NOTIFICATION_DRY_RUN=true`
  に戻す（継続運用は別の Phase で決める）
- 上限は run ごと（同じ run の Re-run で送った分も数える）。候補にしてから24時間を過ぎた本番の候補は送らない（期限切れ）
- 商品の通知の実行では、接続の試験（canary）は送らない（1回の実行で Telegram に送るのは最大1件）
- 定時の実行（dry-run）で先に見つかった変化は、本番の実行では通知しない（同じ変化を二度作らない。送るのは手動の実行のその回に
  行動できるようになった商品）
- 「Send notifications」が動かなかった（取り消し・失敗）実行や、送信の手順の後の保存に失敗した実行の SENDING は、次の実行で
  「届いたか不明」になる（送り直さない側）。Telegram に届いていなければ `notification resolve <ID> not-delivered --confirm` で解決する

### Phase 24 の受入を始めるとき（Phase 25 の受入状態）

定時の CI（Daily LP Update）が、実データで「行動できない → できる」になった確定の利益商品を検知して記録する（送信しない）。
状態は運営者向けの画面の「Phase 24 の受入状態」・CI の Summary・`python -m src.cli notification readiness`・
`exports/notifications/actionable/phase24_readiness.json` で確かめる。

| 状態 | 意味 | すること |
|---|---|---|
| `PHASE24_WAITING` | 実データの候補待ち | 何もしない（定時の CI が検知を続ける） |
| `PHASE24_REAL_CANDIDATE_READY` | 受入候補あり（検知から24時間以内・今も行動できる・送っていない） | 下の手順で受入を行う |
| `PHASE24_REVIEW_REQUIRED` | 判定できなかった（診断・台帳の失敗） | CI のログを確かめる（READY とは扱わない） |

受入の手順（候補が READY のときだけ。偽の候補は作らない）:
1. reviewer の確認（Critical / High / Medium 0） 2. auditor の確認（同じ）
3. 変数を受入の値に設定（`PRODUCT_REAL_SEND_ENABLED=true`・`PRODUCT_NOTIFICATION_LIMITED_MODE=true`・`NOTIFICATION_REAL_SEND=true`・
   `NOTIFICATION_DRY_RUN=false`・`NOTIFICATION_PROVIDERS=telegram`）と、送る候補を1件だけ選ぶ
   `PHASE24_ACCEPTANCE_CANDIDATE_ID=<候補の ID>`（運営者向けの画面・Summary・`phase24_readiness.json` の16桁の ID。商品名・商品 ID では送れない）
4. Actions → Daily LP Update → Run workflow（手動の実行。定時の実行では送らない）
5. 商品の通知が1件だけ届くことを Telegram で確かめる（2通目は送らない）
6. 変数を安全な値に戻す（`PRODUCT_REAL_SEND_ENABLED=false`・`NOTIFICATION_REAL_SEND=false`・`NOTIFICATION_DRY_RUN=true`・
   `PHASE24_ACCEPTANCE_CANDIDATE_ID` を削除）

受入の関門（Phase 26）: 商品の通知は、変数の関門に加えて、受入状態が READY・指定が今の候補に完全に一致・この受入をまだ使っていない
（台帳に本番の商品の送信済み・届いたか不明が無い）ときだけ送る。受入で1件送った後は、変数を戻し忘れても・同じ run の Re-run でも・
保留の候補を指定しても送らない（受入済み。追加の送信は別の判断）。届いたか不明なら人が解決するまで送らない。出し直し待ち（429・503）は
同じ候補だけ（変数を戻さずに次の手動の実行をすると、出し直し待ちの同じ候補はもう一度送られる。届いたか不明を not-delivered で
解決した後も同じ。止めたいときは変数を安全な値に戻す）。送れずに終わった（失敗・期限切れ）後は、別の候補を明示して指定したときだけ
新しい受入になる。届いたか不明を cancel で解決したものは、届いていたかもしれないので受入済みとして扱う。

- 受入の実行は、定時の実行で検知した変化を検知から24時間以内なら引き継いで送る（検知の時刻は変えない。それより古い変化は送らない）
- 候補が複数でも送るのは既存の順位の先頭の1件だけ（残りは次の手動の実行へ。検知から24時間を過ぎたら外れる）

届いたか不明（UNKNOWN_DELIVERY）の配信は自動では送り直さない。人が配信先で確かめて、手元で解決する:

```bash
python -m src.cli notification list-unknown
python -m src.cli notification resolve <通知の ID> delivered|not-delivered|cancel|keep-unknown --confirm
```

解決は main の台帳と手元の台帳が同じときだけ書き換える（`git pull` で合わせてから）。台帳だけをコミットして
`git push origin tcg-push:main`（CI の実行中は push しない）。


## eBay の成約（Marketplace Insights API。Phase 13）

eBay の成約（売れた価格・成約日時）は **Marketplace Insights API** だけで取る。CI の「eBay SOLD (Marketplace Insights)」
のステップ（`scripts/collect_ebay_sold.py`）が毎回呼ばれ、次の4つが**すべて**そろったときだけ取りに行く。
1つでも欠けていれば通信0で、状態だけを `exports/sold_history/collect_status.json` に書く（CI は失敗にしない）。

| 順 | 条件 | 設定する場所 | 欠けているときの状態 |
|---|---|---|---|
| 1 | 資格情報 | Secrets: `EBAY_CLIENT_ID`・`EBAY_CLIENT_SECRET` | `PENDING_USER_CONFIGURATION` |
| 2 | Marketplace Insights API の利用許可（eBay の審査制・Limited Release）を人が確認した | Variables: `EBAY_INSIGHTS_APPROVED=true` | `PENDING_EBAY_APPROVAL` |
| 3 | 成約のデータを**公開リポジトリ**（`exports/`）に保存してよいと、eBay の API の利用規約で人が確認した | Variables: `EBAY_SOLD_LICENSE_CONFIRMED=true` | `PENDING_LICENSE_CONFIRMATION` |
| 4 | 取得の明示・dry-run でない | Variables: `ENABLE_EBAY_API=true`・`API_DRY_RUN=false` | `DISABLED` / `DRY_RUN` |

- `ENABLE_EBAY_API=true` だけでは取りに行かない。`ENABLE_EBAY_API=false` にすれば、いつでも通信0に戻せる（停止スイッチ）。
- `API_DRY_RUN=false` は楽天・Yahoo の API のステップにも効く。
- 利用規約の解釈は推測しない。確認できるまで 3 を true にしない。
- token の取得で 401 が返ったら `AUTH_FAILED`（資格情報の誤り）、400（invalid_scope）か 403 が返ったら `PENDING_EBAY_APPROVAL`（許可が無い）。
- 429 は Retry-After（秒数・HTTP-date）に従う。120秒を超える待ちを求められたら、その実行では取りに行かない。

### 段階（勝手に広げない）

1. **canary**（`EBAY_SOLD_CANARY=true` が既定）: 1商品（`EBAY_SOLD_CANARY_PRODUCT`。既定は `prod_ps5_pro`）だけを取る。
   取得・変換・報告（`exports/sold_history/canary.json`）までで、**成約の履歴には書かない**（ルート・利益商品に入らない）。
   報告の内容: 検索語・マーケット（EBAY_US）・返ってきた件数・使えた件数・使わなかった件数と理由・成約日時の範囲・
   状態・価格の範囲・item ID・ライセンスの状態・関門の結果。
   - PS5 Pro は eBay US では地域の型番（CFI-7000 / CFI-7100 / CFI-7014 など）が混ざる。canary の報告で使えた件数が
     少なければ、`EBAY_SOLD_CANARY_PRODUCT` を段階の一覧の別の商品（`prod_x100vi` など、型番が世界共通の商品）に変える
2. canary が合格（`passed: true`）したら、人が報告を見てから `EBAY_SOLD_CANARY=false` にする。
   ここから成約の履歴（`exports/sold_history/latest.json`）に書く。段階は `EBAY_SOLD_STAGE`（1 → 3 → 10 商品）。
3. 段階ごとの関門: 誤った成約・同一性の誤り・秘密の値・アクセス制限・重複・取得の失敗がすべて0で、使える成約が1件以上。
   通らなければ履歴に書かない。前の段階を通っていなければ（`exports/sold_history/rollout.json`）、指定しても段階を上げない。
   10商品より先には広げない（全商品への展開はしない）。

### ローカルでの確認

```bash
python scripts/collect_ebay_sold.py --dry-run
```

送る予定のリクエストと、4つの条件の状態だけを出す（ネットワークに出ない・秘密の値は出さない）。

### 使わなくなったもの

- `EBAY_APP_ID` と Finding API（`findItemsByKeywords`・`findCompletedItems`）: 2025-02-05 に廃止された。呼ぶコードは
  Phase 13 で削除した（`EBAY_CLIENT_ID` を登録しても、廃止された API へ client id を送らない）。
- eBay の検索結果の HTML: Phase 12 で取得を停止した。`scripts/update_overseas_prices.py` は eBay を取らない。


## 自動取得の拡張（2026-07-23）— キー投入で自動起動

「できるだけ自動取得」方針。以下は**Secret を登録するだけで自動化が起動**する設計。
未設定でも動作する（手動キュレーションが働く。HTML の取得には戻らない）。

### 公式定価コレクター（キー不要・実装済み）
- `apple/ricoh/fujifilm` に加え `canon/nikon/sony` を追加（`src/collectors/official/`）。
- 日次CIで `python -m src.cli collect-official` が走り公式定価を自動更新。
- **canon/nikon/sony を実際に収集するには** `product_source_config` に各商品の
  公式ストア `target_url` を登録する必要がある（未登録の商品は安全にスキップ）。
- robots.txt 準拠・`rate_limit_sec` 遵守で低頻度アクセス。

### 公式API統合（env-gated・キー投入で自動有効化）
`src/collectors/api/official_apis.py`。GitHub Secrets にキーを登録し、Variables の `ENABLE_RAKUTEN_API` /
`ENABLE_YAHOO_API` を true と明示したときだけ API を使う（CI の既定は false。キーが無い・true 以外なら通信0。Phase 13）:

| Secret 名 | 用途 | 効果 |
|-----------|------|------|
| `RAKUTEN_APP_ID` + `RAKUTEN_ACCESS_KEY` | 楽天 Ichiba Item Search API | 楽天の新品価格を API で取得（HTML の取得は停止）。2026-02-10 の新認証で applicationId と accessKey の**両方が必須**（片方だけでは取得しない）。旧 app.rakuten.co.jp は 2026-05-14 停止。エンドポイントは公式の一次資料で確認できた 20260401 版（2027-01-18 廃止予定。20260701 は公式ページを取得できず未確認のため使わない。詳細は internal/audits/2026-12-15_価格取得基盤/楽天_20260701の再確認.md）。許可ドメインを登録したときだけ `RAKUTEN_REFERER` に設定（Referer の要件は公式の一次資料で未確認）|
| `RAKUTEN_AFFILIATE_ID` | 楽天アフィリ（任意）| 任意 |
| `YAHOO_SHOPPING_APP_ID` | Yahoo!ショッピング API | 新品ショッピング価格（※落札soldとは別種・混在させない）|

### 自動化できない領域（ToS・正直な上限）
- **メルカリ / ラクマ**: スクレイピング禁止・公式価格APIなし → **手動キュレーション継続**が正しい設計。
- **クラウドIPブロック**: GitHub Actions のIPは多くの日本の小売サイトにブロックされる（成功率が上がらない主因）。ブロックは回避しない（プロキシ・偽装はしない。取得元の判断を尊重して、その実行では打ち切る）。

