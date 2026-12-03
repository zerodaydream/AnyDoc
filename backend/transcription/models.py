"""Speech models: fixed files from sherpa-onnx releases, fetched once into ASR_MODEL_DIR and checked by SHA-256.
Licences (evidence D20): Parakeet TDT 0.6B v2 CC-BY-4.0 (attribution in README), pyannote segmentation 3.0 MIT,
3D-Speaker CAM++ Apache-2.0, Silero VAD MIT."""

import hashlib
import os
import shutil
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.config import get_settings
from backend.core.errors import TransientError

_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
_TIMEOUT_S = 60
_CAMPPLUS = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"


@dataclass(frozen=True, slots=True)
class Model:
    name: str  # folder under ASR_MODEL_DIR
    url: str  # a single file, or a .tar.bz2 holding `files`
    files: dict[str, str]  # file name -> sha256
    size_mb: int  # download size, for progress messages


PARAKEET = Model(
    "parakeet-tdt-0.6b-v2-int8",
    f"{_BASE}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2",
    {
        "encoder.int8.onnx": "92a10bd9c23936ea0566c29f963bc57c2a5df4261b6a8921c39abea66557ca8b",
        "decoder.int8.onnx": "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41",
        "joiner.int8.onnx": "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428",
        "tokens.txt": "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d",
    },
    482,
)
VAD = Model(
    "silero-vad-v5",
    f"{_BASE}/asr-models/silero_vad_v5.onnx",
    {"silero_vad_v5.onnx": "6b99cbfd39246b6706f98ec13c7c50c6b299181f2474fa05cbc8046acc274396"},
    2,
)
SEGMENTATION = Model(
    "pyannote-segmentation-3.0",
    f"{_BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    {"model.int8.onnx": "d582f4b4c6b48205de7e0643c57df0df5615a3c176189be3fc461e9d18827b5d"},
    6,
)
EMBEDDING = Model(
    "campplus-en-voxceleb",
    f"{_BASE}/speaker-recongition-models/{_CAMPPLUS}",
    {_CAMPPLUS: "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"},
    29,
)


class ModelUnavailable(TransientError):
    """A model could not be fetched or failed its checksum. Infrastructure, not the user's file: retried."""


def model_dir() -> Path:
    configured = get_settings().asr_model_dir
    return Path(configured).expanduser() if configured else Path.home() / ".cache" / "everydoc" / "models"


def ensure(model: Model, on_fetch: Callable[[Model], None] = lambda m: None) -> Path:
    """The model's folder, fetching it first if any file is missing. Files already present are trusted (checked
    when written); a partial fetch never lands, because files are moved into place only after their checksum."""
    folder = model_dir() / model.name
    if all((folder / f).is_file() for f in model.files):
        return folder
    on_fetch(model)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=f".{model.name}-") as tmp:
        work = Path(tmp)
        try:
            if model.url.endswith(".tar.bz2"):
                _fetch_members(model, work)
            else:
                _fetch_file(model.url, work / next(iter(model.files)))
        except OSError as e:
            raise ModelUnavailable(f"{model.name}: download failed ({type(e).__name__})") from e
        for name, digest in model.files.items():
            if _sha256(work / name) != digest:
                raise ModelUnavailable(f"{model.name}: {name} failed its checksum")
        for name in model.files:
            os.replace(work / name, folder / name)
    return folder


def _fetch_file(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=_TIMEOUT_S) as r, dest.open("wb") as f:  # noqa: S310 - fixed https URL
        shutil.copyfileobj(r, f, 1 << 20)


def _fetch_members(model: Model, work: Path) -> None:
    """Stream the archive and keep only the listed files (by base name): nothing else is written to disk."""
    with (
        urllib.request.urlopen(model.url, timeout=_TIMEOUT_S) as r,  # noqa: S310 - fixed https URL
        tarfile.open(fileobj=r, mode="r|bz2") as tar,
    ):
        for member in tar:
            name = Path(member.name).name
            if member.isfile() and name in model.files:
                src = tar.extractfile(member)
                assert src is not None
                with (work / name).open("wb") as f:
                    shutil.copyfileobj(src, f, 1 << 20)
    missing = [n for n in model.files if not (work / n).is_file()]
    if missing:
        raise ModelUnavailable(f"{model.name}: archive lacks {', '.join(missing)}")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()
