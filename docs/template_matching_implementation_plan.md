# テンプレートマッチング方式 実装案

## 方針

現行のTesseract OCR中心の方式は廃止し、SF6のHUDに特化したテンプレートマッチング方式へ完全に切り替える。移行期間のエンジン切り替えは作らず、Tesseract関連コードは削除または未使用化する。

ゲーム内HUDはフォント、色、数字の描画スタイル、数字の並び方向がほぼ固定なので、汎用OCRよりもテンプレート方式のほうが安定しやすい。さらに、HPゲージ、ドライブゲージ、SAゲージは数字認識ではなく、バー/セグメントの充填率と状態を画像特徴として読む。

ただし、単純にROI全体へ `cv2.matchTemplate` をかけるだけでは足りない。実装は次の3段構成にする。

1. HUD位置を決める。
2. ダメージ/コンボダメージは、数字の表示領域から桁ごとの数字画像を抽出する。
3. 各桁を 0-9 のテンプレートと照合し、時系列補正でCSV値にする。
4. HP/ドライブ/SAゲージは、各ゲージ領域の充填率、セグメント状態、特殊状態を読み取る。

## 推奨アーキテクチャ

```text
video frame
  -> frame normalizer
  -> hud locator
  -> field extractors
       -> digit region extractor
       -> digit segmenter
       -> template digit recognizer
       -> gauge extractor
       -> gauge state recognizer
  -> temporal stabilizer
  -> CSV / debug outputs
```

### 1. Frame Normalizer

役割:

- 入力フレームを基準解像度へ正規化する。
- まずは1920x1080を基準にする。
- 720pや1440pなどの動画は、座標計算だけ正規化するか、画像自体を基準幅へリサイズする。

実装候補:

- `sf6_analysis/frame_normalizer.py`
- `FrameInfo(width, height, scale_x, scale_y, fps)`
- `to_base_rect(rect)` / `from_base_rect(rect)`

最初は現行の正規化ROI方式を使い、内部的には1920x1080基準座標へ変換すればよい。

### 2. HUD Locator

役割:

- 「ダメージ」「コンボダメージ」周辺のHUD位置を確定する。
- まずは固定座標で開始する。
- その後、ラベルまたはHUD背景のテンプレートで座標補正できるようにする。

段階的な実装:

1. Phase 1: 固定座標
   - `docs/hud_roi_notes.md` の座標を基準にする。
   - 現在の `analysis/user_rois.json` は壊れたROIが混ざるため、解析の主入力にしない。

2. Phase 2: 初回キャリブレーション
   - 動画の先頭から数十フレームを見て、ラベルテンプレートを探す。
   - 見つかった位置から数字領域を相対配置で決める。

3. Phase 3: フレーム単位の追跡
   - 通常は前回位置を使う。
   - 信頼度が下がったときだけ再探索する。

実装候補:

- `sf6_analysis/hud_locator.py`
- `HudLayout`
- `HudField`
- `HudLocator.locate(frame) -> dict[str, Rect]`

### 3. Digit Region Extractor

役割:

- `p1_damage`, `p1_combo_damage`, `p2_damage`, `p2_combo_damage` の数字だけを含む画像を切り出す。
- ラベル文字列、括弧、余白、背景をできるだけ除外する。
- 数字が表示されていない場合は `visible=False` と判定する。

重要な点:

- ここで空欄判定をする。
- 空欄フレームをテンプレートマッチングへ渡さない。
- コンボダメージは表示されない時間が多いので、空欄を正常値として扱う。

前処理案:

- BGR -> HSV または Lab に変換する。
- HUD数字の明るい領域または縁取りを抽出する。
- 二値化する。
- 小さいノイズを連結成分で除去する。
- 数字らしい高さ、幅、面積の成分だけ残す。

実装候補:

- `sf6_analysis/digit_extract.py`
- `extract_digit_mask(roi_bgr) -> DigitMask`
- `DigitMask.visible`
- `DigitMask.binary`
- `DigitMask.components`
- `DigitMask.debug_images`

### 4. Digit Segmenter

役割:

- 数字領域から桁ごとの矩形を作る。
- 右揃え表示でも、左から順に桁を並べて文字列化できるようにする。

実装案:

- 二値画像の連結成分を取得する。
- 高さ、幅、面積、縦横比で候補を絞る。
- 近接する成分を1桁としてマージする。
- X座標順に並べる。
- 数字全体の外接矩形を作り、桁間の隙間を見て分割する。

注意点:

