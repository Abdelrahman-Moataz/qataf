"""Qataf web app: one page, one job at a time, Excel at the end."""
from __future__ import annotations

import base64
import datetime as dt
import io
import os
import urllib.parse
import zipfile
import threading
import traceback
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from qataf import export, fetch, learn, llm, paths, pipeline, recipes, saved, store

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = paths.data_dir(ROOT)

SYNC = os.environ.get("QATAF_SYNC", "").strip() in ("1", "true", "yes")
app = FastAPI(title="Qataf")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["content-disposition"],
)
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
    thumbnails: bool = False
    paginate: bool = True
    detail: bool = False
    detail_limit: int = 12
    signed_in: bool = False


class ExportRequest(BaseModel):
    query: str = "Data"
    columns: list[str]
    rows: list[dict]
    thumbnails: bool = False


class SavedRequest(BaseModel):
    query: str
    cadence: str = "daily"
    fields: list[str] | None = None
    max_pages: int = 4
    use_llm: bool = True
    render_js: bool = True


class RestoreItem(BaseModel):
    query: str
    cadence: str = "daily"
    fields: list[str] | None = None
    options: dict = {}
    snapshot: list[dict] = []
    last_run: str = ""


class RestoreRequest(BaseModel):
    items: list[RestoreItem]


class SavedPatch(BaseModel):
    query: str | None = None
    cadence: str | None = None


class LearnRequest(BaseModel):
    url: str


class RecipeRequest(BaseModel):
    url: str = ""
    domain: str = ""
    name: str = ""
    fields: dict


class PreviewRequest(BaseModel):
    url: str
    fields: dict


class CompareRequest(BaseModel):
    previous: list[dict]
    current: list[dict]


