"""Seeded optical-flow tracking and upward-motion candidates. No trained model or LLM."""
import csv
import math
from pathlib import Path

import cv2
import numpy as np

from .display_updates import read_display_updates
from .io.video_source import VideoSource
from .provenance import file_hash

VERSION = 'seeded_jump_motion_v1'
TRACK_COLUMNS = ['image', 'time_s', 'player_id', 'x', 'y', 'width', 'height', 'lift',
                 'camera_dx', 'camera_dy', 'feature_count', 'status', 'reason', 'pose_motion',
                 'retained_features', 'added_features', 'motion_model']
CANDIDATE_COLUMNS = ['candidate_id', 'jumper_id', 'suggested_actor_id', 'start_image', 'end_image',
                     'start_time_s', 'end_time_s', 'peak_lift', 'right_truncated', 'end_reason', 'definition_version']


class MotionTracker:
    def __init__(self, image, box, camera_boxes=None, *, allow_deformation=False):
        self.gray = self.gray_image(image)
        self.allow_deformation = allow_deformation
        self.camera_boxes = camera_boxes or []
        h, w = self.gray.shape
        self.box = np.array(box, dtype=float)*[w,h,w,h]
        self.seed_height = self.box[3]
        self.lift = 0.
        self.points = self.features(self.gray, True)
        if self.points is None or len(self.points) < 6:
            raise ValueError('指定範囲で追跡用の特徴を取れません。キャラクターを囲み直してください。')
        self.refresh_threshold=max(12,min(40,int(len(self.points)*.7)))

    @staticmethod
    def gray_image(image):
        h,w = image.shape[:2]
        return cv2.cvtColor(cv2.resize(image, (640, round(h*640/w))), cv2.COLOR_BGR2GRAY)

    def features(self, gray, foreground):
        h,w = gray.shape; x,y,bw,bh = self.box
        mask = np.zeros_like(gray)
        if foreground:
            left,top,right,bottom = int(x+.15*bw),int(y+.1*bh),int(x+.85*bw),int(y+.85*bh)
            mask[max(0,top):min(h,bottom),max(0,left):min(w,right)] = 255
        else:
            mask[int(.26*h):int(.74*h),int(.1*w):int(.9*w)] = 255
            mask[max(0,int(y-.3*bh)):min(h,int(y+1.3*bh)),max(0,int(x-.3*bw)):min(w,int(x+1.3*bw))] = 0
            # In paired recognition the other character must not become the camera anchor.
            # Exclude its initial horizontal corridor throughout a jump's vertical travel.
            for bx,by,bwidth,bheight in self.camera_boxes:
                mask[:,max(0,int((bx-.3*bwidth)*w)):min(w,int((bx+1.3*bwidth)*w))] = 0
        return cv2.goodFeaturesToTrack(gray, maxCorners=120, qualityLevel=.02, minDistance=5, mask=mask)

    @staticmethod
    def flow(before, after, points):
        if points is None or len(points) < 6:
            return None
        # Pose changes can corrupt the coarsest pyramid while small local motion remains
        # trackable. Keep the same forward/backward and majority-consistency requirements.
        for level in (3,1,0):
            nxt, ok, _ = cv2.calcOpticalFlowPyrLK(before,after,points,None,winSize=(21,21),maxLevel=level)
            if nxt is None:
                continue
            back, reverse_ok, _ = cv2.calcOpticalFlowPyrLK(after,before,nxt,None,winSize=(21,21),maxLevel=level)
            if back is None:
                continue
            good=(ok.ravel()==1)&(reverse_ok.ravel()==1)&(np.linalg.norm(back-points,axis=2).ravel()<1.5)
            p,q = points[good],nxt[good]
            if len(p)<6:
                continue
            motions=(q-p).reshape(-1,2); median=np.median(motions,axis=0)
            stable=np.linalg.norm(motions-median,axis=1)<3
            if stable.sum()>=6 and stable.sum()>=.5*len(points):
                return q[stable], np.median(motions[stable],axis=0)
        return None

    def player_flow(self, gray):
        rigid = self.flow(self.gray, gray, self.points)
        if rigid is not None or not self.allow_deformation:
            return rigid, 'rigid'
        # A pose change need not translate all body parts together. Keep the
        # forward/backward and majority checks within each existing point group.
        # This is adjacent-frame continuity, not detection or reacquisition.
        _, y, _, height = self.box
        parts = []
        for band in range(3):
            mask = ((self.points[:, 0, 1] >= y + band * height / 3) &
                    (self.points[:, 0, 1] < y + (band + 1) * height / 3))
            original = self.points[mask]
            part = self.flow(self.gray, gray, original)
            if part is not None:
                parts.append((part, float(np.median(original[:, 0, 1]))))
        if len(parts) < 2 or np.ptp([center for _, center in parts]) < .3 * height:
            return None, 'body_parts'
        shifts = np.array([part[1] for part, _ in parts])
        shift = np.median(shifts, axis=0)
        if np.max(np.linalg.norm(shifts - shift, axis=1)) > .08 * height:
            return None, 'body_parts'
        retained = np.concatenate([part[0] for part, _ in parts])
        if len(retained) < max(12, .3 * len(self.points)):
            return None, 'body_parts'
        return (retained, shift), 'body_parts'

    def recovery_support(self, points):
        """Require distributed existing evidence, not a surviving hand/head patch."""
        if points is None or len(points) < max(12, .5 * len(self.points)):
            return False
        width, height = self.box[2:]
        for cloud in (self.points, points):
            # Quantiles prevent a single distant outlier from supplying coverage.
            spread = np.quantile(cloud[:, 0, :], .9, axis=0) - np.quantile(cloud[:, 0, :], .1, axis=0)
            if spread[0] < .2 * width or spread[1] < .3 * height:
                return False
        return True

    def recovery_appearance(self, gray, points):
        """Check local appearance against established points across an unseen gap."""
        for level in (3,1,0):
            back,ok,_=cv2.calcOpticalFlowPyrLK(gray,self.gray,points,None,winSize=(21,21),maxLevel=level)
            if back is None:continue
            accepted=[]
            for q,p,valid in zip(points[:,0,:],back[:,0,:],ok.ravel()):
                if not valid or np.min(np.linalg.norm(self.points[:,0,:]-p,axis=1))>=1.5:continue
                before=cv2.getRectSubPix(self.gray,(15,15),tuple(map(float,p)))
                after=cv2.getRectSubPix(gray,(15,15),tuple(map(float,q)))
                if min(float(before.std()),float(after.std()))<5:continue
                score=float(cv2.matchTemplate(after,before,cv2.TM_CCOEFF_NORMED)[0,0])
                if score>=.65:accepted.append(q)
            if len(accepted)>=.7*len(points) and self.recovery_support(
                    np.asarray(accepted,dtype=np.float32).reshape(-1,1,2)):return True
        return False

    def update(self, image, camera_shift=None, *, reacquiring=False):
        gray=self.gray_image(image)
        old_box=self.box.copy()
        if np.mean(cv2.absdiff(gray,self.gray))>45:
            return None,'scene_change'
        if camera_shift is None:
            camera=self.flow(self.gray,gray,self.features(self.gray,False))
            if camera is None:
                return None,'camera_motion_unknown'
            camera_shift=camera[1]
        player,motion_model=self.player_flow(gray)
        if player is None:
            return None,'player_tracking_lost'
        points, shift=player; bg=camera_shift
        if np.linalg.norm(shift-bg)>self.seed_height*.35:
            return None,'abrupt_motion'
        if reacquiring and (not self.recovery_support(points) or
                            np.linalg.norm(shift-bg)>self.seed_height*.25 or
                            not self.recovery_appearance(gray,points)):
            return None,'reacquisition_unconfirmed'
        retained=len(points);added=0
        if retained<self.refresh_threshold and not reacquiring:
            # Validate new corners through the SAME frame pair before admitting them.
            # No refresh is attempted when the established identity's flow has failed.
            fresh=self.flow(self.gray,gray,self.features(self.gray,True))
            if fresh is not None and np.linalg.norm(fresh[1]-shift)<=1.5:
                for point in fresh[0]:
                    if len(points)>=120:break
                    if np.min(np.linalg.norm(points.reshape(-1,2)-point.reshape(2),axis=1))>=5:
                        points=np.concatenate((points,point.reshape(1,1,2)));added+=1
        new_box=self.box.copy();new_box[:2]+=shift
        h,w=gray.shape; x,y,bw,bh=new_box
        if x<0 or y<0 or x+bw>w or y+bh>h:
            return None,'out_of_view'
        self.box=new_box
        self.lift-=float(shift[1]-bg[1])
        def patch(source, box):
            x,y,bw,bh=box
            crop=cv2.getRectSubPix(source,(max(2,int(bw*.7)),max(2,int(bh*.75))),
                                  (float(x+bw*.5),float(y+bh*.475)))
            return cv2.resize(crop,(48,64))
        pose_motion=0. if reacquiring else float(np.mean(cv2.absdiff(patch(self.gray,old_box),patch(gray,self.box))>25))
        self.gray,self.points=gray,points
        return dict(x=float(x/w),y=float(y/h),width=float(bw/w),height=float(bh/h),
                    lift=self.lift/self.seed_height,camera_dx=float(bg[0]/w),camera_dy=float(bg[1]/h),
                    feature_count=len(points),pose_motion=pose_motion,retained_features=retained,added_features=added,
                    motion_model='reacquired' if reacquiring else motion_model),None


