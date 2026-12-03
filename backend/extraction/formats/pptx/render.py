"""Render a deck to PDF with LibreOffice headless, hidden slides included (ADR-0012, evidence D18).

Each call uses its own throwaway profile and output folder, a timeout, and no shell. Any failure returns None with a
reason: the deck is still read from OOXML, only the rendered view is missing.
"""

import os
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from backend.core.config import get_settings

# JSON filter options (verified on LibreOffice 26.8.3): export hidden slides too, so PDF page i is slide i.
_FILTER = 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
_MAC_APP = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")


@dataclass(slots=True)
class Rendered:
    pdf: bytes | None
    reason: str  # "" when rendered; else why not, for metadata and logs (never document content)
    engine: str = ""


def soffice_path() -> str | None:
    configured = get_settings().soffice_path
    if configured:
        return configured if Path(configured).is_file() else None
    found = shutil.which("soffice") or shutil.which("libreoffice")
    return found or (str(_MAC_APP) if _MAC_APP.is_file() else None)


def render_pdf(path: Path) -> Rendered:
    binary = soffice_path()
    if binary is None:
        return Rendered(None, "renderer_missing")
    timeout = get_settings().pptx_render_timeout_s
    with tempfile.TemporaryDirectory(prefix="everydoc-pptx-") as tmp:
        work = Path(tmp)
        src = work / "deck.pptx"  # a fixed name: the upload's name never reaches the command line
        shutil.copyfile(path, src)
        cmd = [
            binary,
            "--headless",
            "--norestore",
            "--nologo",
            "--nolockcheck",
            f"-env:UserInstallation={(work / 'profile').as_uri()}",
            "--convert-to",
            _FILTER,
            "--outdir",
            str(work / "out"),
            str(src),
        ]
        try:
            # Own process group: soffice starts soffice.bin, and a timeout must stop both.
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                cmd, cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
            )
        except OSError:
            return Rendered(None, "renderer_failed")
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return Rendered(None, "render_timeout")
        out = work / "out" / "deck.pdf"
        if not out.is_file() or out.stat().st_size == 0:
            return Rendered(None, "renderer_failed")
        return Rendered(out.read_bytes(), "", engine=Path(binary).name)
