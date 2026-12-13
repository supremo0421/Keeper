"""Read-only decoding and per-image analysis."""
import hashlib
import io
import os
from functools import cache
from statistics import median

import cv2
import numpy as np
from PIL import Image, ImageOps

RAW = {".arw", ".cr2", ".cr3", ".nef", ".nrw", ".dng", ".raf", ".rw2", ".orf", ".pef", ".srw"}
FORMATS = RAW | {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".avif", ".tif", ".tiff",
                 ".bmp", ".gif", ".heic", ".heif", ".hif", ".jxl", ".jp2", ".ico", ".psd", ".ppm"}
METRICS = {
    "resolution": ("해상도", 7), "sharpness": ("선명도", 13), "noise": ("노이즈", 7),
    "compression": ("압축 품질", 5), "visibility": ("얼굴 가시성", 8), "eyes": ("눈", 10),
    "expression": ("표정", 7), "angle": ("촬영 각도", 6), "composition": ("구도", 8),
    "light": ("조명", 8), "color": ("색감", 6), "aesthetic": ("미적 완성도", 15),
}
BASE_VERSION = "2026-11-29.3"
cv2.setNumThreads(2)


def extensions():
    Image.init()
    return FORMATS | set(Image.registered_extensions())


def score(value):
    return round(float(np.clip(value, 0, 100)), 1)


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@cache
def register_heif():
    from pillow_heif import register_heif_opener

    register_heif_opener()


def exif_capture(exif):
    special = exif.get_ifd(34665)
    return str(special.get(36867) or exif.get(36867) or exif.get(306) or "")


def resized_rgb(source, long):
    width, height = source.size
    scale = min(1, long / max(width, height))
    if scale < 1:
        source.draft("RGB", (max(1, int(width * scale)), max(1, int(height * scale))))
    image = ImageOps.exif_transpose(source).convert("RGB")
    image.thumbnail((long, long), Image.Resampling.LANCZOS)
    return image


def read_photo(path, long=1440, full=False):
    if path.suffix.lower() in RAW:
        import rawpy

        try:
            with rawpy.imread(str(path)) as raw:
                width, height = raw.sizes.width, raw.sizes.height
                image = None
                captured = ""
                try:
                    thumb = raw.extract_thumb()
                    if isinstance(thumb.data, bytes):
                        with Image.open(io.BytesIO(thumb.data)) as preview:
                            exif = preview.getexif()
                            captured = exif_capture(exif)
                            expected_portrait = (width < height) != (raw.sizes.flip in {5, 6})
                            if not full and max(preview.size) >= long and min(preview.size) >= .8 * min(width, height):
                                image = resized_rgb(preview, long)
                                if exif.get(274, 1) == 1 and (image.width < image.height) != expected_portrait:
                                    rotate = Image.Transpose.ROTATE_90 if raw.sizes.flip == 5 else Image.Transpose.ROTATE_270
                                    image = image.transpose(rotate)
                                elif 274 not in exif and raw.sizes.flip == 3:
                                    image = image.transpose(Image.Transpose.ROTATE_180)
                except (OSError, ValueError, SyntaxError, rawpy.LibRawError):
                    pass
                method = "camera-preview" if image is not None else "raw-render"
                if image is None:
                    image = Image.fromarray(raw.postprocess(half_size=not full, use_camera_wb=True, output_bps=8))
                    if not full:
                        image.thumbnail((long, long), Image.Resampling.LANCZOS)
                if (width > height) != (image.width > image.height):
                    width, height = height, width
                return image, (width, height), captured, None, method
        except rawpy.LibRawError as error:
            raise OSError(f"RAW 파일을 읽을 수 없습니다. {error}") from error

    if path.suffix.lower() in {".heic", ".heif", ".hif"}:
        register_heif()
    with Image.open(path) as source:
        exif = source.getexif()
        captured = exif_capture(exif)
        width, height = source.size
        if exif.get(274) in {5, 6, 7, 8}:
            width, height = height, width
        quantization = getattr(source, "quantization", None)
        image = resized_rgb(source, max(source.size) if full else long)
    return image, (width, height), captured, quantization, None


def sample(gray, size):
    return cv2.resize(gray, size, interpolation=cv2.INTER_AREA)


def perceptual_hash(gray):
    low = cv2.dct(sample(gray, (32, 32)).astype(np.float32))[:8, :8].ravel()
    bits = low > np.median(low[1:])
    bits[0] = False
    return np.packbits(bits).tobytes().hex()


def write_preview(image, target):
    if target.is_file():
        return
    tmp = target.with_suffix(".tmp")
    image.save(tmp, format="JPEG", quality=88)
    os.replace(tmp, target)