def group_candidates(tracks, player):
    candidates=[]; active=None; pending=[]; grounded=[]
    previous=None;ground_ready=True;ground_count=0
    def finish(reason, truncated, last=None):
        nonlocal active
        if active is not None:
            edge=last or active['last']
            if edge['time_s']-active['first']['time_s']>=.08:
                candidates.append(dict(candidate_id=f'jump_candidate_{len(candidates)+1:05d}',jumper_id=player,
                    suggested_actor_id='p2' if player=='p1' else 'p1',start_image=active['first']['image'],end_image=edge['image'],
                    start_time_s=active['first']['time_s'],end_time_s=edge['time_s'],peak_lift=active['peak'],
                    right_truncated=truncated,end_reason=reason,definition_version=VERSION))
            active=None
    for row in tracks:
        if previous is not None and row['image'] != previous + 1:
            finish('tracking_gap',True);pending=[];grounded=[];ground_ready=False;ground_count=0
        previous=row['image']
        if row['status'] not in ('tracked','seed'):
            finish(row['reason'],True);pending=[];grounded=[];ground_ready=False;ground_count=0;continue
        if not ground_ready:
            ground_count=ground_count+1 if abs(row['lift'])<=.08 else 0
            if ground_count>=3:ground_ready=True
            continue
        if active is None:
            pending=pending+[row] if row['lift']>=.18 else []
            if len(pending)>=3:
                active=dict(first=pending[0],last=row,peak=max(r['lift'] for r in pending));pending=[]
        else:
            active['last']=row;active['peak']=max(active['peak'],row['lift'])
            grounded=grounded+[row] if row['lift']<=.08 else []
            if len(grounded)>=3:
                finish('returned_to_baseline',False,grounded[0]);grounded=[]
    finish('range_end',True)
    return candidates


