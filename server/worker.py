# server/worker.py
#python -m server.worker

from __future__ import annotations

import base64
import csv
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Tuple

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
JOBS_DIR = BASE_DIR / "jobs"
DATA_DIR.mkdir(parents=True, exist_ok=True)
JOBS_DIR.mkdir(parents=True, exist_ok=True)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"[{ts}] {msg}", flush=True)


def _save_job(path: Path, job: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(job, f, indent=2, ensure_ascii=False)


def _job_path(job_id: str) -> Path:
    return JOBS_DIR / f"job_{job_id}.json"


def _iter_queued_jobs() -> List[Path]:
    files = sorted(JOBS_DIR.glob("job_*.json"))
    queued: List[Path] = []
    for p in files:
        try:
            with p.open("r", encoding="utf-8") as f:
                job = json.load(f)
            if job.get("status") == "queued":
                queued.append(p)
        except Exception as exc:
            _log(f"Could not read job file {p}: {exc}")
    return queued


def download_video(user_id: str, video_url: str, max_size_mb: int, job_id: str) -> Path:
    """
    Robuster Video-Download:
    - merkt sich Dateien vor dem Download
    - führt yt-dlp aus
    - nimmt anschließend genau die neu hinzugekommene Videodatei
    """
    target_dir = DATA_DIR / user_id / "videos"
    target_dir.mkdir(parents=True, exist_ok=True)

    _log(f"Download video: {video_url}")

    # Zustand VOR dem Download merken
    before_files = set(p for p in target_dir.iterdir() if p.is_file())

    # Eindeutiges Muster, aber wir verlassen uns NICHT auf den Namen
    output_pattern = "%(id)s_%(epoch)06d.%(ext)s"

    cmd = [
        "yt-dlp",
        "--no-warnings",
        "--quiet",
        "-f", "bv*+ba/best",
        "--format-sort", "res:720",
        "--merge-output-format", "mp4",
        "-o", str(target_dir / output_pattern),
        video_url,
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True)

    if proc.returncode != 0:
        _log(f"yt-dlp error: {proc.stderr}")
        raise RuntimeError(f"yt-dlp failed: {proc.stderr}")

    # Zustand NACH dem Download
    after_files = set(p for p in target_dir.iterdir() if p.is_file())

    # Neue Dateien bestimmen
    new_files = [p for p in (after_files - before_files)
                 if p.suffix.lower() not in {".csv", ".txt"}]

    if not new_files:
        raise RuntimeError("Could not determine downloaded file path (no new video file found).")

    # Falls mehrere neue Dateien (z. B. Audio/Video getrennt), nimm die jüngste
    video_path = max(new_files, key=lambda p: p.stat().st_mtime)

    if not video_path.exists():
        raise RuntimeError(f"Download failed: File not found at {video_path}")

    # Dateigröße prüfen
    size_mb = video_path.stat().st_size / (1024 * 1024)
    if size_mb > max_size_mb:
        _log(f"Warning: video larger than {max_size_mb} MB ({size_mb:.1f} MB)")

    return video_path


    raise RuntimeError("Could not determine downloaded file path (even with fallback).")


def fetch_video_title(video_url: str) -> str:
    """Fetches video title via yt-dlp metadata only (no download)."""
    cmd = [
        "yt-dlp",
        "--skip-download",
        "--no-warnings",
        "--quiet",
        "--print", "%(title)s",
        video_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        _log(f"yt-dlp title fetch error: {proc.stderr}")
        return ""
    return proc.stdout.strip()

def has_audio_stream(video_path: Path) -> bool:
    """Prüft per ffprobe, ob mindestens ein Audiostream vorhanden ist."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "a",
        "-show_entries", "stream=index",
        "-of", "csv=p=0",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        _log(f"ffprobe audio check failed: {proc.stderr}")
        return False
    return bool(proc.stdout.strip())


def extract_audio(video_path: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    audio_path = out_dir / f"{video_path.stem}.mp3"
    cmd = [
        "ffmpeg",
        "-y",
        "-i", str(video_path),
        "-vn",
        "-acodec", "libmp3lame",
        "-ar", "44100",
        "-ac", "2",
        str(audio_path),
    ]
    _log(f"Extract audio: {video_path} -> {audio_path}")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg audio extract failed: {proc.stderr}")
    if not audio_path.exists():
        raise RuntimeError("Audio file not created")
    return audio_path


def get_video_duration_seconds(video_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr}")
    return float(proc.stdout.strip())


def extract_thumbnails(
    video_path: Path,
    out_dir: Path,
    num_thumbs: int = 4,
    use_scene_detection: bool = False,
) -> List[Path]:
    """
    Extrahiert Keyframes aus dem Video.

    - use_scene_detection=True: ffmpeg-Scene-Detection (gt(scene,0.3)),
      bis zu num_thumbs Szenenbilder.
    - sonst: gleichmäßig verteilte Timestamps über die Videolänge.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    thumbs: List[Path] = []

    # Szenenwechsel-Erkennung
    if use_scene_detection:
        try:
            _log(f"Extract thumbnails with scene detection: {video_path.name}, num={num_thumbs}")
            pattern = out_dir / f"{video_path.stem}_scene_%02d.jpg"
            filter_expr = "select='gt(scene,0.3)',scale=640:-1"
            cmd = [
                "ffmpeg",
                "-y",
                "-i", str(video_path),
                "-vf", filter_expr,
                "-frames:v", str(num_thumbs),
                "-vsync", "vfr",
                str(pattern),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                _log(f"ffmpeg scene thumbnail error: {proc.stderr}")
            else:
                thumbs = sorted(out_dir.glob(f"{video_path.stem}_scene_*.jpg"))
        except Exception as exc:
            _log(f"Scene-based thumbnail extraction failed, fallback to uniform: {exc}")
            thumbs = []

        if thumbs:
            return thumbs[:num_thumbs]

    # Gleichmäßige Verteilung über die Dauer
    try:
        duration = get_video_duration_seconds(video_path)
    except Exception as exc:
        _log(f"Could not get duration, fallback to single thumbnail: {exc}")
        duration = None

    if not duration or duration <= 0:
        timestamps = [1.0]
    else:
        num = max(1, num_thumbs)
        fractions = [
            0.1 + 0.8 * i / (num - 1) if num > 1 else 0.5
            for i in range(num)
        ]
        timestamps = [duration * f for f in fractions]

    for idx, ts in enumerate(timestamps, start=1):
        thumb_path = out_dir / f"{video_path.stem}_thumb_{idx:02d}.jpg"
        cmd = [
            "ffmpeg",
            "-y",
            "-ss", str(ts),
            "-i", str(video_path),
            "-vframes", "1",
            "-q:v", "2",
            str(thumb_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            _log(f"ffmpeg thumbnail error at {ts}s: {proc.stderr}")
            continue
        if thumb_path.exists():
            thumbs.append(thumb_path)

    return thumbs[:num_thumbs]


def transcribe_audio_with_openai(audio_path: Path, prompt: str | None = None) -> str:
    client = OpenAI()
    _log(f"Transcribe audio via OpenAI: {audio_path.name}")
    with audio_path.open("rb") as f:
        transcript = client.audio.transcriptions.create(
            model="gpt-4o-mini-transcribe",
            file=f,
            prompt=prompt or "",
            response_format="text",
        )
    # response_format="text" -> direkt String
    return transcript


def analyze_video_with_openai(
    video_path: Path,
    prompt: str,
    columns: List[Dict[str, Any]],
    num_thumbs: int,
    use_scene_detection: bool,
) -> Tuple[Dict[str, str], List[Path]]:
    client = OpenAI()

    thumbs_dir = video_path.parent / "thumbs"
    audio_dir = video_path.parent / "audio"

    # Audio / Transkription (nur falls Audio vorhanden)
    if has_audio_stream(video_path):
        try:
            audio_path = extract_audio(video_path, audio_dir)
            transcript_text = transcribe_audio_with_openai(audio_path, prompt=prompt)
        except Exception as exc:
            _log(f"Audio transcription failed: {exc}")
            transcript_text = ""
    else:
        _log(f"No audio stream in video {video_path.name}, skipping transcription.")
        transcript_text = ""

    thumbnails = extract_thumbnails(
        video_path,
        thumbs_dir,
        num_thumbs=num_thumbs,
        use_scene_detection=use_scene_detection,
    )

    image_contents = []
    for thumb in thumbnails:
        try:
            b = thumb.read_bytes()
            b64 = base64.b64encode(b).decode("utf-8")
            image_contents.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                }
            )
        except Exception as exc:
            _log(f"Could not load thumbnail {thumb}: {exc}")

    column_names = [c["name"] for c in columns]
    system_prompt = (
        "Du bist ein Assistent für Videoanalyse. "
        "Du erhältst eine Transkription des Videos und mehrere Bildausschnitte (Keyframes). "
        "Erzeuge eine strukturierte Auswertung und gib ein JSON-Objekt zurück, "
        "das GENAU die folgenden Schlüssel enthält:\n"
        f"{', '.join(column_names)}\n"
        "Jeder Schlüssel enthält eine ausführliche, aber kompakte Antwort in natürlicher Sprache.\n"
        "Nutze sowohl Transkript als auch Bildinformationen (Szenen, Personen/Objekte, Bewegungen, Abläufe).\n"
    )

    text_content = (
        f"Benutzer-Prompt:\n{prompt}\n\n"
        "Transkription des Videos (ggf. gekürzt):\n"
        f"{transcript_text[:12000]}"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": text_content},
                *image_contents,
            ],
        },
    ]

    _log(f"Call OpenAI gpt-4o-mini for structured video analysis: {video_path.name}")
    completion = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages,
        response_format={"type": "json_object"},
        temperature=0.2,
    )

    raw_content = completion.choices[0].message.content
    if isinstance(raw_content, list):
        json_text = "".join(getattr(part, "text", "") for part in raw_content)
    else:
        json_text = str(raw_content)

    try:
        parsed = json.loads(json_text)
    except Exception as exc:
        _log(f"JSON parse failed, returning fallback texts: {exc}")
        fallback: Dict[str, str] = {}
        for c in columns:
            name = c["name"]
            fallback[name] = (
                "Analyse konnte nicht als JSON geparst werden. Rohtext:\n"
                + json_text[:2000]
            )
        return fallback, thumbnails

    result: Dict[str, str] = {}
    for c in columns:
        name = c["name"]
        value = parsed.get(name, "")
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        result[name] = value

    return result, thumbnails


