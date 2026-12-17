# 評価データと手動録画の運用

更新日: 2026-10-03。対象はD01の画像時点評価、C01の保存設定検査・手動録画登録。ゲージ認識を実装する前に、読み取り精度とカバー率を測れる経路を追加した。

| 工程 | 実装・検証済み | 残るもの |
| --- | --- | --- |
| D01 | 素材manifest、データ混在検査、PTS付き画像抽出、ラベルCSV、画像確認ページ、観測値の採点 | イベント・変化時刻の採点は各認識器と合わせて追加 |
| C01 | OBS保存設定の読み取り検査、容量確認、動画登録、全画像品質検査、プレビュー・メタ情報保存、専用設定の作成手順 | 実機OBSでの専用プロファイル／シーン作成・動作確認 |
| C02 | 未実装 | 認証付きOBS接続、録画開始／停止、実行中の統計取得 |
| D02 | 未実施 | 新しい独立素材の録画、人手による正解確認、評価セット固定 |

後続実装で [HP比率の試作](hp_usage.md) 、[ドライブの試作](drive_usage.md)、[SAの試作](sa_usage.md)、[ダメージ数字の試作](numbers_usage.md) を接続した。評価器は正解データを自動生成しない。LLM・外部推論APIは使わず、ローカルの動画・CSVを処理する。

## 1. 素材を登録する

[開発用manifest](../datasets/existing_development/manifest.json) に既存6動画のSHA-256とパスを登録した。各動画が独立した試合かは確定していないため、すべて同じsource_group、split=`development`とした。既存テンプレートの作成・調整に使った素材を評価専用に数えない。

```powershell
uv run --locked python -m sf6_analysis dataset validate --manifest datasets/existing_development/manifest.json
```

新しい素材のmanifestは、次の形式で別に作る。相対パスはmanifestファイルの場所が基準。ハッシュは小文字の64桁で、`Get-FileHash -Algorithm SHA256 <動画>` で確認できる。

```json
{
  "schema_version": "1.0",
  "dataset_id": "new_matches_v1",
  "samples": [
    {
      "sample_id": "mai_match_01",
      "video": "../../captures/match01.mkv",
      "sha256": "実際のSHA-256に置換",
      "video_stream_index": 0,
      "source_group": "original_match_01",
      "split": "development",
      "lineage_sha256": []
    }
  ]
}
```

`source_group`は元の試合・収録セッションを識別する。同じ試合の別ラウンド、切り出し、再エンコードは同じgroupにし、元動画のハッシュをlineage_sha256へ記録する。同じgroup、同じ動画ハッシュ、共有する元動画ハッシュがdevelopmentとevaluationにまたがる設定は拒否する。申告されていない派生関係を映像から発見する機能ではない。

`dataset validate`は全素材の実ファイルのハッシュを照合する。extract／evaluateもmanifest全体の分割規則を検査し、選択した素材のハッシュを照合する。評価を見て調整に使った素材は開発用へ移し、新しい未使用素材で再確認する。

## 2. 人が確認する画像とラベル雛形を作る

```powershell
uv run --locked python -m sf6_analysis dataset extract --manifest datasets/existing_development/manifest.json --sample main --frames 0,300,600 --profile profiles/replay_1080p60.json --output analysis/my_labels
```

出力先は毎回新しいフォルダーにする。`--frames`は元動画の0始まり画像番号。`--fields hp_ratio,drive_stocks`のように対象を絞れる。既定は両者のHP比率、ドライブ量・状態、SA整数・端数、ダメージ・コンボダメージの7項目。

```text
analysis/my_labels/
  package.json              元素材・時刻・設定・画像のハッシュ
  labels.csv                編集するラベル雛形
  review.html               元画像とROI切り出しの確認ページ
  frame_00000000/
    original.png
    p1_hp.png ...
```

画像を確認してlabels.csvを編集する。2026-10-05以降の抽出では、review.htmlから入力・CSV保存できる。[確認画像の自動抽出と編集画面の使い方](review_preparation_usage.md) を参照。初期値はすべて未確認・空欄で、既存認識器の予測から正解値を埋めない。元画像・切り出しの目視確認を行い、HPバーなら境界から確認できる比率を記入する。バーだけから内部HPの厳密値を付けない。

