"""Fetch only the revision-pinned upstream inference code and weight files."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as disk:
        return file_digest(disk, "sha256").hexdigest()


def download(url, path, expected):
    if path.is_file() and digest(path) == expected:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"下载 {path.parent.name}/{path.name}", flush=True)
    for attempt in range(3):
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as file:
                temp = Path(file.name)
                try:
                    with urlopen(Request(url, headers={"User-Agent": "Kronos-Qlib-Workbench/0.1"}), timeout=60) as response:
                        shutil.copyfileobj(response, file, 1024 * 1024)
                except Exception:
                    file.close()
                    temp.unlink(missing_ok=True)
                    raise
            try:
                if digest(temp) != expected:
                    raise ValueError(f"下载文件指纹不符 {path.name}")
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
            return
        except (URLError, TimeoutError, ConnectionError) as error:
            if attempt == 2:
                raise RuntimeError(f"下载失败 {url} · {error}") from error
            time.sleep(2 ** attempt)


def main():
    home = Path(os.environ.get("WORKBENCH_HOME", ROOT)).expanduser().resolve()
    runtime = Path(os.environ.get("KRONOS_RUNTIME", home / "runtime")).expanduser().resolve()
    spec = json.loads((ROOT / "configs/model-sources.json").read_text(encoding="utf-8"))
    code = f'{spec["code_base"]}/{spec["code_revision"]}'
    for name, checksum in spec["code_files"].items():
        download(f"{code}/{name}", runtime / name, checksum)
    for name, model in spec["weights"].items():
        for filename, checksum in model["files"].items():
            download(f'https://huggingface.co/{model["repo"]}/resolve/{model["revision"]}/{filename}?download=true',
                     runtime / "weights" / name / filename, checksum)
    print(f"模型文件已核对 {runtime}", flush=True)


if __name__ == "__main__":
    main()