def process_single_video_job(job_path: Path, job: Dict[str, Any]) -> None:
    user_id = job["user_id"]
    video_url = job["input"]["video_url"]
    prompt = job["input"]["prompt"]
    cfg = job["config"]
    columns = cfg.get("columns", [])
    delimiter = cfg.get("csv_delimiter", ",")
    num_thumbs = int(cfg.get("num_thumbnails", 10))
    use_scene_detection = bool(cfg.get("use_scene_detection", False))

    max_mb = int(cfg.get("max_file_size_mb", 50))

    try:
        video_path = download_video(user_id, video_url, max_mb, job["job_id"])
        row, thumbs = analyze_video_with_openai(
            video_path,
            prompt,
            columns,
            num_thumbs,
            use_scene_detection,
        )

        user_result_dir = DATA_DIR / user_id / "results"
        user_result_dir.mkdir(parents=True, exist_ok=True)
        result_csv = user_result_dir / f"{job['job_id']}.csv"

        fieldnames = ["video_url"] + [c["name"] for c in columns] + ["thumbnails"]

        with result_csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=delimiter)
            writer.writeheader()
            row_out = {"video_url": video_url}
            row_out.update(row)
            row_out["thumbnails"] = ";".join(str(t) for t in thumbs)
            writer.writerow(row_out)

        job["status"] = "finished"
        job["updated_at"] = _now_iso()
        job["output"]["result_csv"] = str(result_csv)
        job["output"]["thumbnails"] = [str(t) for t in thumbs]
        job["output"]["error_message"] = None
        _save_job(job_path, job)
        _log(f"Job {job['job_id']} finished (single_video)")
    except Exception as exc:
        job["status"] = "failed"
        job["updated_at"] = _now_iso()
        job["output"]["error_message"] = str(exc)
        _save_job(job_path, job)
        _log(f"Job {job['job_id']} failed: {exc}")


