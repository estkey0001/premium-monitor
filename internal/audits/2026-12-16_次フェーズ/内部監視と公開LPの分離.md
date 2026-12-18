# 内部監視と公開 LP の分離（設計）

取得したデータを5つの用途に分け、用途ごとに台帳（`data/publication_ledger.json`）の許可を独立に確認する。
**公開の許可が無いことを理由に、許可されている内部利用を止めない。** 逆に、取得・内部利用・保存の許可が確認できない取得元は、許可済みとして扱わない（既定は拒否）。

## 用途と必要な許可

| # | 用途 | 必要な許可（すべて） | 出力先 | 公開側に出るもの |
|---|---|---|---|---|
| 1 | 内部での価格調査 | fetch_allowed + internal_use_allowed | メモリ上（保存しない） | なし |
| 2 | 内部での利益計算 | fetch_allowed + internal_use_allowed（+ 履歴に残すなら storage_allowed） | `.private/` | なし |
| 3 | 非公開の仕入れ候補一覧 | 上と同じ + storage_allowed | `.private/product_acquisition_status.*` | なし |
| 4 | 内部通知候補（配信しない） | 上と同じ。候補は `notify=False`、重複防止の台帳で冷却 | `.private/stock_probe.json` | なし |
| 5 | 一般公開 LP | 上 + 個別価格は price_republish_allowed、在庫・商品情報は stock_publish_allowed、URL は evidence_url_publish_allowed（それぞれ独立）。集計は aggregate_publish_allowed と許可した種類だけ | `exports/`・`docs/` | 許可した項目だけ（明示選択） |

- 判定は `src/market/publication_guard.py` の1か所: `can_fetch` / `can_use_internally` / `can_store` / `can_publish_price` / `can_publish_stock` / `url_publishable`。
- 台帳の `evidence_urls`（規約の根拠URL）が在るだけでは、URL の公開許可とみなさない。
- 許可が失効（期限切れ・取消・未承認）したら、取得も既存キャッシュ・履歴の再利用も止まる。既存ファイルは消さず、使わないだけ。

## いまの状態（実測）

- 台帳の承認済み取得元は **0 件**。販売店ページの自動取得（`collect_retail_stock`）は、台帳に承認が入るまで1件も取りに行かない（意図どおり）。
- 承認は人が規約を確認して行う。AI は approved にしない。承認を入れれば、用途 1〜4 はそのまま動く（公開 LP は別の許可が要る）。

## Mac mini での非公開監視（最小構成。今回は常駐化・外部リポジトリ作成・鍵発行をしない）

既存設計（`ops/mac_mini_collector/README.md`、`scripts/local_collector_handoff.py`）を使う。必要な最小構成:

1. 非公開の置き場（git の作業ツリーの外。例: ホームの下の専用フォルダ）。`local_collector_handoff` は作業ツリー内への書き出しを拒否する。
2. 手動実行 `python scripts/stock_probe.py`（既定は dry-run。取得は台帳が許可した取得元だけ）。
3. 実行の頻度は人が決める（cron / launchd への登録は別の承認事項。今回は登録しない）。
4. 結果（`.private/` 配下）は公開リポジトリに入れない。公開側へ出すのは台帳が許可した項目だけ。
5. 取得は `src/collectors/polite.py` 経由（robots.txt・取得元ごとの間隔・連続失敗での停止・正直な User-Agent）。

常駐化するときに必要になる判断（今回は実施しない）: 実行ユーザー・実行間隔・失敗時の通知先・ログの保存期間・鍵（GitHub への push をしないなら不要）。

## Mac mini の推奨構成・最低限の設定・頻度・停止方法（提案のみ。常駐化・本番接続はしていない）

| 項目 | 推奨 | 理由 |
|---|---|---|
| 実行 | `python3 scripts/stock_probe.py --profit` を手動、または人が登録した launchd/cron から1回ずつ起動（常駐プロセスにしない） | 失敗時に残るプロセスがなく、止めやすい |
| 頻度 | 販売店ごとの最短間隔 30 分（`MIN_INTERVAL_MIN`。短縮しない）。全体では 1〜2 時間に 1 回が目安。IN_STOCK の有効期間 3 時間より短く回さないと「購入可能」が毎回期限切れになる | 在庫の有効期間は延長しない。取得件数は頻度と取得元の追加で増やす |
| 最低限の設定 | ①承認済みの取得元が `data/publication_ledger.json` にあること（現在 0 件のため何も取得しない）②`config/retail_store_catalog.yaml` の対象③`.private/` が git 管理外であること④Python 3.11 と `requirements.txt` | 台帳が無ければ取得しない設計 |
| 出力 | `.private/stock_probe.json`・`stock_probe_state.json`・`stock_history_probe.json`（非公開） | 公開リポジトリに入れない |
| 通知 | 候補は `notify=False`・`candidates_delivered=False`。配信は別の承認事項 | 重複防止の台帳は state の `candidates_generated`（「生成した」記録。配信した記録ではない。冷却 12 時間）。`candidates_delivered` は常に空 |
| 状態の引き継ぎ | `stock_probe_state.json`（schema `stock_probe_state`・version 2）に店舗ごとの最終試行・連続失敗・`next_allowed_at`（失敗が続くと指数的に延長・上限 24 時間）、商品ごとの最終取得、価格・在庫・在庫復活の履歴を保存。壊れた・未知のものは初期化して理由を出力（`state.load`）。台帳で保存できなくなった取得元の行は使わず書き戻さない。最新の試行が失敗した行は `unknown`（失敗理由つき）で購入可能にしない | `--state-dir` / `--out-dir`、オフライン再生は `--fixture-dir`（`--now` `--catalog` `--ledger-file` `--data-root` は `--fixture-dir` のときだけ） |
| 停止方法 | 登録した launchd/cron の削除（`launchctl bootout` / `crontab -e`）。取得元だけ止めるなら台帳の `fetch_allowed` を false にする。403・429 や連続 2 回の失敗は自動でその取得元を打ち切る | 台帳を false にすれば次の実行から取得しない |
| 実行の検証 | 初回は手動で 1 回だけ実行し、`.private/stock_probe.json` の `status` と `stopped_sources` を確認する | |
