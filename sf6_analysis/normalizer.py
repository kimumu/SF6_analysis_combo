"""Common adoption rules: missing is not zero; raw evidence survives rejection."""
from __future__ import annotations

import math
from dataclasses import replace

from .models import Observation, VALUE_FIELDS, frame_field_specs

STATUS_SOURCE = {"hp_status": "hp_ratio", "drive_status": "drive_stocks", "sa_status": "sa_stocks",
                 "damage_status": "damage_display", "combo_damage_status": "combo_damage_display"}
FIELD_SPECS = frame_field_specs()


def validate_observation(observation: Observation) -> None:
    if type(observation.video_frame_index) is not int or observation.video_frame_index < 0 or observation.field not in VALUE_FIELDS:
        raise ValueError("Invalid observation index/field")
    if observation.visible is not None and type(observation.visible) is not bool:
        raise ValueError("Observation visibility must be boolean or unknown")
    if observation.quality_score is not None and (type(observation.quality_score) not in (int, float) or not math.isfinite(observation.quality_score)):
        raise ValueError("Observation quality score must be a finite number")
    value = observation.value
    if value is None:
        return
    if observation.visible is False:
        raise ValueError("Cannot adopt a value declared not visible")
    spec = FIELD_SPECS[f"p1_{observation.field}"]
    if spec["type"] == "enum":
        if value not in ("normal", "burnout"):
            raise ValueError("Unknown state must remain missing")
        return
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Observation needs a finite, nonnegative number")
    if spec["type"] == "integer" and type(value) is not int:
        raise ValueError("Observation requires integer value")
    maximum = 1 if spec["unit"] == "ratio" else 6 if observation.field == "drive_stocks" else 3 if observation.field in ("sa_level", "sa_stocks") else None
    if maximum is not None and value > maximum:
        raise ValueError("Observation value out of range")
    if observation.field == "sa_partial_ratio" and value >= 1:
        raise ValueError("SA partial ratio must be below one; rollover is unresolved")
    if observation.field == "hp_max" and value == 0:
        raise ValueError("Maximum HP must be positive")


def complete_observations(index: int, observations=()):
    result = {(p, f): Observation(index, p, f) for p in ("p1", "p2") for f in VALUE_FIELDS}
    seen = set()
    for observation in observations:
        validate_observation(observation)
        key = observation.player_id, observation.field
        if observation.video_frame_index != index or key in seen:
            raise ValueError("Observation index mismatch or duplicate key")
        seen.add(key)
        result[key] = observation
    for player in ("p1", "p2"):
        maximum = result[player, "hp_max"].value
        estimate = result[player, "hp_estimate"].value
        ratio = result[player, "hp_ratio"].value
        if estimate is not None and (maximum is None or ratio is None or estimate != round(ratio * maximum)):
            raise ValueError("HP estimate must agree with ratio and verified maximum")
        stocks = result[player, "drive_stocks"].value
        state = result[player, "drive_state"].value
        recovery = result[player, "burnout_recovery_ratio"].value
        if stocks is not None and state is None:
            raise ValueError("Drive quantity requires a confirmed state")
        if state == "burnout" and stocks != 0:
            raise ValueError("Confirmed burnout must have zero available stocks")
        if recovery is not None and state != "burnout":
            raise ValueError("Recovery ratio requires confirmed burnout")
        level = result[player, "sa_level"].value
        partial = result[player, "sa_partial_ratio"].value
        total = result[player, "sa_stocks"].value
        if level == 3 and partial != 0:
            raise ValueError("Maximum SA level requires zero next-stock ratio")
        if total is not None and (level is None or partial is None or not math.isclose(total, level+partial, abs_tol=1e-9, rel_tol=0)):
            raise ValueError("SA total requires consistent level and partial ratio")
    return result


def drive_observations(index, player, measurement):
    reference = f"recognition_evidence.csv#{index}:{player}:drive_stocks"
    values = []
    for field, value in (("drive_stocks", measurement.stocks), ("drive_state", measurement.state),
                         ("burnout_recovery_ratio", measurement.recovery)):
        status = "missing" if value is None else "derived" if field == "drive_stocks" and measurement.state == "burnout" else "estimated"
        reason = ("not_in_burnout" if field == "burnout_recovery_ratio" and measurement.state == "normal" else measurement.reason) if value is None else None
        values.append(Observation(index, player, field, value=value, raw_value=value, status=status,
                                  reason=reason or ("drive_unconfirmed" if value is None else None),
                                  method=measurement.evidence.get("method_version", "drive_cells_v1"), quality_score=measurement.score,
                                  visible=measurement.visible, evidence_ref=reference))
    return values, {"video_frame_index": index, "player_id": player, "field": "drive_stocks",
                    "evidence": {**measurement.evidence, "reason": measurement.reason,
                                 "quality_score": measurement.score,
                                 "score_definition": "scanline/color/border agreement; not probability"}}


