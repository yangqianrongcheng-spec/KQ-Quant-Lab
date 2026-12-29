"""Append one dated prediction at a time. No broker connection."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import pandas as pd
import market as m
from engine import load, write
from ledger import selections, provider, simulate
from stats import metrics, compare
from patterns import pattern_inputs


def validate_day(dates,next_day,now,last=None):
    date = dates[-1]
    if now.date()!=date.date() or not 15<=now.hour<20 or date.weekday()>4:
        raise ValueError("前瞻只在当日北京时间 15:00 至 20:00 之间生成，禁止补录")
    if not next_day or pd.Timestamp(next_day)<=date or pd.Timestamp(next_day).weekday()>4:
        raise ValueError("按交易日历填写下一交易日")
    if last and (last["next"]!=str(date.date()) or
                 last["date"]!=str(dates[-2].date())):
        raise ValueError("日期重复、断档或与已登记的下一交易日不一致，请先核对")


def quote_digest(group):
    return m.digest(group[m.COLUMNS+["available_at"]+[k for k in ("custom","tax_bps","external") if k in group]]
                    .to_csv(index=False,float_format="%.14g"))


def record(frame,pool,dates,cfg,identity,plan,out,progress):
    for k in ("model","engine","sampling"):
        if plan["identity"][k]!=identity[k]:
            raise ValueError("模型或引擎与冻结版本不一致")
    archive = m.LOCAL/"shadow"/plan["id"]
    archive.mkdir(parents=True,exist_ok=True)
    history = []
    for path in sorted(archive.glob("*.json")):
        data = load(path)
        if data["hash"]!=m.digest({k:v for k,v in data.items() if k!="hash"}) or data["prev"]!=(
                history[-1]["hash"] if history else plan["id"]):
            raise ValueError("前瞻链校验失败")
        history.append(data)
    now = datetime.now(timezone(timedelta(hours=8)))
    validate_day(dates,cfg["next_day"],now,history[-1] if history else None)
    today = dates[-1]
    if "available_at" not in frame or (pd.to_datetime(frame[frame.date==today].available_at)>now.replace(tzinfo=None)).any():
        raise ValueError("时间戳缺失或尚未可用")
    g = pool[pool.date==today].copy()
    if g.empty:
        raise ValueError("今日股票池为空")
    progress("生成盘后共享预测")
    g["score"]=m.infer(m.predictor(),frame,g.index.tolist(),pd.Timestamp(cfg["next_day"]),cfg,
                       cfg["samples"],cfg["seed"])
    pattern = cfg.get("pattern",{})
    g, exits = pattern_inputs(frame,g,[today],pattern)
    targets,reasons = selections(g,cfg)
    t = targets[today]
    if pattern.get("exit"):
        t["exit"] = sorted(exits.code)
        write(exits,out/"pattern_exit_signals.csv")
    if t["state"]=="缺失":
        raise ValueError("今日情绪指标缺失，暂停生成新目标")
    write(g[["date","code","score"]],out/"scores.csv")
    write(reasons,out/"filters.csv")
    entry = dict(date=str(today.date()),next=cfg["next_day"],created=now.isoformat(),target=t,
                 scores=m.file_hash(out/"scores.csv"),snapshot=quote_digest(frame[frame.date==today]),
                 prev=history[-1]["hash"] if history else plan["id"])
    result = dict(mode="shadow",source="user",start=history[0]["date"] if history else entry["date"],
                  end=entry["date"],tracks={},note="今日信号已登记，次日行情到达后结算。无真实下单。")
    if history:
        progress("逐笔重放历史目标并核对行情")
        sessions = dates[-len(history)-1:]
        subset = frame[frame.date.isin(sessions)]
        for previous,day in zip(history,sessions):
            if previous["date"]!=str(day.date()) or previous["snapshot"]!=quote_digest(subset[subset.date==day]):
                raise ValueError("前瞻行情发生变化或记录不连续")
        quotes = {d:{r.code:r for r in group.itertuples()} for d,group in subset.groupby("date")}
        with tempfile.TemporaryDirectory(dir=m.LOCAL) as temp:
            exchange = provider(subset,Path(temp)/"provider")
            past = {pd.Timestamp(item["date"]):item["target"] for item in history}
            for h in (1,5):
                stats,reports={},{}
                for track in ("A","B"):
                    r,orders,positions = simulate(exchange,quotes,past,sessions,cfg,track,h)
                    stats[track]=metrics(r,cfg["capital"])
                    reports[track]=r
                    for name,df in [("daily",r.reset_index()),("orders",orders),("positions",positions)]:
                        write(df,out/f"{track}_{h}d_{name}.csv")
                pair=compare(reports["A"],reports["B"],cfg["capital"])
                decision="累计观察，未作正式验收"
                if max(v["drawdown"] for v in stats.values())*100>cfg["risk"]:
                    decision="触及回撤限制，暂停并复核"
                elif pair["paired"] in (120,180,240):
                    decision="达到复核节点，请按手册检查覆盖度和区间"
                result["tracks"][str(h)]=dict(metrics=stats,pair=pair,decision=decision,reconciled=False)
    if datetime.now(timezone(timedelta(hours=8))).hour>=20:
        raise ValueError("本次计算超过截止时间，未登记")
    entry["hash"]=m.digest(entry)
    m.save_json(out/"next_targets.json",entry)
    m.save_json(archive/(entry["date"]+".json"),entry)
    return result
