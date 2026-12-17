# 正解ラベル作成の準備と入力画面

2026-10-05。D02の準備として、確認画像の自動抽出とオフラインのラベル編集画面を追加しました。新しい試合の収録・人手確認・独立評価セットの固定は未完了です。

## すぐに試す

既存動画から用意した [確認画面](../analysis/review_preparation_validation/main/review.html) を通常のブラウザで開いてください。エクスプローラーで `analysis/review_preparation_validation/main/review.html` をダブルクリックしても開けます。解析アプリを起動する必要はありません。フォルダー内の画像も必要です。

1. 「画像」「前の画像」「次の画像」で確認する画像を選びます。
2. 元画像と「拡大するHUD」の切り出しを見て、各P・項目の表示有無と可読性を選びます。
3. 読める項目には正解値、または下限・上限を入力します。体力比率は0〜1、ドライブは0〜6本、SA整数は0〜3です。ドライブ状態は `normal` / `burnout` を使います。
4. 条件名（`stable`、`transition`、`cinematic`、`hidden`など）と根拠を入力し、目視で確認した行だけ「確認済み」にします。判断不能な行は数値を空欄にして、可読性を不明／読めないのまま記録できます。
5. 「ラベルCSVを保存」で `labels.reviewed.csv` をダウンロードします。元の `labels.csv` は上書きしません。続きは「保存したラベルCSVを開く」から再開できます。

編集はメモリー内だけに保持します。閉じる前にCSVを保存し、保存先を確認してください。画像・PTS・対象項目が異なるCSV、行の欠落・重複、不正な値は取り込めません。確認済みで正解値や条件名が不足する行は保存時にエラーを表示します。

16画像・224行のサンプルは既存の調整用素材です。正解欄はすべて空欄・未確認です。独立した評価用の試合として数えることはできません。

## 別の解析結果から作る

素材を [manifestへ登録](evaluation_capture_usage.md#1-素材を登録する) し、完了済みのv2解析runを指定します。出力には毎回新しいフォルダーを指定してください。

```powershell
.\.venv\Scripts\python.exe -m sf6_analysis dataset prepare `
  --manifest datasets/existing_development/manifest.json --sample main `
  --run analysis/app_runs/cfda97d2eee241d59c01d5f810f74eff/results/replay/20261004T133117_17611e41ad26 `
  --profile profiles/replay_hud_1080p60.json `
  --uniform-count 24 --change-count 8 --output analysis/my_review
```

- `--uniform-count`：画像列から両端を含め等間隔で選ぶ数。既定24。時刻ではなく画像番号順の間隔なので、可変fpsでは時間間隔はそろいません。
- `--change-count`：認識値が変化した候補を追加する数。既定0。各候補の前後2画像を抽出します。欠損への変化も含めますが、連続区間や画像番号の切れ目をまたぐ差は候補にしません。
- `--fields hp_ratio,drive_stocks`：対象項目の絞り込み。既定は両Pの7項目。
- `--profile`：HUD切り出し用。省略時は元画像だけを出力します。

同じ画像は重複保存しません。要求数の上限は1パッケージ1000画像です。`selection.json` に選択理由と元runのハッシュを保存します。元素材・runのハッシュ、ストリーム、画像順、行数、PTS対応を検証し、部分run・改変ファイル・破損デコードを完成扱いにしません。

**変化候補は誤読を含む予測であり、実際のゲージ変化やヒットの確定ではありません。** 予測を見て選んだ画像だけで精度を測る偏りを避けるため、`--change-count` は `split=development` に限定しています。`evaluation` は等間隔抽出だけを使えます。等間隔抽出でも必要な30変化区間等が保証されるわけではなく、収録内容と目視の追加確認が必要です。

画像番号を直接指定する既存の `dataset extract` でも、新しい編集画面を出力します。以前に生成したreview.htmlは自動更新しないため、新規フォルダーへ再抽出してください。

## 保存したラベルを採点する

```powershell
.\.venv\Scripts\python.exe -m sf6_analysis evaluate `
  --manifest datasets/existing_development/manifest.json --sample main `
  --labels analysis/my_review/labels.reviewed.csv `
  --run analysis/app_runs/cfda97d2eee241d59c01d5f810f74eff/results/replay/20261004T133117_17611e41ad26 `
  --output analysis/my_review_score.json
```

ダウンロードしたCSVを上記の場所へ保存するか、`--labels` に実際の保存先を指定してください。確認済みの人手ラベルだけを採点し、採用精度とカバー率を別々に出します。確認済み件数もprepareのcompleteも、認識精度やD02の受入完了を意味しません。

## 検証結果

- Python全354テスト、ラベル編集処理のJavaScript 6テストが通過。
- 既存動画から等間隔8画像＋変化候補4組を抽出し、重複なし16画像・224行を生成。
- ブラウザで画像・HUD表示、未入力の確認済み行の拒否、画像移動後の0の保持、実CSVのダウンロードを確認。
- 操作検証の入力をすべて未確認・空欄へ戻してから保存し、ダウンロードCSVの全224行が雛形と一致することを検証。既存evaluateで読み込み、`not_evaluated` を維持することを確認。
- CSVの再取込は、引用符・改行・日本語・大きな整数PTSの保持、別素材・別時刻・重複・不足行の拒否をJavaScriptテストで検証。ブラウザのファイル選択操作自体は未検証。
- 画面操作の検証はPC内の一時HTTPサーバー経由で実施。検証用ブラウザはfile URLを許可しないため、ローカルHTMLの直接起動は未検証です。生成HTMLにはスクリプトとラベルを内包し、通信による読込には依存しません。

独立した5試合、1000時点、各ゲージ30変化区間の確保、実機録画の受入、技・対空・一般コンボの自動解析は引き続き残っています。
