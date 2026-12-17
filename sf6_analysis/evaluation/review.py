"""Produce a self-contained, offline human label editor (no inference)."""
import csv
import json
from pathlib import Path

from ..models import frame_field_specs


def write_review(output, metadata):
    with (output / "labels.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        columns = reader.fieldnames
    root = Path(__file__).parent
    payload = json.dumps({"frames": metadata["frames"], "rows": rows, "columns": columns,
                          "specs": frame_field_specs(), "sample_id": metadata["sample"]["sample_id"],
                          "status": metadata["status"]}, ensure_ascii=False).replace("<", "\\u003c")
    model = (root / "review_model.js").read_text(encoding="utf-8").replace("export function ", "function ")
    ui = (root / "review_ui.js").read_text(encoding="utf-8")
    page = (root / "review_ui.html").read_text(encoding="utf-8")
    page = page.replace("<!--REVIEW_SCRIPT-->", f'<script>const DATA={payload};\n{model}\n{ui}</script>')
    (output / "review.html").write_text(page, encoding="utf-8")
