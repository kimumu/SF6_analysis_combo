# v2基盤の実装状況と使い方

更新日: 2026-10-03 / 対象: [実装計画](implementation_plan.md) のF00～F03

後続のF04～F06については [録画品質検査・HUD校正・区間管理](input_tools_usage.md) を参照。以下の37件・全入力PTS照合は基盤実装時点の検証記録。

## 1. 今回実装したこと

| タスク | 状態 | 成果物・確認内容 |
| --- | --- | --- |
| F00 | validated | 開始時のコード・依存定義のハッシュとGit状態を保存。既存20ファイルのうち、追加依存を記録する2ファイル以外は不変 |
| F01 | validated（foundation範囲） | 新CLI、共通型、設定検証、45列のスキーマ、欠損／品質・能力宣言。未対応機能は実行前に拒否 |
| F02 | validated（既存素材・合成素材） | PyAVによるPTS・time base・画像順の取得、部分範囲でも元動画の時刻原点を保持。ffprobeと全画像を照合 |
| F03 | validated（基盤出力） | CSV逐次保存、入力・コード・設定のハッシュ、再実行ごとの独立run、中断時の部分出力、完了前の整合性検査 |
| F04～F06 | 入力ツールを実装 | 全画像品質検査、ROI校正、手動ラウンド／区間、基本シーン観測。自動ラウンド判定は未検証 |
| C／D | 一部実装 | [画像時点評価・録画設定検査・手動登録](evaluation_capture_usage.md)と[OBS制御の試作](obs_capture_usage.md)。実機検証・新素材の正解確認は未実施 |
| H01～H02 | 試作実装 | [共通観測・桁欠落対策・HP比率](hp_usage.md)。独立素材でのHP精度受入は未完了 |
| H03 | 試作実装 | [ドライブ量・バーンアウト回復・状態遷移](drive_usage.md)。初期回復判定と実戦精度受入は未完了 |
| H04 | 試作実装 | [SA整数・端数・合計](sa_usage.md)。独立素材での精度受入は未完了 |
| H05 | 試作実装 | [ダメージ／コンボダメージの主表示](numbers_usage.md)。表示値のみで、イベント化・独立精度受入は未完了 |
| H06 | 一部実装 | [一括解析・再実行・品質／速度報告](batch_usage.md)。独立素材の精度・録画受入は未完了 |
| B／A | 未完了 | 入力・位置・技、対空・一般コンボの認識と集計 |

これはM0全体やゲージ版M1の完成ではない。CSV形式と時刻・保存の基盤を先に検証した状態である。認識精度、録画の60fps安定性、全ゲーム更新の捕捉は未評価。

基盤専用のstage=`foundation`を開発用に追加した。後続実装で `hud`＋`recognizers=["hp"]` に対応した。combatは未対応。旧CLIは別経路として保持し、新形式CSVへの無条件な移行は行っていない。H01で旧数字認識の部分欠落を欠損にする修正を追加した。

## 2. 実行環境

今回の検証環境はWindows、Python 3.13.3、PyAV 19.0.1。PyAVを実行依存、pytestを開発依存に追加し、uv.lockへ記録した。Python／PyAV／FFmpegライブラリ等の実際の版は、各runのmetadataにも保存する。

```powershell
# プロジェクトルートで依存を復元
uv sync --locked

# 基盤の自動テスト
uv run --locked python -m pytest -q
```

既存venvを直接使う場合は、`uv run --locked python`の代わりに `.\.venv\Scripts\python.exe` を指定できる。依存の初回取得にはネットワークが必要だが、解析処理はローカルで動き、外部推論APIは呼ばない。

## 3. サンプルの全画像解析

```powershell
uv run --locked python -m sf6_analysis analyze --config configs/foundation_sample.json
```

[実行用サンプル設定](../configs/foundation_sample.json) は既存の `videos/Street Fighter 6 2025-10-19 16-49-59.mp4` を対象とする。キャラ・操作タイプ等は未確認のためnullにしている。初期ターゲットの舞という要件を理由に、この素材のキャラを舞と推測していない。

相対パスはプロジェクトルート基準。別ルートを使う場合は `--project-root` を明示する。`input.video_stream_index` はコンテナ内の絶対ストリーム番号であり、「何番目の映像ストリームか」という序数ではない。

新しい動画を対象にする場合は、この設定を別名でコピーし、動画パス・match_id・対象範囲を変える。範囲のstart／endは元動画の0始まり画像番号で、endを含む。end=nullは末尾まで。全画像を読み、`frame_number`だけ指定範囲内の1始まりとする。

## 4. 出力の見方

```text
analysis/foundation_runs/<match_id>/<run_id>/
  frames.csv
  frame_timing.csv
  observations.csv
  segments.csv
  scene_observations.csv
  recognition_evidence.csv
  metadata.json
  quality.json
```

- framesは設計済みの45列。測定値は空欄、statusはmissing、drive_stateはunknown。ゲームフレーム番号は空欄。phase／round_idは手動注釈等があれば設定し、サンプル設定ではunknown／空欄。
- observationsは各画像についてP1／P2の各12項目を持ち、値はmissing、reasonはunsupported。未観測の値を0で埋めない。
- frame_timingは整数PTSとtime base、前画像との時刻差、時刻異常を保持する。
- segmentsは時刻欠損・重複・逆行および手動境界による連続区間。scene_observationsは手動／テンプレートによるphaseの根拠と画像変化候補を保持する。自動ラウンド確定は未検証。
- metadataには実効設定、入力とコードのハッシュ、版、対応していない項目、処理範囲、ファイルハッシュがある。
- qualityには時刻フラグ、破損画像、欠損数・率、処理枚数等がある。人が読める画像のカバー率や認識正解率はまだ計算しない。