| ラベル列 | 記入方法 |
| --- | --- |
| sample_id、video_sha256、video_frame_index、pts、time_base_num／den | 自動記録された対応情報を保持。evaluateでrunと照合する |
| player_id、field | 対象のPと項目。PはHUDの固定ID |
| visible | 表示ありtrue、非表示false、判断不能は空欄 |
| readable | 人が値を読めるtrue、読めないfalse、未確認は空欄。trueならvisibleもtrue |
| value | 正確な正解値。ドライブ状態はnormal／burnout。0は有効な値 |
| minimum、maximum | 値に幅がある場合の下限・上限。両端を含む。valueと併用しない |
| reviewed | 人が確認したらtrue。未確認はfalse |
| condition | stable／transition／cinematic／hiddenなど条件名。確認済み行には必須 |
| note | 根拠・読めない理由など |

readable=trueの確認済み行にはvalueまたは許容範囲が必要。visible=trueかつreadable=falseなら値は空欄のままにし、可視性だけを評価できる。非表示・不明を0で埋めない。画像番号・PTS・time baseを書き換えたラベル、重複キー、NaN、値の範囲違反などは拒否する。CSVを直接編集する方式も引き続き利用できる。

抽出途中の中断や指定画像の不足はpartial／failedに分けてpackage.jsonへ記録する。必要な画像が揃う前に正解データの完成とは扱わない。

## 3. 解析runを採点する

```powershell
uv run --locked python -m sf6_analysis evaluate --manifest datasets/existing_development/manifest.json --sample main --labels analysis/my_labels/labels.csv --run <解析runフォルダー> --output analysis/my_evaluation.json
```

完成済みのschema 2.0 runを対象とする。素材ハッシュ、映像ストリーム、ラベルの整数PTS／time base、CSVファイルのハッシュを照合する。ラベルがrunの範囲外なら拒否する。範囲内なのに予測行がない場合は欠損として採点し、分母から消さない。

指標はP・fieldごと、およびconditionごとに出す。

| 指標 | 定義 |
| --- | --- |
| coverage | 採用された値の件数 ÷ 人が読める確認済み対象数 |
| accuracy_on_adopted | 正しい採用値の件数 ÷ 採用された値の件数 |
| correct_fraction_of_readable | 正しい採用値の件数 ÷ 人が読める確認済み対象数 |
| mae、absolute_error_p95 | 正確な数値ラベルがある採用値の絶対誤差。範囲ラベルは除外し件数を併記 |
| hidden_adoption_rate | 非表示なのに値を採用した件数 ÷ 確認済み非表示数 |
| visibility_coverage／accuracy | 可視性の予測がある割合／予測がある対象での一致率 |
| confusion | ドライブ状態の正解と予測の組み合わせ。予測欠損も残す |

範囲ラベルは範囲内なら正解、正確なvalueのラベルは完全一致で採点する。HP等で誤差を許容したい場合は範囲ラベルを使うか、MAE／P95を参照する。imputedは採用精度・カバー率から除外するが、件数を記録し、人が読める対象の分母には残す。未確認のラベルは採点しない。分母0の指標はnullで、100%や0%に置き換えない。

`decisions`に画像・P・項目ごとの採点結果と除外理由を保存する。レポートにはmanifest、編集後ラベル、runのハッシュとコード版を記録する。`acceptance_status=not_assessed`は、5試合・1000時点・各ゲージ30変化区間等の受入条件をこのコマンドだけでは判定しないことを示す。イベント照合・変化時刻の採点も未実装。

## 4. 録画環境を検査する

```powershell
uv run --locked python -m sf6_analysis capture check --profile profiles/replay_1080p60.json --recording-dir capture_samples --output analysis/my_capture_check.json
```

OBSが別の場所にある場合は `--obs-executable <obs64.exe>`、保存済み設定は `--obs-profile <basic.ini>` と `--scene-collection <シーンコレクション.json>` を指定できる。Windowsの通常の設定先は `%APPDATA%/obs-studio/basic/profiles/` と `basic/scenes/`。既存の設定は読み取るだけで変更しない。

検査対象は基本／出力解像度1920×1080、60fps、録画側の追加リサイズ、保存形式、キャプチャソースの種類、保存先の空き容量。FPSTypeの共通／整数／分数設定を扱い、未知の形式はreviewとする。空き容量の最低値は `--min-free-gib` で変更でき、既定10GiB。容量だけでディスク速度や録画時間を保証しない。

