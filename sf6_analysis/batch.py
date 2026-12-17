"""Sequential batch execution with durable progress and explicit fresh-run retries."""
from __future__ import annotations

import re
from pathlib import Path
from time import perf_counter

from .config import load_config
from .io.export import write_json_atomic, utc_now
from .pipeline import run_analysis
from .profiles import read_json
from .provenance import file_hash
from .reporting import summarize_run, save_report


def load_manifest(path: Path, project_root: Path) -> list[dict]:
    data = read_json(path)
    if set(data) != {"schema_version", "jobs"} or data["schema_version"] != "1.0":
        raise ValueError("Batch manifest requires schema_version=1.0 and jobs")
    jobs = data["jobs"]
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("Batch requires at least one job")
    result, seen = [], set()
    for job in jobs:
        if not isinstance(job, dict) or set(job) != {"id", "config"}:
            raise ValueError("Each batch job requires only id and config")
        name = job["id"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
            raise ValueError("Invalid batch job id")
        if name.casefold() in seen:
            raise ValueError("Duplicate batch job id")
        seen.add(name.casefold())
        if not isinstance(job["config"], str) or not job["config"].strip():
            raise ValueError("Job config must be a local path")
        result.append({"id": name, "config": str((project_root / job["config"]).resolve()), "status": "pending"})
    return result


def run_batch(manifest: Path, project_root: Path, output: Path, max_frames: int | None = None,
              progress=None) -> dict:
    if max_frames is not None and (type(max_frames) is not int or max_frames < 1):
        raise ValueError("max_frames must be a positive integer")
    jobs = load_manifest(manifest, project_root.resolve())
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / "configs").mkdir()
    report = {"schema_version": "1.0", "kind": "batch", "status": "running", "interrupted": False,
              "acceptance_status": "not_evaluated", "started_at": utc_now(),
              "manifest": str(manifest.resolve()), "manifest_sha256": file_hash(manifest),
              "project_root": str(project_root.resolve()), "debug_max_frames": max_frames, "items": jobs}

    def checkpoint():
        pending = [{"id": job["id"], "config": job.get("effective_config", job["config"])}
                   for job in jobs if job["status"] != "complete"]
        # Empty retry manifests are retained as a clear completion record; executing one is an error.
        write_json_atomic(output / "retry.json", {"schema_version": "1.0", "jobs": pending})
        save_report(output, report)

    checkpoint()
    for index, job in enumerate(jobs, 1):
        started = perf_counter()
        job["status"] = "running"
        checkpoint()
        try:
            config = load_config(Path(job["config"]), project_root)
            job["config_sha256"] = file_hash(config.config_path)
            snapshot = output / "configs" / f"job_{index:04d}.json"
            write_json_atomic(snapshot, config.effective)
            job["effective_config"] = str(snapshot)
            checkpoint()
            # Run the snapshot so edits to the original config cannot alter this job.
            config = load_config(snapshot, project_root)
            result = run_analysis(config, max_frames, progress=(
                lambda count, frame: progress(job["id"], count, frame)) if progress else None)
            job.update(status=result["run_status"], result=result, run_dir=result["run_dir"])
            if result.get("interrupted"):
                report["interrupted"] = True
            job["summary"] = summarize_run(Path(result["run_dir"]))
        except KeyboardInterrupt:
            job.update(status="interrupted", error={"type": "KeyboardInterrupt", "message": "Batch interrupted"})
            report["interrupted"] = True
        except Exception as exc:
            job.update(status="report_error" if "run_dir" in job else "failed",
                       error={"type": type(exc).__name__, "message": str(exc)})
        job["wall_elapsed_s"] = perf_counter() - started
        if report["interrupted"]:
            break
        checkpoint()
    report["status"] = "interrupted" if report["interrupted"] else (
        "complete" if all(job["status"] == "complete" for job in jobs) else "incomplete")
    report["finished_at"] = utc_now()
    checkpoint()
    return report
