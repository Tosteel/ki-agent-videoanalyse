import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException
from openai import OpenAI
from pydantic import BaseModel, Field

from . import main as core
from .auth import get_current_user
from .worker import process_json_batch_job

load_dotenv()

router = APIRouter()


class VideoJsonBatchJobRequest(BaseModel):
    class AddColumnSpec(BaseModel):
        name: str
        type: str = "string"
        description: str = ""

    class TableSpec(BaseModel):
        delimiter: str = ","
        columns: List[core.ColumnSpec] = Field(default_factory=list)

    prompt: str
    url_column: Optional[str] = None
    table: Optional[TableSpec] = None
    batches: Optional[int] = None
    count: Optional[int] = None
    rows: List[Dict[str, Any]]
    text: Optional[str] = None
    add_columns: Optional[List[AddColumnSpec]] = None
    add: Optional[List[AddColumnSpec]] = None
    num_thumbnails: Optional[int] = None
    use_scene_detection: Optional[bool] = None


class AnalyzeJsonSyncPromptRequest(BaseModel):
    prompt: str


def _build_json_batch_payload(req: VideoJsonBatchJobRequest) -> tuple[Dict[str, Any], str, List[core.ColumnSpec]]:
    if not req.rows:
        raise HTTPException(status_code=400, detail="'rows' must not be empty")

    url_column = req.url_column or "URL"
    add_specs = req.add_columns if req.add_columns is not None else req.add
    if not add_specs:
        raise HTTPException(status_code=400, detail="Provide 'add_columns' or 'add'")

    if req.table is not None:
        table_data = req.table.model_dump()
        table_delimiter = req.table.delimiter or ","
    else:
        first_row = req.rows[0] if isinstance(req.rows[0], dict) else {}
        inferred_cols = [{"name": str(k), "description": ""} for k in first_row.keys()]
        table_data = {"delimiter": ",", "columns": inferred_cols}
        table_delimiter = ","

    payload: Dict[str, Any] = {
        "prompt": req.prompt,
        "url_column": url_column,
        "table": table_data,
        "batches": req.batches,
        "count": req.count,
        "rows": req.rows,
        "text": req.text,
        "add_columns": [c.model_dump() for c in add_specs],
    }
    columns = [core.ColumnSpec(name=c.name, description=c.description) for c in add_specs]
    return payload, table_delimiter, columns


def _resolve_json_job_runtime_options(req: VideoJsonBatchJobRequest) -> tuple[Optional[int], bool]:
    num_thumbnails = req.num_thumbnails
    use_scene_detection = bool(req.use_scene_detection) if req.use_scene_detection is not None else False
    if num_thumbnails is not None and num_thumbnails < 1:
        raise HTTPException(status_code=400, detail="'num_thumbnails' must be >= 1 when provided")
    return num_thumbnails, use_scene_detection


def _normalize_url(url: str) -> str:
    u = url.strip()
    if u.startswith("www."):
        return f"https://{u}"
    return u


@router.post("/video/analyze_json", response_model=core.JobCreatedResponse)
async def analyze_video_json(
    req: VideoJsonBatchJobRequest,
    user_id: str = Depends(get_current_user),
):
    user_input_dir = core.DATA_DIR / user_id / "input"
    user_input_dir.mkdir(parents=True, exist_ok=True)
    tmp_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    json_path = user_input_dir / f"{tmp_id}.json"

    payload, csv_delimiter, columns = _build_json_batch_payload(req)
    num_thumbnails, use_scene_detection = _resolve_json_job_runtime_options(req)

    try:
        with json_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}")

    job_id = core._create_job(
        user_id=user_id,
        job_type="json_batch",
        input_data={
            "json_path": str(json_path),
            "url_column": payload["url_column"],
            "prompt": req.prompt,
        },
        columns=columns,
        csv_delimiter=csv_delimiter,
        num_thumbnails=num_thumbnails,
        use_scene_detection=use_scene_detection,
    )

    new_json_path = user_input_dir / f"{job_id}.json"
    try:
        json_path.rename(new_json_path)
        job = core._load_job(job_id)
        job["input"]["json_path"] = str(new_json_path)
        core._save_job(core._job_path(job_id), job)
    except Exception as exc:
        core.logger.warning("Could not rename JSON to job_id: %s", exc)

    return core.JobCreatedResponse(job_id=job_id, status="queued")


