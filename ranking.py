"""Similarity grouping and a local, regularized preference model."""
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

from imaging import METRICS, ranked_score, score

MODEL_VERSION = 1


def features(data):
    numeric = [data["metrics"][key] for key in METRICS]
    return [(.5 if n is None else n / 100) for n in numeric] + [
        float(n is not None) * .2 for n in numeric
    ] + [v * .5 for v in data["color_hist"]] + [v * .25 for v in data["visual"]]


def train(examples):
    by_hash = defaultdict(list)
    for digest, data, value in examples:
        by_hash[digest].append((data, value))
    samples = [items[0] for items in by_hash.values() if len({v for _, v in items}) == 1]
    counts = {str(n): sum(value == n for _, value in samples) for n in (1, -1)}
    if min(counts.values()) < 2:
        raise ValueError(f"서로 다른 선호 사진과 비선호 사진을 각각 2장 이상 평가해 주세요. "
                         f"현재 선호 {counts['1']}장, 비선호 {counts['-1']}장")
    x = np.array([features(data) for data, _ in samples], dtype=np.float64)
    y = np.array([value for _, value in samples], dtype=np.float64)
    weight = np.where(y > 0, .5 / counts["1"], .5 / counts["-1"])
    center = np.average(x, axis=0, weights=weight)
    x -= center
    reg = .075 * np.eye(x.shape[1])
    coefficients = np.linalg.solve(x.T @ (weight[:, None] * x) + reg, x.T @ (weight * y))
    return dict(version=MODEL_VERSION, center=center.tolist(), coefficients=coefficients.tolist(),
                counts=counts)


def apply_rank(data, model):
    base = ranked_score(data)
    if not model or model["version"] != MODEL_VERSION:
        return base, base, None
    raw = float(np.dot(np.asarray(features(data)) - model["center"], model["coefficients"]))
    preference = score(50 + 50 * np.tanh(2.5 * raw))
    return score(.75 * base + .25 * preference), base, preference


def capture_key(value):
    try:
        return int(datetime.strptime(value[:19], "%Y:%m:%d %H:%M:%S").timestamp())
    except (ValueError, OSError):
        return None


def group(rows, check_cancelled=lambda: None):
    """Cluster around the first matching representative, avoiding transitive drift."""
    bands = defaultdict(list)
    sequences = defaultdict(list)
    times = defaultdict(list)
    exact = {}
    assignments = []
    sig = [np.asarray(row["data"]["signature"], dtype=np.float32) for row in rows]
    color = [np.asarray(row["data"]["color_hist"], dtype=np.float32) for row in rows]
    hashes = [int(row["data"]["hash"], 16) for row in rows]
    embeddings = [np.asarray(row["data"].get("embedding", ()), dtype=np.float32) for row in rows]
    for i, row in enumerate(rows):
        check_cancelled()
        digest = row["sha"]
        if digest in exact:
            assignments.append(exact[digest])
            continue
        bits = hashes[i]
        chunks = [(part, bits >> (8 * part) & 255) for part in range(8)]
        path = Path(row["path"])
        match = re.fullmatch(r"(.*?)(\d+)", path.stem)
        seq = (str(path.parent).casefold(), match[1].casefold(), int(match[2])) if match else None
        timestamp = capture_key(row["data"]["captured"])
        near = set()
        if seq:
            for number in range(seq[2] - 3, seq[2] + 4):
                near.update(sequences[(*seq[:2], number)])
        if timestamp is not None:
            for second in range(timestamp - 2, timestamp + 3):
                near.update(times[second])
        candidates = near.union(*(bands[key] for key in chunks))
        aspect = row["data"]["width"] / row["data"]["height"]
        found = None
        for j in sorted(candidates):
            related = rows[j]["data"]
            aspect_gap = abs(np.log(aspect * related["height"] / related["width"]))
            distance = (bits ^ hashes[j]).bit_count()
            if aspect_gap > .105 or distance > (19 if j in near else 7):
                if (j in near and aspect_gap <= .34 and distance <= 28 and
                        embeddings[i].size and embeddings[i].shape == embeddings[j].shape and
                        float(np.dot(embeddings[i], embeddings[j])) >= .985 and
                        float(np.dot(color[i], color[j])) >= .94):
                    found = j
                    break
                continue
            pixel = float(np.abs(sig[i] - sig[j]).mean())
            chroma = float(np.dot(color[i], color[j]))
            indistinguishable = distance <= 2 and pixel <= 2.0
            if indistinguishable or (distance <= 7 and pixel <= 16 and chroma >= .82) or (
                    j in near and pixel <= 10 and chroma >= .90):
                found = j
                break
        if found is None:
            found = i
            for key in chunks:
                bands[key].append(i)
            if seq:
                sequences[seq].append(i)
            if timestamp is not None:
                times[timestamp].append(i)
        assignments.append(found)
        exact[digest] = found
    return [rows[index]["id"] for index in assignments]

def usage_hint(metrics, base):
    """Estimate publication readiness from the stored quality scores."""
    problems = []
    for key, limit, reason in (
        ("sharpness", 52, "심한 흐림 가능성"), ("eyes", 45, "눈 감김·초점 저하 가능성"),
        ("visibility", 60, "얼굴 가림 가능성"), ("noise", 64, "강한 노이즈"),
        ("compression", 40, "강한 JPEG 압축"), ("resolution", 35, "낮은 해상도"),
    ):
        value = metrics.get(key)
        if value is not None and value < limit:
            problems.append(reason)
    if problems:
        return {"type": "unusable", "reason": "확인 필요 · " + ", ".join(problems)}

    required = {
        "resolution": 65, "sharpness": 76, "noise": 82, "visibility": 78,
        "eyes": 70, "composition": 65, "light": 54, "color": 57,
    }
    if base is None or base < 77 or any(
        metrics.get(key) is None or metrics[key] < limit for key, limit in required.items()
    ):
        return None
    compression = metrics.get("compression")
    if compression is not None and compression < 65:
        return None

    adjustments = []
    if metrics["light"] < 80:
        adjustments.append("노출·톤")
    if metrics["color"] < 83:
        adjustments.append("색감")
    if adjustments:
        return {"type": "retouch", "reason": "보정 제안 · " + ", ".join(adjustments)}
    if base >= 84 and metrics["sharpness"] >= 78 and metrics["eyes"] >= 72 and metrics["composition"] >= 72:
        return {"type": "ready", "reason": "선명도·눈·조명·색감 기준 통과"}
    return None
