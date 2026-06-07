# server/main.py
#python -m uvicorn server.main:app --host 0.0.0.0 --port 8003

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any, Literal, Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .auth import get_current_user

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
JOBS_DIR = BASE_DIR / "jobs"
DATA_DIR.mkdir(parents=True, exist_ok=True)
JOBS_DIR.mkdir(parents=True, exist_ok=True)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _job_path(job_id: str) -> Path:
    return JOBS_DIR / f"job_{job_id}.json"


def _save_job(path: Path, job: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(job, f, indent=2, ensure_ascii=False)


def _load_job(job_id: str) -> Dict[str, Any]:
    path = _job_path(job_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Job not found")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _ensure_job_belongs_to_user(job: Dict[str, Any], user_id: str) -> None:
    if job.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="Forbidden")


class ColumnSpec(BaseModel):
    name: str
    description: str = ""


class VideoLinkJobRequest(BaseModel):
    video_url: str
    prompt: str
    columns: List[ColumnSpec]
    csv_delimiter: str = ","
    num_thumbnails: int = 12
    use_scene_detection: bool = False


class JobCreatedResponse(BaseModel):
    job_id: str
    status: str


app = FastAPI(title="KI-Agent Videoanalyse API")


def _create_job(
    *,
    user_id: str,
    job_type: Literal["single_video", "csv_batch", "json_batch"],
    input_data: Dict[str, Any],
    columns: List[ColumnSpec],
    csv_delimiter: str = ",",
    num_thumbnails: Optional[int] = 12,
    use_scene_detection: bool = False,
    status: Literal["queued", "running"] = "queued",
) -> str:
    job_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    job_path = _job_path(job_id)

    job: Dict[str, Any] = {
        "job_id": job_id,
        "user_id": user_id,
        "type": job_type,
        "status": status,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "input": input_data,
        "config": {
            "max_file_size_mb": 50,
            "columns": [c.model_dump() for c in columns],
            "csv_delimiter": csv_delimiter,
            "num_thumbnails": num_thumbnails,
            "use_scene_detection": use_scene_detection,
            "progress": {
                "current": 0,
                "total": None,
            },
        },
        "output": {
            "result_csv": None,
            "result_json": None,
            "thumbnails": [],
            "error_message": None,
        },
    }

    _save_job(job_path, job)
    logger.info("Created job %s type=%s user=%s", job_id, job_type, user_id)
    return job_id


@app.post("/video/analyze_link", response_model=JobCreatedResponse)
def analyze_video_link(
    req: VideoLinkJobRequest,
    user_id: str = Depends(get_current_user),
):
    job_id = _create_job(
        user_id=user_id,
        job_type="single_video",
        input_data={
            "video_url": req.video_url,
            "prompt": req.prompt,
        },
        columns=req.columns,
        csv_delimiter=req.csv_delimiter,
        num_thumbnails=req.num_thumbnails,
        use_scene_detection=req.use_scene_detection,
    )
    return JobCreatedResponse(job_id=job_id, status="queued")


@app.post("/video/analyze_csv", response_model=JobCreatedResponse)
async def analyze_video_csv(
    file: UploadFile = File(...),
    url_column: str = Form(...),
    prompt: str = Form(...),
    columns_json: str = Form(...),
    delimiter: str = Form(","),
    num_thumbnails: int = Form(12),
    use_scene_detection: bool = Form(False),
    user_id: str = Depends(get_current_user),
):
    try:
        cols_data = json.loads(columns_json)
        columns = [ColumnSpec(**c) for c in cols_data]
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid columns_json")

    # Input-CSV unter data/<user_id>/input speichern
    user_input_dir = DATA_DIR / user_id / "input"
    user_input_dir.mkdir(parents=True, exist_ok=True)
    tmp_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    csv_path = user_input_dir / f"{tmp_id}.csv"

    content = await file.read()
    with csv_path.open("wb") as f:
        f.write(content)

    job_id = _create_job(
        user_id=user_id,
        job_type="csv_batch",
        input_data={
            "csv_path": str(csv_path),
            "url_column": url_column,
            "prompt": prompt,
        },
        columns=columns,
        csv_delimiter=delimiter,
        num_thumbnails=num_thumbnails,
        use_scene_detection=use_scene_detection,
    )

    # CSV-Datei auf Job-ID umbenennen
    new_csv_path = user_input_dir / f"{job_id}.csv"
    try:
        csv_path.rename(new_csv_path)
        job = _load_job(job_id)
        job["input"]["csv_path"] = str(new_csv_path)
        _save_job(_job_path(job_id), job)
    except Exception as exc:
        logger.warning("Could not rename CSV to job_id: %s", exc)

    return JobCreatedResponse(job_id=job_id, status="queued")


from .llm_request import router as llm_request_router
app.include_router(llm_request_router)


@app.get("/job_status/{job_id}")
def job_status(
    job_id: str,
    user_id: str = Depends(get_current_user),
):
    job = _load_job(job_id)
    _ensure_job_belongs_to_user(job, user_id)
    progress = job.get("config", {}).get("progress", {})
    output = job.get("output", {})
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "job_type": job["type"],
        "progress_current": progress.get("current"),
        "progress_total": progress.get("total"),
        "error_message": output.get("error_message"),
    }


@app.get("/download/{job_id}")
def download_result(
    job_id: str,
    user_id: str = Depends(get_current_user),
):
    job = _load_job(job_id)
    _ensure_job_belongs_to_user(job, user_id)
    output_cfg = job.get("output", {})
    result_json_str: Optional[str] = output_cfg.get("result_json")
    result_csv_str: Optional[str] = output_cfg.get("result_csv")

    result_path_str = result_json_str or result_csv_str
    if not result_path_str:
        raise HTTPException(status_code=404, detail="No result file")
    result_path = Path(result_path_str)
    if not result_path.exists():
        raise HTTPException(status_code=404, detail="Result file not found")

    if result_json_str:
        media_type = "application/json"
    else:
        media_type = "text/csv"

    return FileResponse(
        result_path,
        media_type=media_type,
        filename=result_path.name,
    )


@app.get("/thumbnail/{job_id}/{index}")
def get_thumbnail(
    job_id: str,
    index: int,
    user_id: str = Depends(get_current_user),
):
    job = _load_job(job_id)
    _ensure_job_belongs_to_user(job, user_id)

    thumbs = job.get("output", {}).get("thumbnails", [])
    if not thumbs:
        raise HTTPException(status_code=404, detail="No thumbnails stored for this job")

    idx = index - 1
    if not (0 <= idx < len(thumbs)):
        raise HTTPException(status_code=404, detail="Thumbnail index out of range")

    thumb_path = Path(thumbs[idx])
    if not thumb_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found")

    return FileResponse(
        thumb_path,
        media_type="image/jpeg",
        filename=thumb_path.name,
    )


@app.get("/health")
def health():
    return {"status": "ok"}
