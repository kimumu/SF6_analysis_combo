"""Confirm states without filling missing images or inventing exact transition frames."""
from dataclasses import replace


class DriveStateTracker:
    confirmation_images = 3

    def __init__(self):
        self.players = {}

    def update(self, frame, player, measurement):
        old = self.players.get(player)
        boundary = (old is None or old["segment"] != frame.segment_id or old["round"] != frame.round_id or
                    old["last_index"] + 1 != frame.video_frame_index or frame.timing_flags or frame.scene_flags or
                    frame.is_corrupt or frame.phase in ("intro", "menu", "round_end") or
                    frame.delta_pts_s is None or frame.delta_pts_s <= 0 or frame.delta_pts_s > .1)
        if boundary:
            old = {"segment": frame.segment_id, "round": frame.round_id, "candidate": None, "count": 0,
                   "stable": None, "last_stable_index": None, "gap": False}
        old["last_index"] = frame.video_frame_index
        self.players[player] = old
        state = measurement.state
        if state is None:
            old.update(candidate=None, count=0, gap=True)
            return replace(measurement, evidence={**measurement.evidence, "state_confirmation": {
                "candidate": None, "consecutive_images": 0, "required_images": self.confirmation_images,
                "last_previous_state_index": old["last_stable_index"], "missing_between_states": True,
                "boundary_reset": bool(boundary)}}), None
        if state != old["candidate"]:
            old.update(candidate=state, count=0, first_index=frame.video_frame_index, first_time=frame.timestamp_s)
        old["count"] += 1
        evidence = {**measurement.evidence, "state_confirmation": {
            "candidate": state, "consecutive_images": old["count"], "required_images": self.confirmation_images,
            "first_candidate_index": old["first_index"], "last_previous_state_index": old["last_stable_index"],
            "missing_between_states": old["gap"], "boundary_reset": bool(boundary)}}
        if old["count"] < self.confirmation_images:
            return replace(measurement, stocks=None, state=None, recovery=None, reason="drive_state_pending",
                           evidence={**evidence, "candidate_stocks": measurement.stocks,
                                     "candidate_recovery": measurement.recovery}), None
        event = None
        if old["stable"] is not None and old["stable"] != state:
            event = {"event_id": f"drive_{player}_{frame.video_frame_index}",
                     "event_type": "burnout_start" if state == "burnout" else "burnout_end",
                     "segment_id": frame.segment_id, "round_id": frame.round_id, "actor_id": player,
                     "start_video_frame_index": old["first_index"], "end_video_frame_index": frame.video_frame_index,
                     "start_time_s": old["first_time"], "end_time_s": frame.timestamp_s,
                     "boundary_status": "unresolved", "outcome": "observed_state_change",
                     "quality_score": measurement.score,
                     "evidence_ref": f"recognition_evidence.csv#{frame.video_frame_index}:{player}:drive_stocks",
                     "definition_version": "drive_transition_v1"}
        old.update(stable=state, last_stable_index=frame.video_frame_index, gap=False)
        return replace(measurement, evidence=evidence), event
