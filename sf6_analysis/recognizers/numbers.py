"""Read a complete HUD row before separating its primary value from parentheses."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re

import cv2
import numpy as np

from ..profiles import integer
from .hp import color_mask

SYMBOLS = set("0123456789()%")
FIELDS = {"damage": "damage_display", "combo_damage": "combo_damage_display"}


def split_symbols(mask):
    """Projection runs retain every foreground fragment; never discard an unknown digit."""
    changes = np.diff(np.r_[False, mask.any(axis=0), False].astype(int))
    result = []
    for left, right in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)):
        ys = np.flatnonzero(mask[:, left:right].any(axis=1))
        top, bottom = int(ys[0]), int(ys[-1])+1
        result.append(([int(left), top, int(right), bottom], mask[top:bottom, left:right]))
    return result


def normalized_symbol(mask):
    return cv2.resize(mask.astype(np.uint8), (24,36), interpolation=cv2.INTER_NEAREST).astype(bool)


@dataclass(frozen=True)
class NumberMeasurement:
    value: int | None
    raw_text: str
    score: float
    visible: bool | None
    reason: str | None
    evidence: dict


class NumbersRecognizer:
    def __init__(self, profile):
        self.profile = profile
        self.models = {}
        self.templates = {}
        self.assets = {}
        if profile.data.get("allow_uniform_scaling", False):
            raise ValueError("Numbers require an unscaled calibrated profile")
        shared = profile.data.get("numbers_model")
        if not isinstance(shared, dict) or shared.get("version") != "row_symbols_v1":
            raise ValueError("Numbers require numbers_model version=row_symbols_v1")
        paths = shared.get("symbol_templates")
        if not isinstance(paths, dict) or set(paths) != SYMBOLS:
            raise ValueError("Numbers need all digits, parentheses and percent templates")
        for symbol, names in paths.items():
            if not isinstance(names, list) or not names:
                raise ValueError("Symbol templates must be nonempty lists")
            self.templates[symbol] = []
            for name in names:
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("Invalid symbol template path")
                path = (profile.path.parent / name).resolve()
                raw = path.read_bytes()
                image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                if (image is None or image.ndim != 2 or min(image.shape) < 2 or max(image.shape) > 128 or
                    not np.isin(image,[0,255]).all() or not .05 < (image>0).mean() < .95):
                    raise ValueError("Number template must be a nonconstant binary glyph")
                mask = image>0
                if not (mask[0].any() and mask[-1].any() and mask[:,0].any() and mask[:,-1].any()):
                    raise ValueError("Number template must be tightly cropped")
                self.templates[symbol].append((normalized_symbol(mask), image.shape[1]/image.shape[0]))
                self.assets[str(path)] = {"path":str(path),"sha256":sha256(raw).hexdigest()}
        mapping_path = shared.get("mapping_evidence")
        if not isinstance(mapping_path,str) or not mapping_path:
            raise ValueError("Numbers require documented HUD player mapping")
        mapping_path = (profile.path.parent/mapping_path).resolve()
        data = mapping_path.read_bytes()
        mapping = json.loads(data)
        if not isinstance(mapping,dict) or mapping.get("hud_player_mapping") != {"left":"p1","right":"p2"} or not mapping.get("mapping_observations"):
            raise ValueError("Unsupported or undocumented numeric HUD mapping")
        self.mapping = {"path":str(mapping_path),"sha256":sha256(data).hexdigest(),
                        "hud_player_mapping":mapping["hud_player_mapping"]}
        anchors = {a["id"] for a in profile.anchors if not a.get("phase")}
        for player in ("p1","p2"):
            for field in FIELDS:
                key = f"{player}_{field}"
                entry = profile.data["fields"].get(key,{})
                m = entry.get("number_model")
                if not isinstance(m,dict) or m.get("label_anchor") not in anchors:
                    raise ValueError("Each numeric row requires a calibrated label anchor")
                if m.get("owner") != player or m.get("suffix") != ("percent" if field == "damage" else "number"):
                    raise ValueError("Invalid numeric field ownership/grammar")
                for name, low, high in (("min_score",.8,1),("min_margin",.03,1),("max_aspect_error",0,.2)):
                    if type(m.get(name)) not in (int,float) or not low <= m[name] <= high:
                        raise ValueError("Invalid number threshold: " + name)
                for name in ("max_digits","min_height","max_height","max_digit_gap","min_paren_gap","max_paren_gap"):
                    integer(m.get(name),name,1)
                if m["max_digits"]>6 or m["min_height"]>m["max_height"] or m["min_paren_gap"]>m["max_paren_gap"]:
                    raise ValueError("Invalid numeric row geometry")
                ranges=m.get("text_hsv")
                if not isinstance(ranges,list) or not ranges:
                    raise ValueError("Numbers require text colors")
                for bounds in ranges:
                    if not isinstance(bounds,list) or len(bounds)!=6 or any(type(v) is not int for v in bounds) or any(
                        not 0<=bounds[i]<=bounds[i+3]<=limit for i,limit in enumerate((179,255,255))):
                        raise ValueError("Invalid numeric HSV bounds")
                self.models[key]=m

    def provenance(self):
        return {"method_version":"number_row_symbols_v1","templates":list(self.assets.values()),
                "mapping_evidence":self.mapping,"meaning":"HUD displayed values, not per-image damage events"}

    def recognize(self,image,player,field,*,corrupt=False,phase="unknown",inspection=None):
        key=f"{player}_{field}"
        m=self.models[key]
        evidence={"method_version":"number_row_symbols_v1","hud_owner":player,"display_field":FIELDS[field]}
        def missing(reason, raw="", visible=None, score=0):
            return NumberMeasurement(None,raw,score,visible,reason,evidence)
        if corrupt:return missing("decode_error")
        if phase in ("intro","menu"):return missing("phase_excluded")
        if image is None or image.shape[:2]!=(self.profile.height,self.profile.width):return missing("profile_mismatch")
        checked=inspection if inspection is not None else self.profile.inspect(image)
        anchor=next(a for a in self.profile.anchors if a["id"]==m["label_anchor"])
        label_score=checked.get("anchor_scores",{}).get(anchor["id"],-1)
        evidence["label_score"]=label_score
        if not checked.get("geometry_valid") or label_score<anchor["min_score"]:
            return missing("numeric_label_unconfirmed")
        roi=self.profile.fields[key]
        mask=color_mask(cv2.cvtColor(roi.slice_from(image),cv2.COLOR_BGR2HSV),m["text_hsv"])
        evidence["foreground_fraction"]=float(mask.mean())
        if not mask.any():return missing("numeric_text_absent")
        if mask[[0,-1]].any() or mask[:,[0,-1]].any():return missing("numeric_text_clipped_or_occluded")
        segments=split_symbols(mask)
        if len(segments)>2*m["max_digits"]+3:return missing("numeric_layout_unconfirmed",visible=True)
        symbols=[]
        matches=[]
        for rect,pixels in segments:
            left,top,right,bottom=rect
            ratio=(right-left)/(bottom-top)
            normalized=normalized_symbol(pixels)
            scores={}
            for symbol,variants in self.templates.items():
                scores[symbol]=max((float(2*np.count_nonzero(normalized&t)/(normalized.sum()+t.sum()))
                                    if abs(ratio-aspect)<=m["max_aspect_error"] else 0.0 for t,aspect in variants))
            ranked=sorted(scores,key=scores.get,reverse=True)
            best,second=ranked[:2]
            score,margin=scores[best],scores[best]-scores[second]
            adopted=(m["min_height"]<=bottom-top<=m["max_height"] and score>=m["min_score"] and margin>=m["min_margin"])
            symbols.append(best if adopted else "?")
            matches.append({"rect":rect,"symbol":symbols[-1],"best_candidate":best,"score":score,"margin":margin,"scores":scores})
        raw="".join(symbols)
        evidence.update(raw_row=raw,symbols=matches)
        if symbols.count("(")!=1 or symbols.count(")")!=1 or symbols[-1]!=")":
            return missing("numeric_delimiter_unconfirmed",raw,True)
        opening=symbols.index("(")
        main="".join(symbols[:opening]);suffix="".join(symbols[opening+1:-1])
        evidence.update(raw_main=main,raw_parenthetical=suffix)
        if not 1<=opening<=m["max_digits"]:
            return missing("numeric_digit_count_unconfirmed",main,True)
        # All prefix fragments must be accounted for; never drop ? from 12?4.
        if not main.isascii() or not main.isdigit():return missing("ambiguous_primary_digit",main,True)
        expected_suffix=r"[0-9?]{1,"+str(m["max_digits"])+r"}"+("%" if m["suffix"]=="percent" else "")
        if re.fullmatch(expected_suffix,suffix) is None:
            return missing("numeric_suffix_layout_unconfirmed",main,True)
        if len(main)>1 and main[0]=="0":return missing("numeric_leading_zero_unconfirmed",main,True)
        main_rects=[x[0] for x in segments[:opening]]
        heights=[r[3]-r[1] for r in main_rects]
        baselines=[r[3] for r in main_rects]
        gaps=[b[0]-a[2] for a,b in zip(main_rects,main_rects[1:])]
        paren_gap=segments[opening][0][0]-main_rects[-1][2]
        evidence["primary_layout"]={"gaps":gaps,"paren_gap":paren_gap,"heights":heights,"baselines":baselines}
        if (any(g>m["max_digit_gap"] for g in gaps) or not m["min_paren_gap"]<=paren_gap<=m["max_paren_gap"] or
            max(heights)-min(heights)>2 or max(baselines)-min(baselines)>2):
            return missing("numeric_primary_layout_unconfirmed",main,True)
        score=min(matches[i]["score"] for i in [*range(opening),opening,len(matches)-1])
        return NumberMeasurement(int(main),main,score,True,None,evidence)
