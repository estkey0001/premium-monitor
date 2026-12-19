# 既存 OSS と自作の比較（2026-12-16。隔離した venv で実測。requirements.txt は変更していない）

再現: 別の venv に `price-parser python-stdnum rapidfuzz` を入れ、リポジトリのルートで `python internal/audits/2026-12-16_次フェーズ/oss_compare.py`。

| 用途 | 比較 | 結果 | 採否 |
|---|---|---|---|
| 価格文字列（15 ケース。正解は人が決めた） | 自作 `parse_price_guarded` / price-parser 0.5.1 / price-parser＋NFKC | 自作: 一致 12、**誤価格 0**、取りこぼし 3（「1万2千円」「1.5万円」「税込 ¥1,980 〜」は None）。price-parser: 一致 9、**誤価格 6**（全角「１２，３４０円」→12、「1万2千円」→1、「0円」→0、「ポイント 1,000pt」→1000、「送料 ¥800」→800）。NFKC 前処理でも誤価格 5 | **不採用**。誤価格は最悪の誤り。取りこぼしは None で安全に落ちる自作を維持（万円・千円の展開は別途検討） |
| JAN 検証（7 ケース＋乱数 20,000 件） | 自作 `jan_ok` / python-stdnum 2.2（LGPL-2.1） | 判定の差 0 件。速度は自作 23ms／stdnum 51ms | **不採用**（同一精度で依存と LGPL が増えるだけ） |
| 商品名の曖昧一致（9 ペア。容量・色・世代違いを含む） | difflib / RapidFuzz ratio / token_set_ratio | 閾値 90: difflib 誤一致 0・取りこぼし 1、ratio 同じ、token_set 誤一致 3 | **不採用**。容量・色違いを誤一致させるため。同一性は JAN・型番で決め、文字列の類似は候補提示だけ（現状の方針どおり） |
| changedetection.io | プロキシ・ブラウザ操作が前面。禁止事項に近い | 導入せず | **不採用**（在庫復活の判定の考え方だけ参考） |
| extruct | JSON-LD は標準 json＋既存 `jsonld_offers.py` で足りる。依存が重く最終リリースが 2024-11 | 比較用の実ページが取得できず未実測 | 保留 |

出典: https://github.com/scrapinghub/price-parser / https://github.com/arthurdejong/python-stdnum / https://github.com/rapidfuzz/RapidFuzz / https://github.com/dgtlmoon/changedetection.io / https://github.com/scrapinghub/extruct
