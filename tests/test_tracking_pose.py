import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from sf6_analysis.jump_candidates import MotionTracker


def pose_case():
    folder = Path(__file__).parent / 'fixtures' / 'tracking_pose'
    if not folder.exists():
        pytest.skip("Local replay images are not distributed")
    case = json.loads((folder / 'case.json').read_text())
    before = cv2.imread(str(folder / 'before.png'))
    after = cv2.imread(str(folder / 'after.png'))
    tracker = MotionTracker(before, case['box'], allow_deformation=True)
    tracker.points = np.array(case['points'], dtype=np.float32)
    return tracker, after, np.array(case['camera'])


def test_real_grounded_pose_change_keeps_multiple_body_parts():
    tracker, after, camera = pose_case()
    assert tracker.flow(tracker.gray, tracker.gray_image(after), tracker.points) is None
    values, reason = tracker.update(after, camera_shift=camera)
    assert reason is None and values['motion_model'] == 'body_parts'
    assert values['retained_features'] >= 12
    assert -.04 < values['lift'] < .04  # A grounded pose change is not a jump.
    assert .24 < values['x'] < .27


@pytest.mark.parametrize('case', ['one_part', 'diverging_parts', 'all_lost'])
def test_pose_fallback_requires_separated_consistent_existing_parts(monkeypatch, case):
    tracker, after, camera = pose_case()
    previous = tracker.box.copy()
    # Simulate correspondences that the strict flow accepts for individual parts.
    def flow(before, gray, points):
        if points is tracker.points or len(points) < 6 or case == 'all_lost':
            return None
        upper = np.median(points[:, 0, 1]) < tracker.box[1] + tracker.box[3] / 2
        if case == 'one_part' and not upper:
            return None
        if case == 'one_part' and np.median(points[:, 0, 1]) > tracker.box[1] + tracker.box[3] / 3:
            return None
        shift = np.array([0., -40. if upper else 40.]) if case == 'diverging_parts' else np.zeros(2)
        return points + shift.astype(np.float32), shift
    monkeypatch.setattr(tracker, 'flow', flow)
    monkeypatch.setattr(tracker, 'features', lambda *args: pytest.fail('No new corners after identity loss'))
    values, reason = tracker.update(after, camera_shift=camera)
    assert values is None and reason == 'player_tracking_lost'
    assert np.array_equal(tracker.box, previous)


def test_real_pose_fallback_does_not_follow_a_replaced_character():
    tracker, after, camera = pose_case()
    rng = np.random.default_rng(42)
    x, y, w, h = tracker.box.astype(int)
    after[y:y+h, x:x+w] = rng.integers(60, 150, (h, w, 3), dtype=np.uint8)
    values, reason = tracker.update(after, camera_shift=camera)
    assert values is None and reason == 'player_tracking_lost'