- 0, 8, 9 のような穴のある数字は複数輪郭になることがある。
- 1 は細く、ノイズ除去で消えやすい。
- 4 や 7 は斜め線が分断されることがある。
- 桁の一部が縁取りとして分かれる場合は、連結成分単体ではなく近接マージが必要。

実装候補:

- `sf6_analysis/digit_segment.py`
- `segment_digits(mask) -> list[DigitCandidate]`
- `DigitCandidate.rect`
- `DigitCandidate.image`
- `DigitCandidate.confidence_hint`

### 5. Template Digit Recognizer

役割:

- 1桁画像を 0-9 のテンプレートと照合する。
- 最もスコアが高い数字と信頼度を返す。

テンプレート保存形式:

```text
templates/
  sf6_hud_digits/
    metadata.json
    damage/
      0.png
      1.png
      ...
      9.png
    combo_damage/
      0.png
      1.png
      ...
      9.png
```

最初は `damage` と `combo_damage` を分ける。もし描画スタイルが同じなら後で統合できる。

照合方法:

- 入力桁画像とテンプレートを同じサイズへ正規化する。
- `cv2.matchTemplate` の `TM_CCOEFF_NORMED` または `TM_CCORR_NORMED` を使う。
- 二値画像同士だけでなく、エッジ画像や距離変換画像も比較候補にする。
- 最高スコアと2位スコアの差を信頼度として使う。

採用条件例:

- `best_score >= 0.75`
- `best_score - second_score >= 0.08`
- 桁候補の高さが期待範囲内
- 桁数が期待範囲内

戻り値例:

```python
DigitMatch(
    digit=7,
    score=0.91,
    second_digit=1,
    second_score=0.72,
)
```

実装候補:

- `sf6_analysis/template_digits.py`
- `DigitTemplateSet`
- `TemplateDigitRecognizer`
- `recognize_digit(candidate) -> DigitMatch`
- `recognize_number(candidates) -> NumberObservation`

### 6. Temporal Stabilizer

役割:

- フレーム単位の認識結果をそのままCSVに出さず、表示状態とゲーム上の制約で安定化する。

現行の「OCR失敗なら前回値」は廃止する。

状態:

- `blank`: 数字非表示
- `uncertain`: 候補はあるが信頼度不足
- `stable`: 確定値
- `stale`: 短時間だけ前回値を保持

ルール案:

- 空欄判定が出たら、そのフィールドは空欄にする。
- 認識値は2フレーム以上連続、または直近3フレーム多数決で確定する。
- 信頼度が低い値は `raw_value` には残すが `value` には採用しない。
- 補完は最大3フレーム程度に制限する。
- `damage` はラウンド中の累積値なので、通常は大きく減少しない。
- `combo_damage` はコンボ終了で空欄になるため、前回値を長く保持しない。

CSV出力案:

```text
frame_index,timestamp_s,
p1_damage,p1_damage_raw,p1_damage_confidence,p1_damage_visible,p1_damage_status,
p1_combo_damage,p1_combo_damage_raw,p1_combo_damage_confidence,p1_combo_damage_visible,p1_combo_damage_status,
p2_damage,p2_damage_raw,p2_damage_confidence,p2_damage_visible,p2_damage_status,
p2_combo_damage,p2_combo_damage_raw,p2_combo_damage_confidence,p2_combo_damage_visible,p2_combo_damage_status,
p1_hp_value,p1_hp_ratio,p1_hp_confidence,p1_hp_visible,
p2_hp_value,p2_hp_ratio,p2_hp_confidence,p2_hp_visible,
p1_drive_value,p1_drive_segments_filled,p1_drive_segments_total,p1_drive_ratio,p1_drive_state,p1_drive_confidence,
p2_drive_value,p2_drive_segments_filled,p2_drive_segments_total,p2_drive_ratio,p2_drive_state,p2_drive_confidence,
p1_sa_value,p1_sa_level,p1_sa_next_ratio,p1_sa_total_ratio,p1_sa_confidence,
p2_sa_value,p2_sa_level,p2_sa_next_ratio,p2_sa_total_ratio,p2_sa_confidence,
source_video
```

要件の最小CSV列だけにする場合でも、内部ではraw/confidence/visibleを保持し、`summary.json` とデバッグCSVへ出す。

## ゲージ読み取り実装案

HPゲージ、ドライブゲージ、SAゲージは「数字テンプレート認識」とは別の認識器で扱う。各ゲージは以下の2種類に分けて実装する。