def prepare_tracking(csv_path, settings, max_duration_s=10):
    source=read_display_updates(csv_path)
    if not isinstance(settings,dict) or settings.get('source_sha256')!=source['source_sha256']:
        raise ValueError('表示中のCSVが変わりました。再読み込みしてください。')
    player=settings.get('player_id');seed=settings.get('seed_image');duration=settings.get('duration_s');box=settings.get('box')
    if player not in ('p1','p2') or type(seed) is not int or seed<0:
        raise ValueError('追跡するPと開始画像を指定してください。')
    if type(duration) not in (int,float) or not math.isfinite(duration) or not .5<=duration<=max_duration_s:
        raise ValueError(f'追跡時間は0.5〜{max_duration_s}秒で指定してください。')
    if not isinstance(box,list) or len(box)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in box):
        raise ValueError('地上のキャラクターを四角で囲んでください。')
    x,y,w,h=box
    if not (0<=x<1 and 0<=y<1 and .03<=w<=.6 and .05<=h<=.9 and x+w<=1 and y+h<=1):
        raise ValueError('指定範囲の大きさまたは位置が不正です。')
    with csv_path.open(encoding='utf-8-sig',newline='') as handle:
        rows={int(r['video_frame_index']):r for r in csv.DictReader(handle)}
    def usable(row):
        return row and row['timestamp_s'] and float(row['timestamp_s'])>=0 and row['frame_quality']!='invalid' and row['phase'] not in ('intro','menu','round_end')
    first=rows.get(seed)
    if not usable(first):
        raise ValueError('有効な地上画像から開始してください。')
    stamp=float(first['timestamp_s']); end=seed
    while end+1 in rows and usable(rows[end+1]) and rows[end+1]['round_id']==first['round_id']:
        dt=float(rows[end+1]['timestamp_s'])-float(rows[end]['timestamp_s'])
        if not 0<dt<=.100000001 or float(rows[end+1]['timestamp_s'])-stamp>duration:
            break
        end+=1
    if end-seed<3:
        raise ValueError('指定位置の後に連続した映像が不足しています。')
    return source,player,seed,box,rows,end


