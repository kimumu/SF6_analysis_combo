# Codex解析アプリの仕様と検証手順

利用者向けの起動方法と依頼文は [README](README.md) にあります。対象はWindows上のローカルアプリです。

## 処理の分担

| 役割 | 実装 | 入出力 |
| --- | --- | --- |
| 録画と品質確認 | `sf6_analysis/capture/`、`io/video_source.py` | 手動で再生したリプレイのOBS録画、収録状態のレポート |
| 受付と再開 | `review_batch.py`、`review_media.py` | フォルダ直下の録画から受付IDを作り、待機中の1本と作業場所を返す |
| 映像の確認と記録 | [sf6-replay-review](skills/sf6-replay-review/SKILL.md) | Codexが動画理解で指定された試合を確認し、試合情報とラウンド別の下書きを作る |
| 検査と保存 | `review_quality.py`、`codex_reviews.py`、`io/export.py` | 下書きを組み立て、形式・体力収支・件数・関連IDを検査し、試合単位でJSONを保存する |
| 表示と再生 | `app.py`、`app_reviews.html`、`app_ui.js`、`app_reviews.js` | 受付、試合一覧、元動画の再生、解説、JSONの読み込みと書き出し |
| 集計 | `app_combat.js`、`app_setplay.js`、`app_compare.js` | 1試合の明細と複数試合の比較、表示中の結果のCSV出力 |
| 技振り・間合い | `move_logs.py`、`app_moves.js` | [ラウンド別の技振り](docs/moves.md)の検査、距離帯と結果の集計、前後の技への移動 |
| 技振りの下書きと照合 | `move_review.py`、`move_audit.py`、`move_view.html` | アプリと共通の検査、保留からの再開、CSV・単独閲覧用HTML出力 |
| フレーム確認の補助 | `move_frames.py` | 赤い持続表示の候補時刻と床目盛りの再計測 |
| 保存先の解決 | `locations.py` | アプリ・受付CLI・技振りの保存先を同じローカル設定から決定 |

### 守るべき動作

- アプリは127.0.0.1で待ち受け、接続先と送信元を確認する。APIには起動ごとのトークンを使う。動画再生時のみURLのトークンも受け付け、照合済みの元動画を指定バイト範囲で返す。
- 受付と録画の準備はローカルで行う。動画理解への送信は利用者が解析を依頼した範囲に限定する。1本ずつ登録または保留し、再開時も同じ受付ID・指定番号を使う。[受付の詳細](docs/review_batch.md)
- 1試合の識別子は元動画のSHA-256。軽量コピーを解析に使っても、時刻・保存先・再生は原本に合わせる。別の視点で同じ動画を再登録する場合も1件として扱う。
- 新規解析は [品質検査](docs/review_quality.md) を通してから登録する。未解決の試合は理由と下書きを残す。登録済みの結果を一括処理で上書きしない。過去の `sf6.codex.v1` は引き続き表示・読み込みできる。
- 解説の `events` は注目場面の抜粋。集計には [combat](docs/combat_log.md) の明細を使い、未確認と0件を区別する。比較では対象のラウンド数や機会数を分母に使う。

### ローカルのデータ

技振りは `move_logs/<原本SHA-256>/moves-r<R番号>.json` から読み取る。試合JSONと分離し、集計用の要約取得にも含めない。以下の表は `analysis/app_runs/` を基準にする。受付IDと元動画のSHA-256は用途が異なる。

| パス | 内容 |
| --- | --- |
| `review_batches/`、`last_series.json` | 受付ごとの対象、最後にセットした受付ID |
| `review_sources/` | 元動画の保存場所 |
| `drafts/<受付ID>/<番号>/` | 試合情報、各ラウンドの下書き |
| `review_holds/` | 受付と試合ごとの保留理由 |
| `review_media/` | 必要な試合だけ作る解析用の軽量コピー |
| `codex_reviews/`、`codex_reviews/history/` | 登録済みの試合と更新前のJSON |

## 開発時の確認

プロジェクト直下のPowerShellで実行する。JavaScriptのテストにはNode.jsが必要。テスト用に実際の試合を送信したり、ゲームやOBSで録画を開始したりする必要はない。

```powershell
uv sync --locked
.\.venv\Scripts\python.exe -m pytest -q
$tests = (Get-ChildItem tests -Filter '*.test.mjs').FullName
node --experimental-default-type=module --test $tests
.\.venv\Scripts\python.exe -m sf6_analysis app --no-browser
```

最後のコマンドは表示されたURLをブラウザーで開く。未登録なら受付の案内が出ること、登録済みなら試合一覧、区間再生、詳細集計、複数試合の比較が開けることを確認する。終了は「アプリを終了」または端末の Ctrl+C を使う。

CLIの入口は `python -m sf6_analysis --help` と `python -m sf6_analysis.review_batch --help`。録画の検査やHUD領域の確認は [録画支援](docs/obs_capture_usage.md) を参照する。