- 連続バー: 塗られている長さや面積の割合を読む。
- セグメントバー: ブロックごとに充填/空/特殊状態を分類する。

ゲージ読み取りは以下の確定前提で実装する。

- HPはゲーム内HP `0-10000` へ換算する。
- ドライブゲージは6セグメント固定で扱う。
- ドライブのバーンアウトは `0` ではなく `burnout` 状態として残す。
- SAゲージは使用可能レベル `0-3` と、次レベルまでの途中充填率を出す。
- 解析対象はまずリプレイ動画に固定する。

フレームごとに以下を出す。

```text
visible, fill_ratio, segments_filled, segments_total, state, confidence
```

HPについては `hp_ratio` から `round(hp_ratio * 10000)` でゲーム内HPへ変換する。ゲージ端の丸み、枠、アンチエイリアスの影響があるため、満タン/空の基準フレームで内側の有効幅をキャリブレーションする。

### HPゲージ

想定:

- 画面上部の左右にある横長バー。
- 基本的には連続バーとして扱う。
- 1Pは左から右へ、2Pは右から左へ減る可能性があるため、プレイヤーごとに減少方向を定義する。
- 出力は割合とゲーム内HP値の両方を持つ。

読み取り方法:

1. `HudLocator` から `p1_hp`, `p2_hp` の矩形を取得する。
2. ゲージ枠の内側だけを切り出す。
3. HSVまたはLab色空間へ変換し、HPとして塗られている色領域を抽出する。
4. 横方向の列ごとに「塗りあり/なし」を判定する。
5. プレイヤーごとの向きを考慮して、塗られている長さを `hp_ratio` として出す。
6. `hp_value = round(hp_ratio * 10000)` として `0-10000` に丸める。

出力案:

```text
p1_hp_value,p1_hp_ratio,p1_hp_confidence,p1_hp_visible
p2_hp_value,p2_hp_ratio,p2_hp_confidence,p2_hp_visible
```

必要に応じて、黄色/赤/回復可能領域などの複数色を別状態として扱う。ただし最初は「現在残HPの主バー」だけを読む。

### ドライブゲージ

想定:

- 各プレイヤーに複数ブロックで表示される。
- 6セグメント固定で扱う。
- 通常、減少、回復、バーンアウトなどで色や表示が変わる。
- バーンアウトは `0` とは別の状態としてCSVに残す。

読み取り方法:

1. `p1_drive`, `p2_drive` の矩形を取得する。
2. セグメント境界を固定座標または画像特徴から決める。
3. 各セグメントを個別ROIとして切り出す。
4. セグメントごとに、色/輝度/面積から状態を分類する。

状態案:

- `filled`: 使用可能
- `empty`: 消費済み
- `recovering`: 回復中または一部充填
- `burnout`: バーンアウト表示
- `unknown`: 信頼度不足

出力案:

```text
p1_drive_value,p1_drive_segments_filled,p1_drive_segments_total,p1_drive_ratio,p1_drive_state,p1_drive_confidence
p2_drive_value,p2_drive_segments_filled,p2_drive_segments_total,p2_drive_ratio,p2_drive_state,p2_drive_confidence
```

`drive_value` は `0.0-6.0` のゲージ量として出す。`drive_ratio` は `drive_value / 6.0` とする。部分充填セグメントが読める場合は各セグメントの充填率を合計する。バーンアウト時は `drive_state=burnout` とし、`drive_value` は観測できる表示に応じて `0.0` または空欄にする。

### SAゲージ

想定:

- 各プレイヤーに最大3レベル分のゲージとして表示される。
- セグメント/ストック形式で読みやすい可能性が高い。
- 使用可能レベルと、次レベルまでの途中充填率を両方出す。

読み取り方法:

1. `p1_sa`, `p2_sa` の矩形を取得する。
2. 3レベル分の領域へ分割する。
3. 各レベルの充填率を読む。
4. 完全充填レベル数と、次レベルへの進捗を算出する。
5. 全体量を `0.0-3.0` の `sa_value` として出す。

出力案:

```text
p1_sa_value,p1_sa_level,p1_sa_next_ratio,p1_sa_total_ratio,p1_sa_confidence
p2_sa_value,p2_sa_level,p2_sa_next_ratio,p2_sa_total_ratio,p2_sa_confidence
```

例:

- `p1_sa_level=2`
- `p1_sa_value=2.16`
- `p1_sa_next_ratio=0.16`
- `p1_sa_total_ratio=0.72`

