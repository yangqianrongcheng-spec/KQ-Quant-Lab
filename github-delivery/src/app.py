"""Local-only research interface."""
import json
import argparse
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
import psutil
from flask import Flask, request, render_template, send_from_directory, abort

from gate_diagnostics import display_status, explain

from market import ROOT, OUTPUT, INBOX, LOCAL, TEMPLATE, DEFAULT, FEATURES, FEATURE_GROUPS, MODES, SENTIMENT, digest, settings, save_json

app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=65536,TRUSTED_HOSTS=["127.0.0.1","localhost"])
URL = "http://127.0.0.1:8765"
WORKSPACE = digest(str(LOCAL))
mutex = threading.Lock()
codex_mutex = threading.Lock()
process = None
STOPPABLE={"research","benchmark","prepare","audit","emotion"}


def load(path):
    # Windows can deny a read briefly while the worker replaces status.json.
    for attempt in range(8):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.05)


def directory(name):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+",name) or not (OUTPUT/name/"config.json").is_file():
        abort(404)
    return OUTPUT/name


def live_worker(name, info):
    if info.get("state")!="running" or not info.get("pid"):
        return False
    try:
        args=psutil.Process(info["pid"]).cmdline()
    except (psutil.Error,TypeError,ValueError):
        return False
    return any(os.path.basename(arg)=="worker.py" and following==name for arg,following in zip(args,args[1:]))


@app.before_request
def check():
    # Restrict mutations to JSON requests from this loopback dashboard.
    if request.method=="POST" and (request.headers.get("Origin") not in (None,request.host_url.rstrip("/"))
                                    or not request.is_json):
        abort(403)


@app.get("/")
def home():
    return render_template("index.html", defaults=DEFAULT, features=FEATURES, feature_groups=FEATURE_GROUPS,
                           modes=MODES, sentiment=SENTIMENT, research_preset=load(ROOT/"configs/local-research.json"))


@app.get("/api/list")
def history():
    items = []
    for d in sorted(OUTPUT.iterdir(),key=lambda x:x.stat().st_mtime,reverse=True):
        if not (d/"status.json").exists() or not (d/"config.json").exists():
            continue
        status_data=load(d/"status.json")
        if status_data.get("state")=="running" and status_data.get("pid") and not psutil.pid_exists(status_data["pid"]):
            status_data=load(d/"status.json")
            if status_data["state"]=="running":
                save_json(d/"status.json",dict(state="failed",message="后台任务已中断，已完成的预测按日保留"))
        cfg = load(d/("effective.json" if (d/"effective.json").exists() else "config.json"))
        state = load(d/"status.json")["state"]
        r=load(d/"result.json") if state=="done" and (d/"result.json").exists() else {}
        b={h:track["metrics"]["B"] for h,track in r.get("tracks",{}).items() if "B" in track.get("metrics",{})}
        items.append(dict(id=d.name,state=state,mode=cfg.get("mode","research"),source=cfg.get("source","hk"),
                          can_stop=cfg.get("mode") in STOPPABLE and live_worker(d.name,status_data),
                          stopping=(d/"stop.request").exists(),start=r.get("start",cfg.get("start")),end=r.get("end",cfg.get("end")),
                          capital=cfg.get("capital"),hypothesis=cfg.get("hypothesis",""),
                          b={h:{"net":v.get("net"),"drawdown":v.get("drawdown")} for h,v in b.items()}))
    return dict(items=items,file=(INBOX/"bars.csv").exists(),frozen=(LOCAL/"frozen/plan.json").exists(),
                workspace=WORKSPACE)


@app.post("/api/pattern-codex")
def pattern_codex():
    from pattern_codex import propose
    data = request.get_json()
    message = data.get("message") if isinstance(data,dict) else None
    if not isinstance(message,str) or not 1 <= len(message.strip()) <= 1600:
        return {"error":"请填写 1 至 1600 字的策略要求"},400
    if not codex_mutex.acquire(blocking=False):
        return {"error":"正在生成上一组参数"},409
    try:
        return propose(message.strip(),data.get("pattern",{}))
    except subprocess.TimeoutExpired:
        return {"error":"Codex CLI 生成超时，可继续手填参数"},504
    except (OSError, KeyError, TypeError, ValueError) as e:
        return {"error":str(e)},400
    finally:
        codex_mutex.release()


@app.post("/api/strategy-codex")
def strategy_codex():
    from strategy_codex import translate
    data = request.get_json()
    message = data.get("message") if isinstance(data,dict) else None
    if not isinstance(message,str) or not 1 <= len(message.strip()) <= 1600:
        return {"error":"请填写 1 至 1600 字的策略要求"},400
    if not codex_mutex.acquire(blocking=False):
        return {"error":"Codex 正在处理另一条消息"},409
    try:
        return translate(message.strip(),data.get("strategy",{}),data.get("history",[]))
    except subprocess.TimeoutExpired:
        return {"error":"Codex CLI 请求超时。当前配置保留，可继续手动编辑"},504
    except (OSError,KeyError,TypeError,ValueError,AttributeError) as e:
        return {"error":str(e)},400
    finally:
        codex_mutex.release()


