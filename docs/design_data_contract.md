# SF6 リプレイ解析 データ設計

設計版: 1.1 / 更新日: 2026-10-03 / 状態: 基盤・入力ツールを一部実装。実装範囲は [基盤](foundation_usage.md) と [入力ツール](input_tools_usage.md) を参照。

[基本・詳細設計書](design.md) のデータ契約。既存の旧CSVとは意味・列が異なる。段階1のフレームCSVはschema_version=`2.0`、段階2の追加列を持つものは`2.1`とする。文書の版、設定の版、CSVの版は独立して管理する。

## 1. 保存先とファイルの関係

```text
captures/<capture_id>/
  recording.mkv
  capture_metadata.json
  capture_quality.json
  preview.png

analysis/<match_id>/<run_id>/
  metadata.json
  quality.json
  frames.csv
  frame_timing.csv
  observations.csv
  segments.csv
  scene_observations.csv      基盤。画像ごとのphaseと観測根拠
  recognition_evidence.csv    ゲージ・数字の試作。画像・P・fieldごとの数値認識根拠
  events.csv                  H03でバーンアウト状態変化のみ試作実装
  event_links.csv             出来事同士の関係
  event_snapshots.csv         判断時点・開始前・終了後の観測参照
  input_segments.csv          段階2。HUD履歴を読めた区間
  combos.csv                  段階2。コンボの一覧
  combo_steps.csv             段階2。構成技と不明区間
  metrics.csv                 集計を含めた実行で出力
  evidence.jsonl              根拠・候補・認識過程
  debug/                      必要箇所のみ画像保存

summaries/<summary_id>/
  metadata.json               親run、集計設定と定義版
  metrics.csv                 保存済みrunからの再集計
```

`match_id`は解析対象の1試合、`run_id`はその試合を特定の設定で解析した実行。リプレイの公式IDが不明でもローカルIDを発行できる。元動画・解析範囲・Pの対応はmetadataに固定する。1つの動画を複数試合へ分ける場合は範囲ごとに別match_idとする。

基本結合キーは `(match_id, run_id, video_frame_index)`。プレイヤー項目はさらに `player_id`、観測項目は `field` を加える。event_id等はrun内一意とし、runをまたぐ結合では複合キーを使う。

## 2. 共通の型・欠損・品質

| 項目 | 契約 |
| --- | --- |
| CSV | UTF-8、ヘッダーあり、カンマ区切り、必要箇所は標準CSV引用、改行を統一 |
| 数値 | 小数点`.`。桁区切りなし。整数は整数表現。NaN／Infinityは禁止 |
| 欠損 | 空欄。0、-1、文字列nullを欠損の代用にしない |
| bool | `true / false / 空欄`。空欄は判定不能 |
| player_id | `p1 / p2`。適用対象がないメタ行では空欄 |
| ID | 同じrunの同じ対象で安定する文字列。氏名・オンライン名を必須にしない |
| 区間 | 開始・終了の動画画像番号をともに含む。実境界が不明ならboundary_statusで示す |
| 時刻 | 秒。保存表示は小数9桁を基準とし、厳密な元値は整数PTSとtime baseで保持 |
| enum | 未知の値は`unknown`。値の非該当や測定欠損は空欄＋reason。区別を列定義で固定 |

### 採用状態

| status | 意味 | 例 |
| --- | --- | --- |
| `observed` | 画面表示を直接読み取った値 | ダメージ数字、SA整数表示 |
| `estimated` | 画素・姿勢等から推定した量 | HP比率、バー換算HP、画面内位置 |
| `derived` | 採用した別項目やイベントから計算した値 | 正味ゲージ変化、関連が確認できたダメージ集計 |
| `imputed` | 観測されていない区間を補完した値 | 将来の明示的補完。初期版では生成しない |
| `missing` | 値を採用できない | 非表示、未対応、曖昧、破損 |

`reason`は `not_visible / low_confidence / unsupported / ambiguous / decode_error / not_applicable / profile_mismatch / timing_unknown`等。acceptedのときは空欄でよい。全コードはmetadataの辞書に記録する。より細かな診断はevidenceに保存する。

`quality_score`は認識器固有の0～1スコア。異なる認識器のスコアを平均して「正解率」にしない。派生値には必要な元観測の参照を残す。補完値は初期の受入精度・戦術集計の標準対象から外す。