この場合、SAゲージ全体の72%が溜まっており、使用可能レベルは2、次のレベル3までは16%進んでいると解釈する。

### Gauge Extractor

実装候補:

- `sf6_analysis/gauge_extract.py`
- `sf6_analysis/gauge_recognizer.py`
- `GaugeObservation`
- `GaugeSegmentObservation`
- `GaugeRecognizer.recognize(frame, gauge_rects) -> dict[str, GaugeObservation]`

データ構造案:

```python
@dataclass
class GaugeObservation:
    fill_ratio: float | None
    segments_filled: float | None
    segments_total: int | None
    state: str
    confidence: float
    visible: bool
```

### ゲージ前処理

ゲージはテンプレート数字よりも色の影響が大きい。以下の特徴を併用する。

- HSV色範囲による充填色抽出
- Lab色空間での背景との差分
- CannyまたはSobelによる枠/境界検出
- 列方向またはセグメント方向の投影ヒストグラム
- 連結成分の面積比

### ゲージの時系列補正

ゲージもフレーム単位の結果をそのまま採用しない。

- HPは通常、短時間で増えることは少ない。ただし回復、ラウンド切替、演出区間では例外にする。
- ドライブゲージは消費と回復があるため増減を許容するが、1フレームだけの大きな跳ねは棄却する。
- SAゲージは通常増加方向だが、SA使用時に大きく減る。
- `visible=False` が続く区間では前回値を長く保持しない。

### デバッグ出力

ゲージは誤差原因が見えにくいため、以下を保存する。

```text
analysis/gauge_debug/
  frame_000200_p1_hp_roi.png
  frame_000200_p1_hp_mask.png
  frame_000200_p1_drive_segments.png
  frame_000200_p1_sa_segments.png
```

`summary.json` にはフィールドごとの平均信頼度、低信頼フレーム数、visible率、急変検出数を入れる。

## 既存コードへの差し込み案

### 削除または置き換えるもの

- `sf6_analysis/ocr.py`
  - TesseractラッパーとOCR前処理は削除する。
  - 数字前処理は `digit_extract.py` へ移す。

- `scripts/run_analysis.py` の `--tesseract-cmd`, `--disable-ocr`
  - テンプレート方式専用にするため削除する。
  - `--template-dir`, `--layout`, `--debug-frames` などに置き換える。

- `pyproject.toml` の `pytesseract`
  - テンプレート方式に完全移行するなら依存から外す。

### 残すもの

- `scripts/run_analysis.py`
  - CLI入口として残す。
  - ただしエンジン切り替えは作らず、テンプレート/ゲージ方式だけを実行する。

- `sf6_analysis/video_analyzer.py`
  - 動画走査とCSV保存の骨格は残す。
  - OCR処理部分を `HudAnalyzer` インターフェースへ差し替える。

- `sf6_analysis/roi_config.py`
  - 初期固定座標の管理に使える。
  - ただし、壊れたユーザーROIを無検証で採用する挙動は修正する。

### 新規追加するもの

```text
sf6_analysis/
  geometry.py
  hud_locator.py
  digit_extract.py
  digit_segment.py
  template_digits.py
  gauge_extract.py
  gauge_recognizer.py
  hud_analyzer.py
  temporal.py

scripts/
  build_digit_templates.py
  debug_template_matching.py
  collect_digit_samples.py
  validate_template_recognition.py
  debug_gauge_recognition.py

templates/
  sf6_hud_digits/
    metadata.json
```

### インターフェース案

```python
@dataclass
class NumberObservation:
    value: int | None
    raw_text: str | None
    confidence: float
    visible: bool
    status: str


@dataclass
class HudObservation:
    numbers: dict[str, NumberObservation]
    gauges: dict[str, GaugeObservation]


class HudAnalyzer:
    def analyze(self, frame: np.ndarray) -> HudObservation:
        ...
```

`video_analyzer.py` は数字認識やゲージ認識の詳細を意識せず、`HudAnalyzer` の結果だけ受け取るようにする。旧Tesseract方式との切り替えは作らない。

## テンプレート作成フロー

### Step 1. サンプルフレーム抽出

`collect_digit_samples.py` で動画からHUD数字領域を切り出す。

出力例:

```text
analysis/digit_samples/
  p1_damage/
    frame_000200.png
    frame_000201.png
  p1_combo_damage/
    frame_000200.png
```

最初は自動で数字ラベルを付けず、画像を見て人間が選別する。

### Step 2. 桁画像へ分割

数字領域を桁ごとの画像へ分割する。

