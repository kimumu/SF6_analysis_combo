"""Timed OBS capture and registration, without changing OBS configuration."""
from __future__ import annotations

import math
from pathlib import Path
import re
import shutil
import time

from .obs_controller import ObsClient, ObsError, RecordingOwner
from .register import register_video
from ..io.export import write_json_atomic, utc_now
from ..provenance import file_hash, code_provenance

REQUESTS = {"GetVersion", "GetVideoSettings", "GetRecordStatus", "GetRecordDirectory", "GetProfileParameter",
            "GetCurrentProgramScene", "GetSceneItemList", "GetInputList", "StartRecord", "StopRecord"}
COUNTERS = ("renderSkippedFrames", "renderTotalFrames", "outputSkippedFrames", "outputTotalFrames")


def preflight(client, scene, recording_dir, min_free_gib):
    version = client.request("GetVersion")
    available = version.get("availableRequests", [])
    if not REQUESTS.issubset(available):
        raise ObsError("Required OBS requests are unavailable")
    video = client.request("GetVideoSettings")
    if ([video.get(k) for k in ("baseWidth", "baseHeight", "outputWidth", "outputHeight")] != [1920,1080,1920,1080] or
        type(video.get("fpsNumerator")) is not int or type(video.get("fpsDenominator")) is not int or
        video["fpsDenominator"] <= 0 or video["fpsNumerator"] != 60 * video["fpsDenominator"]):
        raise ObsError("OBS video settings must be 1920x1080 at 60 fps")
    def parameter(category, name):
        return client.request("GetProfileParameter", {"parameterCategory": category, "parameterName": name}).get("parameterValue")
    mode = parameter("Output", "Mode")
    if mode not in ("Simple", "Advanced"):
        raise ObsError("Unsupported OBS output mode")
    section = "SimpleOutput" if mode == "Simple" else "AdvOut"
    container = parameter(section, "RecFormat2") or parameter(section, "RecFormat")
    if container != "mkv":
        raise ObsError("OBS recording format must be MKV")
    if mode == "Advanced" and (parameter(section, "RecType") != "Standard" or parameter(section, "RecRescale") != "false"):
        raise ObsError("Advanced recording requires Standard output without rescaling")
    current = client.request("GetCurrentProgramScene")
    if current.get("currentProgramSceneName") != scene:
        raise ObsError("The expected recording scene is not active")
    inputs = client.request("GetInputList").get("inputs", [])
    kinds = {x.get("inputName"): x.get("unversionedInputKind", x.get("inputKind")) for x in inputs}
    if "game_capture" in kinds.values():
        raise ObsError("Game Capture is outside the agreed OS capture workflow")
    items = client.request("GetSceneItemList", {"sceneName": scene}).get("sceneItems", [])
    visible = [x for x in items if x.get("sceneItemEnabled") is True]
    if len(visible) != 1 or visible[0].get("isGroup") or kinds.get(visible[0].get("sourceName")) not in ("window_capture", "monitor_capture"):
        raise ObsError("Use one visible OS window/display source directly in the recording scene")
    raw_dir = client.request("GetRecordDirectory").get("recordDirectory")
    if not isinstance(raw_dir, str) or not Path(raw_dir).is_absolute() or Path(raw_dir).resolve() != recording_dir:
        raise ObsError("OBS recording directory differs from the specified local directory")
    if not recording_dir.is_dir() or shutil.disk_usage(recording_dir).free < min_free_gib * 1024**3:
        raise ObsError("Recording directory is missing or free space is insufficient")
    if client.request("GetRecordStatus").get("outputActive") is not False:
        raise ObsError("OBS is already recording or its state is unknown")
    return {"obs_version": version.get("obsVersion") if re.fullmatch(r"[0-9A-Za-z.+_-]{1,64}", str(version.get("obsVersion", ""))) else None,
            "websocket_version": version.get("obsWebSocketVersion") if re.fullmatch(r"[0-9A-Za-z.+_-]{1,64}", str(version.get("obsWebSocketVersion", ""))) else None,
            "scene": scene, "source_kind": kinds[visible[0]["sourceName"]], "size": [1920,1080], "fps": 60,
            "format": container, "recording_dir": str(recording_dir), "stats_available": "GetStats" in available,
            "unverified": ["source_window_identity", "source_transform_and_filters", "HUD_layout", "encoder_load", "actual_capture_cadence"]}


def stats(client, enabled):
    if not enabled:
        return {key: None for key in COUNTERS}
    values = client.request("GetStats")
    return {key: values.get(key) if type(values.get(key)) is int and values[key] >= 0 else None for key in COUNTERS}


def counter_deltas(samples):
    result = {}
    for key in COUNTERS:
        values = [row["counters"][key] for row in samples]
        valid = len(values) >= 2 and all(v is not None for v in values)
        result[key] = values[-1] - values[0] if valid and all(b >= a for a,b in zip(values, values[1:])) else None
    return result


