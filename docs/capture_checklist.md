# SF6 解析用素材取得チェックリスト

## 基本ルール

- まずはリプレイ動画だけを対象にする。
- 解析予定と同じ録画設定で取得する。
- 解像度は最初は 1920x1080 を推奨する。
- PNGは全画面で保存する。必要部分だけの手動切り取りはしない。
- 動画は短いクリップを複数用意し、元の長い動画も残す。
- ファイル名に状態を入れる。

推奨配置:

```text
capture_samples/
  1080p/
    screenshots/
    clips/
    full_round/
```

## 最小セット

### 1. 全体検証用

- [ ] 1ラウンド丸ごとのリプレイ動画を1本
  - 例: `capture_samples/1080p/full_round/replay_round_001.mp4`
  - 用途: 最終E2E検証、HUDの表示/非表示区間確認。

### 2. 数字テンプレート用スクリーンショット

0から9の数字が、ダメージまたはコンボダメージ欄に出ている全画面PNGを集める。

- [☑] `0` が見えるPNG
- [☑] `1` が見えるPNG
- [☑] `2` が見えるPNG
- [☑] `3` が見えるPNG
- [☑] `4` が見えるPNG
- [☑] `5` が見えるPNG
- [☑] `6` が見えるPNG
- [☑] `7` が見えるPNG
- [☑] `8` が見えるPNG
- [☑] `9` が見えるPNG

例:

```text
capture_samples/1080p/screenshots/digit_0_damage.png
capture_samples/1080p/screenshots/digit_7_combo_damage.png
capture_samples/1080p/screenshots/damage_1544_combo_1044.png
```

補足:

- 同じ数字でも背景が違うものを2から3枚取れるとよい。
- P1側とP2側で数字の見え方が違う可能性があるため、両側の例があるとよい。

### 3. 桁分割確認用

- [ ] 1桁の表示例
- [ ] 2桁の表示例
- [☑] 3桁の表示例
- [☑] 4桁の表示例

例:

```text
capture_samples/1080p/screenshots/damage_7.png
capture_samples/1080p/screenshots/damage_70.png
capture_samples/1080p/screenshots/damage_750.png
capture_samples/1080p/screenshots/damage_1544.png
```

### 4. 空欄判定用

- [☑] コンボダメージが表示されていない全画面PNG
- [ ] コンボダメージが表示され始めた直後の全画面PNG
- [ ] コンボ終了でコンボダメージが消える前後の短い動画

例:

```text
capture_samples/1080p/screenshots/combo_blank.png
capture_samples/1080p/clips/combo_appears_and_disappears.mp4
```

## ゲージ用素材

### 5. HPゲージ

HPはゲーム内HP `0-10000` へ換算するため、満タンと減少状態の基準が必要。

- [☑] P1/P2ともHP満タンのPNG
- [☑] P1が半分程度まで減ったPNG
- [☑] P2が半分程度まで減ったPNG
- [ ] P1が瀕死付近のPNG
- [☑] P2が瀕死付近のPNG
- [ ] HPが減る瞬間を含む5から10秒の動画

例:

```text
capture_samples/1080p/screenshots/hp_full_p1_p2.png
capture_samples/1080p/screenshots/hp_half_p1.png
capture_samples/1080p/screenshots/hp_low_p2.png
capture_samples/1080p/clips/hp_damage_transition.mp4
```

### 6. ドライブゲージ

ドライブは6セグメント固定、バーンアウトは別状態として読む。

- [☑] 6セグメント満タン
- [☑] 5セグメント程度
- [☑] 3セグメント程度
- [☑] 1セグメント程度
- [ ] 部分回復中
- [☑] バーンアウト状態
- [ ] ドライブを消費する瞬間を含む5から10秒の動画
- [ ] バーンアウトへ入る瞬間を含む5から15秒の動画

例:

```text
capture_samples/1080p/screenshots/drive_full.png
capture_samples/1080p/screenshots/drive_three_segments.png
capture_samples/1080p/screenshots/drive_recovering.png
capture_samples/1080p/screenshots/drive_burnout_p1.png
capture_samples/1080p/clips/drive_spend_transition.mp4
capture_samples/1080p/clips/drive_burnout_transition.mp4
```

### 7. SAゲージ

SAは使用可能レベルと次レベルまでの途中充填率を読む。

- [☑] SA 0本
- [☑] SA 1本ちょうど
- [☑] SA 1本 + 次レベル途中
- [☑] SA 2本ちょうど
- [☑] SA 2本 + 次レベル途中
- [☑]SA 3本
- [☑]SAを使用してゲージが減る瞬間の5から10秒動画

例:

```text
capture_samples/1080p/screenshots/sa_level_0.png
capture_samples/1080p/screenshots/sa_level_1.png
capture_samples/1080p/screenshots/sa_level_1_partial.png
capture_samples/1080p/screenshots/sa_level_2.png
capture_samples/1080p/screenshots/sa_level_2_partial.png
capture_samples/1080p/screenshots/sa_level_3.png
capture_samples/1080p/clips/sa_spend_transition.mp4
```

## あると精度改善に効く追加素材

- [ ] 明るいステージ背景のサンプル
- [ ] 暗いステージ背景のサンプル
- [ ] エフェクトが激しい状態のサンプル
- [ ] KO直後のサンプル
- [ ] ラウンド開始直後のサンプル
- [ ] リプレイUIや一時停止表示が重なったサンプル

## 優先順位

最初に必要なのは以下。

- [ ] `replay_round_001.mp4`
- [ ] `combo_blank.png`
- [ ] `damage_0.png`
- [ ] 0から9が見える数字PNGまたは短い動画
- [ ] `hp_full_p1_p2.png`
- [ ] `hp_half_p1.png` または `hp_half_p2.png`
- [ ] `drive_full.png`
- [ ] `drive_burnout_p1.png` または `drive_burnout_p2.png`
- [ ] `sa_level_0.png`
- [ ] `sa_level_1_partial.png`
- [ ] `sa_level_3.png`

この最小セットがあれば、固定ROIの補正、数字テンプレート作成、ゲージ検出の初期閾値調整まで進められる。