`pts_s`はデコードされたPTSの秒換算、`timestamp_s`は元動画で最初の有効なPTSからの経過秒。範囲の途中から解析しても、timestamp_sの原点を範囲先頭へ変えない。PTSが欠けた画像の時刻は欠損のまま保持する。

FFmpegのデコーダーが時刻を推定する可能性を排除できないため、`pts_origin=unknown`としている。ffprobeとの一致は同じ動画画像の時刻対応の検証であり、ゲーム更新との同期やコンテナ由来の時刻であることを証明しない。PTSの意味は [PyAVのフレーム仕様](https://pyav.org/docs/stable/api/frame.html) を参照。

`run_status=complete`は要求した範囲の基盤処理の完了。品質は現在 `review` とし、ゲージ読み取りや録画品質が合格したとは表示しない。同じ条件で実行しても新しいrunを作り、過去結果を上書きしない。完了結果の自動再利用は未実装。

## 5. 中断・失敗・範囲不足

```powershell
# 開発用の上限。必ず部分出力扱いになる
uv run --locked python -m sf6_analysis analyze --config configs/foundation_sample.json --max-frames 30
```

この上限、Ctrl+C、処理途中の例外、範囲末尾に達する前のEOFは、正常完了と区別する。デコードできた部分は `*.csv.partial` に保存し、metadataに理由と処理済み範囲を残す。1画像分の書き込み中の中断は関連CSVをその画像の直前へ戻し、結合可能な部分結果を保つ。

破損フラグ付きの画像が返された場合は、その行をinvalidとして残し、run全体をpartialにする。破損をデコーダーが黙って隠した場合まで検出できる保証はない。

| 終了コード | 意味 |
| --- | --- |
| 0 | 要求した範囲の基盤処理完了、またはinspectの情報取得完了 |
| 1 | 処理失敗 |
| 2 | 無効な設定・入力等 |
| 3 | 部分結果。debug上限や途中の処理失敗等 |
| 130 | ユーザーによる中断 |

プロセス強制終了やディスク書込不能では、runningのmetadataやpartialファイルが残る場合がある。それを完了済み結果として扱わない。自動再開・部分結果の補修は未実装で、新runとして再実行する。

## 6. inspectとPTS照合

```powershell
uv run --locked python -m sf6_analysis inspect "videos/Street Fighter 6 2025-10-19 16-49-59.mp4"
```

上記のinspectはコンテナの解像度、コーデック、報告fps・画像数・time baseを表示し、`quality_status=not_evaluated`を返す。全デコードの品質検査には後続実装の `--full --output` を指定する。詳細は [入力ツールの使い方](input_tools_usage.md) を参照。

PTSの比較には開発用スクリプトを用意した。ffprobeのパスと対象runを明示する。

```powershell
uv run --locked python scripts/verify_foundation_pts.py <runのフォルダー> --ffprobe <ffprobe.exeのパス> --output <新しい検証レポート.json>
```

このスクリプトは元動画とCSVのハッシュを確認し、各画像の整数PTS・time base・CSV秒表現を照合する。既存の検証レポートは上書きしない。ffprobeは解析パイプラインの必須実行依存ではない。

検証用ffprobeは、[FFmpeg公式のWindows向け案内](https://ffmpeg.org/download.html) に掲載された [Gyan配布ビルド](https://www.gyan.dev/ffmpeg/builds/) から取得し、公開SHA-256と照合した。プロジェクト内の `.cache/ffmpeg/` に置き、システムPATHは変更していない。取得元・ハッシュは同ディレクトリのsource.jsonに保存した。

## 7. 検証結果と次の工程

自動テストでは、既知の不等間隔PTS・非ゼロ原点、同じ画像の連続、途中範囲、時刻欠損／逆行、設定拒否、途中終了、破損フラグ、複数CSVの巻き戻し、区間参照の不整合、再実行時の結果保持を検証した。

| 検証 | 結果 |
| --- | --- |
| 自動テスト | 37件成功 |
| 既存動画 | 6本・合計5,576画像を全画像処理 |
| ffprobe照合 | 5,576画像のPTS・時刻表現・出力件数に不一致なし |
| 再実行・部分出力 | 独立runで過去結果を保持。デバッグ上限、Ctrl+C、例外の部分結果を検証 |
| 旧CLI | 別出力先で2画像の動作確認に成功。認識精度の再評価ではない |

対象は主動画861画像、バーンアウト短尺378画像、ドライブ・HP・SA短尺各352画像、1ラウンド動画3,281画像。作成時の元動画ハッシュ、ffprobe版、run_idは検証記録に残した。

実動画の検証結果は [全入力の検証記録](../analysis/foundation_validation/all_inputs/summary.json) を参照。これはゲージ・技の精度評価ではない。処理速度の記録もデコードと基盤CSVの書き込みの測定であり、ゲージ認識込みの性能目標達成とは扱わない。

開始時の記録は [baseline.json](../analysis/foundation_baseline/baseline.json)。旧CLIは別出力先で2画像の動作確認を行い、従来のソースは変更していない。

後続実装で入力・評価ツールとH01～H02のHP試作を追加した。H03の [ドライブ試作](drive_usage.md) も追加した。H04の [SA試作](sa_usage.md) も追加した。H05の [ダメージ数字試作](numbers_usage.md) も追加した。独立素材での評価とH06の一括処理・品質確認の整備が次工程。
