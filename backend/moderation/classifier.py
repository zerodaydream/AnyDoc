"""Local NSFW image classifier: Falconsai ViT-base, int8 ONNX (onnx-community conversion), on onnxruntime CPU.
Fetched once into the models folder and checked by SHA-256. Evidence and licence: TECHNOLOGY_EVALUATION.md D28."""

import functools
import io
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from backend.transcription.models import Model, ensure

_REVISION = "1ceb3c7fe1e9f3f2507e6df577437f23a9149fd5"  # onnx-community/nsfw_image_detection-ONNX, pinned
NSFW = Model(
    "nsfw-image-detection-int8",
    f"https://huggingface.co/onnx-community/nsfw_image_detection-ONNX/resolve/{_REVISION}/onnx/model_int8.onnx",
    {"model_int8.onnx": "bdc941491cd09ae75c5f40b038a5cd64482fa4e2b5297747323c5cda31303920"},
    84,
)
SIZE = 224  # preprocessor_config.json: 224 x 224 bilinear, rescale 1/255, mean 0.5, std 0.5
NSFW_INDEX = 1  # config.json id2label: 0 normal, 1 nsfw
BATCH = 16


@functools.cache
def _session() -> Any:
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    path = ensure(NSFW) / "model_int8.onnx"
    return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])


def _pixels(jpeg: bytes) -> NDArray[np.float32]:
    img = Image.open(io.BytesIO(jpeg)).convert("RGB").resize((SIZE, SIZE), Image.Resampling.BILINEAR)
    a = np.asarray(img, dtype=np.float32) / 255.0
    return ((a - 0.5) / 0.5).transpose(2, 0, 1)


def scores(samples: list[bytes]) -> list[float]:
    """NSFW probability (0..1) of each sample, in order. Samples are the small JPEGs from `samples.sample`."""
    session = _session()
    name = session.get_inputs()[0].name
    out: list[float] = []
    for i in range(0, len(samples), BATCH):
        logits = session.run(None, {name: np.stack([_pixels(s) for s in samples[i : i + BATCH]])})[0]
        e = np.exp(logits - logits.max(axis=1, keepdims=True))
        out += (e[:, NSFW_INDEX] / e.sum(axis=1)).tolist()
    return out
