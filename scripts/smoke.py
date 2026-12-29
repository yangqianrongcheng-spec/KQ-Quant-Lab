"""Run a real CPU demo through the HTTP API in an isolated temporary workspace."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

import psutil

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args()
    runtime = Path(os.environ.get("KRONOS_RUNTIME", Path(os.environ.get("WORKBENCH_HOME", ROOT)) / "runtime")).resolve()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"

    def request(path, data=None):
        body = None if data is None else json.dumps(data).encode("utf-8")
        req = Request(url + path, data=body, headers={"Content-Type": "application/json", "Origin": url})
        with urlopen(req, timeout=10) as response:
            return response.read()

    with tempfile.TemporaryDirectory(prefix="kronos-smoke-") as work:
        env = dict(os.environ, WORKBENCH_HOME=work, KRONOS_RUNTIME=str(runtime))
        log = Path(work) / "server.log"
        with log.open("wb") as fh:
            job = subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(ROOT / "src/app.py"), "--port", str(port)],
                                   cwd=ROOT, env=env, stdout=fh, stderr=subprocess.STDOUT)
        try:
            for _ in range(80):
                try:
                    assert b"researchPreset" in request("/")
                    break
                except URLError:
                    if job.poll() is not None:
                        raise RuntimeError("看板启动失败")
                    time.sleep(.25)
            else:
                raise RuntimeError("看板没能在限定时间内启动")
            def run_job(config):
                uid = json.loads(request("/api/run", config))["id"]
                deadline = time.monotonic() + args.timeout
                while True:
                    result = json.loads(request("/api/run/" + uid))
                    if result["state"] == "done":
                        break
                    if result["state"] != "running" or time.monotonic() >= deadline:
                        detail = request(f"/files/{uid}/log.txt").decode("utf-8", errors="replace")
                        raise RuntimeError(f'{result["message"]}\n{detail[-5000:]}')
                    time.sleep(1)
                # Wait for the worker to release its log before deleting the workspace.
                if result.get("pid"):
                    try:
                        psutil.Process(result["pid"]).wait(timeout=20)
                    except psutil.NoSuchProcess:
                        pass
                return uid, result

            assert b"open,high,low,close" in request("/template")
            shutil.copyfile(ROOT / "data/inbox/bars.example.csv", Path(work) / "data/inbox/bars.csv")
            _, checked = run_job(dict(source="user", mode="audit"))
            assert checked["result"]["audit"]["rows"] == 4
            cfg = dict(source="synthetic", mode="research", start="2024-09-30", end="2024-10-11", pool=12,
                       count=3, batch=12, samples=1, capital=1000000)
            uid, result = run_job(cfg)
            for h in (1, 5):
                track = result["result"]["tracks"][str(h)]
                assert track["reconciled"] and track["metrics"]["A"]["turnover"] > 0
                for name in ("A", "B", "rule_only"):
                    doc = request(f"/files/{uid}/{name}_{h}d.html")
                    assert b"Plotly.newPlot" in doc and "Qlib 中文回测报告" in doc.decode("utf-8")
            assert b"Kronos" in request(f"/files/{uid}/summary.md")
            print("通过：用户 CSV 体检、真实 Kronos CPU 推理、Qlib 1/5 日撮合、空规则对账、六张中文图、报告下载")
        except Exception:
            print(log.read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
            raise
        finally:
            # On Windows a venv launcher can sit above the actual Python server.
            # Stop only the subprocess tree created by this isolated test.
            try:
                server = psutil.Process(job.pid)
                processes = server.children(recursive=True)
                for process in reversed(processes):
                    try:
                        process.terminate()
                    except psutil.NoSuchProcess:
                        pass
                psutil.wait_procs(processes, timeout=10)
                server.terminate()
            except psutil.NoSuchProcess:
                pass
            job.wait(timeout=10)


if __name__ == "__main__":
    main()