@app.post("/api/strategy-preview")
def strategy_preview():
    from strategy_inspector import preview
    data=request.get_json()
    try:
        return preview(data["config"],data.get("date",""),str(data.get("code","")).strip().upper())
    except (OSError,KeyError,TypeError,ValueError,AttributeError) as e:
        return {"error":"校验失败 · "+str(e)},400


@app.post("/api/run")
def start():
    global process
    with mutex:
        if process and process.poll() is None:
            return {"error":"已有任务在运行，请等它结束"},409
        if any(live_worker(path.parent.name,load(path)) for path in OUTPUT.glob("*/status.json")):
            return {"error":"已有本地任务在运行，请等它结束"},409
        try:
            cfg = settings(request.get_json())
            if cfg["mode"] in ("gate","evaluate","freeze","shadow") and cfg["source"]!="user":
                raise ValueError("请切换到自己的日线数据")
        except (KeyError,TypeError,ValueError,AttributeError) as e:
            return {"error":"参数有误 · "+str(e)},400
        name = datetime.now().strftime("%Y%m%d-%H%M%S-")+uuid.uuid4().hex[:5]
        d = OUTPUT/name
        d.mkdir()
        save_json(d/"config.json",cfg)
        save_json(d/"status.json",dict(state="running",message="正在启动独立任务"))
        try:
            with (d/"log.txt").open("wb") as log:
                process = subprocess.Popen([sys.executable,"-B","-X","utf8","-u",str(ROOT/"src/worker.py"),name],
                                 cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,
                                 creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except OSError as error:
            save_json(d/"status.json",dict(state="failed",message="后台任务无法启动"))
            return {"error":f"后台任务无法启动 · {error}"},500
        def watch(p):
            code = p.wait()
            if load(d/"status.json")["state"]=="running":
                save_json(d/"status.json",dict(state="failed",message=f"进程意外退出 {code}，请查日志"))
        threading.Thread(target=watch,args=(process,),daemon=True).start()
        return {"id":name}


@app.post("/api/run/<name>/stop")
def stop(name):
    d=directory(name)
    with mutex:
        cfg=load(d/"config.json")
        if not live_worker(name,load(d/"status.json")):
            return {"error":"该任务已结束或当前未找到对应本地进程"},409
        if cfg.get("mode") not in STOPPABLE:
            return {"error":"当前模式不支持中止，避免中断正式记账"},409
        (d/"stop.request").touch()
    return {"ok":True}


@app.get("/api/run/<name>")
def status(name):
    d = directory(name)
    info = load(d/"status.json")
    info["config"]=load(d/("effective.json" if (d/"effective.json").exists() else "config.json"))
    info["can_stop"]=info["config"]["mode"] in STOPPABLE and live_worker(name,info)
    info["stopping"]=info["state"]=="running" and (d/"stop.request").exists()
    if info["state"]=="done":
        info["result"]=load(d/"result.json")
        for check in info["result"].get("gate",{}).values():
            check["diagnostics"]=explain(check)
            check["display_status"]=display_status(check)
    info["files"]=sorted(f.name for f in d.iterdir() if f.is_file() and f.suffix in
                         (".csv",".json",".txt",".html",".log",".md"))
    return info


@app.get("/files/_assets/plotly.min.js")
def plotly_asset():
    return send_from_directory(OUTPUT/"_assets","plotly.min.js")


@app.get("/files/<name>/<filename>")
def artifact(name,filename):
    if filename.endswith((".csv",".json",".txt",".html",".log",".md")):
        return send_from_directory(directory(name),filename,as_attachment=filename.endswith((".csv",".md")))
    abort(404)


@app.get("/template")
def template():
    return send_from_directory(TEMPLATE.parent,TEMPLATE.name,as_attachment=True)


@app.post("/api/folder")
def folder():
    try:
        if os.name=="nt":
            os.startfile(str(INBOX))
        elif sys.platform=="darwin":
            subprocess.Popen(["open",str(INBOX)])
        elif shutil.which("xdg-open") and (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            subprocess.Popen(["xdg-open",str(INBOX)])
        else:
            return {"ok":False,"path":str(INBOX)}
    except OSError:
        return {"ok":False,"path":str(INBOX)}
    return {"ok":True,"path":str(INBOX)}


if __name__=="__main__":
    import urllib.request
    parser=argparse.ArgumentParser(description="在本机回环地址启动双轨研究台")
    parser.add_argument("--open",action="store_true",help="在默认浏览器打开看板")
    parser.add_argument("--port",type=int,default=8765)
    options=parser.parse_args()
    if not 1024 <= options.port <= 65535:
        parser.error("端口必须在 1024 到 65535 之间")
    URL=f"http://127.0.0.1:{options.port}"
    try:
        with urllib.request.urlopen(URL+"/api/list",timeout=2) as response:
            if json.load(response).get("workspace")==WORKSPACE:
                if options.open:
                    webbrowser.open(URL)
                sys.exit()
            parser.exit(1,"端口已被其他工作目录或服务使用。请通过 --port 指定其他端口。\n")
    except (OSError,ValueError):
        pass
    if options.open:
        threading.Timer(1.8,lambda:webbrowser.open(URL)).start()
    app.run(host="127.0.0.1",port=options.port,debug=False,use_reloader=False)
