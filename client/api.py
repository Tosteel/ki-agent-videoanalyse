# client/api.py

import json
from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Any

import requests


@dataclass
class ColumnSpec:
    name: str
    description: str = ""


@dataclass
class ClientConfig:
    server: str
    api_key: str
    csv_delimiter: str = ","
    num_thumbnails: int = 12
    use_scene_detection: bool = False

    @classmethod
    def from_file(cls, path: str | Path) -> "ClientConfig":
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return cls(
            server=cfg["server"].rstrip("/"),
            api_key=cfg["api_key"],
            csv_delimiter=cfg.get("csv_delimiter") or ",",
            num_thumbnails=int(cfg.get("num_thumbnails", 12)),
            use_scene_detection=bool(cfg.get("use_scene_detection", False)),
        )

    @property
    def headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
        }


def start_video_job(
    cfg: ClientConfig,
    video_url: str,
    prompt: str,
    columns: List[ColumnSpec],
) -> str:
    url = f"{cfg.server}/video/analyze_link"
    payload: Dict[str, Any] = {
        "video_url": video_url,
        "prompt": prompt,
        "columns": [c.__dict__ for c in columns],
        "csv_delimiter": cfg.csv_delimiter,
        "num_thumbnails": cfg.num_thumbnails,
        "use_scene_detection": cfg.use_scene_detection,
    }
    resp = requests.post(url, headers=cfg.headers, json=payload, timeout=60)
    resp.raise_for_status()
    data = resp.json()
    return data["job_id"]


def start_csv_job(
    cfg: ClientConfig,
    csv_path: str | Path,
    url_column: str,
    prompt: str,
    columns: List[ColumnSpec],
) -> str:
    url = f"{cfg.server}/video/analyze_csv"
    columns_json = json.dumps([c.__dict__ for c in columns], ensure_ascii=False)

    csv_path = Path(csv_path)
    files = {
        "file": (csv_path.name, csv_path.open("rb"), "text/csv"),
    }
    data = {
        "url_column": url_column,
        "prompt": prompt,
        "columns_json": columns_json,
        "delimiter": cfg.csv_delimiter,
        "num_thumbnails": str(cfg.num_thumbnails),
        "use_scene_detection": "true" if cfg.use_scene_detection else "false",
    }

    resp = requests.post(url, headers=cfg.headers, files=files, data=data, timeout=120)
    resp.raise_for_status()
    data_resp = resp.json()
    return data_resp["job_id"]


def get_job_status(cfg: ClientConfig, job_id: str) -> Dict[str, Any]:
    url = f"{cfg.server}/job_status/{job_id}"
    resp = requests.get(url, headers=cfg.headers, timeout=30)
    resp.raise_for_status()
    return resp.json()


def download_result(cfg: ClientConfig, job_id: str, out_path: str | Path) -> None:
    url = f"{cfg.server}/download/{job_id}"
    resp = requests.get(url, headers=cfg.headers, timeout=120)
    resp.raise_for_status()

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as f:
        f.write(resp.content)
