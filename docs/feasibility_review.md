# SF6解析: 実現性と既存資産の調査

調査日: 2026-10-03。実ファイル・公開ソースの調査であり、最新SF6でのMOD動作確認は未実施。

## 1. 判断

ゲージとHUD数字の読み取りは、既存のOpenCV・専用テンプレートの構成を基盤に実装する価値がある。最初に必要なのは時間軸、状態の定義、独立した評価データの整備。

映像だけの全キャラ技認識は別の大きな課題。内部の技ID・状態・入力の取得は技術的には有力だが、ユーザーの規約遵守条件と公式EULAの確認により、今回は採用保留とした。[規約確認メモ](policy_review.md) を参照。最初は舞・クラシックの対空と各種コンボを対象に、映像から認識する。コンボは対空始動に限定しない。

## 2. 既存リポジトリの確認結果

| 対象 | 確認したこと | 再利用／変更方針 |
| --- | --- | --- |
| `sf6_analysis/hud_layout.py`, `hud_locator.py` | 1080p基準ROIの拡縮と切り出し | プロファイルとして再利用。最小サイズ・範囲・HUD検証を追加 |
| `digit_extract.py`, `digit_segment.py`, `template_digits.py` | 桁分割、専用数字照合、低信頼・空欄の状態 | 再利用し、未知素材で評価 |
| `gauge_recognizer.py` | 色マスク、HP、ドライブの分割、SA数字＋端数 | 部品を再利用。状態と値の仕様を改める |
| `hud_analyzer.py` | 各認識器の呼び出し、ROIデバッグ画像 | 認識器を独立させる骨格に利用 |
| `video_analyzer.py` | CSVとsummary出力。時刻はframe_idx/fps | PTS基準、ストリーミング保存、品質情報を整備 |
| `scripts/` | 素材からのテンプレート作成・検証 | 作成／評価のデータ分割を追加 |
| `templates/` | 数字・SAテンプレートが存在 | 出典・作成条件・版を整理して再利用 |
| `capture_samples/` | 全画面PNG 26枚、短尺4本、1ラウンド動画1本 | 調整用に再利用。独立評価用を追加 |
| `requirements.md`, 過去のdocs | 旧仕様・試行記録がある | 上書きせず、新要件との差分を明示 |

作業開始時点で多数の未コミット変更があった。この要件定義作業では既存の実装・素材・出力・旧文書を変更していない。

### 設計上の修正点

- HP値が `ratio × 10000` 固定で、換算値と正確なゲーム値を区別していない。
- 旧要件の「画面左側が1P」は、キャラの左右入れ替えを扱う際に曖昧。固定プレイヤーIDと画面左右を分ける。
- 旧要件の「ダメージ＝ラウンド累積」は、HUD表示値の定義として採用しない。表示値と集計値を別項目にする。
- バーンアウト回復の見た目と、実際に使用可能なドライブ量を分ける必要がある。
- 現在の `confidence` は類似度や画素密度等であり、校正された正解確率ではない。ドライブの計算式には1を超え得る枝もあるため、共通品質指標への整理が必要。
- `FixedHudLocator` は固定ROIの拡縮であり、HUDを自動発見する機能ではない。
- 現在の `HudAnalyzer.analyze` は各画像の独立認識。過去文書にある時系列状態機械が実装済みとは扱わない。
- `templates/sf6_hud_digits/metadata.json` は一部が `templates_not_collected` のままで、実ファイルの存在と合っていない。
- 設計時の追加確認: `TemplateDigitRecognizer.recognize_number` は、部分的に読めなかった桁を除いて、読めた桁だけを数値化する。例えば `12?4` を `124` と採用し得るため、数字列全体の採否判定へ修正する。

## 3. 動画の時刻を確認した結果

既存venvのOpenCVで各動画のメタ情報と先頭120フレームの `CAP_PROP_POS_MSEC` を確認した。今回の確認はffprobeによるPTS全件監査ではなく、入力条件を見直すための予備調査。

| ファイル | 解像度 | 報告フレーム数 | 報告平均fps |
| --- | --- | ---: | ---: |
| `videos/Street Fighter 6 2025-10-19 16-49-59.mp4` | 1920×1080 | 861 | 36.177 |
| `capture_samples/1080P/clips/drive_burnout_transition.mp4` | 1920×1080 | 378 | 36.542 |
| `capture_samples/1080P/clips/drive_spend_transition.mp4` | 1920×1080 | 352 | 36.541 |
| `capture_samples/1080P/clips/hp_damage_transition_p2.mp4` | 1920×1080 | 352 | 36.541 |
| `capture_samples/1080P/clips/sa_spend_transition.mp4` | 1920×1080 | 352 | 36.541 |
| `capture_samples/1080P/full_round/replay_round_001.mp4` | 1920×1080 | 3281 | 36.009 |