H01～H02の試作ではrecognition_evidenceを `match_id, run_id, video_frame_index, player_id, field, evidence_json` のCSVとして保存する。observationsのevidence_refは `recognition_evidence.csv#画像番号:P:field` の行キー参照。同じ根拠をHP比率・最大値・換算値から参照できる。行キーと参照の一致、framesとの値・status一致を完了前に検査する。実装済みの根拠CSVは将来のevidence.jsonlの代替となる初期形式で、framesの45列は変更しない。

## 3. frames.csv

schema_version=`2.0`の基本45列は [架空の3画像のCSV例](examples/frames_v2.example.csv) と同一順序。11個の共通列と、P1／P2それぞれ17列で構成する。CSV例の10000等は架空の例であり、全キャラの最大HP設定ではない。

### 共通11列

| 列 | 型 | 定義 |
| --- | --- | --- |
| `schema_version` | string | `2.0`、段階2拡張は`2.1` |
| `match_id`, `run_id` | string | 試合・解析実行 |
| `frame_number` | int | 指定範囲の出力順、1始まり。標準実行では連続 |
| `video_frame_index` | int | 元動画のデコード画像順、0始まり |
| `pts_s` | float? | 元PTSの秒換算。負のPTSも勝手に0へ変更しない |
| `timestamp_s` | float? | 元動画先頭の有効PTSからの経過秒。試合範囲の開始時刻ではない |
| `game_frame_index` | int? | ゲーム更新との対応が確認できた場合のみ。動画経路では原則空欄 |
| `round_id` | int? | 対象試合内のラウンド番号、1始まり。不明は空欄 |
| `phase` | enum | `intro / playing / round_end / menu / unknown` |
| `frame_quality` | enum | `ok / warning / invalid`。原因は詳細表へ |

frame_qualityのokは正解を保証しない。要求した観測に低信頼や時刻異常がある画像はwarning、画像・配置全体が使用不能ならinvalid。未実装と事前宣言した任意機能の列が空でも、実行対象の観測が正常ならokにできる。

### プレイヤーごとの17列

以下の接頭辞は `p1_` と `p2_`。この表の順番で展開する。

| 列 | 型・範囲 | 定義 |
| --- | --- | --- |
| `hp_ratio` | float? [0,1] | 現在残量バーの比率 |
| `hp_max` | int? >0 | キャラ・バージョン別の確認済み設定値 |
| `hp_estimate` | int? ≥0 | 比率から換算したHP。内部値の正確な取得とは別 |
| `hp_exact` | int? ≥0 | 正確な数値を確認できる経路がある時のみ。通常のバー認識では空欄 |
| `drive_stocks` | float? [0,6] | 現在利用できるドライブ量 |
| `drive_state` | enum | `normal / burnout / unknown` |
| `burnout_recovery_ratio` | float? [0,1] | バーンアウト回復の進捗。通常時は空欄 |
| `sa_level` | int? [0,3] | 整数ストック |
| `sa_partial_ratio` | float? [0,1) | 次ストックへの充填率。満タン直前と繰り上がりを整合させる |
| `sa_stocks` | float? [0,3] | 整数＋端数。整数3の時は3 |
| `damage_display` | int? ≥0 | 当該P側のHUD主表示。与ダメージの対応はプロファイルで検証 |
| `combo_damage_display` | int? ≥0 | 同じくコンボダメージの主表示 |
| `hp_status` | enum | hp_ratioの採用状態。hp_max等の個別状態はobservations参照 |
| `drive_status` | enum | drive_stocksの採用状態 |
| `sa_status` | enum | sa_stocksの採用状態。整数だけ読めた場合、合計はmissing |
| `damage_status` | enum | damage_displayの採用状態 |
| `combo_damage_status` | enum | combo_damage_displayの採用状態 |

`sa_level=3`が確認できた時は `sa_partial_ratio=0`。整数・端数が矛盾する遷移画像は合計を欠損にし、元観測を残す。SAレベルは読めたがバーが読めない場面では、レベルのobservedと合計のmissingが同時に成立する。

H04試作では整数の連続2画像一致を合計採用の追加条件にする。整数・端数はその画像の観測として保持し、整数の切替直後や境界で合計を欠損にする。整数が0～2または不明でバー比率1を観測した場合は繰り上がり未確定として端数・合計を欠損にする。整数3では端数0をderivedとし、バーが読めない場合も整数の連続確認後に合計3を許可する。ただし読めたバーが0.98未満なら成分矛盾として合計を保留する。元のバー比率と照合スコアは`recognition_evidence.csv#画像番号:p1:sa_stocks`等に保持する。整数はobserved、通常端数はestimated、合計はderived。SA用テンプレートの実体ハッシュはmetadata.sa_recognizerに記録する。

