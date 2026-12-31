"""Where the app keeps run files: writable everywhere, including serverless."""
from __future__ import annotations

import os


def data_dir(root: str) -> str:
    d = os.environ.get("QATAF_DATA_DIR")
    if not d:
        d = os.path.join("/tmp", "qataf-data") if os.environ.get("VERCEL") else os.path.join(root, "data")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = os.path.join("/tmp", "qataf-data")
        os.makedirs(d, exist_ok=True)
    return d