def finalized_file(client, raw_path, directory, existed, sleep, monotonic, timeout=15):
    if not isinstance(raw_path, str) or not Path(raw_path).is_absolute():
        raise ObsError("OBS did not return an absolute output filename")
    path = Path(raw_path).resolve()
    if path.parent != directory or path in existed or path.suffix.lower() != ".mkv":
        raise ObsError("Recording path is unexpected or pre-existing; file not registered")
    deadline, previous, stable, stopped = monotonic() + timeout, None, 0, False
    while monotonic() < deadline:
        state = client.request("GetRecordStatus")
        if state.get("outputActive") is not False:
            raise ObsError("OBS is recording again; finalized file is unconfirmed")
        for event in client.take_events():
            data = event.get("eventData", {})
            if event.get("eventType") != "RecordStateChanged" or data.get("outputState") not in ("OBS_WEBSOCKET_OUTPUT_STOPPING", "OBS_WEBSOCKET_OUTPUT_STOPPED"):
                raise ObsError("Unexpected recording transition during finalization")
            if data["outputState"] == "OBS_WEBSOCKET_OUTPUT_STOPPED":
                event_path = data.get("outputPath")
                if not isinstance(event_path,str) or Path(event_path).resolve() != path:
                    raise ObsError("Stopped event and response filenames disagree")
                stopped = True
        if path.is_file():
            info = path.stat()
            fingerprint = (info.st_size, info.st_mtime_ns)
            stable = stable + 1 if fingerprint == previous and info.st_size > 0 else 0
            previous = fingerprint
            if stopped and stable >= 2:
                digest = file_hash(path)
                after = path.stat()
                if fingerprint != (after.st_size, after.st_mtime_ns):
                    raise ObsError("Recording changed while hashing")
                return {"path": str(path), "sha256": digest, "size_bytes": info.st_size}
        sleep(.5)
    raise ObsError("Recording file did not finalize within the deadline")


def capture_obs(output: Path, password: str, scene: str, recording_dir: Path, seconds=None, port=4455,
                min_free_gib=10, profile=None, client_factory=ObsClient, sleep=time.sleep, monotonic=time.monotonic,
                register=register_video, progress=None):
    """seconds=None is a read-only connection check; otherwise perform one timed recording."""
    if not isinstance(scene,str) or not scene.strip():
        raise ValueError("An explicit OBS scene is required")
    if seconds is not None and (type(seconds) not in (int,float) or not math.isfinite(seconds) or not 1 <= seconds <= 43200):
        raise ValueError("Recording duration must be between 1 and 43200 seconds")
    if not math.isfinite(min_free_gib) or not 0 <= min_free_gib < 10**6:
        raise ValueError("Invalid free-space threshold")
    output = output.resolve(); recording_dir = recording_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    metadata = {"schema_version":"1.0", "method_version":"obs_record_v1", "provenance":code_provenance(),
                "status":"running", "quality_status":"review", "started_at":utc_now(),
                "mode":"check" if seconds is None else "record", "requested_seconds":seconds,
                "interrupted":False, "error":None, "statistics":[], "recording":None,
                "manual_recording_check_required":False, "acceptance_status":"not_evaluated"}
    client = owner = None
    start_attempted = False
    stop_path = None
    def save():
        write_json_atomic(output/"obs_session.json", metadata)
    def sample():
        metadata["statistics"].append({"elapsed_s":monotonic()-started, "counters":stats(client,metadata["preflight"]["stats_available"])})
    started = monotonic()
    save()
    try:
        client = client_factory(password, port=port)
        metadata["preflight"] = preflight(client,scene,recording_dir,min_free_gib)
        sample()
        if seconds is None:
            metadata["status"] = "complete"
        else:
            existed = {p.resolve() for p in recording_dir.iterdir()}
            owner = RecordingOwner(client)
            start_attempted = True
            metadata["manual_recording_check_required"] = True
            save()  # persisted before a mutating request can be sent
            owner.start()
            deadline = monotonic() + 10
            while True:
                state = owner.check(allow_starting=True)
                if owner.started and state.get("outputActive") is True:
                    break
                if monotonic() >= deadline:
                    raise ObsError("Recording start confirmation timed out; inspect OBS manually")
                sleep(.1)
            metadata["start_confirmed_at"] = utc_now()
            if progress:
                progress("Recording started; leave OBS recording controls unchanged. Ctrl+C requests a safe stop.")
            end = monotonic() + seconds
            try:
                while monotonic() < end:
                    sleep(max(0, min(1, end-monotonic())))
                    owner.check()
                    sample()
                    save()
            except KeyboardInterrupt:
                metadata["interrupted"] = True
            stop_path = owner.stop()
            metadata["recording"] = finalized_file(client,stop_path,recording_dir,existed,sleep,monotonic)
            metadata["manual_recording_check_required"] = False
            if progress:
                progress("Recording stopped and file finalized; inspecting the saved video.")
            sample()
            save()
            registered = register(Path(metadata["recording"]["path"]), output/"registered", profile)
            metadata["registration"] = {"path":str(output/"registered/capture_metadata.json"),
                                        "status":registered["status"], "quality_status":registered.get("quality_status")}
            metadata["interrupted"] = metadata["interrupted"] or registered.get("interrupted",False)
            metadata["status"] = "partial" if metadata["interrupted"] or registered["status"] != "complete" else "complete"
    except KeyboardInterrupt:
        metadata.update(status="partial",interrupted=True,error={"type":"KeyboardInterrupt", "message":"Interrupted outside monitored recording; inspect OBS manually"})
    except Exception as exc:
        metadata.update(status="partial" if start_attempted else "failed",
                        error={"type":type(exc).__name__,"message":str(exc) if isinstance(exc,ObsError) else "Capture failed; details suppressed to avoid exposing credentials"})
    finally:
        if client is not None:
            client.close()
        metadata["finished_at"] = utc_now()
        metadata["statistics_delta"] = counter_deltas(metadata["statistics"])
        metadata["statistics_scope"] = "OBS global counters between samples; includes setup/stop time, not exclusively this recording"
        skips = [metadata["statistics_delta"][k] for k in ("renderSkippedFrames","outputSkippedFrames")]
        metadata["quality_status"] = "fail" if metadata["status"] == "failed" or any(v is not None and v>0 for v in skips) or metadata.get("registration",{}).get("quality_status")=="fail" else "review"
        save()
    return metadata