H05試作ではdamage_display／combo_damage_displayをHUDの固定P側に対応する主表示値として保存する。中央の対応ラベル、括弧の位置、全主数字の一致と配置を確認し、括弧内を主値に連結しない。不明桁はraw_valueに`12?4`等で保持し、採用値はmissing。括弧内はraw_parentheticalとして根拠にだけ保存し、値の意味を勝手に追加しない。対応ラベルが確認できない画像も欠損にする。同じ表示が残る画像にも同じ表示値を保存するが、新規ダメージやコンボのイベントを生成しない。各観測は自身のfieldをキーにrecognition_evidenceを参照し、テンプレートとP対応の出典ハッシュはmetadata.numbers_recognizerへ記録する。

### 段階2の拡張列（2.1）

45列を先頭に保ち、以下をP1→P2の順で追加する。未対応列もヘッダーには含め、空欄とcapabilitiesで未対応を示す。

| 追加列 | 定義 |
| --- | --- |
| `input_direction_screen` | `neutral / up / down / left / right / up_left / up_right / down_left / down_right`。不明は空欄 |
| `input_direction_relative` | 同様にleft/rightをback/forwardへ変換。向き不明は空欄 |
| `input_buttons` | `LP,MP,HP,LK,MK,HK`の規定順で`+`連結。ボタンなしは`none`、不明は空欄 |
| `input_duration_frames` | 該当するHUD履歴の継続数。現在入力と時刻対応が確認できた場合のみ |
| `x_norm`, `y_norm` | 画像左上原点、右と下が正、足元点を幅・高さで正規化した[0,1]座標 |
| `facing` | `left / right / unknown`。画面上の位置とは別 |
| `airborne` | bool?。空中／地上を判定できた時のみ |
| `move_id`, `move_instance_id` | 技辞書IDとその発動のID。技不明でもインスタンスが確認できる場合は後者のみ可 |
| `action_frame` | 技のゲーム内進行フレーム。未対応は空欄 |
| `state` | `idle / moving / airborne / attacking / hitstun / blockstun / knockdown / wakeup / unknown`等 |
| `combo_id` | 参加している確定コンボのID。複数候補で一意に決まらない時は空欄、詳細関係は別表 |

入力の非攻撃系アイコンや追加ボタンは、実際の表示と操作タイプを検証して辞書に登録する。モダン固有の意味をクラシックへ無理に対応させない。新たな列・enumを追加する際はスキーマと対応範囲を更新する。

検出矩形、床基準、相対距離、COUNTER等の表示、ヒット数、接触結果、固有強化状態は、まずobservationsとeventsへ保存する。頻繁に使う値をframesへ追加する際はスキーマを版上げする。

## 4. frame_timing.csv / segments.csv

frame_timingはframesと1対1で、以下を持つ。

```text
match_id, run_id, video_frame_index, segment_id,
pts, time_base_num, time_base_den, pts_origin,
delta_pts_s, decode_status, timing_flags
```

`pts_origin=container / decoder_estimated / unknown`で由来を表す。由来を検証できない場合にcontainerと断定しない。`timing_flags`は規定コードを`|`連結し、詳細はqualityに保存する。フレーム間隔は隣接する有効PTSから計算するが、境界をまたいだ間隔は集計から分ける。

segmentsは `segment_id, round_id, start_video_frame_index, end_video_frame_index, boundary_reason, boundary_source, quality_score` と共通のmatch_id／run_idを持つ。boundary_sourceはmanual／detected／mixed。同じ画像の手動境界と時刻断絶は理由を併記し、mixedとする。手動修正は動画SHA-256付きの別注釈に保存し、元の検出結果を保持する。

F06で追加したscene_observationsは共通のmatch_id／run_idに `video_frame_index, segment_id, round_id, phase, method, quality_score, flags, evidence_json` を持ち、framesと1対1。現在のrunスキーマ2.0に含む追加ファイルで、framesの45列は変更しない。methodはmanual／template／unknown、flagsは`|`区切り。evidence_jsonには画像差分、暗転・静止・画面変化の候補、ROI検査、アンカーごとの相関値を保存する。手動phaseを優先し、テンプレート競合はunknown。手動境界・時刻断絶以外の候補だけではsegmentを分けない。付属プロファイルにはphaseの実戦テンプレートはまだ含まない。