def tile_sharpness(gray, tile=64):
    """라플라시안을 타일로 나눠 타일별 분산의 98퍼센타일."""
    lap = cv2.Laplacian(gray, cv2.CV_32F)
    h, w = lap.shape
    ny, nx = h // tile, w // tile
    if ny == 0 or nx == 0:
        return float(lap.var())
    t = lap[: ny * tile, : nx * tile].reshape(ny, tile, nx, tile)
    return float(np.percentile(t.var(axis=(1, 3)), 98))


def face_sharpness(gray, box):
    """얼굴 ROI 라플라시안 분산 / ROI 표준편차. box는 픽셀 (x, y, w, h)."""
    x, y, w, h = [int(round(v)) for v in box]
    H, W = gray.shape
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return 0.0
    roi = gray[y0:y1, x0:x1]
    lap = cv2.Laplacian(roi, cv2.CV_32F)
    return float(lap.var() / max(float(roi.std()), 5.0))


def signature(gray):
    return cv2.resize(gray, (16, 9), interpolation=cv2.INTER_AREA).flatten().astype(int).tolist()


class Faces:
    def __init__(self, yunet, landmark):
        self.detector = cv2.FaceDetectorYN.create(
            "onnx", np.fromfile(yunet, np.uint8), np.empty(0, np.uint8), (320, 320), .66, .3, 500
        )
        self.landmarker = None
        if landmark:
            import mediapipe as mp

            self.mp = mp
            opts = mp.tasks.vision.FaceLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(landmark)),
                output_face_blendshapes=True, num_faces=1)
            self.landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(opts)

    def close(self):
        if self.landmarker:
            self.landmarker.close()

    def detect(self, rgb):
        h, w = rgb.shape[:2]
        factor = min(1, 1120 / max(h, w))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        small = cv2.resize(bgr, (max(1, round(w * factor)), max(1, round(h * factor))),
                           interpolation=cv2.INTER_AREA)
        if min(small.shape[:2]) < 32:
            return [], factor
        self.detector.setInputSize((small.shape[1], small.shape[0]))
        _, detections = self.detector.detect(small)
        if detections is not None:
            detections = [f for f in detections if np.isfinite(f).all() and
                          0 < f[2] <= small.shape[1] * 4 and 0 < f[3] <= small.shape[0] * 4]
        return sorted(detections, key=lambda f: f[2] * f[3] * f[-1] ** 2, reverse=True) if detections is not None else [], factor

    def evaluate(self, rgb, gray):
        detections, factor = self.detect(rgb)
        if not detections:
            return dict.fromkeys(("visibility", "eyes", "expression", "angle")), None, 0, "얼굴 미검출", None
        result, center, note, expression, _ = self.evaluate_face(rgb, gray, detections[0], factor)
        return result, center, len(detections), note, expression

    def evaluate_face(self, rgb, gray, face, factor):
        h, w = gray.shape
        result = dict.fromkeys(("visibility", "eyes", "expression", "angle"))
        x, y, fw, fh = face[:4] / factor
        points = face[4:14].reshape(5, 2) / factor
        eye1, eye2, nose, mouth1, mouth2 = points
        distance = max(float(np.linalg.norm(eye2 - eye1)), 1)
        midpoint = (eye1 + eye2) / 2
        horizontal = (eye2 - eye1) / distance
        yaw = abs(float(np.dot(nose - midpoint, horizontal))) / distance
        roll = abs(float(np.degrees(np.arctan2(horizontal[1], abs(horizontal[0])))))
        inside = max(0, min(w, x + fw) - max(x, 0)) * max(0, min(h, y + fh) - max(y, 0))
        visible_fraction = inside / max(fw * fh, 1)
        eye_detail = median(face_sharpness(
            gray, (p[0] - .15 * distance, p[1] - .11 * distance, .3 * distance, .22 * distance))
            for p in (eye1, eye2))
        mouth = (mouth1 + mouth2) / 2
        lower_detail = face_sharpness(
            gray, (mouth[0] - .35 * distance, mouth[1] - .25 * distance, .70 * distance, .42 * distance))
        lower_evidence = 12 * max(0, 1 - lower_detail / max(.4 * eye_detail, .6)) if eye_detail > 2 else 0
        result["visibility"] = score(45 + 50 * float(face[-1]) - 70 * (1 - visible_fraction) - lower_evidence)
        result["angle"] = score(100 - 105 * yaw - .65 * roll)
        eye_focus = score(24 + 26 * np.log1p(eye_detail))
        result["eyes"] = eye_focus
        note = "YuNet 기반 가시성·각도 추정, 눈은 초점만 평가"
        expression = None
        if self.landmarker and fw >= 36:
            x0, y0 = max(0, int(x - .25 * fw)), max(0, int(y - .25 * fh))
            x1, y1 = min(w, int(x + 1.25 * fw)), min(h, int(y + 1.25 * fh))
            crop = np.ascontiguousarray(rgb[y0:y1, x0:x1])
            if crop.size:
                detail = self.landmarker.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=crop))
                if detail.face_blendshapes:
                    values = {v.category_name: v.score for v in detail.face_blendshapes[0]}
                    left, right = values["eyeBlinkLeft"], values["eyeBlinkRight"]
                    result["eyes"] = score(.55 * result["eyes"] + 45 * (1 - min(left, right)))
                    smile = (values["mouthSmileLeft"] + values["mouthSmileRight"]) / 2
                    tension = (values["mouthPressLeft"] + values["mouthPressRight"]) / 2
                    result["expression"] = score(75 + 15 * smile - 22 * tension)
                    expression = {"smile": round(smile, 3), "jaw_open": round(values["jawOpen"], 3),
                                  "eye_closed_left": round(left, 3), "eye_closed_right": round(right, 3)}
                    note = "가시성은 검출 신뢰도·프레임 잘림·눈과 입 주변의 디테일 차이로 추정"
        center = (float((x + fw / 2) / w), float((y + .38 * fh) / h))
        return result, center, note, expression, eye_focus