出力例:

```text
analysis/digit_glyph_candidates/
  unknown/
    frame_000200_x012.png
    frame_000200_x034.png
```

### Step 3. 人間が 0-9 へ分類

分類後:

```text
templates/sf6_hud_digits/damage/0/...
templates/sf6_hud_digits/damage/1/...
...
```

最終テンプレートは代表画像1枚ではなく、各数字につき複数枚持つほうがよい。

例:

- 通常表示
- 明るい背景
- 暗い背景
- アニメーション中
- 縁取りが太く見えるフレーム

### Step 4. 代表テンプレート生成

複数枚の同じ数字を同サイズへ正規化し、中央値画像または最良サンプルをテンプレートにする。

最初は複数テンプレートをそのまま全部照合するほうが実装が簡単です。

## ユーザーに取得してほしい情報

テンプレート方式では、数字そのもののサンプル品質が精度を決めます。以下を直接ゲーム画面または録画から集めてください。

### 必須

1. 0から9までのHUD数字が見えるスクリーンショットまたは短い動画
   - `damage` と `combo_damage` の両方で取得できるとよい。
   - できれば同じ解像度、同じ画質設定、同じUI言語で揃える。

2. 空欄状態のスクリーンショット
   - コンボダメージが表示されていない状態。
   - これは空欄判定の基準になる。

3. 0表示のスクリーンショット
   - 空欄と数字 `0` を区別するために必要。

4. 1桁、2桁、3桁、4桁の表示例
   - 桁分割と右揃え/左揃えの確認に必要。
   - 例: `7`, `70`, `750`, `1544`, `4078` のような表示。

5. P1側とP2側の両方
   - 左右で色、縁取り、背景、座標が違う可能性がある。

6. HPゲージの満タン、半分程度、瀕死付近のスクリーンショットまたは短い動画
   - 連続バーの塗り方向、色、枠内座標、10000換算の基準幅を決めるために必要。
   - P1/P2両方を取得する。

7. ドライブゲージの代表状態
   - 満タン、1から2ブロック消費、部分回復中、バーンアウト状態。
   - 6セグメントの境界、色状態、バーンアウト検出を確定するために必要。

8. SAゲージの代表状態
   - 0本、1本、2本、3本、次レベルまで途中の状態。
   - 使用可能レベル、全体充填率、次レベルまでの途中充填率を復元するために必要。

### できれば取得してほしい

1. 明るい背景と暗い背景の両方
   - ステージや演出で二値化条件が変わるため。

2. コンボ中に数字が増えている短い動画
   - 時系列補正とコンボ終了時の空欄化を検証できる。

3. ラウンド開始直後、KO直後、リプレイメニュー表示中
   - HUD無効区間を除外する判定に使う。

4. 720p/1080p/1440pなど、実際に解析したい解像度のサンプル
   - 解像度差への対応方針を決められる。

5. UI言語違いを使う可能性がある場合、そのサンプル
   - 数字テンプレートは同じでもラベル検出アンカーが変わる可能性がある。

6. 配信オーバーレイやクロップが入った動画
   - 固定座標がずれる場合、HUD Locatorの必要度が上がる。

7. ゲージが急変する短い動画
   - HPが減る瞬間、ドライブを使う瞬間、SAを使う瞬間。
   - 時系列補正で「正しい急変」と「誤検出の跳ね」を分けるために使う。

### 取得時の注意

- 画像は再圧縮しすぎない。
- 可能ならOBS等で実際に解析予定と同じ設定で録画する。
- スクリーンショットはPNGが望ましい。
- 動画から切り出す場合も、元動画を残しておく。
- 解析対象がリプレイ動画なら、テンプレートもリプレイ画面から作る。

## 最初に必要な素材セット

最小セットは以下です。

```text
capture_samples/
  1080p/
    blank_combo.png
    damage_0.png
    digits_0_to_9_damage.mp4
    digits_0_to_9_combo.mp4
    hp_full_half_low.mp4
    drive_full_spent_burnout.mp4
    sa_0_1_2_3_partial.mp4
    p1_examples.mp4
    p2_examples.mp4
```

各動画は完全に別ファイルでなくても構いません。重要なのは、0から9の各数字、空欄、各ゲージ状態がHUD上に出ているフレームを後から切り出せることです。

## 実装フェーズ

### Phase 0: 壊れたROIを使わない

- `analysis/user_rois.json` をテンプレート方式の主入力から外す。
- 1920x1080基準の固定レイアウトをコード内または新規JSONに定義する。
- ROIサイズ検証だけ先に入れる。