## 5. observations.csv / evidence.jsonl

observationsには各画像・P・観測fieldについて、採用・欠損を含め1行を保存する。基本項目は全画像で行を作り、未実行モジュールはcapabilitiesに宣言する。派生の候補を複数持つ場合は、採用値をこの表に1つだけ置き、候補はevidenceへ保存する。

```text
match_id, run_id, video_frame_index, player_id, field,
raw_value, value, status, reason, method,
quality_score, visible, evidence_ref
```

fieldは `hp_ratio / hp_max / hp_estimate / sa_level / sa_stocks / damage_display / hit_count_display`等。型・単位はmetadataのfield辞書に定義する。raw_valueは桁不明の`12?4`なども保存する文字列。valueはfieldの型に従う。枠や複数候補等の構造化された診断値はevidenceのJSONへ保存する。

evidence_refはrun内一意の根拠ID。evidenceには次を含める。

- 元動画ハッシュ、画像番号、ROI、必要時のdebug画像相対パス。
- 認識器・閾値・テンプレート版、候補スコアと棄却理由。
- 派生の場合の元Observationキーまたはevent_id。
- 複数画像で確認した場合の対象範囲と、最初の観測時刻／確認時刻。

画像を保存しない設定でも、元動画から対象画像を再取得できる参照を残す。パスを持つ場合はrun内の相対パスにし、機密の認証情報は記録しない。

## 6. events.csvと関連表

### events.csv

```text
match_id, run_id, event_id, event_type, segment_id, round_id,
actor_id, target_id,
start_video_frame_index, end_video_frame_index,
start_time_s, end_time_s,
start_game_frame_index, end_game_frame_index,
boundary_status, outcome, move_id, move_instance_id, combo_id,
damage_dealt_event, damage_taken_event, damage_status,
quality_score, evidence_ref, definition_version
```

event_typeは `attack / hit / guard / parry / throw / knockdown / wakeup / hit_sequence / combo / jump_episode / antiair_opportunity / antiair_attempt / burnout_start / burnout_end`等。追加種別は辞書へ登録する。

- 接触イベントのactorは攻撃側、targetは被接触側。対空機会・試行のactorは対空側、targetはジャンプ側。
- 対象Pの状態遷移はactorをそのP、targetを空欄にする。
- damage_dealt_eventはactorの与ダメージ、damage_taken_eventはtargetの被ダメージ。同じ接触に同額が入っても二重加算しない。
- コンボ総ダメージはcomboイベント／combosに持ち、構成hitイベントとの総和を重ねて集計しない。
- start_time_s／end_time_sはtimestamp_sと同じ原点。フレーム番号を時間で逆算しない。
- boundary_statusは `complete / left_truncated / right_truncated / both_truncated / unresolved`。
- truncated時の端点は観測できた範囲を表し、実際の開始・終了がその画像だったとは主張しない。
- quality_scoreだけで採否を決めず、根拠・boundary_status・outcome・必要fieldの採用状態を合わせて利用する。

H03試作の`drive_transition_v1`では、3画像の連続観測で状態を確認する。`start_video_frame_index`は確認列の最初の画像、`end_video_frame_index`は3枚目であり、正確なゲーム内発生時刻ではない。`boundary_status=unresolved`、`outcome=observed_state_change`とする。直前の確定状態の画像番号・欠損の有無・確認画像数は`evidence_ref`が指すドライブ認識根拠の`state_confirmation`に保存する。通常→バーンアウトで`burnout_start`、逆で`burnout_end`を出すが、区間先頭ですでにバーンアウトの場合や、区間・ラウンド・シーン変化候補・PTS異常等の境界をまたぐ場合には生成しない。ゲームフレーム・技・ダメージ列は空欄。foundation／HP専用runのevents.csvはヘッダーのみ。画像とイベントを同時保存し、失敗時は両方を巻き戻す。

### event_links.csv

```text
match_id, run_id, from_event_id, relation, to_event_id, evidence_ref
```

relationは `contains / caused_by / response_to / same_exchange / followup_of`等。例: comboが構成hitをcontains、antiair_attemptがopportunityへresponse_to、comboがantiair_attemptへfollowup_of。関連のない地上始動コンボに、対空IDを必須にしない。単に時間が近いだけで因果関係を確定しない。

### event_snapshots.csv

```text
match_id, run_id, event_id, snapshot_kind, player_id, field,
reference_video_frame_index, reference_time_s, age_s,
value, status, reason, evidence_ref
```

