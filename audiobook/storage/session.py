"""Session-scoped temporary storage for Streamlit uploads."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path


class JobStorage:
    def __init__(self):
        self._temporary_directory = tempfile.TemporaryDirectory(prefix="audiobook-mvp-")
        self.root = Path(self._temporary_directory.name)

    def save_bytes(self, name: str, content: bytes) -> Path:
        # Keep the stem for the alignment stage, but never let one upload
        # overwrite an already-ingested file with the same visible name.
        safe_name = Path(name.replace("\\", "/")).name
        if safe_name in ("", ".", ".."):
            safe_name = "upload.bin"
        folder = Path(tempfile.mkdtemp(prefix="upload-", dir=self.root))
        destination = folder / safe_name
        try:
            destination.write_bytes(content)
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return destination

    def clear(self) -> None:
        self._temporary_directory.cleanup()

    def __del__(self):
        try:
            self._temporary_directory.cleanup()
        except Exception:
            pass