def process_csv_batch_job(job_path: Path, job: Dict[str, Any]) -> None:
    user_id = job["user_id"]
    cfg = job["config"]
    columns = cfg.get("columns", [])
    delimiter = cfg.get("csv_delimiter", ",")
    num_thumbs = int(cfg.get("num_thumbnails", 10))
    use_scene_detection = bool(cfg.get("use_scene_detection", False))

    input_cfg = job["input"]
    csv_path = Path(input_cfg["csv_path"])
    url_column = input_cfg["url_column"]
    prompt = input_cfg["prompt"]

    max_mb = int(cfg.get("max_file_size_mb", 50))

    try:
        if not csv_path.exists():
            raise RuntimeError(f"Input CSV not found: {csv_path}")

        _log(f"Read input CSV: {csv_path} (delimiter='{delimiter}')")
        with csv_path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter=delimiter)
            rows = list(reader)

        if not rows:
            raise RuntimeError("Input CSV has no data")

        user_result_dir = DATA_DIR / user_id / "results"
        user_result_dir.mkdir(parents=True, exist_ok=True)
        result_csv = user_result_dir / f"{job['job_id']}.csv"

        fieldnames = list(rows[0].keys()) + [c["name"] for c in columns] + ["thumbnails"]

        with result_csv.open("w", encoding="utf-8-sig", newline="") as out_f:
            writer = csv.DictWriter(out_f, fieldnames=fieldnames, delimiter=delimiter)
            writer.writeheader()

            for idx, row_in in enumerate(rows, start=1):
                url = (row_in.get(url_column) or "").strip()
                if not url:
                    _log(f"No URL in column '{url_column}' (row {idx})")
                    row_out = dict(row_in)
                    for c in columns:
                        row_out[c["name"]] = ""
                    row_out["thumbnails"] = ""
                    writer.writerow(row_out)
                    continue

                try:
                    video_path = download_video(user_id, url, max_mb, job["job_id"])
                    row_result, thumbs = analyze_video_with_openai(
                        video_path,
                        prompt,
                        columns,
                        num_thumbs,
                        use_scene_detection,
                    )
                except Exception as exc:
                    _log(f"Row {idx}: analysis failed: {exc}")
                    row_out = dict(row_in)
                    for c in columns:
                        row_out[c["name"]] = f"Fehler: {exc}"
                    row_out["thumbnails"] = ""
                    writer.writerow(row_out)
                    continue

                row_out = dict(row_in)
                row_out.update(row_result)
                row_out["thumbnails"] = ";".join(str(t) for t in thumbs)
                writer.writerow(row_out)

                job["config"]["progress"]["current"] = idx
                job["config"]["progress"]["total"] = len(rows)
                job["updated_at"] = _now_iso()
                _save_job(job_path, job)

        job["status"] = "finished"
        job["updated_at"] = _now_iso()
        job["output"]["result_csv"] = str(result_csv)
        job["output"]["error_message"] = None
        _save_job(job_path, job)
        _log(f"Job {job['job_id']} finished (csv_batch), output: {result_csv}")

    except Exception as exc:
        job["status"] = "failed"
        job["updated_at"] = _now_iso()
        job["output"]["error_message"] = str(exc)
        _save_job(job_path, job)
        _log(f"Job {job['job_id']} failed (csv_batch): {exc}")