snapshot_kindは `before_action / before_first_hit / after_sequence`等。age_sは基準となるイベント境界との時間差の絶対値。参照フレームを持てない欠損行も作り、集計時に不足理由が分かるようにする。

before_action／before_first_hitは開始フレームより前、after_sequenceは終了フレームより後を参照する。出来事の区間は両端を含むため、区間内の値を開始前・終了後の値にしない。PTSが同じだけでは前後を決めず、画像順と時刻の両方が整合する観測を使用する。利用できる観測がない場合は欠損とする。

## 7. input_segments.csv

```text
match_id, run_id, input_segment_id, player_id, segment_id,
first_seen_video_frame_index, last_seen_video_frame_index,
direction_screen, buttons, duration_display_frames,
duration_is_lower_bound,
mapped_start_video_frame_index, mapped_end_video_frame_index,
alignment_status, quality_score, evidence_ref
```

first_seen／last_seenは履歴行を画面上で見た範囲。mapped_start／endは実入力と動画の対応を確認できた場合の範囲であり、両者を同一視しない。alignment_statusは `verified / approximate / unknown`。framesの現在入力列へ展開するのはverifiedのみとする。

履歴の上限表示はduration_is_lower_bound=true。99等の表示上限値そのものはプロファイルで確認する。ボタンの離しやニュートラルを履歴仕様が省略する場合、省略を実入力なしと誤解しない。履歴の画面更新遅延も校正対象にする。

## 8. combos.csv / combo_steps.csv

combosは確定コンボ1件につき1行。eventsの対応comboイベントと同じcombo_idを持つ。未確定の候補はeventsのhit_sequenceとして保持する。

| 列群 | 内容 |
| --- | --- |
| 識別 | match_id、run_id、combo_id、event_id、actor_id、target_id、round_id、segment_id |
| 区間 | start／end_video_frame_index、boundary_status |
| 始動 | starter_move_id、starter_context、hit_condition。技不明でも行を保持 |
| 結果 | hit_count、total_damage、damage_status、hp_loss_estimate、end_state、ko |
| 構成 | route_key、route_complete、unknown_step_count |
| ゲージ | drive_net_change、sa_net_change、drive_spent_confirmed、sa_spent_confirmed、resource_attribution_complete |
| 根拠 | evidence_ref、definition_version |

route_keyは技列の正規化キー。不明な技はunknown区間として含め、不明な位置も特定できない場合はキーを空欄にする。route_completeは技列の観測が完全という意味。プレイヤーの意図したルートの完走とは異なる。

正味変化は終了後−開始前の利用可能量。消費は正の量。既知の技コストだけから、発動を確認できない行動の消費を追加しない。resource_attribution_complete=falseなら確認できた消費量は部分集計であり、総消費と表示しない。全く帰属できない場合、消費列は0でなく空欄にする。

combo_stepsは `match_id, run_id, combo_id, step_index, move_instance_id, move_id, start_video_frame_index, end_video_frame_index, recognition_status, evidence_ref`。不明な区間もstepとして残す。多段ヒットと技数を分け、段数は構成hitイベントを参照する。

開始時の条件別集計はevent_snapshotsを結合する。始動技が不明でbefore_actionも不明なら、「選択時ゲージが不明」の群に入れ、before_first_hitで無言に代用しない。

## 9. metrics.csv

```text
summary_id, metric_id, actor_id, group_key, value, unit,
numerator, denominator, unknown_count, excluded_count,
filter_conditions, source_run_ids, definition_version, evidence_ref
```

group_key・filter_conditions・source_run_idsはCSVの引用規則に従うJSON文字列とする。evidence_refから対象イベントID一覧へ戻れる。集計対象にunknownを含めない指標でも、unknown_countは必ず表示する。

| 指標ID例 | 定義 |
| --- | --- |
| `antiair.response_rate` | 対応ありの機会数／対応有無を判定できた対象機会数 |
| `antiair.attempt_success_rate` | clean_successの試行数／結果を判定できた対象試行数 |
| `antiair.trade_rate` | tradeの試行数／結果を判定できた対象試行数 |
| `combo.route_share` | 条件内で当該ルートを選んだ件数／条件内でルートまで判定できたコンボ数 |
| `combo.mean_damage` | 条件内で総ダメージを採用できたコンボの平均。分母はその件数 |
| `combo.mean_drive_spent` | 帰属が完全なコンボの平均消費。部分帰属は別集計 |

