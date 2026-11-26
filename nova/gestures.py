"""Webcam hand-gesture control using MediaPipe hand landmarks.

Gestures:
  Point (index finger up)          -> move the mouse cursor
  Pinch (thumb + index touch)      -> left click (pinch twice quickly = double click)
  Two fingers up (index + middle)  -> scroll (move hand up / down)
  Open palm, held still ~1s        -> wake NOVA (start listening)
  Fist, held ~1s                   -> play / pause media
  Open palm swipe left / right     -> previous / next window (Alt+Tab)
  Thumbs up / thumbs down, held    -> volume up / down
"""
import math
import os
import threading
import time

from .config import MODELS_DIR, settings

TIP = [4, 8, 12, 16, 20]
PIP = [3, 6, 10, 14, 18]


class GestureController:
    def __init__(self, on_gesture, on_state, on_wake):
        self.on_gesture = on_gesture
        self.on_state = on_state
        self.on_wake = on_wake
        self.running = False
        self.thread = None
        self.error = ""

    def start(self):
        if self.running:
            return True
        # a just-stopped loop may still hold the camera: let it release first
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3)
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True, name="gestures")
        self.thread.start()
        return True

    def stop(self):
        self.running = False

    # ------------------------------------------------------------------
    @staticmethod
    def _fingers(lm, handed):
        up = []
        # thumb: compare x relative to the joint, mirrored by handedness
        if handed == "Right":
            up.append(lm[4].x < lm[3].x)
        else:
            up.append(lm[4].x > lm[3].x)
        for t, p in zip(TIP[1:], PIP[1:]):
            up.append(lm[t].y < lm[p].y)
        return up

    def _loop(self):
        try:
            import cv2
            import mediapipe as mp
            import pyautogui
            from mediapipe.tasks.python import BaseOptions
            from mediapipe.tasks.python import vision
        except Exception as e:
            self.error = f"Gesture libraries missing: {e}"
            self.on_state("error", self.error)
            self.running = False
            return
        model = os.path.join(MODELS_DIR, "hand_landmarker.task")
        if not os.path.exists(model):
            self.error = "Hand model missing"
            self.on_state("error", self.error)
            self.running = False
            return
        cap = cv2.VideoCapture(int(settings.get("camera_index")), cv2.CAP_DSHOW)
        if not cap.isOpened():
            self.error = "No webcam found. Connect a camera to use gestures."
            self.on_state("error", self.error)
            self.running = False
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        opts = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model),
            running_mode=vision.RunningMode.VIDEO, num_hands=1,
            min_hand_detection_confidence=0.6, min_tracking_confidence=0.5)
        detector = vision.HandLandmarker.create_from_options(opts)
        self.on_state("on", "")

        sw, sh = pyautogui.size()
        sens = float(settings.get("gesture_sensitivity"))
        sx, sy = sw / 2, sh / 2
        pinching = False
        last_click = 0.0
        hold = {"name": None, "since": 0.0, "fired": False}
        palm_track = []
        scroll_y = None
        last_swipe = 0.0
        t0 = time.time()
        frame_gap = 1 / 24

        while self.running:
            tick = time.time()
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            frame = cv2.flip(frame, 1)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            res = detector.detect_for_video(img, int((tick - t0) * 1000))
            name = "none"
            if res.hand_landmarks:
                lm = res.hand_landmarks[0]
                handed = res.handedness[0][0].category_name if res.handedness else "Right"
                f = self._fingers(lm, handed)
                pinch_d = math.dist((lm[4].x, lm[4].y), (lm[8].x, lm[8].y))
                hand_size = math.dist((lm[0].x, lm[0].y), (lm[9].x, lm[9].y)) or 0.1

                if all(f[1:]) and f[0]:
                    name = "palm"
                elif not any(f[1:]) and f[0] and lm[4].y < lm[3].y < lm[2].y:
                    name = "thumbs_up"
                elif not any(f[1:]) and f[0] and lm[4].y > lm[3].y > lm[2].y:
                    name = "thumbs_down"
                elif not any(f):
                    name = "fist"
                elif f[1] and f[2] and not f[3] and not f[4]:
                    name = "scroll"
                elif f[1] and not f[2] and not f[3] and not f[4]:
                    name = "point"
                if pinch_d / hand_size < 0.28 and f[2] is False:
                    name = "pinch"

                # cursor movement (point / pinch keep tracking)
                if name in ("point", "pinch"):
                    ix = (lm[8].x - 0.2) / 0.6
                    iy = (lm[8].y - 0.15) / 0.55
                    tx = max(0, min(sw - 1, ix * sw))
                    ty = max(0, min(sh - 1, iy * sh))
                    alpha = 0.35 * sens
                    sx += (tx - sx) * min(1, alpha)
                    sy += (ty - sy) * min(1, alpha)
                    pyautogui.moveTo(int(sx), int(sy), _pause=False)

                if name == "pinch" and not pinching:
                    pinching = True
                    if tick - last_click < 0.45:
                        pyautogui.doubleClick(_pause=False)
                    else:
                        pyautogui.click(_pause=False)
                    last_click = tick
                    self.on_gesture("click")
                elif name != "pinch":
                    pinching = False

                if name == "scroll":
                    y = (lm[8].y + lm[12].y) / 2
                    if scroll_y is not None:
                        dy = (scroll_y - y) * 4000 * sens
                        if abs(dy) > 25:
                            pyautogui.scroll(int(dy), _pause=False)
                    scroll_y = y
                else:
                    scroll_y = None

                # swipe detection with open palm
                if name == "palm":
                    palm_track.append((tick, lm[9].x))
                    palm_track = [p for p in palm_track if tick - p[0] < 0.4]
                    if len(palm_track) > 3 and tick - last_swipe > 1.0:
                        dx = palm_track[-1][1] - palm_track[0][1]
                        if abs(dx) > 0.25:
                            last_swipe = tick
                            hold["fired"] = True
                            if dx > 0:
                                pyautogui.hotkey("alt", "tab", _pause=False)
                                self.on_gesture("swipe right: next window")
                            else:
                                pyautogui.hotkey("alt", "shift", "tab", _pause=False)
                                self.on_gesture("swipe left: previous window")
                            palm_track.clear()
                else:
                    palm_track.clear()
            else:
                scroll_y = None
                pinching = False

            # held gestures
            if name != hold["name"]:
                hold.update(name=name, since=tick, fired=False)
            elif not hold["fired"] and tick - hold["since"] > 0.9:
                if name == "palm":
                    hold["fired"] = True
                    self.on_gesture("open palm: listening")
                    self.on_wake()
                elif name == "fist":
                    hold["fired"] = True
                    pyautogui.press("playpause")
                    self.on_gesture("fist: play/pause")
                elif name in ("thumbs_up", "thumbs_down"):
                    hold["since"] = tick - 0.5  # repeat while held
                    from . import actions
                    actions.change_volume(8 if name == "thumbs_up" else -8)
                    self.on_gesture("volume " + ("up" if name == "thumbs_up" else "down"))

            self.on_state("on", name)
            spent = time.time() - tick
            if spent < frame_gap:
                time.sleep(frame_gap - spent)

        cap.release()
        detector.close()
        self.on_state("off", "")