OSの画面／ウィンドウキャプチャを使う合意に合わせ、game_captureがコレクションに存在すればfailとする。使用中のシーン、非表示ソース、座標変換、実際の録画状態までは確認しないため、保存設定の項目がpassでも実機確認は残る。認証情報・配信キーなどはレポートへコピーしない。

### 専用設定を作る手順

1. OBSで新規プロファイル `SF6 Analysis 1080p60` を作成する。
2. 新規シーンコレクション `SF6 Analysis` を作り、OSのウィンドウキャプチャまたは画面キャプチャを追加する。SF6の対象ウィンドウ・画面は画面上で確認する。
3. 基本解像度と出力解像度を1920×1080、fpsを60にする。録画側の追加リサイズは無効にする。ゲーム映像とHUDを欠けずに取り込み、拡縮・余白がないかプレビューを確認する。
4. 録画形式をMKV、保存先を専用フォルダーにする。エンコーダーは実機で利用可能なものを選び、負荷を検証して固定する。
5. SF6の標準リプレイ操作で通常速度、ダメージ表示、両者の入力履歴を設定する。舞・クラシックを初期対象にする。
6. 動きのある60秒録画を3回作り、下記のregisterとcalibrateで確認する。OBSの統計画面で描画／エンコードスキップを確認し、確認できなければ不明のまま残す。

OBSでは出力設定を [プロファイル](https://obsproject.com/kb/profiles)、シーンとソースを [シーンコレクション](https://obsproject.com/kb/scene-collections) で分けて保存する。MKVと必要時の再格納は [公式録画ガイド](https://obsproject.com/kb/standard-recording-output-guide)、キャプチャソースは [公式ソース案内](https://obsproject.com/kb/sources-guide) を参照。保存設定の読取キーは [OBS公式実装](https://github.com/obsproject/obs-studio/blob/master/frontend/settings/OBSBasicSettings.cpp) に基づく。専用設定の自動適用・OBSの起動や録画制御は今回含めていない。

## 5. 手動で録画した動画を登録する

```powershell
uv run --locked python -m sf6_analysis capture register "captures/match01.mkv" --profile profiles/replay_1080p60.json --session docs/examples/capture_session.example.json --output captures/registered_match01
```

[sessionの見本](examples/capture_session.example.json) の確認できた値を編集して使う。省略も可能。申告情報と実測結果は分離し、未確認のOBS版やエンコーダー等はnullにする。

登録先へ `capture_metadata.json`、全画像を検査した `capture_quality.json`、元動画画像0の `preview.png` を作る。動画そのものは複製せず、元の絶対パスとSHA-256を保持するので、元動画は保存しておく。場所を変えた場合は新しい登録を作る。

status=completeは登録処理の完了。quality_status=reviewなら品質の確認が必要で、60fpsの安定録画が認定された意味ではない。デコード失敗・解像度不一致などはpartial／failとして保存する。OBS統計は未取得のためnullで、スキップ数を0としない。新規フォルダーのみ使用し、既存結果は上書きしない。

## 6. 今回の検証記録

- 自動テスト79件成功。正解率とカバー率の分離、0・欠損・補完・範囲ラベル、非表示の誤採用、表示されているが読めない場合、データ分割漏れ、ハッシュ／PTS改変、OBS設定の不一致と秘密項目の除外を検証した。
- 既存6素材のハッシュとmanifestを検証。評価専用素材は0件。
- 主動画の画像0／300／600から42行の [ラベル雛形](../analysis/evaluation_validation/main_labels/labels.csv) と [確認ページ](../analysis/evaluation_validation/main_labels/review.html) を生成した。人手確認は未実施。
- [実runとの評価動作確認](../analysis/evaluation_validation/unreviewed_evaluation.json) はラベル未確認のためnot_evaluated。読み取り精度の実測値ではない。
- [録画環境確認](../analysis/evaluation_validation/capture_check.json) はreview。標準インストール先でOBS実行ファイルが見つからず、OBS実機確認・60秒×3回の録画は未実施。
- 主動画861画像の [手動登録結果](../analysis/evaluation_validation/registered_capture/capture_metadata.json) は処理complete、品質review。以前から確認している60fps基準との間隔違いをそのまま報告する。

後続実装でH01の共通認識契約・数字の部分欠落対策、H02のHP試作と[C02の録画制御の試作](obs_capture_usage.md)を追加した。C01／C02の実機確認とD02の新しい正解素材は残っており、現時点でM0／M1の受入完了とはしない。
