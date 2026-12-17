"""Recognize the Japanese SF6 replay UI locally. Only two menu actions are offered."""
from dataclasses import dataclass

import cv2
import numpy as np

SIZE = (1080, 1920)
OPEN_LATEST = (732, 256)
PLAY = (884, 552)


def _check(image):
    if image.shape[:2] != SIZE:
        raise ValueError("SF6の表示を1920×1080にしてください。")


def _gray(region):
    return cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)


def _light(region):
    return np.mean(region[:, :, :3].min(axis=2) > 165)


def first_row(image):
    """Require My Replays, Self and the very top of the scrollbar."""
    _check(image)
    bar = image[205:215, 1831:1836, :3].mean((0, 1))
    tab = image[67:115, 405:645, :3].mean((0, 1))
    return bool(
        bar[0] > 210 and bar[2] < 90 and bar[0] - bar[1] > 70
        and tab[0] > 110 and tab[0] - tab[2] > 78
        and _light(image[31:60, 57:153]) > .33
        and _light(image[138:167, 110:342]) > .80
        and _gray(image[225:258, 1725:1794]).std() > 24
        and _gray(image[225:258, 1530:1666]).std() > 24
        and _gray(image[235:285, 680:780]).std() > 30
    )


def date_strips(image):
    if not first_row(image):
        raise ValueError("「マイリプレイ → 自分」の一覧を先頭まで戻してください。")
    row = _gray(image[230:255, 1520:1800])
    if row.mean() > 125:
        row = 255 - row  # selected row has dark text
    return row[:, 14:141].copy(), row[:, 208:271].copy()


def details(image):
    _check(image)
    panel = image[110:190, 610:1220, :3].mean((0, 1))
    return bool(
        panel[0] - panel[2] > 40
        and .02 < _light(image[135:169, 396:560]) < .65
        and _light(image[535:572, 579:1342]) > .78
        and _light(image[598:631, 580:1342]) < .18
        and _gray(image[110:140, 1278:1469]).std() > 40
    )


def matches_detail(image, strips):
    """Compare the actual date and time glyphs, including the minute digits."""
    if not details(image):
        return False
    date, clock = strips
    target = _gray(image[115:140, 1278:1470])
    for expected, actual in ((date, target[:, :127]), (clock, target[:, 129:]),
                             (clock[:, -29:], target[:, -29:])):
        score = cv2.matchTemplate(actual, expected, cv2.TM_CCOEFF_NORMED)[0, 0]
        if not score > .91:
            return False
    return True


def replay_ended(image):
    """The two-button replay-again / quit prompt, with either button selected."""
    _check(image)
    panel = image[451:482, 589:1320, :3].mean((0, 1))
    if not (panel[0] - panel[2] > 28 and panel[2] < 40):
        return False
    top = _light(image[497:532, 683:1237])
    bottom = _light(image[548:582, 683:1237])
    if max(top, bottom) < .75 or min(top, bottom) > .18:
        return False
    return bool(_gray(image[501:526, 885:1036]).std() > 28
                and _gray(image[552:578, 877:1043]).std() > 28)


def has_hud(image):
    # SF6 timer outline plus a long horizontal border of the life bars.
    b, g, r = cv2.split(image[46:131:2, 911:1009:2, :3].astype(np.int16))
    purple = np.mean((b > 122) & (r > 100) & (np.minimum(b, r) > g + 34))
    if purple < 0.18:
        return False
    stripe = image[60:100, 200:1570:5, :3].max(axis=2)
    edges = np.r_[60:68, 91:100] - 60
    return bool((purple > .32 and np.std(g) > 24) or any(
        np.max(np.mean(side[edges] > 149, axis=1)) > .45
        for side in (stripe[:, :123], stripe[:, -99:])
    ))


@dataclass
class MatchWatch:
    """Debounce loading, round changes and supers. Times are media seconds."""
    first: float | None = None
    last: float | None = None
    seen: int = 0
    candidate: float | None = None
    menu_since: float | None = None
    reason: str = ""

    def update(self, now, visible, menu=False):
        if self.reason:
            return
        if menu and self.last is not None:
            if self.menu_since is None:
                self.menu_since = now
            if now - self.menu_since >= .4:
                self.reason = "replay_menu" if self.seen >= 40 and self.last - self.first >= 16 else "too_short"
                return
        else:
            self.menu_since = None
        if visible and not menu:
            if self.candidate is None:
                self.candidate = now
            if now - self.candidate >= .45:
                if self.first is None:
                    self.first = self.candidate
                self.seen += 1
                self.last = now
        else:
            self.candidate = None
        if self.last is None:
            if now > 120:
                self.reason = "start_timeout"
        elif now - self.last >= 32:
            self.reason = "missing_end_menu"
        if now > 720:
            self.reason = "time_limit"
