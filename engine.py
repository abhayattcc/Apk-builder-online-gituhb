import math, os, shutil, subprocess, tempfile, wave
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
import cv2
import numpy as np

SAMPLE_RATE = 22050

@dataclass
class Character:
    char_id: str
    name: str = "Hero"
    x: float = 420.0
    y: float = 580.0
    scale: float = 1.0
    flip: int = 1
    action: str = "idle"
    speech: str = ""
    neck_offset_y: int = 0
    skin_bgr: Tuple[int, int, int] = (161, 199, 244)
    hair_bgr: Tuple[int, int, int] = (32, 31, 35)
    top_bgr: Tuple[int, int, int] = (11, 158, 245)
    bottom_bgr: Tuple[int, int, int] = (95, 58, 30)
    head_img: Optional[np.ndarray] = None
    torso_img: Optional[np.ndarray] = None
    full_img: Optional[np.ndarray] = None

@dataclass
class PropItem:
    prop_id: str
    name: str = "Prop"
    x: float = 640.0
    y: float = 590.0
    scale: float = 1.0
    img: Optional[np.ndarray] = None

@dataclass
class AudioClip:
    clip_id: str
    name: str
    path: str
    start_time: float = 0.0
    speaker_id: str = "all"
    volume: float = 1.0
    samples: Optional[np.ndarray] = None
    duration: float = 0.0

@dataclass
class Keyframe:
    time: float
    cam_zoom: float = 1.0
    cam_shake: bool = False
    chars: Dict[str, dict] = field(default_factory=dict)
    props: Dict[str, dict] = field(default_factory=dict)

def load_image_bgra(path: str) -> np.ndarray:
    img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError(f"Cannot read image: {path}")
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    if img.shape[2] == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    return img

def tight_crop_alpha(img: np.ndarray, pad: int = 4) -> np.ndarray:
    ys, xs = np.where(img[:, :, 3] > 20)
    if len(xs) == 0:
        return img
    h, w = img.shape[:2]
    return img[max(0, int(ys.min()) - pad):min(h, int(ys.max()) + 1 + pad),
               max(0, int(xs.min()) - pad):min(w, int(xs.max()) + 1 + pad)].copy()

def remove_bg(img_bgra: np.ndarray, tolerance: int = 38) -> np.ndarray:
    h, w = img_bgra.shape[:2]
    if max(h, w) > 960:
        sc = 960.0 / max(h, w)
        img_bgra = cv2.resize(img_bgra, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA)
        h, w = img_bgra.shape[:2]
    out = img_bgra.copy()
    corners = [out[0, 0], out[0, w - 1], out[h - 1, 0], out[h - 1, w - 1]]
    opaque = [c[:3].astype(np.float32) for c in corners if c[3] > 200]
    if not opaque:
        return tight_crop_alpha(out)
    bg_bgr = np.mean(opaque, axis=0)
    dist = np.linalg.norm(out[:, :, :3].astype(np.float32) - bg_bgr, axis=2)
    tol = float(tolerance) * 1.732
    cand = (dist <= tol) | (out[:, :, 3] < 20)
    _, labels = cv2.connectedComponents(cand.astype(np.uint8), connectivity=4)
    edge_lbls = set(np.unique(labels[0, :])) | set(np.unique(labels[h - 1, :])) | \
                set(np.unique(labels[:, 0])) | set(np.unique(labels[:, w - 1]))
    edge_lbls.discard(0)
    is_bg = np.isin(labels, list(edge_lbls))
    out[is_bg, 3] = 0
    dil = cv2.dilate(is_bg.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1).astype(bool)
    fringe = dil & (~is_bg) & (dist <= tol * 1.45)
    out[fringe, 3] = (out[fringe, 3].astype(np.float32) * 0.35).astype(np.uint8)
    return tight_crop_alpha(out)

def split_3x2_sheet(path: str, tolerance: int = 38) -> Tuple[np.ndarray, np.ndarray]:
    sheet = load_image_bgra(path)
    h, w = sheet.shape[:2]
    cw, ch = w // 3, h // 2
    return remove_bg(sheet[0:ch, 0:cw], tolerance), remove_bg(sheet[0:ch, cw:cw * 2], tolerance)

