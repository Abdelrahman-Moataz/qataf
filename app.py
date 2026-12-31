"""Qataf web app: one page, one job at a time, Excel at the end."""
from __future__ import annotations

import datetime as dt
import os
import threading
import traceback
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from qataf import export, fetch, llm, pipeline, store

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
os.makedirs(DATA, exist_ok=True)

SYNC = os.environ.get("QATAF_SYNC", "").strip() in ("1", "true", "yes")
app = FastAPI(title="Qataf")
WEB_DIR = os.path.join(ROOT, "web")
if os.path.isdir(WEB_DIR):
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

JOBS: dict[str, dict] = {}
LOCK = threading.Lock()


class RunRequest(BaseModel):
    input: str
    fields: list[str] | None = None
    max_pages: int = 5
    use_llm: bool = True
    render_js: bool = True


class ExportRequest(BaseModel):
    query: str = "Data"
    columns: list[str]
    rows: list[dict]


def _worker(job_id: str, req: RunRequest) -> None:
    lines: list[str] = []

    def log(msg: str) -> None:
        lines.append(f"{dt.datetime.now().strftime('%H:%M:%S')}  {msg}")
        with LOCK:
            JOBS[job_id]["log"] = list(lines)
        store.update(job_id, log=__import__("json").dumps(lines, ensure_ascii=False))

    try:
        result = pipeline.run_sync(
            req.input, req.fields or None, max_pages=req.max_pages,
            use_llm=req.use_llm, render_js=req.render_js, log=log
        )
        with LOCK:
            JOBS[job_id].update(
                status="done",
                rows=result["rows"],
                columns=result["columns"],
                sources=result["sources"],
                strategies=result["strategies"],
                xlsx=result["xlsx"],
                seconds=result["seconds"],
            )
        store.update(
            job_id, status="done", rows=len(result["rows"]), xlsx=result["xlsx"],
            sources=__import__("json").dumps(result["sources"]),
        )
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        with LOCK:
            JOBS[job_id].update(status="error", error=f"{type(exc).__name__}: {exc}")
        store.update(job_id, status="error", error=f"{type(exc).__name__}: {exc}")


@app.get("/")
def index():
    page = os.path.join(WEB_DIR, "index.html")
    if not os.path.exists(page):
        return JSONResponse({"error": "web/index.html missing"}, status_code=500)
    return FileResponse(page)


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "llm": llm.available(),
        "model": llm.MODEL,
        "mode": "sync" if SYNC else "job",
        "chrome": bool(fetch.chrome_path()),
    }


@app.post("/api/run-sync")
def run_sync_endpoint(req: RunRequest):
    """Same work, answered in one response. For hosts that stop the process after it."""
    if not req.input.strip():
        raise HTTPException(400, "اكتب لينك أو جملة الأول")
    lines: list[str] = []
    try:
        result = pipeline.run_sync(
            req.input, req.fields or None, max_pages=min(req.max_pages, 4),
            use_llm=req.use_llm, render_js=req.render_js,
            log=lambda m: lines.append(m),
        )
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return JSONResponse({"status": "error", "error": f"{type(exc).__name__}: {exc}",
                             "log": lines}, status_code=200)
    return {
        "status": "done",
        "rows": result["rows"],
        "columns": result["columns"],
        "sources": result["sources"],
        "strategies": result["strategies"],
        "seconds": result["seconds"],
        "log": lines,
    }


@app.post("/api/run")
def start_run(req: RunRequest):
    if not req.input.strip():
        raise HTTPException(400, "اكتب لينك أو جملة الأول")
    job_id = uuid.uuid4().hex[:12]
    with LOCK:
        JOBS[job_id] = {"id": job_id, "status": "running", "log": [], "rows": [], "columns": []}
    store.create(job_id, req.input.strip(), req.fields or [])
    threading.Thread(target=_worker, args=(job_id, req), daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/job/{job_id}")
def job_state(job_id: str):
    with LOCK:
        job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "مفيش الشغلانة دي")
    return JSONResponse(job)


@app.get("/api/job/{job_id}/xlsx")
def job_xlsx(job_id: str):
    with LOCK:
        job = JOBS.get(job_id)
    path = (job or {}).get("xlsx") or ""
    if not path or not os.path.exists(path):
        raise HTTPException(404, "الملف لسه مش جاهز")
    return FileResponse(path, filename=os.path.basename(path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.post("/api/export")
def export_edited(req: ExportRequest):
    if not req.rows:
        raise HTTPException(400, "مفيش صفوف")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(DATA, f"qataf-{stamp}.xlsx")
    meta = {
        "query": req.query,
        "title": req.query[:28] or "Data",
        "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sources": sorted({str(r.get("source_page", "")) for r in req.rows if r.get("source_page")}),
    }
    export.build(req.rows, req.columns, meta, path)
    # the bytes go back in this same response: no second request, no shared disk
    return FileResponse(path, filename=os.path.basename(path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/file/{name}")
def get_file(name: str):
    if "/" in name or not name.endswith(".xlsx"):
        raise HTTPException(400, "اسم ملف غلط")
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        raise HTTPException(404, "الملف مش موجود")
    return FileResponse(path, filename=name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/history")
def history():
    return {"runs": store.recent(20)}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), log_level="info")
