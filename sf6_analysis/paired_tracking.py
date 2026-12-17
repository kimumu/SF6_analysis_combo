"""Shared camera tracking with bounded, confirmed recovery of the same identities."""
import copy

import cv2
import numpy as np

from .io.video_source import VideoSource
from .jump_candidates import MotionTracker, prepare_tracking
from .provenance import file_hash

TRACKER_VERSION='shared_camera_recovery_v3'
RECOVERY_SECONDS=.5


def background_features(gray,boxes):
    h,w=gray.shape;mask=np.zeros_like(gray)
    mask[int(.26*h):int(.74*h),int(.1*w):int(.9*w)]=255
    for x,y,bw,bh in boxes:
        mask[max(0,int(y-.3*bh)):min(h,int(y+1.3*bh)),max(0,int(x-.3*bw)):min(w,int(x+1.3*bw))]=0
    return cv2.goodFeaturesToTrack(gray,maxCorners=160,qualityLevel=.01,minDistance=5,mask=mask)


def overlapping(values):
    a,b=values['p1'],values['p2']
    overlap=max(0,min(a['x']+a['width'],b['x']+b['width'])-max(a['x'],b['x']))
    return overlap/min(a['width'],b['width'])>.4


def trial_pair(trackers,image,camera,*,reacquiring=False):
    # A failed or unconfirmed pair must not partially advance either identity.
    trials={p:copy.copy(t) for p,t in trackers.items()}
    values={};reasons={}
    for p,t in trials.items():
        values[p],reasons[p]=t.update(image,camera_shift=camera,reacquiring=reacquiring)
    return trials,values,reasons


def track_pair(video,path,settings,*,cancelled=lambda:False,progress=lambda n:None):
    configs={p:dict(source_sha256=settings.get('source_sha256'),player_id=p,seed_image=settings.get('seed_image'),
                   duration_s=settings.get('duration_s'),box=settings['boxes'][p]) for p in ('p1','p2')}
    prepared={p:prepare_tracking(path,c,60) for p,c in configs.items()}
    source,_,seed,_,rows,end=prepared['p1']
    if source['source_sha256']!=prepared['p2'][0]['source_sha256']:
        raise ValueError('CSVが更新されました。')
    before=video.stat();digest=file_hash(video);trackers={};tracks={p:[] for p in configs};stop='range_end'
    player_stops={};stop_image=None;gaps=[];gap=None;pending=None
    previous=None;last_time=None;camera_total=np.zeros(2)
    with VideoSource(video) as stream:
        aspect_ratio=stream.metadata['width']/stream.metadata['height']
        for frame in stream.frames(0,end):
            if cancelled():stop='cancelled';break
            i=frame.video_frame_index
            if i<seed:continue
            if frame.timestamp_s is None or abs(float(frame.timestamp_s)-float(rows[i]['timestamp_s']))>.002 or frame.is_corrupt:
                raise ValueError('動画とCSVの画像時刻が一致しないか、破損画像です。')
            time=float(frame.timestamp_s);values={};reasons={p:None for p in configs}
            gray=MotionTracker.gray_image(frame.frame_bgr)
            if not trackers:
                for p in configs:
                    tracker=MotionTracker(frame.frame_bgr,configs[p]['box'],allow_deformation=True);trackers[p]=tracker
                    x,y,w,h=configs[p]['box']
                    values[p]=dict(x=x,y=y,width=w,height=h,lift=0.,camera_dx=0.,camera_dy=0.,
                        feature_count=len(tracker.points),pose_motion=0.,retained_features=len(tracker.points),added_features=0,
                        motion_model='seed')
                status='seed'
            else:
                scene=np.mean(cv2.absdiff(gray,previous))>45
                boxes=[]
                for t in trackers.values():
                    box=t.box.copy();box[:2]+=camera_total
                    if gap is not None:
                        margin=.1*t.seed_height*min(1.,(time-last_time)/RECOVERY_SECONDS)
                        box[:2]-=margin;box[2:]+=2*margin
                    boxes.append(box)
                camera=None if scene else MotionTracker.flow(previous,gray,background_features(previous,boxes))
                if camera is None:
                    if gap is not None:gap.update(search_end_image=i,search_end_time_s=time)
                    stop='scene_change' if scene else 'camera_motion_unknown';stop_image=i;break
                camera_total+=camera[1]
                if gap is not None:
                    gap.update(search_end_image=i,search_end_time_s=time)
                    if time-last_time>RECOVERY_SECONDS+1e-9:
                        stop='reacquisition_timeout';stop_image=i;break
                    # First match is provisional. Confirm both players on the next image.
                    trials,values,reasons=trial_pair(pending or trackers,frame.frame_bgr,
                        camera[1] if pending else camera_total,reacquiring=True)
                    for p,t in trials.items():
                        if values[p] is not None and np.linalg.norm(t.box[:2]-trackers[p].box[:2]-camera_total)>.25*t.seed_height:
                            values[p]=None;reasons[p]='reacquisition_unconfirmed'
                    if all(v is not None for v in values.values()):
                        if overlapping(values):
                            stop='identity_overlap';stop_image=i;break
                        if pending is None:
                            pending=trials;previous=gray;continue
                        trackers=trials
                        gap.update(outcome='recovered',resume_image=i,resume_time_s=time,
                                   end_image=i-1,end_time_s=float(rows[i-1]['timestamp_s']))
                        gap=None;pending=None
                    else:
                        pending=None;previous=gray;continue
                else:
                    trials,values,reasons=trial_pair(trackers,frame.frame_bgr,camera[1])
                    if any(v is None for v in values.values()):
                        failures=[r for r in reasons.values() if r]
                        if any(r!='player_tracking_lost' for r in failures):
                            stop=next(r for r in failures if r!='player_tracking_lost');stop_image=i
                            player_stops={p:reasons[p] or 'other_player_lost' for p in configs};break
                        gap=dict(start_image=i,start_time_s=time,last_tracked_image=i-1,
                            search_end_image=i,search_end_time_s=time,resume_image=None,resume_time_s=None,
                            reasons={p:reasons[p] or 'other_player_lost' for p in configs},outcome='pending')
                        gaps.append(gap);previous=gray;continue
                    trackers=trials
                status='tracked'
            if overlapping(values):
                stop='identity_overlap';stop_image=i;break
            for p in configs:tracks[p].append(dict(image=i,time_s=time,player_id=p,status=status,reason=None,**values[p]))
            previous=gray;last_time=time;camera_total=np.zeros(2)
            progress(sum(map(len,tracks.values())))
    if gap is not None:
        if stop=='range_end':stop='reacquisition_incomplete';stop_image=gap['search_end_image']
        gap.update(outcome=stop,end_image=gap['search_end_image'],end_time_s=gap['search_end_time_s'])
    after=video.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns) or file_hash(path)!=source['source_sha256']:
        raise ValueError('解析中に元ファイルが更新されました。')
    return [dict(source_sha256=source['source_sha256'],video_sha256=digest,settings=configs[p],tracks=tracks[p],
        stop_reason=player_stops.get(p,stop),stop_image=stop_image,
        stop_time_s=float(rows[stop_image]['timestamp_s']) if stop_image in rows else None,
        requested_end_time_s=float(rows[end]['timestamp_s']),
        processed_images=len(tracks[p]),requested_end_image=end,time_based=source['time_based'],
        tracking_gaps=gaps,recovery_max_seconds=RECOVERY_SECONDS,recovery_confirmation_images=2,
        aspect_ratio=aspect_ratio,tracking_version=TRACKER_VERSION) for p in configs]
