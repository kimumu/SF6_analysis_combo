"""Cheap visual evidence; never equates static/black/cuts with game state."""
import cv2


class VisualObserver:
    def __init__(self):
        self.previous = None

    def observe(self, image):
        if image is None:
            self.previous = None
            return {"black": None, "difference": None, "scene_change_candidate": False, "static_candidate": False}
        gray = cv2.cvtColor(cv2.resize(image, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        difference = float(cv2.absdiff(gray, self.previous).mean()) if self.previous is not None else None
        result = {"black": bool(gray.mean() < 3 and gray.max() < 12), "difference": difference,
                  "scene_change_candidate": difference is not None and difference >= 35,
                  "static_candidate": difference is not None and difference <= .15}
        self.previous = gray
        return result