最初の動画の時刻は `0, 5.533, 11.100, 16.633, 22.233, 27.867, 33.500, 61.100 ms`。先頭120枚の間隔は約5.533～33.400msで、一律60fpsまたは平均fpsの等間隔として扱えない。

この結果だけで原因を録画欠落、可変fps、編集などのいずれかに断定しない。次にffprobe等でPTS、平均／公称fps、継続時間を突き合わせる。動画の各画像の解析は可能だが、この素材だけで60Hzの全ゲーム更新を観測できたとはいえない。

## 4. 既存の精度・速度情報の解釈

`analysis/digit_template_validation.csv` は16項目すべて一致している。ただし16項目すべてに、同じ元画像名・項目名から作成したテンプレートが存在した。これはテンプレート作成元の再認識確認であり、未知の試合に対する認識率99%以上の根拠にはならない。

`analysis/template_sample_run/summary.json` には短尺4本の処理記録があり、各動画352～378枚中71～76枚を処理し、処理速度は約13.5～14.3画像/秒。間引いた過去の実行記録であり、今回の全フレーム処理のベンチマークではない。`gauge_sample_report.csv` も観測結果の一覧で、独立した正解値との誤差評価ではない。

素材PNGでは、ダメージ／コンボダメージ、両者の入力履歴、フレームメーターを含むHUD構成を確認できた。同じ構成で新しい評価動画を用意すれば、第1段階から第2段階へ情報を追加しやすい。

## 5. 調査した公開プロジェクト

REFramework依存の候補は技術比較資料であり、現計画で導入しない。OpenCV・FFmpeg・PyAV・OBSを使う動画経路を優先する。

| 候補 | 一次情報で確認できた役割 | この計画での扱い |
| --- | --- | --- |
| [OpenCV](https://docs.opencv.org/4.x/d4/dc6/tutorial_py_template_matching.html) | 画像処理・テンプレート照合 | 動画解析の主な部品。既に依存関係にある |
| [FFmpeg / ffprobe](https://ffmpeg.org/ffprobe.html) | 動画ストリーム・フレーム情報の検査 | PTS、fps、入力品質の検証候補 |
| [PyAV](https://pyav.org/docs/stable/api/time.html) | PythonからPTS・time baseを扱える | 正確な動画時刻の取り込み候補。未導入 |
| [OBS Studio](https://obsproject.com/kb/standard-recording-output-guide) | ローカル録画、MKV保存、MP4への再格納 | 録画支援の基盤。実機でエンコーダーと安定性を検証 |
| [obs-websocket](https://github.com/obsproject/obs-websocket) | OBSを制御するAPI | 録画開始／停止と状態取得に利用する候補 |
| [REFramework](https://github.com/praydog/REFramework) | SF6を含むRE Engine用のスクリプト基盤 | 動画解析器ではない。直接取得の基盤候補 |
| [rkaganda/sf6_replays_data](https://github.com/rkaganda/sf6_replays_data) | リプレイ情報のJSON出力・解析用の実装 | 技術資料。規約遵守の条件により導入保留 |
| [alphazolam/MMDK](https://github.com/alphazolam/MMDK) | action ID、技データ、フレーム進行等の調査・編集 | 技IDと技辞書の調査資料。技を変更する機能は目的に含めない |
| [ZGako/SF6-Training-Mode-Plus](https://github.com/ZGako/SF6-Training-Mode-Plus) | HP・ゲージ・位置等の表示と練習機能 | ゲージや座標の実測を行う補助候補。リプレイCSV生成の代替と断定しない |

`sf6_replays_data` の [replay_capture.lua](https://github.com/rkaganda/sf6_replays_data/blob/main/replay_capture.lua) では、入力、技ID、HP、ドライブ、SA、座標、硬直等を収集している。描画時のコールバックと `stage_timer` を利用しているため、ゲーム更新を欠落なく取れているかを別途検証する必要がある。`HP_cap` はコード上 `vital_old` 由来なので、名前だけで最大HPと解釈しない。

公開リポジトリにあることだけで最新環境での動作やコード再利用条件を保証しない。REFrameworkとMMDKは調査時のGitHub表示にMITライセンスがある。その他は対象コード・依存物のライセンスを導入前に確認し、条件が不明なら参考調査にとどめる。今回MODのダウンロード、インストール、ゲーム操作は行っていない。

## 6. 次の小さな実証で確認すること

動画経路: 新しい基準素材を1本作り、PTS、HUD位置、両者の満タン／0／部分ゲージ、ダメージ変化が測れるかを確認する。その後、同じ録画条件で独立評価試合を増やす。

直接取得経路を将来再検討できる条件: 適用可能な公式の許諾根拠が得られること。そのうえで、同一の1リプレイの状態と映像を照合する。現時点ではこの実証を実行しない。

要件の詳細・受入基準は [requirements_v2.md](requirements_v2.md) に記載。