分母0ならvalueは空欄。件数指標の分母は非該当、平均のnumeratorは合計値とする。率は0～1で保存し、表示側で%へ変換する。初期のゲージ帯は [設定例](examples/run_config_v2.example.json) で固定し、比較対象ごとに勝手に境界を変えない。

未知ルートを除いたroute_shareだけで全体の選択分布を表さず、技列の未認識件数・区間の検出カバー率を併記する。総ダメージのmeanには技列不明でもダメージが確認できたコンボを含められる。

## 10. metadata.json / quality.json

metadataは少なくとも以下を保持する。

- 各ファイルのスキーマ版、run_id、match_id、親run／summaryとの関係。
- `run_status=running / complete / partial / failed`、開始・終了時刻、処理範囲、要求したstage。
- 入力のパス・SHA-256、ストリーム選択、解像度、公称／平均fps、time base、元動画先頭PTS。
- 両Pのキャラ・操作タイプ、対象P、確認できたバトルバージョン、HUD言語・表示設定。
- コードのリビジョンと未コミット差分を識別するハッシュ、Python・ライブラリ・コーデックの版。
- 設定、プロファイル、テンプレート、技辞書の版とハッシュ、最大HPの根拠。
- `capabilities`：各field／認識器の `enabled / unsupported / disabled / failed`と検証済み条件。
- fieldの型・単位・enum・欠損規則、時刻の定義、スコア定義、集計定義の版。
- 作成ファイルのパス・件数・ハッシュ、デバッグ／間引きの設定、合否判定に使用した正解データ版。

qualityは `quality_status=pass / review / fail`、デコード画像数、出力数、時刻異常、P／field／シーン別の欠損率・可視性、遷移品質、エラー、処理時間・速度、メモリの計測値を持つ。正解ラベルがある場合のみ精度評価を追加する。

run_status=completeでも未知技が多くquality_status=reviewという結果はあり得る。quality_status=passは、宣言された対応範囲と評価条件についての判定であり、全項目・全キャラの正解保証ではない。

## 11. 設定契約と整合性検査

[run_config_v2.example.json](examples/run_config_v2.example.json) は架空の動画に対する設計例。実際の素材・プロファイル・技辞書へのパスとバージョンを設定して使う。現時点の実行ファイルではない。

- `null`は未確認／未指定。バトルバージョン不明でもstage hudは可能だが、最大HP換算やバージョン依存技認識には制約を付ける。
- H02試作では `players.<P>.hp_max_source` に確認根拠を追加した。character・battle_version・正のhp_max・空でないhp_max_sourceが揃う場合だけ、最大HPを利用者による確認済み設定として採用する。比率は最大HP未確認でも出力できる。
- 相対パスはプロジェクトルートから解決し、実行時には解決済みパスを記録する。絶対パスも指定できる。
- `example_only=true`は見本を示す。実行用設定としては拒否し、実際の入力・条件を設定してfalseにしたファイルを使用する。
- reportの条件はsummarize時に適用する。stage hudに将来の集計条件を書いても、未対応の対空・コンボ解析を実行しない。
- `starter_move_ids=[]`は全始動を対象とする。指定してもコンボの検出対象を制限せず、集計フィルターにのみ用いる。
- ゲージ帯のedgesは昇順。左を含み右を含まない区間とし、最後だけ右端も含む。`separate_maximum=true`の場合は最大値を独立した群とし、最終区間の右端には含めない。HPは比率、ドライブ／SAはストック数。設定例ではSAの3本を2本台から分ける。
- `imputation.enabled=false`が初期の標準。将来有効にする場合も元観測を保持する。
- run開始時に、存在する入力、設定版、対象P、範囲、ROI、テンプレート、要求stageの対応可否を検査する。

完了前には次を検証する。

1. framesの行数が正常デコードした対象画像数に一致し、キーが重複しない。
2. frame_timingとframesが1対1。PTS由来の秒表現が丸め誤差内で一致する。
3. 値の型・範囲・状態が整合し、SA整数3／バーンアウト等の複合規則に矛盾がない。
4. events・snapshots・combos・linksの参照先が存在し、区間境界をまたいで接続していない。
5. 非表示・未知を0／失敗へ変換していない。未対応機能がcapabilitiesに記録されている。
6. metricsの対象ID・分子・分母・不明／除外件数を元レコードから再計算できる。

途中までしか処理できない場合は、部分出力としてこれらの検査結果と未処理範囲を残す。
