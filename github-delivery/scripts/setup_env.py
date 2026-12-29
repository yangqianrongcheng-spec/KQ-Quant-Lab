"""Create a project-local Python environment and install CPU dependencies."""
import argparse
import os
from pathlib import Path
import platform
import subprocess
import sys
import venv


ROOT = Path(__file__).resolve().parents[1]


def install(folder, torch_index):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("请用 CPython 3.12 执行安装脚本。")
    os_name = platform.system()
    arch = platform.machine().lower()
    supported = (os_name in ("Windows", "Linux") and arch in ("x86_64", "amd64")) or (
        os_name == "Darwin" and arch == "arm64" and int(platform.mac_ver()[0].split(".")[0]) >= 14)
    if not supported:
        raise SystemExit("本安装入口支持 Windows / Linux x64、macOS 14+ Apple Silicon。其他架构请使用 Linux x64 环境。")
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        venv.EnvBuilder(with_pip=True).create(folder)
    pip = [str(python), "-m", "pip", "--disable-pip-version-check"]
    subprocess.run([*pip, "install", "--upgrade", "pip"], check=True)
    torch_args = [*pip, "install", "torch==2.16.0"]
    if os_name != "Darwin" and (torch_index == "cpu" or (torch_index == "auto" and os_name == "Linux")):
        torch_args += ["--index-url", "https://download.pytorch.org/whl/cpu"]
    subprocess.run(torch_args, check=True)
    subprocess.run([*pip, "install", "-r", str(ROOT / "requirements.txt")], check=True)
    subprocess.run([*pip, "check"], check=True)
    print(f"安装完成 {python}", flush=True)
    return python


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venv", type=Path, default=ROOT / ".venv")
    parser.add_argument("--model", action="store_true", help="安装依赖后下载上游模型")
    parser.add_argument("--torch-index", choices=("auto", "cpu", "pypi"), default="auto")
    args = parser.parse_args()
    python = install(args.venv.resolve(), args.torch_index)
    if args.model:
        subprocess.run([str(python), str(ROOT / "scripts/fetch_model.py")], check=True)
