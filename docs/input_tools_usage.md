# 録画品質検査・HUD校正・区間管理

更新日: 2026-10-03 / [実装計画](implementation_plan.md) のF04～F06。F00～F03は [基盤の使い方](foundation_usage.md) を参照。

## 実装範囲

| 項目 | 現在できること | 残る確認・実装 |
| --- | --- | --- |
| F04 録画品質 | 全画像のデコード、解像度、PTS間隔、破損フラグ、暗転・静止・画面変化の候補、HUDラベル照合を報告 | OBS統計の取得、ゲーム更新の捕捉確認はC01／C02 |
| F05 HUD校正 | ROIの枠・切り出し・編集用プロファイルを保存。範囲外・極小領域・縦横比違いを拒否 | 各ゲージの数値精度、別試合でのHUD検出精度は未評価 |
| F06 区間管理 | 手動のラウンド・phase・境界、時刻断絶をCSVへ反映。画像差分と任意のphaseテンプレートの根拠を保存 | 実戦映像でのラウンド・メニュー自動判定は未検証 |

M0全体は未完了。録画支援と独立した正解データの整備が残る。foundationでは数値列は空欄。後続実装の [HP試作版](hp_usage.md) は `hud`＋`recognizers=["hp"]` で実行する。LLMや外部推論APIは使用しない。

## 1. 録画済み動画を検査する

プロジェクトルートで実行する。以下の出力先は新規のパスを指定する。既存レポートは上書きしない。

```powershell
uv run --locked python -m sf6_analysis inspect "videos/Street Fighter 6 2025-10-19 16-49-59.mp4" --full --profile profiles/replay_1080p60.json --output analysis/my_quality.json
```

既定の期待条件は1920×1080、60fps。`--expected-size 1920x1080` と `--expected-fps 60` で明示できる。`--max-frames 120` は動作確認用の部分検査となり、全動画を検査したとは扱わない。`--full` がないinspectは従来どおりコンテナ情報のみを表示する。

レポートの `checks` は項目ごとに `pass / review / fail` と理由を持つ。

- PTSの正の間隔を期待fpsと比較する。隣接time baseの量子化誤差を許容するが、許容幅は期待間隔の10%を上限とする。画像を補間・間引き・重複除去しない。
- 解像度違い・デコードエラー・破損フラグはfail。PTS不足・間隔違い・部分検査はreview。
- 暗転・大きな画面変化・長い静止は確認候補。ゲームの演出、ヒットストップ、メニューなどでも発生するため、録画落ちと断定しない。
- ROIが画面内にあるかと、HUDのラベルを照合できるかを別項目にする。HUDがない演出でもラベル不一致になり得る。
- 現在はOBS統計を収集しないため、録画スキップ数は不明。`obs_statistics=review`、`game_frame_coverage=unverified`を保持する。公称60fpsだけで全ゲーム更新の取得を保証しない。

終了コード0はレポートの生成完了であり、quality_status=passとは限らない。failは1、入力不正は2、中断は130。Ctrl+Cでも取得済みの部分レポートを保存する。

画像判定の初期値は、160×90のグレースケール差分、暗転候補が平均輝度3未満かつ最大12未満、静止候補が平均絶対差0.15以下、画面変化候補が35以上。これらは実戦での正解率を評価した閾値ではない。詳細は [visual.py](../sf6_analysis/visual.py) とレポート内のコードハッシュで追跡する。

## 2. HUDの読み取り領域を確認・調整する

```powershell
uv run --locked python -m sf6_analysis calibrate "videos/Street Fighter 6 2025-10-19 16-49-59.mp4" --profile profiles/replay_1080p60.json --frames 0,300,600 --output analysis/my_calibration
```

画像番号は元動画の0始まり。各画像の `original.png`、枠と項目名の付いた `overlay.png`、項目別の切り出しPNG、PTS・座標・ラベル照合結果を保存する。出力先の `profile.json` とテンプレート画像を一式でコピーするので、元のプロファイルを変更せずに調整できる。

1. overlayと各切り出し画像を見て、ゲージ端・数字全体が入っているか確認する。
2. 出力先のprofile.jsonの `fields.<項目>.rect` を編集する。座標は `[left, top, right, bottom]`、right／bottomの画素を含まない。
3. 編集したプロファイルを `--profile` に指定し、新しい出力フォルダーで再実行する。

基準は1920×1080。自動拡縮は既定で無効。同一縦横比の拡縮を使う場合のみ `allow_uniform_scaling=true` を明示する。拡縮後も最小ROIサイズを検査し、範囲外を勝手に切り詰めない。校正のcompleteは指定画像の保存成功を示すだけで、`human_review_required=true`を残す。