成果物:

- `HudLayout` 定義
- ROIオーバーレイデバッグ画像

### Phase 1: テンプレート作成ツール

- 動画から数字領域を切り出す。
- 桁候補を分割する。
- 人間が分類しやすいフォルダ構造で出力する。

成果物:

- `scripts/collect_digit_samples.py`
- `scripts/build_digit_templates.py`
- `templates/sf6_hud_digits/metadata.json`

### Phase 2: 1桁認識

- 桁画像1枚を 0-9 に分類する。
- スコアと2位との差分を出す。
- 既知サンプルで混同行列を作る。

成果物:

- `TemplateDigitRecognizer`
- `scripts/validate_template_recognition.py`
- `analysis/template_validation.csv`

### Phase 3: 複数桁認識

- 数字領域から桁分割して、整数値に復元する。
- 空欄判定を入れる。
- P1/P2、damage/combo_damageの4フィールドに対応する。

成果物:

- `NumberTemplateRecognizer`
- デバッグ画像
- raw結果CSV

### Phase 4: ゲージ領域読み取り

- HP、ドライブ、SAの固定レイアウトを追加する。
- 各ゲージROIのオーバーレイ画像を出す。
- HPは連続バーの充填率として読む。
- ドライブ/SAはセグメントまたはレベル単位に分割して読む。

成果物:

- `GaugeRecognizer`
- `analysis/gauge_debug/`
- ゲージraw結果CSV

### Phase 5: 時系列補正

- raw値、visible、confidenceを使って確定値を出す。
- 現行の無制限前回値補完を廃止する。
- 要件CSVとデバッグCSVを分ける。

成果物:

- `TemporalStabilizer`
- `analysis/summary.json`

### Phase 6: HUD位置補正

- 固定座標で精度が足りない動画が出たら追加する。
- ラベルまたはHUD背景テンプレートで初期位置を補正する。

成果物:

- `HudLocator`
- HUDアンカーテンプレート

## 合格基準

最低限の合格基準:

- 空欄フレームを数字として出さない。
- `p2_combo` のような壊れたROIで解析が進まない。
- 既知サンプルの数字認識が95%以上一致する。
- 低信頼値がCSVの確定値に入らない。
- 誤認識が3フレーム以上継続しない。
- HP換算値が手作業基準に対して±150以内に収まる。
- ドライブの6セグメント状態とバーンアウト状態を代表サンプルで正しく分類する。
- SAの使用可能レベルを代表サンプルで正しく分類し、途中充填率の大きな逆転が出ない。

理想基準:

- 手作業正解データ100フレームで、表示中数字の完全一致率98%以上。
- 空欄判定のPrecision/Recallがともに98%以上。
- HP換算値が手作業基準に対して±50以内。
- ドライブ/SAの状態分類が98%以上。
- フルHD動画で実時間0.5倍速以内。

## 確定した前提

ゲージ実装は以下の前提で進める。

1. HPゲージ
   - `0-10000` のゲーム内HP値へ換算する。
   - `hp_ratio` と `hp_value` の両方を出力する。
   - まずは現在残HPの主バーを対象にする。回復可能ダメージなどの副次色は後続拡張とする。

2. ドライブゲージ
   - 6セグメント固定で扱う。
   - `drive_value` は `0.0-6.0`、`drive_ratio` は `0.0-1.0` で出す。
   - バーンアウトは `drive_state=burnout` として残す。

3. SAゲージ
   - 使用可能レベル `0-3` を `sa_level` として出す。
   - 次レベルまでの途中充填率を `sa_next_ratio` として出す。
   - 全体量は `sa_value=0.0-3.0`、全体割合は `sa_total_ratio=0.0-1.0` として出す。

4. 解析対象
   - まずはリプレイ動画固定。
   - トレーニングモード、実戦録画、配信オーバーレイ入り動画は初期対象外。

## 判断

このプロジェクトでは、Tesseract OCRを改善し続けるより、テンプレートマッチング方式へ切り替えるほうが妥当です。理由は、対象が自然文ではなく固定UIの数字であり、必要な文字種が0から9だけだからです。

旧Tesseract方式は併存させない。最初の実装では、HUD位置は固定座標、数字認識はテンプレートマッチング、ゲージ認識は色/セグメント解析、補正は短い多数決に絞るのがよいです。HUDアンカー検出や軽量CNNは、固定座標とテンプレート方式で不足が見えた後に追加すれば十分です。
