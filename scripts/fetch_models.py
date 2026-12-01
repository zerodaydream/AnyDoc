"""Fetch the speech models into ASR_MODEL_DIR ahead of the first audio upload (~520 MB). Safe to re-run.
Usage: uv run python -m scripts.fetch_models"""

from backend.transcription import models


def main() -> None:
    for m in (models.VAD, models.SEGMENTATION, models.EMBEDDING, models.PARAKEET):
        folder = models.ensure(m, lambda m: print(f"Fetching {m.name} ({m.size_mb} MB)…", flush=True))
        print(f"{m.name}: {folder}")


if __name__ == "__main__":
    main()