付属の [プロファイル](../profiles/replay_1080p60.json) は既存試作の10領域と、日本語のダメージ／コンボダメージ見出し2枚を使う開発用の初期値。見出し画像の取得元は [source.json](../profiles/assets/replay_hud_labels_v1/source.json) に記録した。主動画の画像0から切り出しており、独立した評価データではない。2P数字の主値と括弧表記の分離などはH05で調整する。

ラベルは固定位置のグレースケール画像をOpenCVの `TM_CCOEFF_NORMED` で照合する。初期閾値は0.9で、一定色の画像を一致としない。相関値は正解確率ではない。方式は [OpenCV公式資料](https://docs.opencv.org/4.x/d4/dc6/tutorial_py_template_matching.html) に基づく。現在の実装はHUDの位置ずれを自動補正しない。

## 3. ラウンド・区間を手動指定する

[手動注釈の例](examples/manual_segments.example.json) をコピーし、動画のSHA-256、画像範囲、ラウンド番号を実素材に合わせて編集する。例のハッシュとラウンドは架空で、そのままでは実行できない。

```powershell
Get-FileHash -Algorithm SHA256 "videos/Street Fighter 6 2025-10-19 16-49-59.mp4"
```

ハッシュは小文字の64桁で記入する。`ranges` の開始・終了は元動画の0始まりで両端を含み、昇順・非重複とする。`phase` は `intro / playing / round_end / menu / unknown`。ラウンド番号が不明ならnullにする。`boundaries` はカットや巻き戻しなど、状態を接続しない画像番号と理由を指定する。

[foundation設定](../configs/foundation_sample.json) のコピーに以下を追加してanalyzeを実行する。注釈のパスはプロジェクトルート基準。プロファイル内のテンプレートのパスはプロファイル自身の場所を基準とする。

```json
{
  "input": {
    "video": "videos/対象動画.mp4",
    "manual_segments_file": "annotations/対象動画.json"
  },
  "hud_profile": "profiles/replay_1080p60.json"
}
```

この断片は設定への追加例で、単独の実行設定ではない。未注釈の範囲はラウンド不明のまま。手動phaseを優先し、未注釈部分のみ任意のphaseテンプレートを使う。付属プロファイルはHUDラベルのみで、phase用の実戦テンプレートはまだ含まない。

手動範囲の出入り・手動境界・時刻断絶でsegmentを分ける。自動の画像差分やphase候補だけでは新しいラウンドや区間を確定しない。素材ハッシュ不一致、範囲重複、不正な項目名を拒否する。動画末尾までデコードした場合は注釈が末尾を超えていないかも検査する。途中範囲の解析では未デコードの末尾について検証しない。

## 4. CSVの追加情報

`frames.csv` は45列を維持し、`round_id` と `phase` を注釈等から設定する。`frame_timing.csv` のsegment_idを通して区間へ結合できる。

新しい `scene_observations.csv` は各画像につき1行。phaseの採用方法、スコア、候補フラグ、画像差分・HUD照合の根拠を保存する。`segments.csv` の `boundary_source` は `manual / detected / mixed`。同じ画像に複数理由がある場合は両方を保持する。

metadataに注釈・プロファイル・テンプレートのハッシュを残す。`recognition_performed=true` はラベル照合も含むため、数値認識の実施は別の `hud_value_recognition_performed` を確認する。foundationではfalse、HP用hudではtrue。既存のCSVと新CSVをまとめて保存・整合性検査し、中断時にも結合可能な部分結果を残す。

## 5. 検証と次の工程

```powershell
uv run --locked python -m pytest -q
```

基盤37件と入力ツール21件、計58件成功。ROI境界・拡縮・ラベル不一致・phase競合、PTSの丸めと30fpsの取り違え、破損・中断、校正出力、注釈の範囲・誤記・動画対応、CSV間の結合と実行間の状態分離を検証した。

実素材6本・5,576画像の全デコード検査は [検証一覧](../analysis/input_tools_validation/full_inspection_v2/summary.json) を参照。いずれも60fps基準とのPTS間隔違いがあり、総合結果はreview。ラベルが一致しない画像は保存された候補で、人手で確認した検出誤り率ではない。

主動画の画像0／300／600について [校正結果](../analysis/input_tools_validation/calibration_v2/calibration.json) を保存した。主動画861画像でプロファイル付きCSV出力も確認し、[PTS照合結果](../analysis/input_tools_validation/full_inspection_v2/pts_verification.json) に元動画との対応を記録した。数値・技の認識精度評価は含まない。

後続実装で [D01の画像時点評価とC01の保存設定検査・手動録画登録](evaluation_capture_usage.md) を追加した。新素材での評価条件を整えつつ、次はH01の観測アダプター、H02のHP読み取りへ進む。対空と一般のコンボは、その後の独立した分析対象として維持する。