class ZipRequest(BaseModel):
    rows: list[dict]
    limit: int = 200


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
        raise HTTPException(400, "Type a link or a phrase first")
    lines: list[str] = []
    try:
        result = pipeline.run_sync(
            req.input, req.fields or None, max_pages=min(req.max_pages, 4),
            use_llm=req.use_llm, render_js=req.render_js,
            log=lambda m: lines.append(m), thumbnails=req.thumbnails,
            paginate=req.paginate, detail=req.detail,
            detail_limit=min(req.detail_limit, 20), signed_in=req.signed_in,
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
        raise HTTPException(400, "Type a link or a phrase first")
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
        raise HTTPException(404, "No such job")
    return JSONResponse(job)


@app.get("/api/job/{job_id}/xlsx")
def job_xlsx(job_id: str):
    with LOCK:
        job = JOBS.get(job_id)
    path = (job or {}).get("xlsx") or ""
    if not path or not os.path.exists(path):
        raise HTTPException(404, "The file is not ready yet")
    return FileResponse(path, filename=os.path.basename(path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.post("/api/export")
def export_edited(req: ExportRequest):
    if not req.rows:
        raise HTTPException(400, "No rows")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(DATA, f"qataf-{stamp}.xlsx")
    meta = {
        "query": req.query,
        "title": req.query[:28] or "Data",
        "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sources": sorted({str(r.get("source_page", "")) for r in req.rows if r.get("source_page")}),
        "thumbnails": req.thumbnails,
    }
    export.build(req.rows, req.columns, meta, path)
    # the bytes go back in this same response: no second request, no shared disk
    return FileResponse(path, filename=os.path.basename(path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.on_event("startup")
def _start_scheduler() -> None:
    """On his own machine the saved runs fire by themselves; a serverless host stops the process."""
    if not os.environ.get("VERCEL"):
        from qataf import scheduler
        scheduler.start()


@app.post("/api/learn/read")
def learn_read(req: LearnRequest):
    """Fetch the page once and say what it would pull, so he can mark it by hand."""
    import httpx

    url = req.url.strip()
    if not url.startswith("http"):
        url = "https://" + url
    try:
        resp = httpx.get(url, follow_redirects=True, timeout=25,
                         headers={"User-Agent": "Qataf/1.0 (+open source scraper)"})
        html = resp.text
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Could not open that page: {type(exc).__name__}") from exc
    if resp.status_code != 200 or not html:
        raise HTTPException(400, f"The page answered {resp.status_code}")
    out = learn.read(html, url)
    out["domain"] = recipes.domain_of(url)
    out["existing"] = bool(recipes.for_domain(url))
    return out


@app.post("/api/learn/preview")
def learn_preview(req: PreviewRequest):
    import httpx

    url = req.url.strip()
    if not url.startswith("http"):
        url = "https://" + url
    try:
        resp = httpx.get(url, follow_redirects=True, timeout=25,
                         headers={"User-Agent": "Qataf/1.0 (+open source scraper)"})
        html = resp.text
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Could not open that page: {type(exc).__name__}") from exc
    rows = learn.extract(html, url, req.fields)
    if not rows:
        return {"rows": [], "total": 0,
                "note": "That recipe matches nothing on this page. Nothing was saved."}
    return {"rows": rows[:6], "total": len(rows), "columns": list(rows[0].keys())}


@app.get("/api/recipes")
def recipes_list():
    return {"recipes": recipes.all_recipes()}


@app.post("/api/recipes")
def recipes_save(req: RecipeRequest):
    if not req.fields:
        raise HTTPException(400, "Mark at least one field first")
    domain = recipes.domain_of(req.url) or req.domain.strip().lower()
    if not domain:
        raise HTTPException(400, "Which site is this recipe for?")
    item = recipes.save(domain, req.name or domain, req.fields)
    return item


@app.patch("/api/recipes/{recipe_id}")
def recipes_patch(recipe_id: str, req: RecipeRequest):
    item = recipes.update(recipe_id, req.name or None, req.fields or None)
    if not item:
        raise HTTPException(404, "No such recipe")
    return item


@app.delete("/api/recipes/{recipe_id}")
def recipes_delete(recipe_id: str):
    if not recipes.delete(recipe_id):
        raise HTTPException(404, "No such recipe")
    return {"deleted": True}


@app.get("/api/saved")
def saved_list():
    return {"saved": saved.all_saved(), "scheduler": not bool(os.environ.get("VERCEL"))}


@app.post("/api/saved")
def saved_create(req: SavedRequest):
    if not req.query.strip():
        raise HTTPException(400, "Type the query you want to save")
    item = saved.create(req.query, req.cadence, req.fields or [],
                        {"max_pages": req.max_pages, "use_llm": req.use_llm, "render_js": req.render_js})
    item.pop("snapshot", None)
    return item


@app.post("/api/saved/restore")
def saved_restore(req: RestoreRequest):
    """A serverless host forgets its disk, so the browser hands the saved runs back."""
    have = {item["query"] for item in saved.all_saved()}
    made = 0
    for it in req.items[:50]:
        if it.query in have:
            continue
        item = saved.create(it.query, it.cadence, it.fields or [], it.options or {})
        if it.snapshot:
            saved.set_snapshot(item["id"], it.snapshot, it.last_run)
        made += 1
    return {"restored": made}


@app.patch("/api/saved/{saved_id}")
def saved_patch(saved_id: str, req: SavedPatch):
    item = saved.update(saved_id, req.query, req.cadence)
    if not item:
        raise HTTPException(404, "No such saved run")
    item.pop("snapshot", None)
    return item


@app.delete("/api/saved/{saved_id}")
def saved_delete(saved_id: str):
    if not saved.delete(saved_id):
        raise HTTPException(404, "No such saved run")
    return {"deleted": True}


@app.get("/api/saved/{saved_id}/diff")
def saved_diff(saved_id: str):
    item = saved.get(saved_id)
    if not item:
        raise HTTPException(404, "No such saved run")
    return {"saved": {k: v for k, v in item.items() if k != "snapshot"}, "diff": saved.last_diff(saved_id)}


@app.post("/api/saved/{saved_id}/run")
def saved_run(saved_id: str):
    item = saved.get(saved_id)
    if not item:
        raise HTTPException(404, "No such saved run")
    options = item.get("options") or {}
    lines: list[str] = []
    try:
        result = pipeline.run_sync(
            item["query"], item.get("fields") or None,
            max_pages=int(options.get("max_pages", 4)),
            use_llm=bool(options.get("use_llm", True)),
            render_js=bool(options.get("render_js", True)),
            log=lines.append,
        )
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return JSONResponse({"status": "error", "error": f"{type(exc).__name__}: {exc}", "log": lines},
                            status_code=200)
    change = saved.record_run(saved_id, result["rows"])
    return {"status": "done", "rows": result["rows"], "columns": result["columns"],
            "sources": result["sources"], "seconds": result["seconds"],
            "diff": change, "log": lines}


@app.post("/api/compare")
def compare_runs(req: CompareRequest):
    """Any two runs of the same query: new rows, gone rows, changed values."""
    return saved.compare(req.previous, req.current)


@app.post("/api/zip")
def zip_images(req: ZipRequest):
    """Every picture in the table, in one zip, with an honest count of what failed."""
    urls: list[str] = []
    seen: set[str] = set()
    for row in req.rows:
        for key in ("image", "gallery"):
            for piece in str(row.get(key) or "").split(","):
                u = piece.strip()
                if u.startswith("http") and u not in seen:
                    seen.add(u)
                    urls.append(u)
    urls = urls[: max(1, min(req.limit, 500))]
    if not urls:
        raise HTTPException(400, "No image links in this table")
    import httpx

    buf = io.BytesIO()
    got = failed = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        with httpx.Client(follow_redirects=True, timeout=20) as client:
            for i, u in enumerate(urls, start=1):
                try:
                    resp = client.get(u, headers={"User-Agent": "Qataf/1.0"})
                    if resp.status_code != 200 or not resp.content:
                        failed += 1
                        continue
                    name = os.path.basename(urllib.parse.urlparse(u).path) or "image.jpg"
                    z.writestr(f"{i:03d}-{name}", resp.content)
                    got += 1
                except Exception:
                    failed += 1
    if not got:
        raise HTTPException(400, f"No image could be downloaded ({failed} links failed)")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return {
        "zip_b64": base64.b64encode(buf.getvalue()).decode(),
        "filename": f"qataf-images-{stamp}.zip",
        "images": got,
        "failed": failed,
    }


@app.get("/api/file/{name}")
def get_file(name: str):
    if "/" in name or not name.endswith(".xlsx"):
        raise HTTPException(400, "Bad file name")
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        raise HTTPException(404, "File not found")
    return FileResponse(path, filename=name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/history")
def history():
    return {"runs": store.recent(20)}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), log_level="info")