@router.post("/video/analyze_json_sync")
def analyze_video_json_sync(
    req: VideoJsonBatchJobRequest,
    user_id: str = Depends(get_current_user),
):
    user_input_dir = core.DATA_DIR / user_id / "input"
    user_input_dir.mkdir(parents=True, exist_ok=True)
    tmp_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    json_path = user_input_dir / f"{tmp_id}.json"

    payload, csv_delimiter, columns = _build_json_batch_payload(req)
    num_thumbnails, use_scene_detection = _resolve_json_job_runtime_options(req)

    try:
        with json_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}")

    job_id = core._create_job(
        user_id=user_id,
        job_type="json_batch",
        input_data={
            "json_path": str(json_path),
            "url_column": payload["url_column"],
            "prompt": req.prompt,
        },
        columns=columns,
        csv_delimiter=csv_delimiter,
        num_thumbnails=num_thumbnails,
        use_scene_detection=use_scene_detection,
        status="running",
    )

    new_json_path = user_input_dir / f"{job_id}.json"
    try:
        json_path.rename(new_json_path)
        job = core._load_job(job_id)
        job["input"]["json_path"] = str(new_json_path)
        core._save_job(core._job_path(job_id), job)
    except Exception as exc:
        core.logger.warning("Could not rename JSON to job_id: %s", exc)
        job = core._load_job(job_id)

    process_json_batch_job(core._job_path(job_id), job)

    final_job = core._load_job(job_id)
    if final_job.get("status") != "finished":
        err = final_job.get("output", {}).get("error_message") or "analyze_json_sync failed"
        raise HTTPException(status_code=500, detail=err)

    result_path_str = final_job.get("output", {}).get("result_json")
    if not result_path_str:
        raise HTTPException(status_code=500, detail="No JSON result produced")
    result_path = Path(result_path_str)
    if not result_path.exists():
        raise HTTPException(status_code=500, detail="JSON result file missing")

    with result_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _build_analyze_json_sync_request_from_prompt(prompt: str, user_id: str) -> Dict[str, Any]:
    try:
        client = OpenAI()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "OpenAI client not configured. "
                "Set OPENAI_API_KEY (e.g. in server/.env) and restart the API server."
            ),
        ) from exc

    detected_urls = [_normalize_url(u) for u in re.findall(r"(https?://[^\s,;]+|www\.[^\s,;]+)", prompt, flags=re.IGNORECASE)]

    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "prompt": {"type": "string"},
            "url_column": {"type": "string"},
            "rows": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "URL": {"type": "string"},
                        "Videotitel": {"type": "string"},
                    },
                    "required": ["URL", "Videotitel"],
                },
            },
            "add": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                    },
                    "required": ["name", "description"],
                },
            },
            "text": {"type": "string"},
            "num_thumbnails": {"type": ["integer", "null"]},
            "use_scene_detection": {"type": ["boolean", "null"]},
        },
        "required": [
            "prompt",
            "url_column",
            "rows",
            "add",
            "text",
            "num_thumbnails",
            "use_scene_detection",
        ],
    }

    system_prompt = (
        "Erzeuge aus dem Nutzerprompt ein valides Request-JSON für /video/analyze_json_sync. "
        "Nutze Structured Output strikt nach Schema. "
        "Leite die Ausgabespalten in 'add' eigenständig aus dem Prompt ab und liefere mindestens eine Spalte. "
        "Wenn der Nutzer ungenau ist, ergänze proaktiv sinnvolle Analyse-Spalten, die über Titel/URL hinausgehen "
        "(z. B. Zusammenfassung, Zielgruppe, Kernbotschaft, Stärken/Schwächen, Relevanz). "
        "Bevorzuge inhaltliche Analysefelder statt Metadaten-Felder. "
        "num_thumbnails und use_scene_detection sind optional und sollen nur gesetzt werden, "
        "wenn der Nutzer sie explizit vorgibt."
    )
    user_prompt = (
        f"user_id={user_id}\n"
        f"prompt:\n{prompt}\n\n"
        f"detected_urls={json.dumps(detected_urls, ensure_ascii=False)}"
    )

    try:
        resp = client.responses.create(
            model="gpt-4o-mini",
            input=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "analyze_json_sync_request",
                    "schema": schema,
                    "strict": True,
                }
            },
        )
        generated = json.loads(resp.output_text)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Structured-output generation failed: {exc}")

    if not isinstance(generated, dict):
        raise HTTPException(status_code=500, detail="Structured output is not an object")

    generated["prompt"] = str(generated.get("prompt") or prompt).strip()
    generated["url_column"] = str(generated.get("url_column") or "URL").strip() or "URL"

    rows = generated.get("rows")
    if not isinstance(rows, list):
        rows = []
    cleaned_rows: List[Dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        norm = {str(k): ("" if v is None else str(v)) for k, v in row.items()}
        if generated["url_column"] in norm:
            norm[generated["url_column"]] = _normalize_url(norm[generated["url_column"]])
        cleaned_rows.append(norm)

    if not cleaned_rows and detected_urls:
        cleaned_rows = [{generated["url_column"]: u} for u in detected_urls]
    if not cleaned_rows:
        raise HTTPException(status_code=400, detail="No video URLs could be derived from prompt")

    # Store the complete rows payload as a JSON string in text.
    generated["text"] = json.dumps(cleaned_rows, ensure_ascii=False)

    add = generated.get("add")
    if isinstance(add, list) and add:
        clean_add: List[Dict[str, str]] = []
        for item in add:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            desc = str(item.get("description") or "").strip()
            if name:
                clean_add.append({"name": name, "description": desc})
        add = clean_add
    else:
        add = []

    if not add:
        raise HTTPException(
            status_code=400,
            detail="No analysis columns provided by model.",
        )

    generated["rows"] = cleaned_rows
    generated["add"] = add
    if "num_thumbnails" in generated:
        try:
            val = int(generated["num_thumbnails"])
            if val < 1:
                generated.pop("num_thumbnails", None)
            else:
                generated["num_thumbnails"] = val
        except Exception:
            generated.pop("num_thumbnails", None)
    if "use_scene_detection" in generated and generated["use_scene_detection"] is not None:
        generated["use_scene_detection"] = bool(generated["use_scene_detection"])

    return generated


@router.post("/video/build_analyze_json_sync_request")
def build_analyze_json_sync_request(
    req: AnalyzeJsonSyncPromptRequest,
    user_id: str = Depends(get_current_user),
):
    return _build_analyze_json_sync_request_from_prompt(req.prompt, user_id)


@router.post("/video/analyze_json_sync_from_prompt")
def analyze_json_sync_from_prompt(
    req: AnalyzeJsonSyncPromptRequest,
    user_id: str = Depends(get_current_user),
):
    generated = _build_analyze_json_sync_request_from_prompt(req.prompt, user_id)
    parsed_req = VideoJsonBatchJobRequest.model_validate(generated)
    return analyze_video_json_sync(parsed_req, user_id)
