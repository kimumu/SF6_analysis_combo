"""Conservative changes in displayed HUD numbers, never hit/combo events."""
from __future__ import annotations

import csv
import io
from collections import Counter
from decimal import Decimal, InvalidOperation
from math import isfinite
from pathlib import Path

from .io.export import write_json_atomic
from .models import FRAME_COLUMNS
from .provenance import file_hash

FIELDS = {"damage_display": "damage_status", "combo_damage_display": "combo_damage_status"}
VERSION = "display_updates_v1"
COLUMNS = ["candidate_id", "player_id", "field", "round_id", "previous_value", "display_value", "direction",
           "last_previous_image", "first_new_image", "confirmed_image", "last_previous_time_s",
           "first_new_time_s", "confirmed_time_s", "confirmation_images", "definition_version"]


def decimal(text):
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("表示更新の数値が不正です。") from exc
    if not value.is_finite() or not isfinite(float(value)):
        raise ValueError("表示更新の数値は有限値である必要があります。")
    return value


class DisplayTrack:
    def __init__(self):
        self.baseline = self.last = self.pending = None
        self.count = 0

    def update(self, value, index, stamp, required):
        point = (index, stamp)
        if value == self.baseline:
            self.last = point
            self.pending = None
            self.count = 0
            return None
        if self.pending != value:
            self.pending, self.first, self.count = value, point, 0
        self.count += 1
        if self.count < required:
            return None
        change = (self.baseline, self.last, self.first, point) if self.baseline is not None else None
        self.baseline, self.last, self.pending, self.count = value, point, None, 0
        return change


def read_display_updates(path: Path, confirmation_images=3):
    if type(confirmation_images) is not int or not 2 <= confirmation_images <= 60:
        raise ValueError("確認画像数は2～60の整数で指定してください。")
    digest = file_hash(path)
    tracks = {(p, f): DisplayTrack() for p in ("p1", "p2") for f in FIELDS}
    usable = Counter(); resets = Counter(); candidates = []
    previous = None; count = 0; time_based = True
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != FRAME_COLUMNS:
            raise ValueError("表示更新にはv2 frames.csvの全列が必要です。")
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError("CSVの列数が一致しません。")
            if row["schema_version"] != "2.0":
                raise ValueError("表示更新はschema_version=2.0のCSVに対応しています。")
            if not row["video_frame_index"].isdigit():
                raise ValueError("動画画像番号が不正です。")
            index = int(row["video_frame_index"])
            if previous and index <= previous[0]:
                raise ValueError("動画画像番号が重複または逆行しています。")
            stamp = decimal(row["timestamp_s"]) if row["timestamp_s"] else None
            identity = (row["match_id"], row["run_id"])
            if previous and identity != previous[3]:
                raise ValueError("異なる解析runの行が混在しています。")
            boundary = None
            if stamp is None or stamp < 0:
                time_based = False; boundary = "unknown_time"
            if previous:
                if previous[1] is None or stamp is None:
                    boundary = "unknown_time"
                elif stamp <= previous[1]:
                    time_based = False; boundary = "reversed_time"
                elif stamp - previous[1] > Decimal("0.1"):
                    boundary = "time_gap"
                if index != previous[0] + 1:
                    boundary = "image_gap"
                if row["round_id"] != previous[2]:
                    boundary = "round_boundary"
            excluded = row["phase"] in ("intro", "menu", "round_end") or row["frame_quality"] == "invalid" or stamp is None or stamp < 0
            if excluded:
                boundary = "excluded_frame"
            if boundary:
                resets[boundary] += 1
                tracks = {key: DisplayTrack() for key in tracks}
            for (player, field), track in list(tracks.items()):
                status = row[f"{player}_{FIELDS[field]}"]
                raw = row[f"{player}_{field}"]
                if excluded or status not in ("observed", "estimated", "derived") or raw == "":
                    tracks[player, field] = DisplayTrack()
                    continue
                number = decimal(raw)
                if number < 0 or number != number.to_integral_value():
                    raise ValueError("ダメージ表示は0以上の整数である必要があります。")
                value = int(number)
                usable[player, field] += 1
                change = track.update(value, index, stamp, confirmation_images)
                if change:
                    old, before, first, confirmed = change
                    candidates.append({"candidate_id": f"display_{len(candidates)+1:06d}", "player_id": player,
                        "field": field, "round_id": row["round_id"] or None,
                        "previous_value": old, "display_value": value,
                        "direction": "reset_to_zero" if value == 0 else "increase" if value > old else "decrease",
                        "last_previous_image": before[0], "first_new_image": first[0], "confirmed_image": confirmed[0],
                        "last_previous_time_s": float(before[1]), "first_new_time_s": float(first[1]),
                        "confirmed_time_s": float(confirmed[1]), "confirmation_images": confirmation_images,
                        "definition_version": VERSION})
            previous = (index, stamp, row["round_id"], identity)
            count += 1
    if not count:
        raise ValueError("CSVに画像がありません。")
    if file_hash(path) != digest:
        raise ValueError("抽出中にCSVが変更されました。")
    candidates.sort(key=lambda item: (item["first_new_image"], item["player_id"], item["field"]))
    for i, item in enumerate(candidates, 1):
        item["candidate_id"] = f"display_{i:06d}"
    return {"schema_version": "1.0", "definition_version": VERSION, "source_sha256": digest,
            "source_csv": str(path.resolve()),
            "frames": count, "time_based": time_based, "confirmation_images": confirmation_images,
            "max_gap_s": 0.1, "candidate_count": len(candidates), "candidates": candidates,
            "fields": [{"player_id": p, "field": f, "usable_images": usable[p, f],
                        "status": "available" if usable[p, f] else "no_usable_observations"} for p, f in tracks],
            "reset_counts": dict(resets), "acceptance_status": "not_assessed",
            "limitations": ["display_changes_only_not_hits_or_combos", "missing_values_break_continuity",
                            "unchanged_repeat_hits_and_changes_shorter_than_confirmation_are_not_detected",
                            "unmarked_scene_cuts_cannot_be_excluded_from_frames_csv_alone",
                            "persistent_recognition_errors_can_form_candidates", "source_may_be_partial"]}


def updates_csv(report):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS)
    writer.writeheader(); writer.writerows(report["candidates"])
    return buffer.getvalue().encode("utf-8-sig")


def export_display_updates(path, output, confirmation_images=3):
    if output.exists():
        raise ValueError("表示更新の出力先は新しいフォルダーを指定してください。")
    report = read_display_updates(path, confirmation_images)
    output.mkdir(parents=True, exist_ok=False)
    (output / "display_updates.csv").write_bytes(updates_csv(report))
    write_json_atomic(output / "display_updates.json", report)
    return report
