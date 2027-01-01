"""Runs saved queries when they come due. Only where the process stays alive (his own machine)."""
from __future__ import annotations

import threading
import time
import traceback

from . import pipeline, saved

_started = False


def _run(item: dict) -> None:
    options = item.get("options") or {}
    result = pipeline.run_sync(
        item["query"], item.get("fields") or None,
        max_pages=int(options.get("max_pages", 4)),
        use_llm=bool(options.get("use_llm", True)),
        render_js=bool(options.get("render_js", True)),
    )
    saved.record_run(item["id"], result["rows"])


def _loop(stop: threading.Event) -> None:
    while not stop.wait(60):
        try:
            for item in saved.due_now():
                _run(item)
        except Exception:
            traceback.print_exc()


def start() -> bool:
    global _started
    if _started:
        return False
    _started = True
    threading.Thread(target=_loop, args=(threading.Event(),), daemon=True).start()
    return True
