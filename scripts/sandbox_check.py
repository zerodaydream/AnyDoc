"""Read each file through its format's sandbox budget (timeout + memory cap) and report time, peak memory and outcome.
Used to check that real extraction fits the limits on Linux, where RLIMIT_AS is enforced.
Usage: python -m scripts.sandbox_check FILE_OR_DIR..."""

import resource
import sys
import tempfile
import time
from pathlib import Path

from backend.core.config import get_settings
from backend.document_ir.models import ExtractLimits
from backend.extraction.registry import budget, detect
from backend.extraction.sandbox import run_sandboxed


def check(path: Path) -> bool:
    s = get_settings()
    with path.open("rb") as f:
        head = f.read(8192)
    try:
        handler = detect(path.name, head)
    except Exception as e:  # unsupported file: report and move on
        print(f"{path.name}: not detected ({e})")
        return False
    timeout_s, mem_mb = budget(handler)
    before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="everydoc-check-") as work:
        limits = ExtractLimits(max_pages=s.max_pages, max_chars=s.max_text_chars, out_dir=work)
        try:
            result = run_sandboxed(handler.extract, path, limits, timeout_s=timeout_s, mem_mb=mem_mb)
            outcome, ok = f"ok, {len(result.blocks)} blocks", True
        except Exception as e:  # the outcome is the report
            outcome, ok = f"FAILED {type(e).__name__}: {e}", False
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    peak_mb = peak / (1024 * 1024 if sys.platform == "darwin" else 1024)  # ru_maxrss: bytes on macOS, KiB on Linux
    note = "" if peak > before else " (peak not above an earlier file's)"
    print(
        f"{path.name}: {handler.name}, cap {mem_mb} MB / {timeout_s} s, {time.monotonic() - start:.1f} s, "
        f"peak child RSS {peak_mb:.0f} MB{note}, {outcome}",
        flush=True,
    )
    return ok


def main() -> None:
    files = sorted(
        p for arg in sys.argv[1:] for p in ([Path(arg)] if Path(arg).is_file() else Path(arg).iterdir()) if p.is_file()
    )
    results = [check(p) for p in files]
    print(f"{sum(results)}/{len(results)} read within limits")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