def analyze_jumps(video, csv_path, settings, *, cancelled=lambda:False, progress=lambda n:None, max_duration_s=10, camera_boxes=None):
    source,player,seed,box,rows,end=prepare_tracking(csv_path,settings,max_duration_s)
    x,y,w,h=box
    before=video.stat();video_hash=file_hash(video)
    tracks=[];tracker=None;stop_reason='range_end';previous=None
    with VideoSource(video) as stream:
        aspect_ratio=stream.metadata['width']/stream.metadata['height']
        for frame in stream.frames(0,end):
            if cancelled():
                stop_reason='cancelled';break
            if frame.video_frame_index<seed:
                continue
            index=frame.video_frame_index
            if frame.timestamp_s is None or abs(float(frame.timestamp_s)-float(rows[index]['timestamp_s']))>.002 or frame.is_corrupt:
                raise ValueError('動画とCSVの画像時刻が一致しないか、破損画像です。')
            time=float(frame.timestamp_s)
            if previous is not None and not 0<time-previous<=.100000001:
                stop_reason='time_boundary';break
            previous=time
            if tracker is None:
                tracker=MotionTracker(frame.frame_bgr,box,camera_boxes=camera_boxes)
                values=dict(x=x,y=y,width=w,height=h,lift=0.,camera_dx=0.,camera_dy=0.,feature_count=len(tracker.points),pose_motion=0.,retained_features=len(tracker.points),added_features=0,motion_model='seed')
                status,reason='seed',None
            else:
                values,reason=tracker.update(frame.frame_bgr);status='tracked' if values else 'lost'
            tracks.append(dict(image=index,time_s=time,player_id=player,status=status,reason=reason,
                               **(values or {k:None for k in ('x','y','width','height','lift','camera_dx','camera_dy','feature_count','pose_motion','retained_features','added_features','motion_model')})))
            progress(len(tracks))
            if status=='lost':
                stop_reason=reason;break
    if (before.st_size,before.st_mtime_ns)!=(video.stat().st_size,video.stat().st_mtime_ns) or file_hash(csv_path)!=source['source_sha256']:
        raise ValueError('解析中に元ファイルが更新されました。')
    return dict(definition_version=VERSION,source_sha256=source['source_sha256'],video_sha256=video_hash,
                settings=settings,tracks=tracks,candidates=group_candidates(tracks,player),stop_reason=stop_reason,
                processed_images=len(tracks),requested_end_image=end,time_based=source['time_based'],
                scope='seeded_short_interval',automatic_outcome=False,aspect_ratio=aspect_ratio,
                limitations=['upward_motion_not_confirmed_jump','seed_must_be_grounded','no_reidentification_after_loss',
                             'camera_motion_estimated','no_move_or_contact_detection'])
