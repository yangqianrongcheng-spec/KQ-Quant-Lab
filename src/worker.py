"""Run a single experiment and persist the status consumed by the dashboard."""
import os
import sys
import traceback
from market import OUTPUT, save_json, settings

out = OUTPUT/sys.argv[1]


class StopRequested(Exception):
    pass


def update(message, state="running"):
    if state=="running" and (out/"stop.request").exists():
        raise StopRequested
    save_json(out/"status.json",dict(state=state,message=message,pid=os.getpid()))


try:
    update("正在加载本地引擎")
    from engine import run, load
    cfg = settings(load(out/"config.json"))
    result = run(cfg,out,update)
    update("正在保存实验结果")
    save_json(out/"result.json",result)
    from summary_md import save_card
    effective=load(out/"effective.json") if (out/"effective.json").exists() else cfg
    save_card(out,effective,load(out/"result.json"))
    update("本次运行结束","done")
except StopRequested:
    update("已按请求中止。已完成的按日预测缓存保留。","cancelled")
except Exception as e:
    traceback.print_exc()
    update(f"{type(e).__name__} · {str(e)[:500]}","failed")
    sys.exit(1)