def analyze(path, faces):
    image, (width, height), captured, jpeg, raw = read_photo(path)
    rgb = np.asarray(image)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    _, saturation, value = cv2.split(hsv)
    low, mid, high = np.percentile(gray, [5, 50, 95])
    edges = cv2.Laplacian(gray, cv2.CV_32F)
    smooth = cv2.GaussianBlur(gray, (3, 3), 0)
    residual = cv2.absdiff(gray, smooth)
    gradient = cv2.absdiff(smooth, cv2.GaussianBlur(smooth, (7, 7), 0))
    flat = gradient <= 2
    noise = max(float(np.median(residual[flat])) if flat.any() else 0,
                float(np.percentile(residual, 25)))
    blur_index = max(0, tile_sharpness(gray) - 18 * noise ** 2)
    clipped = float(np.mean(value >= 252))
    face_metrics, subject, number, face_note, expression = faces.evaluate(rgb, gray)
    if subject is None:
        weights = np.abs(edges)
        yc, xc = weights.sum(axis=1), weights.sum(axis=0)
        total = max(float(xc.sum()), 1)
        subject = (float(np.dot(xc, np.linspace(0, 1, len(xc))) / total),
                   float(np.dot(yc, np.linspace(0, 1, len(yc))) / total)) if xc.any() else (.5, .5)
    x, y = subject
    comp_distance = min(np.hypot(x - a, y - b)
                        for a, b in ((.33, .33), (.67, .33), (.5, .5), (.33, .67), (.67, .67)))
    sat = float(np.median(saturation))
    metrics = {
        "resolution": score(100 * np.sqrt(width * height / 12_000_000)),
        "sharpness": score(12 * np.log1p(blur_index)),
        "noise": score(100 - 6 * noise),
        "compression": score(100 - 1.9 * max(0, np.median(list(jpeg[0])) - 5)) if jpeg and 0 in jpeg else None,
        "composition": score(96 - 135 * comp_distance),
        "light": score(93 - 90 * clipped - .34 * max(0, 38 - mid) - .30 * max(0, mid - 179)
                       - .42 * max(0, 68 - (high - low))),
        "color": score(93 - .31 * max(0, sat - 150) - 40 * clipped),
        **face_metrics,
    }
    metrics["aesthetic"] = score(.36 * metrics["composition"] + .30 * metrics["light"] +
                                 .18 * metrics["color"] + .16 * metrics["sharpness"])
    hsv_small = cv2.resize(hsv, (64, 64), interpolation=cv2.INTER_AREA)
    hist = cv2.calcHist([hsv_small], [0, 1], None, [12, 4], [0, 180, 0, 256]).ravel()
    return image, {
        "width": width, "height": height, "captured": captured, "raw": bool(raw), "raw_method": raw, "metrics": metrics,
        "faces": number, "face_note": face_note, "expression": expression, "aesthetic_mode": "heuristic",
        "hash": perceptual_hash(gray), "signature": signature(gray),
        "color_hist": np.sqrt(hist / max(hist.sum(), 1)).round(5).tolist(),
        "visual": (sample(gray, (8, 8)).astype(float).ravel() / 255).round(4).tolist(),
    }


def ranked_score(data):
    items = [(value, METRICS[key][1]) for key, value in data["metrics"].items() if value is not None]
    return round(sum(value * weight for value, weight in items) / sum(weight for _, weight in items), 1)