def sa_observations(index, player, measurement):
    ref = f"recognition_evidence.csv#{index}:{player}:sa_stocks"
    total = (measurement.level + measurement.partial if measurement.level is not None and
             measurement.partial is not None and measurement.total_reason is None else None)
    total_reason = measurement.total_reason or measurement.level_reason or measurement.partial_reason or "sa_components_missing"
    values = []
    for field, value, status, reason, score in (
        ("sa_level", measurement.level, "observed", measurement.level_reason, measurement.level_score),
        ("sa_partial_ratio", measurement.partial, "derived" if measurement.level == 3 else "estimated",
         measurement.partial_reason, measurement.level_score if measurement.level == 3 else measurement.partial_score),
        ("sa_stocks", total, "derived", total_reason,
         measurement.level_score if measurement.level == 3 else min(measurement.level_score,measurement.partial_score))):
        values.append(Observation(index,player,field,value=value,raw_value=value,status=status if value is not None else "missing",
                                  reason=None if value is not None else reason or "sa_component_unconfirmed",
                                  method="sa_digit_bar_v1",quality_score=score,visible=True if value is not None else None,evidence_ref=ref))
    return values, {"video_frame_index":index,"player_id":player,"field":"sa_stocks",
                    "evidence":{**measurement.evidence,"level_reason":measurement.level_reason,
                                "partial_reason":measurement.partial_reason,"total_reason":None if total is not None else total_reason,
                                "score_definition":"digit mask Dice and bar agreement, not probability"}}


def hp_observations(index, player, measurement, player_config, battle_version):
    reference = f"recognition_evidence.csv#{index}:{player}:hp_ratio"
    ratio = Observation(index, player, "hp_ratio", raw_value=measurement.ratio, value=measurement.ratio,
                        status="estimated" if measurement.ratio is not None else "missing", reason=measurement.reason,
                        method="hp_scanline_v1", quality_score=measurement.score, visible=measurement.visible,
                        evidence_ref=reference)
    verified = (player_config.get("hp_max") is not None and (player_config.get("character") or "").strip() and
                (battle_version or "").strip() and (player_config.get("hp_max_source") or "").strip())
    maximum = Observation(index, player, "hp_max", value=player_config["hp_max"] if verified else None,
                          status="derived" if verified else "missing", reason=None if verified else "maximum_hp_unverified",
                          method="user_verified_character_version_config", evidence_ref=reference)
    estimate = Observation(index, player, "hp_estimate", reason=measurement.reason or "maximum_hp_unverified",
                           method="hp_ratio_times_verified_maximum", visible=measurement.visible, evidence_ref=reference)
    if verified and measurement.ratio is not None:
        estimate = replace(estimate, value=round(measurement.ratio * maximum.value), status="estimated", reason=None,
                           quality_score=measurement.score)
    evidence = {**measurement.evidence, "reason": measurement.reason, "quality_score": measurement.score,
                "score_definition": "minimum border/color/scanline agreement; not probability",
                "maximum_hp": {"adopted": bool(verified), "character": player_config.get("character"),
                               "battle_version": battle_version, "source": player_config.get("hp_max_source")}}
    return (ratio, maximum, estimate), {"video_frame_index": index, "player_id": player, "field": "hp_ratio", "evidence": evidence}


def number_observation(index, player, field, candidate):
    """Adapter for legacy digit candidates; never concatenate around unknown digits."""
    raw = candidate.raw_text
    accepted = (candidate.status == "accepted" and raw.isascii() and raw.isdigit() and
                type(candidate.value) is int and candidate.value == int(raw))
    score = candidate.confidence if math.isfinite(candidate.confidence) else 0
    observation = Observation(index, player, field, raw_value=raw, value=candidate.value if accepted else None,
                              status="observed" if accepted else "missing", reason=None if accepted else "ambiguous_digits",
                              method="legacy_digit_template_adapter_v1", quality_score=max(0, min(1, score)), visible=candidate.visible)
    validate_observation(observation)
    return observation, {"raw_score": candidate.confidence if math.isfinite(candidate.confidence) else None,
                         "raw_text": raw, "candidate_status": candidate.status}


def display_number_observation(index, player, field, measurement):
    if field not in ("damage_display","combo_damage_display"):
        raise ValueError("Unsupported displayed-number field")
    raw = measurement.raw_text
    accepted = (measurement.value is not None and type(measurement.value) is int and
                raw.isascii() and raw.isdigit() and int(raw)==measurement.value)
    ref = f"recognition_evidence.csv#{index}:{player}:{field}"
    observation = Observation(index,player,field,raw_value=raw,value=measurement.value if accepted else None,
                              status="observed" if accepted else "missing",
                              reason=None if accepted else measurement.reason or "numeric_candidate_inconsistent",
                              method="number_row_symbols_v1",quality_score=measurement.score,
                              visible=measurement.visible,evidence_ref=ref)
    validate_observation(observation)
    return observation, {"video_frame_index":index,"player_id":player,"field":field,
                         "evidence":{**measurement.evidence,"reason":observation.reason,"quality_score":measurement.score,
                                     "meaning":"display value; not newly dealt damage on this image",
                                     "score_definition":"minimum primary/delimiter Dice match; not probability"}}