def process_json_batch_job(job_path: Path, job: Dict[str, Any]) -> None:
    user_id = job["user_id"]
    cfg = job["config"]
    columns = cfg.get("columns", [])
    delimiter = cfg.get("csv_delimiter", ",")
    configured_num_thumbs = cfg.get("num_thumbnails")
    use_scene_detection = bool(cfg.get("use_scene_detection", False))

    input_cfg = job["input"]
    json_path = Path(input_cfg["json_path"])
    url_column = input_cfg["url_column"]
    prompt = input_cfg["prompt"]

    max_mb = int(cfg.get("max_file_size_mb", 50))

    try:
        if not json_path.exists():
            raise RuntimeError(f"Input JSON not found: {json_path}")

        _log(f"Read input JSON: {json_path}")
        with json_path.open("r", encoding="utf-8") as f:
            payload = json.load(f)

        if not isinstance(payload, dict):
            raise RuntimeError("Input JSON must be an object with a 'rows' field")

        rows = payload.get("rows")
        if not isinstance(rows, list):
            raise RuntimeError("Input JSON has no valid 'rows' array")
        if not rows:
            raise RuntimeError("Input JSON has no rows")

        normalized_rows: List[Dict[str, Any]] = []
        for i, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                _log(f"Row {i}: invalid row type {type(row).__name__}, using empty object")
                normalized_rows.append({})
            else:
                normalized_rows.append(row)

        user_result_dir = DATA_DIR / user_id / "results"
        user_result_dir.mkdir(parents=True, exist_ok=True)
        result_json = user_result_dir / f"{job['job_id']}.json"

        result_rows: List[Dict[str, Any]] = []
        all_thumbs: List[str] = []
        for idx, row_in in enumerate(normalized_rows, start=1):
            raw_url = row_in.get(url_column)
            url = str(raw_url).strip() if raw_url is not None else ""
            if not url:
                _log(f"No URL in column '{url_column}' (row {idx})")
                row_out = dict(row_in)
                for c in columns:
                    row_out[c["name"]] = ""
                result_rows.append(row_out)
                continue

            row_out = dict(row_in)
            try:
                # Always refresh title from source metadata if title column exists.
                for title_key in ("Videotitel", "video_title", "title", "Titel"):
                    if title_key in row_out:
                        fetched_title = fetch_video_title(url)
                        if fetched_title:
                            row_out[title_key] = fetched_title
                        break

                video_path = download_video(user_id, url, max_mb, job["job_id"])
                if configured_num_thumbs is None:
                    num_thumbs = 30
                else:
                    num_thumbs = int(configured_num_thumbs)
                row_result, thumbs = analyze_video_with_openai(
                    video_path,
                    prompt,
                    columns,
                    num_thumbs,
                    use_scene_detection,
                )
                all_thumbs.extend(str(t) for t in thumbs)
            except Exception as exc:
                _log(f"Row {idx}: analysis failed: {exc}")
                for c in columns:
                    row_out[c["name"]] = f"Fehler: {exc}"
                result_rows.append(row_out)
                continue

            row_out.update(row_result)
            result_rows.append(row_out)

            job["config"]["progress"]["current"] = idx
            job["config"]["progress"]["total"] = len(normalized_rows)
            job["updated_at"] = _now_iso()
            _save_job(job_path, job)

        result_payload = dict(payload)
        result_payload["rows"] = result_rows
        result_payload["count"] = len(result_rows)
        result_payload["text"] = json.dumps(result_rows, ensure_ascii=False)

        table_cfg = result_payload.get("table")
        if not isinstance(table_cfg, dict):
            table_cfg = {"delimiter": delimiter, "columns": []}
            result_payload["table"] = table_cfg
        raw_cols = table_cfg.get("columns")
        base_cols = raw_cols if isinstance(raw_cols, list) else []
        add_cols = [{"name": c.get("name"), "description": c.get("description", "")} for c in columns]
        table_cfg["columns"] = base_cols + add_cols

        with result_json.open("w", encoding="utf-8") as out_f:
            json.dump(result_payload, out_f, ensure_ascii=False, indent=2)

        job["status"] = "finished"
        job["updated_at"] = _now_iso()
        job["output"]["result_json"] = str(result_json)
        job["output"]["result_csv"] = None
        job["output"]["thumbnails"] = all_thumbs
        job["output"]["error_message"] = None
        _save_job(job_path, job)
        _log(f"Job {job['job_id']} finished (json_batch), output: {result_json}")

    except Exception as exc:
        job["status"] = "failed"
        job["updated_at"] = _now_iso()
        job["output"]["error_message"] = str(exc)
        _save_job(job_path, job)
        _log(f"Job {job['job_id']} failed (json_batch): {exc}")


def main():
    _log("Worker started")
    while True:
        jobs = _iter_queued_jobs()
        if not jobs:
            time.sleep(2)
            continue

        for job_file in jobs:
            try:
                with job_file.open("r", encoding="utf-8") as f:
                    job = json.load(f)
            except Exception as exc:
                _log(f"Could not load job {job_file}: {exc}")
                continue

            if job.get("status") != "queued":
                continue

            job["status"] = "running"
            job["updated_at"] = _now_iso()
            _save_job(job_file, job)

            job_type = job.get("type")
            if job_type == "single_video":
                process_single_video_job(job_file, job)
            elif job_type == "csv_batch":
                process_csv_batch_job(job_file, job)
            elif job_type == "json_batch":
                process_json_batch_job(job_file, job)
            else:
                _log(f"Unknown job type: {job_type}")
                job["status"] = "failed"
                job["output"]["error_message"] = f"Unknown job type {job_type}"
                job["updated_at"] = _now_iso()
                _save_job(job_file, job)


if __name__ == "__main__":
    main()
