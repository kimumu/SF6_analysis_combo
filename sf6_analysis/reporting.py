"""Operational summaries of existing runs; never substitute for human-label evaluation."""
from __future__ import annotations

import csv
from fractions import Fraction
from pathlib import Path

from .io.export import write_json_atomic, utc_now
from .models import FRAME_COLUMNS, VALUE_FIELDS
from .profiles import read_json
from .provenance import file_hash


def summarize_run(directory: Path) -> dict:
    directory = directory.resolve()
    metadata = read_json(directory / "metadata.json")
    if metadata.get("schema_version") != "2.0" or metadata.get("run_status") not in ("complete", "partial", "failed"):
        raise ValueError("Report requires a finalized schema 2.0 run")
    verified = {}
    for name in ("frames", "quality"):
        spec = metadata["files"][name]
        path = (directory / spec["path"]).resolve()
        if path.parent != directory or file_hash(path) != spec["sha256"]:
            raise ValueError(f"Run {name} path/hash mismatch")
        verified[name] = path
    quality = read_json(verified["quality"])
    first = last = None
    valid_time, count = True, 0
    with verified["frames"].open(encoding="utf-8", newline="") as handle:
        rows = csv.DictReader(handle)
        if rows.fieldnames != FRAME_COLUMNS:
            raise ValueError("Unexpected frames header")
        for row in rows:
            count += 1
            if row["match_id"] != metadata["match_id"] or row["run_id"] != metadata["run_id"]:
                raise ValueError("Frame/run identity mismatch")
            current = Fraction(row["pts_s"]) if row["pts_s"] else None
            if current is None or (last is not None and current <= last):
                valid_time = False
            if count == 1:
                first = current
            last = current
    if count != metadata["files"]["frames"]["rows"] or count != quality["row_counts"]["frames"]:
        raise ValueError("Frame/report row counts disagree")
    span = float(last - first) if valid_time and count > 1 and first is not None and last is not None else None
    elapsed = metadata.get("runtime", {}).get("decode_and_write_elapsed_s")
    fields = []
    for player in ("p1", "p2"):
        for field in VALUE_FIELDS:
            if metadata.get("capabilities", {}).get(field) != "enabled":
                continue
            key = f"{player}_{field}"
            missing = quality["field_missing_counts"][key]
            if type(missing) is not int or not 0 <= missing <= count:
                raise ValueError("Invalid missing count")
            fields.append({"player_id": player, "field": field, "images": count,
                           "adopted": count - missing, "missing": missing,
                           "missing_rate": missing / count if count else None})
    return {
        "run_dir": str(directory), "run_id": metadata["run_id"], "match_id": metadata["match_id"],
        "run_status": metadata["run_status"], "quality_status": quality["quality_status"],
        "completion_reason": metadata["completion_reason"], "frames": count,
        "recognizers": metadata["effective_config"]["analysis"]["recognizers"],
        "input_sha256": metadata["input"]["sha256"],
        "effective_config_sha256": metadata["effective_config_sha256"],
        "metadata_sha256": file_hash(directory / "metadata.json"),
        "verified_hashes": {name: metadata["files"][name]["sha256"] for name in verified},
        "verification_scope": "frames and quality file hashes; no new source/accuracy verification",
        "acceptance_status": "not_evaluated", "fields": fields,
        "timing_flag_counts": quality["timing_flag_counts"],
        "scene_flag_counts": quality["scene_flag_counts"], "corrupt_images": quality["corrupt_images"],
        "missing_reason_counts": quality["missing_reason_counts"], "notices": quality["notices"],
        "performance": {"decode_and_write_elapsed_s": elapsed,
                        "frames_per_second": count / elapsed if elapsed and elapsed > 0 else None,
                        "selected_pts_span_s": span,
                        "processing_to_pts_span_ratio": elapsed / span if elapsed is not None and span else None,
                        "scope": "decode/write loop including decoded prefix; excludes setup/hash/final validation; PTS span excludes last-image duration"},
    }


def save_report(output: Path, report: dict) -> None:
    """Atomic individual exports; report.json is committed last as the authoritative state."""
    items = report["items"]
    sources = {}
    for item in items:
        digest = item.get("summary", {}).get("input_sha256")
        if digest:
            sources.setdefault(digest, []).append(item["id"])
    report["duplicate_source_groups"] = [
        {"sha256": digest, "item_ids": ids} for digest, ids in sources.items() if len(ids) > 1]
    csv_path = output / "fields.csv"
    temporary = csv_path.with_suffix(".csv.tmp")
    columns = ["item_id", "run_id", "run_status", "player_id", "field", "images", "adopted", "missing", "missing_rate"]
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for item in items:
            summary = item.get("summary", {})
            for field in summary.get("fields", []):
                writer.writerow({"item_id": item["id"], "run_id": summary["run_id"],
                                 "run_status": summary["run_status"], **field})
    temporary.replace(csv_path)
    lines = ["# 解析処理・品質の一覧", "", "認識精度・録画品質の受入判定は未実施です。欠損率の分母は出力画像数で、人が読める対象の採用率ではありません。", "",
             "| 項目 | 状態 | 画像数 | 品質 | 処理画像/秒 |", "| --- | --- | ---: | --- | ---: |"]
    for item in items:
        s = item.get("summary", {})
        fps = s.get("performance", {}).get("frames_per_second")
        lines.append(f"| {item['id']} | {item['status']} | {s.get('frames', '')} | {s.get('quality_status', '')} | {fps:.2f} |" if fps is not None else
                     f"| {item['id']} | {item['status']} | {s.get('frames', '')} | {s.get('quality_status', '')} | — |")
    lines += ["", "詳細な欠損理由・時刻異常・run参照・エラーはreport.json、採用数と欠損率はfields.csvを参照してください。",
              "速度は解析ループのみです。初期化・ハッシュ計算・最終検証を含む総時間とは異なります。",
              "同じ入力ハッシュのrunを独立した試合として数えません。"]
    for group in report["duplicate_source_groups"]:
        lines.append("同一入力: " + ", ".join(group["item_ids"]))
    temporary = output / "report.md.tmp"
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(output / "report.md")
    report["updated_at"] = utc_now()
    write_json_atomic(output / "report.json", report)


def report_runs(runs: list[Path], output: Path) -> dict:
    if not runs or len({p.resolve() for p in runs}) != len(runs):
        raise ValueError("Specify nonempty, distinct run directories")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": "1.0", "kind": "run_report", "acceptance_status": "not_evaluated", "items": []}
    for i, run in enumerate(runs, 1):
        item = {"id": f"run_{i}", "run_dir": str(run.resolve())}
        try:
            item["summary"] = summarize_run(run)
            item["status"] = item["summary"]["run_status"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            item.update(status="report_error", error={"type": type(exc).__name__, "message": str(exc)})
        report["items"].append(item)
    report["status"] = "complete" if all(x["status"] == "complete" for x in report["items"]) else "incomplete"
    save_report(output, report)
    return report