def load_audio_mono(path: str) -> Tuple[np.ndarray, float]:
    wav_path, tmp = path, None
    if not path.lower().endswith(".wav"):
        ff = shutil.which("ffmpeg")
        if not ff:
            raise RuntimeError("Use .wav audio (ffmpeg not bundled on device).")
        tmp = tempfile.mktemp(suffix=".wav")
        subprocess.run([ff, "-y", "-i", path, "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "wav", tmp], check=True)
        wav_path = tmp
    try:
        with wave.open(wav_path, "rb") as wf:
            nch, sw, sr = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        data = (np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0) if sw == 2 else \
               ((np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0)
        if nch > 1:
            data = data.reshape(-1, nch).mean(axis=1)
        if sr != SAMPLE_RATE and len(data) > 0:
            nlen = max(1, int(len(data) * SAMPLE_RATE / float(sr)))
            data = np.interp(np.linspace(0, 1, nlen), np.linspace(0, 1, len(data)), data).astype(np.float32)
        return data, len(data) / float(SAMPLE_RATE)
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)

def mix_timed_audio(clips: List[AudioClip], duration: float, out_wav: str) -> None:
    total = max(1, int(duration * SAMPLE_RATE))
    mix = np.zeros(total, dtype=np.float32)
    for cl in clips:
        if cl.samples is None:
            continue
        s0 = max(0, int(cl.start_time * SAMPLE_RATE))
        s1 = min(total, s0 + len(cl.samples))
        if s1 > s0:
            mix[s0:s1] += cl.samples[:s1 - s0] * cl.volume
    pcm = (np.clip(mix, -0.98, 0.98) * 32767.0).astype(np.int16)
    with wave.open(out_wav, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())

def speaker_rms(clips: List[AudioClip], char_id: str, t: float) -> float:
    best, win = 0.0, int(SAMPLE_RATE * 0.04)
    for cl in clips:
        if cl.samples is None or (cl.speaker_id != char_id and cl.speaker_id != "all"):
            continue
        rel = t - cl.start_time
        if 0.0 <= rel < cl.duration:
            seg = cl.samples[int(rel * SAMPLE_RATE):int(rel * SAMPLE_RATE) + win]
            if len(seg):
                best = max(best, min(1.0, float(np.sqrt(np.mean(seg * seg))) * 4.5))
    return best

def alpha_blit(dst: np.ndarray, src: np.ndarray, cx: int, cy: int, scale: float = 1.0, flip: int = 1) -> None:
    if src is None or src.size == 0:
        return
    nw, nh = max(2, int(src.shape[1] * abs(scale))), max(2, int(src.shape[0] * abs(scale)))
    spr = cv2.resize(src, (nw, nh), interpolation=cv2.INTER_AREA)
    if flip < 0:
        spr = cv2.flip(spr, 1)
    x0, y0 = int(cx - nw // 2), int(cy - nh)
    dh, dw = dst.shape[:2]
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    wc, hc = min(nw - sx0, dw - dx0), min(nh - sy0, dh - dy0)
    if wc <= 0 or hc <= 0:
        return
    p = spr[sy0:sy0 + hc, sx0:sx0 + wc]
    a = p[:, :, 3:4].astype(np.float32) / 255.0
    roi = dst[dy0:dy0 + hc, dx0:dx0 + wc].astype(np.float32)
    dst[dy0:dy0 + hc, dx0:dx0 + wc] = (p[:, :, :3] * a + roi * (1.0 - a)).astype(np.uint8)

class OfflineAnimationEngine:
    def __init__(self, width: int = 1280, height: int = 720):
        self.width, self.height = width, height
        self.bg_type = "park"
        self.custom_bg: Optional[np.ndarray] = None
        self.cam_zoom, self.cam_shake, self.duration = 1.0, False, 10.0
        self.characters = [
            Character("char_1", "Aarav", x=430, y=585, flip=1, action="talk", speech="Pure Python APK!"),
            Character("char_2", "Meera", x=840, y=585, flip=-1, action="wave", top_bgr=(153, 72, 236)),
        ]
        self.props: List[PropItem] = []
        self.audio_clips: List[AudioClip] = []
        self.keyframes: List[Keyframe] = []

    def add_keyframe(self, t: float) -> None:
        kf = Keyframe(round(t, 2), self.cam_zoom, self.cam_shake,
                      {c.char_id: dict(x=c.x, y=c.y, scale=c.scale, flip=c.flip, action=c.action, speech=c.speech) for c in self.characters},
                      {p.prop_id: dict(x=p.x, y=p.y, scale=p.scale) for p in self.props})
        self.keyframes = [k for k in self.keyframes if abs(k.time - kf.time) > 0.08] + [kf]
        self.keyframes.sort(key=lambda k: k.time)

    def apply_timeline(self, t: float) -> None:
        if not self.keyframes:
            return
        pk, nk = self.keyframes[0], self.keyframes[-1]
        for k in self.keyframes:
            if k.time <= t: pk = k
            if k.time >= t: nk = k; break
        span = nk.time - pk.time
        u = max(0.0, min(1.0, (t - pk.time) / span)) if span > 1e-4 else 0.0
        e = u * u * (3.0 - 2.0 * u)
        self.cam_zoom = pk.cam_zoom + (nk.cam_zoom - pk.cam_zoom) * e
        self.cam_shake = pk.cam_shake
        for c in self.characters:
            a, b = pk.chars.get(c.char_id), nk.chars.get(c.char_id)
            if a and b:
                c.x, c.y = a["x"] + (b["x"] - a["x"]) * e, a["y"] + (b["y"] - a["y"]) * e
                c.scale, c.flip, c.action, c.speech = a["scale"] + (b["scale"] - a["scale"]) * e, a["flip"], a["action"], a["speech"]
        for p in self.props:
            a, b = pk.props.get(p.prop_id), nk.props.get(p.prop_id)
            if a and b:
                p.x, p.y = a["x"] + (b["x"] - a["x"]) * e, a["y"] + (b["y"] - a["y"]) * e
                p.scale = a["scale"] + (b["scale"] - a["scale"]) * e

    def render_frame_bgr(self, t: float) -> np.ndarray:
        self.apply_timeline(t)
        f = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        h, w = self.height, self.width
        if self.bg_type == "custom" and self.custom_bg is not None:
            f[:] = cv2.resize(self.custom_bg[:, :, :3], (w, h), interpolation=cv2.INTER_AREA)
        elif self.bg_type == "greenscreen":
            f[:] = (64, 177, 0)
        else:
            gy = int(h * 0.72)
            f[:gy, :] = (248, 189, 56) if self.bg_type == "park" else ((59, 41, 30) if self.bg_type == "night" else (71, 140, 245))
            f[gy:, :] = (55, 45, 35) if self.bg_type == "night" else (94, 197, 34)
            cv2.circle(f, (int(w * 0.82), int(h * 0.18)), 40, (71, 224, 253), -1, cv2.LINE_AA)

        items = [("p", p.y, p) for p in self.props] + [("c", c.y, c) for c in self.characters]
        items.sort(key=lambda x: x[1])
        for kind, _, obj in items:
            if kind == "p" and obj.img is not None:
                alpha_blit(f, obj.img, int(obj.x), int(obj.y), (150.0 * obj.scale) / max(1, max(obj.img.shape[:2])))
            elif kind == "c":
                self._draw_char(f, obj, t)
        if self.cam_zoom > 1.01 or self.cam_shake:
            sx = np.random.randint(-8, 9) if self.cam_shake else 0
            sy = np.random.randint(-8, 9) if self.cam_shake else 0
            M = np.array([[self.cam_zoom, 0, w * (1 - self.cam_zoom) / 2 + sx],
                          [0, self.cam_zoom, h * (1 - self.cam_zoom) / 2 + sy]], dtype=np.float32)
            f = cv2.warpAffine(f, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
        return f

    def _draw_char(self, f: np.ndarray, c: Character, t: float) -> None:
        rms = speaker_rms(self.audio_clips, c.char_id, t)
        bob = int(math.sin(t * 2.6) * 3)
        leg_l, leg_r, arm_l, arm_r, mouth = 4.0, -4.0, 16.0, -16.0, rms
        if c.action == "talk":
            mouth = rms if rms > 0.05 else (0.5 + 0.5 * math.sin(t * 13.0))
            arm_l, arm_r = 24 + math.sin(t * 6.5) * 24, -28 - math.cos(t * 5.2) * 20
        elif c.action in ("walk", "run"):
            spd, amp = (14.0, 52.0) if c.action == "run" else (7.5, 32.0)
            cyc = math.sin(t * spd)
            bob = int(abs(math.cos(t * spd)) * (-12 if c.action == "run" else -7))
            leg_l, leg_r, arm_l, arm_r = cyc * amp, -cyc * amp, -cyc * amp, cyc * amp
        elif c.action == "wave":
            arm_r = -135 + math.sin(t * 11.0) * 24
        elif c.action == "fight":
            arm_r, arm_l = (-110 if (t * 2.4) % 1.0 < 0.45 else -65), 55
        elif c.action == "sit":
            bob, leg_l, leg_r = 26, -75, -70
        elif c.action == "sleep":
            bob = 48

        cx, cy, sc = int(c.x), int(c.y + bob * c.scale), c.scale
        cv2.ellipse(f, (int(c.x), int(c.y + 4)), (int(42 * sc), int(10 * sc)), 0, 0, 360, (30, 45, 30), -1)
        if c.full_img is not None:
            alpha_blit(f, c.full_img, cx, cy, (230.0 * sc) / max(1, c.full_img.shape[0]), c.flip)
        else:
            hip_y, sh_y = int(cy - 74 * sc), int(cy - 146 * sc)
            neck_y = int(hip_y - 78 * sc + c.neck_offset_y * sc)
            for dx, ang in [(-11 * sc, leg_l), (11 * sc, leg_r)]:
                rad = math.radians(ang * c.flip + 90)
                cv2.line(f, (int(cx + dx), hip_y), (int(cx + dx + math.cos(rad) * 72 * sc), int(hip_y + math.sin(rad) * 72 * sc)), c.bottom_bgr, max(4, int(15 * sc)), cv2.LINE_AA)
            if c.torso_img is not None:
                alpha_blit(f, c.torso_img, cx, hip_y + int(6 * sc), (86.0 * sc) / max(1, c.torso_img.shape[0]), c.flip)
            else:
                cv2.rectangle(f, (int(cx - 27 * sc), int(hip_y - 78 * sc)), (int(cx + 27 * sc), hip_y), c.top_bgr, -1)
            cv2.rectangle(f, (int(cx - 8 * sc), int(neck_y - 16 * sc)), (int(cx + 8 * sc), int(neck_y + 8 * sc)), c.skin_bgr, -1)
            if c.head_img is not None:
                alpha_blit(f, c.head_img, cx, int(neck_y - 4 * sc), (92.0 * sc) / max(1, c.head_img.shape[0]), c.flip)
            else:
                hcy = int(neck_y - 44 * sc)
                cv2.circle(f, (cx, hcy), int(34 * sc), c.skin_bgr, -1, cv2.LINE_AA)
                cv2.ellipse(f, (cx, int(hcy - 10 * sc)), (int(35 * sc), int(26 * sc)), 0, 180, 360, c.hair_bgr, -1, cv2.LINE_AA)
                cv2.circle(f, (int(cx - 10 * sc), int(hcy - 4 * sc)), max(2, int(4 * sc)), (25, 25, 35), -1)
                cv2.circle(f, (int(cx + 12 * sc), int(hcy - 4 * sc)), max(2, int(4 * sc)), (25, 25, 35), -1)
                if mouth > 0.14:
                    cv2.ellipse(f, (cx, int(hcy + 14 * sc)), (int(8 * sc), max(3, int(mouth * 10 * sc))), 0, 0, 360, (30, 30, 155), -1)
            for dx, ang in [(-24 * sc * c.flip, arm_l), (24 * sc * c.flip, arm_r)]:
                rad = math.radians(ang * c.flip + 90)
                cv2.line(f, (int(cx + dx), sh_y), (int(cx + dx + math.cos(rad) * 60 * sc), int(sh_y + math.sin(rad) * 60 * sc)), c.top_bgr, max(4, int(12 * sc)), cv2.LINE_AA)
        if c.speech.strip():
            txt = c.speech.strip()[:34]
            (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
            cv2.rectangle(f, (cx - tw // 2 - 12, int(cy - 255 * sc)), (cx + tw // 2 + 12, int(cy - 255 * sc) + th + 18), (255, 255, 255), -1)
            cv2.putText(f, txt, (cx - tw // 2, int(cy - 255 * sc) + th + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (15, 23, 42), 2, cv2.LINE_AA)

    def export_mp4(self, out_mp4: str, fps: int = 24, progress_cb: Optional[Callable[[float], None]] = None) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
        total = max(1, int(self.duration * fps))
        raw_mp4 = out_mp4 + ".raw.mp4"
        writer = cv2.VideoWriter(raw_mp4, cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (self.width, self.height))
        for i in range(total):
            writer.write(self.render_frame_bgr(i / float(fps)))
            if progress_cb and (i % 4 == 0 or i == total - 1):
                progress_cb((i + 1) / float(total))
        writer.release()
        if any(cl.samples is not None for cl in self.audio_clips):
            wav_out = out_mp4.replace(".mp4", ".wav")
            mix_timed_audio(self.audio_clips, self.duration, wav_out)
            ff = shutil.which("ffmpeg")
            if ff:
                subprocess.run([ff, "-y", "-i", raw_mp4, "-i", wav_out, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", out_mp4], check=True)
                os.remove(raw_mp4); os.remove(wav_out)
                return out_mp4
        shutil.move(raw_mp4, out_mp4)
        return out_mp4