"""Optional local inference using the upstream Aesthetic Predictor V2.5 package."""
import gc
import os

import numpy as np

from imaging import hash_file


class Factory:
    def __init__(self, encoder, head, device, batch):
        self.encoder = encoder
        self.head = head
        self.device = device
        self.batch = batch
        config = hash_file(encoder / "config.json")[:12]
        weight = (encoder / "model.safetensors").stat()
        self.version = f"siglip-v2.5-v2/{config}/{hash_file(head)[:12]}/{weight.st_size}-{weight.st_mtime_ns}"

    def __call__(self):
        return Aesthetics(self.encoder, self.head, self.device, self.batch)


class Aesthetics:
    def __init__(self, encoder, head, requested, batch):
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        import torch
        from aesthetic_predictor_v2_5.siglip_v2_5 import AestheticPredictorV2_5Model
        from transformers import SiglipImageProcessor, SiglipVisionConfig

        self.torch = torch
        if requested == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA용 PyTorch를 확인해 주세요.")
        self.device = "cuda" if requested != "cpu" and torch.cuda.is_available() else "cpu"
        if self.device == "cpu":
            torch.set_num_threads(min(6, torch.get_num_threads()))
        self.dtype = torch.float32
        if self.device == "cuda":
            torch.cuda.reset_peak_memory_stats()
            self.dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        self.batch = min(batch, 1 if self.device == "cpu" else 4)
        self.projection = None
        config = SiglipVisionConfig.from_pretrained(encoder, local_files_only=True)
        self.model, info = AestheticPredictorV2_5Model.from_pretrained(
            encoder, config=config, local_files_only=True, use_safetensors=True,
            dtype=self.dtype, low_cpu_mem_usage=True, output_loading_info=True)
        missing = [key for key in info["missing_keys"] if not key.startswith("layers.")]
        if missing:
            raise RuntimeError(f"SigLIP 가중치가 일치하지 않습니다. {missing[:3]}")
        self.model.layers.load_state_dict(torch.load(head, map_location="cpu", weights_only=True))
        self.processor = SiglipImageProcessor.from_pretrained(encoder, local_files_only=True)
        self.model.to(self.device).eval()

    def _infer(self, images):
        with self.torch.inference_mode():
            tensor = self.processor(images=images, return_tensors="pt").pixel_values
            output = self.model(tensor.to(self.device, dtype=self.dtype))
            raw = output.logits.flatten().float().cpu().tolist()
            vectors = output.hidden_states.float().cpu().numpy()
        if self.projection is None:
            rng = np.random.default_rng(42)
            self.projection = rng.standard_normal((vectors.shape[-1], 128), dtype=np.float32)
        vectors = vectors @ self.projection
        vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-8)
        return [(float(value), embedding.round(4).tolist()) for value, embedding in zip(raw, vectors)]

    def predict(self, images):
        results = []
        position = 0
        while position < len(images):
            try:
                results.extend(self._infer(images[position:position + self.batch]))
            except self.torch.cuda.OutOfMemoryError:
                if self.batch == 1:
                    raise RuntimeError("GPU 메모리가 부족합니다. 다른 GPU 작업을 종료하거나 --device cpu로 실행하세요.") from None
            else:
                position += self.batch
                continue
            self.batch = max(1, self.batch // 2)
            self.torch.cuda.empty_cache()
        if any(not np.isfinite(value) for value, _ in results):
            raise RuntimeError("SigLIP가 유효한 점수를 반환하지 않았습니다.")
        return results

    def peak_mib(self):
        if self.device == "cuda":
            return round(self.torch.cuda.max_memory_allocated() / 1024 ** 2)
        return None

    def close(self):
        del self.model
        gc.collect()
        if self.device == "cuda":
            self.torch.cuda.empty_cache()
