"""Rule-based, explicitly provisional anti-air recognition from paired motion and HUD evidence."""
import csv
import math

from .contact_candidates import read_contact_candidates
from .jump_candidates import group_candidates
from .paired_tracking import track_pair, TRACKER_VERSION
from .provenance import file_hash

VERSION = 'paired_motion_antiair_v2'
COLUMNS = ['candidate_id', 'actor_id', 'jumper_id', 'start_image', 'end_image', 'start_time_s',
           'end_time_s', 'attempt_image', 'attempt_time_s', 'response', 'outcome', 'reason',
           'right_truncated', 'peak_lift', 'min_gap_heights', 'pose_motion_peak',
           'actor_hp_coverage', 'target_hp_coverage', 'evidence_ids', 'definition_version',
           'jump_start_image', 'jump_start_time_s']
METRIC_COLUMNS = ['actor_id', 'candidate_count', 'classified_count', 'success_count', 'trade_count',
                  'beaten_count', 'unknown_count', 'excluded_count', 'classified_fraction',
                  'provisional_success_fraction', 'classified_ids', 'unknown_ids', 'excluded_ids']


def usable(row):
    return row and row['status'] in ('seed', 'tracked')


def gap_heights(actor, target, aspect_ratio):
    gap=max(0., abs(actor['x']+actor['width']/2-target['x']-target['width']/2)
            -(actor['width']+target['width'])/2)
    return gap*aspect_ratio/actor['height']


def infer_candidates(tracks, evidence, hp_valid, aspect_ratio):
    """No evidence of response is unknown, never a confirmed failure/no-response."""
    by_player={p:{t['image']:t for t in tracks if t['player_id']==p} for p in ('p1','p2')}
    result=[]
    for jumper in ('p1','p2'):
        actor='p2' if jumper=='p1' else 'p1'
        jump_tracks=[t if usable(by_player[actor].get(t['image'])) else
                     {**t,'status':'lost','reason':'paired_tracking_gap'} for t in by_player[jumper].values()]
        for jump in group_candidates(jump_tracks,jumper):
            a,b=jump['start_image'],jump['end_image']
            pairs=[(by_player[actor].get(i),by_player[jumper].get(i)) for i in range(a,b+1)]
            complete=all(usable(x) and usable(y) for x,y in pairs)
            good=[(x,y) for x,y in pairs if usable(x) and usable(y)]
            gaps=[gap_heights(x,y,aspect_ratio) for x,y in good]
            ground=[(x,y) for x,y in good if abs(x['lift'])<=.10 and gap_heights(x,y,aspect_ratio)<=1.5]
            # Look slightly before the jump threshold; a grounded anti-air may itself rise.
            # Groundedness is required before action onset, not throughout the attack.
            activity=None
            for i,x in by_player[actor].items():
                y=by_player[jumper].get(i);nxt=by_player[actor].get(i+1)
                before=[by_player[actor].get(i-k) for k in (1,2)]
                if not (usable(x) and usable(y) and usable(nxt) and
                        jump['start_time_s']-.2<=x['time_s']<=jump['end_time_s'] and
                        nxt['time_s']<=jump['end_time_s']):continue
                # Do not connect a pre-gap action to a post-recovery jump.
                if any(not usable(by_player[p].get(j)) for p in ('p1','p2')
                       for j in range(i-2,max(a,i+1)+1)):continue
                if (x.get('pose_motion',0)>=.12 and nxt.get('pose_motion',0)>=.12 and
                        all(usable(t) and abs(t['lift'])<=.10 for t in before) and gap_heights(x,y,aspect_ratio)<=1.5):
                    activity=x;break
            coverage=lambda p,lo,hi:sum(hp_valid.get(p,{}).get(i,False) for i in range(lo,hi+1))/(hi-lo+1)
            peak=max((x.get('pose_motion',0) or 0 for x,y in good),default=0.)
            outcome='unknown';reason='no_grounded_action_evidence';response='unknown';refs=[]
            actor_coverage=coverage(actor,a,b);target_coverage=coverage(jumper,a,b)
            if not complete or jump['right_truncated']:
                reason='tracking_or_interval_incomplete'
            elif not ground and activity is None:
                if gaps and min(gaps)>1.5:outcome='excluded_candidate';reason='distant_jump'
                elif good and all(x['lift']>=.18 for x,y in good):outcome='excluded_candidate';reason='air_to_air'
                else:reason='ground_state_unknown'
            elif activity:
                response='action_candidate'
                end_time=min(jump['end_time_s'],activity['time_s']+.5)
                window=[e for e in evidence if max(activity['time_s'],jump['start_time_s'])<=e['time_s']<=end_time
                        and usable(by_player[jumper].get(e['image'])) and by_player[jumper][e['image']]['lift']>=.18]
                target_hp=[e for e in window if e['player_id']==jumper and e['field']=='hp_ratio']
                actor_hp=[e for e in window if e['player_id']==actor and e['field']=='hp_ratio']
                damage=[e for e in window if e['player_id']==actor and e['field'] in ('damage_display','combo_damage_display')]
                refs=[e['evidence_id'] for e in window]
                last=max(x['image'] for x,y in good if x['time_s']<=end_time)
                actor_coverage=coverage(actor,activity['image'],last)
                target_coverage=coverage(jumper,activity['image'],last)
                if target_hp and actor_hp and any(abs(x['time_s']-y['time_s'])<=.12 for x in target_hp for y in actor_hp):
                    outcome='trade_candidate';reason='grounded_motion_and_nearby_both_hp_losses'
                elif target_hp and damage and not actor_hp and actor_coverage>=.9:
                    outcome='success_candidate';reason='grounded_motion_target_hp_and_damage_display'
                elif actor_hp and not target_hp and target_coverage>=.9:
                    outcome='beaten_candidate';reason='grounded_motion_actor_hp_loss'
                else:reason='insufficient_or_ambiguous_contact_evidence'
            result.append(dict(candidate_id=f'auto_aa_{len(result)+1:05d}',actor_id=actor,jumper_id=jumper,
                start_image=min(a,activity['image']) if activity else a,end_image=b,
                start_time_s=min(jump['start_time_s'],activity['time_s']) if activity else jump['start_time_s'],
                end_time_s=jump['end_time_s'],jump_start_image=a,jump_start_time_s=jump['start_time_s'],
                attempt_image=activity['image'] if activity else None,attempt_time_s=activity['time_s'] if activity else None,
                response=response,outcome=outcome,reason=reason,right_truncated=jump['right_truncated'] or not complete,
                peak_lift=jump['peak_lift'],min_gap_heights=min(gaps) if gaps else None,pose_motion_peak=peak,
                actor_hp_coverage=actor_coverage,target_hp_coverage=target_coverage,evidence_ids=refs,definition_version=VERSION))
    return sorted(result,key=lambda c:(c['start_image'],c['actor_id']))


