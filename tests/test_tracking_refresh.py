import numpy as np

from sf6_analysis.jump_candidates import MotionTracker


def test_refresh_keeps_identity_on_gradually_changing_texture():
    rng=np.random.default_rng(8)
    background=rng.integers(60,150,(360,640,3),dtype=np.uint8)
    patch=rng.integers(0,255,(150,80,3),dtype=np.uint8)
    def frame():
        image=background.copy();image[160:310,200:280]=patch;return image
    tracker=MotionTracker(frame(),[200/640,160/360,80/640,150/360]);added=0
    # Model an already depleted track, retaining real corners on the same object.
    # Mild texture changes alone need not discard corners in every OpenCV build.
    tracker.points=tracker.points[:8]
    for i in range(1,81):
        if i%3==0:
            x=((i//3)%10)*8;patch[:,x:x+8]=rng.integers(0,255,(150,8,3),dtype=np.uint8)
        value,reason=tracker.update(frame(),camera_shift=np.zeros(2))
        assert reason is None
        added+=value['added_features']
        assert abs(value['x']-200/640)<.005 and abs(value['lift'])<.02
    assert added>0


def test_established_tracking_loss_never_triggers_refresh(monkeypatch):
    rng=np.random.default_rng(2);image=rng.integers(0,255,(360,640,3),dtype=np.uint8)
    tracker=MotionTracker(image,[.3,.3,.2,.5]);previous=tracker.box.copy()
    calls=[]
    def fail(*args):calls.append(1);return None
    monkeypatch.setattr(tracker,'flow',fail)
    value,reason=tracker.update(image,camera_shift=np.zeros(2))
    assert value is None and reason=='player_tracking_lost' and len(calls)==1
    assert np.array_equal(previous,tracker.box)


def test_new_corners_with_different_motion_are_not_admitted(monkeypatch):
    rng=np.random.default_rng(3);image=rng.integers(0,255,(360,640,3),dtype=np.uint8)
    tracker=MotionTracker(image,[.3,.3,.2,.5]);tracker.refresh_threshold=40
    points=tracker.points[:8].copy();results=iter([(points,np.zeros(2)),(tracker.points,np.array([4.,0.]))])
    monkeypatch.setattr(tracker,'flow',lambda *args:next(results))
    value,reason=tracker.update(image,camera_shift=np.zeros(2))
    assert reason is None and value['retained_features']==8 and value['added_features']==0
