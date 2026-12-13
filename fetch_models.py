"""Download Keeper's local models on demand, outside the photo analysis process."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

MODELS = Path(__file__).resolve().parent / "models"
YUNET = (
    "face_detection_yunet_2023mar.onnx",
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
LANDMARK = (
    "face_landmarker.task",
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task",
    "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
)
HEAD = (
    "aesthetic_predictor_v2_5.pth",
    "https://raw.githubusercontent.com/discus0434/aesthetic-predictor-v2-5/"
    "c0e15567fa61252cbff43d70c49a8bd27202ca9a/models/aesthetic_predictor_v2_5.pth",
    "a6caf256b3dc434273c98dcb12f6bf17c5d4fc647d8df11f038386923dd06220",
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(name, url, sha256):
    target = MODELS / name
    if target.is_file() and digest(target) == sha256:
        print("Verified", name)
        return
    print("Downloading", name)
    with tempfile.TemporaryDirectory(dir=MODELS) as folder:
        tmp = Path(folder) / name
        with urlopen(url, timeout=90) as source, tmp.open("wb") as out:
            shutil.copyfileobj(source, out)
        if digest(tmp) != sha256:
            raise SystemExit(f"SHA-256 mismatch: {name}. Check the upstream file.")
        os.replace(tmp, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--landmarks", action="store_true", help="Also fetch MediaPipe Face Landmarker")
    parser.add_argument("--aesthetics", action="store_true", help="Also fetch SigLIP and the scoring head (~3.5 GB)")
    args = parser.parse_args()
    MODELS.mkdir(exist_ok=True)
    fetch(*YUNET)
    if args.landmarks:
        fetch(*LANDMARK)
    if args.aesthetics:
        from huggingface_hub import snapshot_download

        fetch(*HEAD)
        snapshot_download(
            repo_id="google/siglip-so400m-patch14-384",
            revision="9fdffc58afc957d1a03a25b10dba0329ab15c2a3",
            local_dir=MODELS / "siglip-so400m-patch14-384",
            allow_patterns=["config.json", "preprocessor_config.json", "model.safetensors"],
        )


if __name__ == "__main__":
    main()