def summarize(candidates):
    metrics=[]
    for actor in ('p1','p2'):
        items=[c for c in candidates if c['actor_id']==actor]
        known=[c for c in items if c['outcome'] in ('success_candidate','trade_candidate','beaten_candidate')]
        unknown=[c for c in items if c['outcome']=='unknown'];excluded=[c for c in items if c['outcome']=='excluded_candidate']
        counts={kind:sum(c['outcome']==kind+'_candidate' for c in known) for kind in ('success','trade','beaten')}
        metrics.append(dict(actor_id=actor,candidate_count=len(items),classified_count=len(known),
            success_count=counts['success'],trade_count=counts['trade'],beaten_count=counts['beaten'],
            unknown_count=len(unknown),excluded_count=len(excluded),classified_fraction=len(known)/len(items) if items else None,
            provisional_success_fraction=counts['success']/len(known) if known else None,
            classified_ids=[c['candidate_id'] for c in known],unknown_ids=[c['candidate_id'] for c in unknown],
            excluded_ids=[c['candidate_id'] for c in excluded]))
    return metrics


def analyze_auto_antiair(video,path,settings,*,cancelled=lambda:False,progress=lambda n:None):
    if not isinstance(settings,dict) or settings.get('both_grounded') is not True:
        raise ValueError('開始画像で両者が地上にいることを確認してください。')
    duration=settings.get('duration_s')
    if type(duration) not in (int,float) or not math.isfinite(duration) or not .5<=duration<=60:
        raise ValueError('自動対空解析は0.5〜60秒で指定してください。')
    boxes=settings.get('boxes')
    if not isinstance(boxes,dict) or set(boxes)!= {'p1','p2'}:
        raise ValueError('P1とP2をそれぞれ囲んでください。')
    for box in boxes.values():
        if not isinstance(box,list) or len(box)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in box):
            raise ValueError('P1とP2の囲み位置が不正です。')
    x,y,w,h=boxes['p1'];xx,yy,ww,hh=boxes['p2']
    intersection=max(0,min(x+w,xx+ww)-max(x,xx))*max(0,min(y+h,yy+hh)-max(y,yy))
    if min(w*h,ww*hh)<=0 or intersection/min(w*h,ww*hh)>.3:
        raise ValueError('両者の指定範囲が重なりすぎています。離れている画像から開始してください。')
    video_before=video.stat()
    reports=track_pair(video,path,settings,cancelled=cancelled,progress=progress)
    count=sum(r['processed_images'] for r in reports)
    digest=reports[0]['source_sha256']
    if any(r['source_sha256']!=digest or r['video_sha256']!=reports[0]['video_sha256'] for r in reports) or file_hash(path)!=digest:
        raise ValueError('解析中に元ファイルが変わりました。')
    tracks=sorted([t for r in reports for t in r['tracks']],key=lambda t:(t['image'],t['player_id']))
    evidence=[];candidates=[];contact_report=None;shared_end=None
    if len(reports)==2:
        valid_sets=[{t['image'] for t in r['tracks'] if usable(t)} for r in reports]
        shared=valid_sets[0]&valid_sets[1]
        if shared:
            shared_end=max(shared)
            # Require both identities to remain separate. Fixed P IDs never swap on crossing.
            paired={p:{t['image']:t for t in tracks if t['player_id']==p} for p in ('p1','p2')}
            for i in sorted(shared):
                left,right=paired['p1'][i],paired['p2'][i]
                overlap=max(0,min(left['x']+left['width'],right['x']+right['width'])-max(left['x'],right['x']))
                if overlap/min(left['width'],right['width'])>.4:
                    shared_end=i-1;break
            if shared_end>=settings['seed_image']:
                tracks=[t for t in tracks if t['image']<=shared_end]
                contact_report=read_contact_candidates(path,'p1',settings['seed_image'],shared_end,digest)
                evidence=contact_report['evidence']
                hp_valid={p:{} for p in ('p1','p2')}
                with path.open(encoding='utf-8-sig',newline='') as f:
                    for row in csv.DictReader(f):
                        for p in hp_valid:
                            raw=row[p+'_hp_ratio']
                            try:value=float(raw)
                            except ValueError:value=float('nan')
                            hp_valid[p][int(row['video_frame_index'])]=row[p+'_hp_status'] in ('observed','estimated','derived') and 0<=value<=1
                candidates=infer_candidates(tracks,evidence,hp_valid,reports[0]['aspect_ratio'])
    stop='cancelled' if cancelled() else 'range_end'
    if stop!='cancelled' and shared_end is not None and shared_end<min(r['requested_end_image'] for r in reports):stop='paired_tracking_lost_or_overlap'
    if stop!='cancelled' and shared_end is None:stop='no_paired_tracking'
    video_after=video.stat()
    if file_hash(path)!=digest or (video_before.st_size,video_before.st_mtime_ns)!=(video_after.st_size,video_after.st_mtime_ns):
        raise ValueError('解析中に元ファイルが変わりました。')
    requested_end=min(r['requested_end_image'] for r in reports)
    eligible_count=requested_end-settings['seed_image']+1
    tracked_images={t['image'] for t in tracks if usable(t) and t['player_id']=='p1'} & {
        t['image'] for t in tracks if usable(t) and t['player_id']=='p2'}
    coverage=dict(start_image=settings['seed_image'],end_image=requested_end,
        eligible_images=eligible_count,tracked_images=len(tracked_images),
        untracked_images=eligible_count-len(tracked_images),
        tracked_fraction=len(tracked_images)/eligible_count,
        start_time_s=tracks[0]['time_s'] if tracks else None,
        end_time_s=reports[0].get('requested_end_time_s'))
    return dict(definition_version=VERSION,source_sha256=digest,video_sha256=reports[0]['video_sha256'],
        settings=settings,tracking_version=TRACKER_VERSION,tracks=tracks,candidates=candidates,metrics=summarize(candidates),evidence=evidence,
        tracking_gaps=reports[0].get('tracking_gaps',[]),
        recovery=dict(max_seconds=reports[0].get('recovery_max_seconds'),
                      confirmation_images=reports[0].get('recovery_confirmation_images')),
        contact_report_id=contact_report['report_id'] if contact_report else None,
        processed_images=count,shared_end_image=shared_end,stop_reason=stop,
        player_stop_reasons=[r['stop_reason'] for r in reports],time_based=reports[0]['time_based'],
        tracking_coverage=coverage,
        player_intervals=[dict(player_id=r['settings']['player_id'],processed_images=r['processed_images'],
            requested_end_image=r['requested_end_image'],last_image=r['tracks'][-1]['image'] if r['tracks'] else None,
            first_image=r['tracks'][0]['image'] if r['tracks'] else None,
            first_time_s=r['tracks'][0]['time_s'] if r['tracks'] else None,
            last_time_s=r['tracks'][-1]['time_s'] if r['tracks'] else None,
            stop_reason=r['stop_reason'],stop_image=r.get('stop_image'),stop_time_s=r.get('stop_time_s'),
            body_parts_images=sum(t.get('motion_model')=='body_parts' for t in r['tracks']),
            reacquired_images=sum(t.get('motion_model')=='reacquired' for t in r['tracks'])) for r in reports],
        scope='seeded_paired_interval',automatic_outcome=True,review_status='unreviewed',
        thresholds=dict(ground_lift=.10,jump_lift=.18,near_gap_heights=1.5,pose_motion=.12,
                        pose_confirmation_images=2,action_lead_s=.2,contact_window_s=.5,trade_window_s=.12,hp_coverage=.9),
        limitations=['pose_motion_is_not_confirmed_attack','hp_loss_may_be_chip','upward_motion_may_be_knockback',
                     'no_move_name_or_guard_recognition','no_confirmed_no_response_or_whiff',
                     'recovery_limited_to_confirmed_short_gaps','no_reidentification_after_crossing',
                     'provisional_fraction_is_not_whole_match_success_rate'])
