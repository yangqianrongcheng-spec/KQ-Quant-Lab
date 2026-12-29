"""Research workflow. All times in the data contract refer to Shanghai time."""
import json
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import market as m
from patterns import pattern_inputs
from ledger import provider, selections, simulate
from stats import compare, gate, compare_rankings, metrics
from reports import save_chinese_report

LOCK = m.LOCAL/"frozen"
KEYS = "window samples seed batch temperature top_p top_k pool score_mode".split()


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def model_id():
    # Keep relative path separators stable across Windows and POSIX installations.
    return m.digest({p.relative_to(m.RUNTIME).as_posix():m.file_hash(p) for p in m.model_files()})


def stamp(cfg,frame):
    import hashlib
    data = hashlib.sha256(pd.util.hash_pandas_object(frame,index=False).values.tobytes()).hexdigest()
    return dict(data=data,model=model_id(),engine=m.digest({p.name:m.file_hash(p) for p in
                Path(__file__).parent.glob("*.py")}),sampling={k:cfg[k] for k in KEYS})


def prediction(frame, selected, future, cfg, identity, progress):
    cache = m.LOCAL/"cache"/m.digest(identity)
    cache.mkdir(exist_ok=True)
    model = None
    aligned=cfg.get("score_mode","close")=="open_open"
    results = []
    for i,(date,group) in enumerate(selected.groupby("date")):
        idx = group.index.tolist()
        target=future[date]
        first=target[0] if aligned else target
        suffix=f"_{target[1]:%Y%m%d}" if aligned else ""
        dest = cache/f"{date:%Y%m%d}_{first:%Y%m%d}{suffix}.json"
        progress(f"Kronos · {date.date()} · {i+1}/{len(future)} · {len(idx)} 只")
        if not dest.exists():
            if model is None:
                model = m.predictor()
            scores = m.infer(model,frame,idx,target,cfg,cfg["samples"],cfg["seed"])
            record=dict(indices=idx,scores=scores.tolist())
            if aligned:
                reference=m.infer(model,frame,idx,first,dict(cfg,score_mode="close"),cfg["samples"],cfg["seed"])
                record["reference_score"]=reference.tolist()
            m.save_json(dest,record)
        saved = load(dest)
        if saved["indices"]!=idx or not np.isfinite(saved["scores"]).all():
            raise ValueError("缓存与当日股票池不匹配")
        payload={"score":saved["scores"]}
        if aligned:
            reference=saved.get("reference_score",[])
            if len(reference)!=len(idx) or not np.isfinite(reference).all():
                raise ValueError("缓存缺少原口径参考打分")
            payload["reference_score"]=reference
        results.append(group.assign(**payload))
    return pd.concat(results)


def write(df,path):
    df.to_csv(path,index=False,encoding="utf-8-sig",float_format="%.12g")


def audit(frame,selected,out):
    by = frame.groupby("date")
    info = by.agg(rows=("code","size"),members=("member","sum"),paused=("suspended","sum"),
                  down=("down","first"),broken=("broken","first"),buy_blocked=("blockbuy","sum"),
                  sell_blocked=("blocksell","sum"))
    info["limit_up"] = (frame.upper.gt(0)&frame.close.ge(frame.upper-1e-7)&frame.suspended.eq(0)).groupby(frame.date).sum()
    info["pool"] = selected.groupby("date").size().reindex(info.index,fill_value=0)
    write(info.reset_index(),out/"coverage.csv")
    sessions = frame.date.map({d:i for i,d in enumerate(info.index)})
    gaps = sessions.groupby(frame.code).diff().gt(1)
    write(frame.loc[gaps,["code","date"]],out/"gaps.csv")
    return dict(rows=len(frame),stocks=frame.code.nunique(),sessions=len(by),
                gaps=int(gaps.sum()),usable=int((info.pool>=100).sum()),
                time_verified="available_at" in frame,
                time_assumed=uses_assumed_availability(frame))


def paired_files(a,b,folder,h):
    annual = []
    for year,first in a.groupby(a.index.year):
        second = b.loc[first.index]
        loc = a.index.get_loc(first.index[0])
        cap_a,cap_b = (a.account.iloc[loc-1],b.account.iloc[loc-1]) if loc else (initial(a),initial(b))
        x,y = metrics(first,cap_a),metrics(second,cap_b)
        annual.append(dict(year=year,A=x["net"],B=y["net"],drawdown_delta=x["drawdown"]-y["drawdown"],
                           B_cash_days=y["cash_days"],missing=int((second.switch=="缺失").sum())))
    write(pd.DataFrame(annual),folder/f"annual_{h}d.csv")
    events = []
    for _,g in b.groupby((b.switch!=b.switch.shift()).cumsum()):
        i = a.index.get_loc(g.index[0])
        baseline = a.loc[g.index]
        x = metrics(baseline,a.account.iloc[i-1] if i else initial(a))
        y = metrics(g,b.account.iloc[i-1] if i else initial(b))
        events.append(dict(start=g.index[0],end=g.index[-1],state=g.switch.iloc[0],days=len(g),
            A=x["net"],B=y["net"],delta=y["net"]-x["net"],risk_delta=x["drawdown"]-y["drawdown"]))
    write(pd.DataFrame(events),folder/f"regimes_{h}d.csv")


def initial(r):
    return r.account.iloc[0]/(1+r["return"].iloc[0]-r.cost.iloc[0])


def backtest(frame,signals,dates,cfg,out,progress,exchange,allowed,formal=False,emotion=False):
    pattern = cfg.get("pattern", {})
    research = cfg.get("mode")=="research" and not formal and not emotion
    score_filter = any(rule["field"]=="score" for rule in cfg["rules"])
    rule_control = research and not score_filter
    signals,exits = pattern_inputs(frame,signals,dates[:-1],{} if emotion else pattern)
    if pattern.get("exit") and not emotion:
        write(exits,out/"pattern_exit_signals.csv")
    targets,reasons = selections(signals,cfg,emotion,rule_control=rule_control)
    for date,group in exits.groupby("date"):
        targets.setdefault(date, {})["exit"] = set(group.code)
    write(reasons,out/"filters.csv")
    q = {d:{row.code:row for row in g.itertuples()} for d,g in
         frame[frame.date.isin(dates)].groupby("date")}
    base_targets = {d:dict(t,B=t.get("A"),exit=set()) for d,t in targets.items()}
    result = {}
    title = "合成数据演示" if cfg["source"]=="synthetic" else "历史研究"
    for h in allowed:
        reports = {}
        stats = {}
        stress = []
        tracks = ["A","B"] if emotion else ["equal","simple","A","B"]
        if rule_control:
            tracks.append("rule_only")
        for track in tracks:
            progress(f"{h} 日 · {track} · Qlib 撮合及对账")
            r,orders,holdings = simulate(exchange,q,targets,dates,cfg,track,h,emotion=emotion)
            reports[track] = r
            stats[track] = metrics(r,cfg["capital"])
            for kind,df in [("daily",r.reset_index()),("orders",orders),("positions",holdings)]:
                write(df,out/f"{track}_{h}d_{kind}.csv")
            if track=="A":
                check = simulate(exchange,q,base_targets,dates,dict(cfg,exposure=100,pattern={}),"B",h,emotion=emotion)
                for ref,test in zip((r,orders,holdings),check):
                    pd.testing.assert_frame_equal(ref.drop(columns="switch",errors="ignore"),
                                                  test.drop(columns="switch",errors="ignore"),check_exact=True)
                if formal and (any(stats[k]["turnover"]<=0 for k in ("A","simple","equal")) or stats["A"]["net"]<=max(
                        stats["equal"]["net"],stats["simple"]["net"])):
                    break
        for track in ("A","B"):
            if track not in reports:
                continue
            r = reports[track].copy()
            ref = reports["A" if emotion else "equal"]
            r["bench"] = ref["return"]-ref.cost
            save_chinese_report(r,out/f"{track}_{h}d.html",f"{title} · {track} 线 · {h} 日调仓")
            for scenario,offset in ([("slip",0),("late",0),("churn",0)]+[("base",i) for i in range(1,h)]):
                progress(f"{h} 日 · {track} · 压力测试 {scenario} +{offset}")
                s,_,_ = simulate(exchange,q,targets,dates,cfg,track,h,scenario,offset,emotion)
                stress.append(dict(track=track,scenario=scenario,offset=offset,**metrics(s,cfg["capital"])))
        if rule_control:
            control = reports["rule_only"].copy()
            control["bench"] = reports["equal"]["return"]-reports["equal"].cost
            save_chinese_report(control,out/f"rule_only_{h}d.html",f"{title} · 仅规则 · {h} 日调仓")
        if "B" in reports:
            matched,_,_=simulate(exchange,q,targets,dates,cfg,"A",h,"matched",emotion=emotion)
            write(matched.reset_index(),out/f"matched_{h}d.csv")
            stress.append(dict(track="A",scenario="matched",offset=0,**metrics(matched,cfg["capital"])))
        write(pd.DataFrame(stress),out/f"stress_{h}d.csv")
        record = dict(metrics=stats,reconciled=True,decision="A 扣费后未胜出或有组合未成交，跳过 B")
        if "B" in reports:
            a,b = reports["A"],reports["B"]
            paired_files(a,b,out,h)
            pair = compare(a,b,cfg["capital"])
            record.update(pair=pair,decision="仅作研究")
            if rule_control:
                record["ranking_increment"] = compare(reports["rule_only"],b,cfg["capital"])
            elif research and score_filter:
                record["ranking_increment_skip"] = "买入条件使用了模型打分。移除该条件后可做独立的仅规则对照。"
            if formal:
                enough = (pair["paired"]>=120 and pair["different"]>=20 and pair["retreats"]>=2
                          and min(stats[t]["closed"] for t in ("A","B"))>=30)
                if max(stats[k]["drawdown"] for k in ("A","B"))*100>cfg["risk"]:
                    record["decision"]="超过回撤上限，暂停"
                elif enough and all(bounds["risk"][0]*100>=cfg["improve"] and bounds["net"][0]*100>=-cfg["sacrifice"]
                                    for bounds in pair["sensitivity"].values()):
                    record["decision"]="历史候选，仍须前瞻验证" if h==1 else "次要候选，须单独前瞻验证"
                else:
                    record["decision"]="历史证据不足或未达目标"
        result[str(h)] = record
    return result


def evidence_key(cfg,identity):
    controls = {k:v for k,v in identity["sampling"].items() if k!="samples"}
    return m.digest([identity["model"],identity["engine"],identity["data"],controls,
                     cfg["count"],cfg["experience"]])


def verify_benchmark(cfg,identity):
    path=LOCK/("speed_"+evidence_key(cfg,identity)+".json")
    if not path.exists():
        raise ValueError("先在相同用户数据、模型和股票池设置下完成研究期采样测时")
    speed=load(path)
    passing=[x for x in speed["rows"] if x["stable"] and x["stocks"]>=100]
    if not passing:
        raise ValueError("研究期测时未过稳定性或样本门槛，保留研究用途，不能冻结")
    if cfg["samples"]!=passing[0]["samples"]:
        raise ValueError(f"请使用测时达标的最低采样数 {passing[0]['samples']}")
    return speed


def check_dates(cfg,dates):
    mode = cfg["mode"]
    if cfg["source"]!="user":
        if mode in ("freeze","gate","evaluate","shadow"):
            raise ValueError("演示数据不能用于冻结、留出或前瞻")
        return
    if mode in ("audit","shadow"):
        return
    start = pd.Timestamp("2024-06-01")
    if not cfg["experience"]:
        raise ValueError("先填写最早开始系统看盘、模拟或实盘的月份")
    cutoff = pd.Timestamp(cfg["experience"]+"-01")
    if mode in ("freeze","gate","evaluate","prepare","historical_gate"):
        if dates.min()<start or dates.max()>=cutoff or not cfg["start"] or not cfg["end"] or pd.Timestamp(cfg["start"])<start or pd.Timestamp(cfg["end"])>=cutoff:
            raise ValueError("留出期需明确起止，应从 2024-06 起且早于经验月")
    elif mode=="emotion" and ((LOCK/"evaluate.json").exists() or
           ((LOCK/"gate.json").exists() and not any(x["status"]=="通过"
            for x in load(LOCK/"gate.json")["gate"].values()))):
        return
    elif dates.min()<cutoff and dates.max()>=start:
        raise ValueError("保护留出窗口。研究和测时请选择经验月以后，长期情绪测试可截至 2024-05")


def uses_assumed_availability(frame):
    return ("available_at_basis" in frame
            and frame.available_at_basis.astype(str).str.lower().str.startswith("assumed").any())


def run(cfg,out,progress):
    mode = cfg["mode"]
    lock = LOCK/"plan.json"
    if mode in ("gate","evaluate","shadow"):
        if not lock.exists():
            raise ValueError("需先冻结实验")
        plan = load(lock)
        cfg = dict(plan["config"],mode=mode,next_day=cfg["next_day"])
        m.save_json(out/"effective.json",cfg)
    progress("校验行情、时间戳和股票池")
    frame = m.features(m.read_data(cfg))
    dates = pd.DatetimeIndex(sorted(frame.date.unique()))
    if mode not in ("shadow","audit"):
        if cfg["start"]:
            dates = dates[dates>=pd.Timestamp(cfg["start"])]
        if cfg["end"]:
            dates = dates[dates<=pd.Timestamp(cfg["end"])]
    if len(dates)<(1 if mode=="audit" else 3):
        raise ValueError("区间内交易日不足，请检查起止日期")
    if cfg["source"]=="user" and lock.exists() and mode not in ("audit","gate","evaluate","shadow","freeze"):
        if cfg["experience"]!=load(lock)["config"]["experience"]:
            raise ValueError("已冻结，请使用登记的经验月份")
    check_dates(cfg,dates)
    pool = m.universe(frame,cfg)
    aligned=cfg.get("score_mode","close")=="open_open"
    signal_dates=dates[:-2] if aligned else dates[:-1]
    selected = pool[pool.date.isin(signal_dates)]
    future = dict(zip(signal_dates,zip(dates[1:-1],dates[2:]))) if aligned else dict(zip(signal_dates,dates[1:]))
    summary = dict(mode=mode,source=cfg["source"],start=str(dates[0].date()),end=str(dates[-1].date()))
    if mode=="audit":
        summary["audit"]=audit(frame,pool,out)
        progress("验证 Qlib 日历、报价和交易限制回读")
        with tempfile.TemporaryDirectory(dir=m.LOCAL) as temp:
            provider(frame,Path(temp)/"provider")
        return summary
    if selected.empty:
        raise ValueError("无可用股票，请补足窗口预热数据并核对 member")
    if cfg["switch"]=="external" and "external" not in frame:
        raise ValueError("请提供 external 外部情绪指标")
    if mode in ("freeze","gate","evaluate","shadow","historical_gate"):
        if "available_at" not in frame:
            raise ValueError("正式实验必须提供 available_at")
        if mode=="historical_gate" and ("available_at_basis" not in frame or
                not frame.available_at_basis.astype(str).str.lower().str.startswith("assumed").all()):
            raise ValueError("历史假设验收要求所有输入行显式标注 available_at_basis=assumed…")
        if mode!="historical_gate" and uses_assumed_availability(frame):
            raise ValueError("正式验收需要真实数据时点，18:00 假设仅用于历史排序验收")
        if (pd.to_datetime(frame.available_at)<frame.date+pd.Timedelta(hours=15)).any():
            raise ValueError("完整日线的 available_at 不得早于 15:00")
        if frame.date.map({d:i for i,d in enumerate(sorted(frame.date.unique()))}).groupby(frame.code).diff().gt(1).any():
            raise ValueError("正式实验发现个股日线断档，先补齐停牌等状态")
    if mode=="emotion" and cfg["switch"]=="off":
        raise ValueError("请指定情绪指标")
    identity = stamp(cfg,frame) if mode!="emotion" else {}
    m.save_json(out/"identity.json",identity)
    if mode=="benchmark":
        max_paths = max(m.benchmark_paths(cfg))
        if cfg["batch"] * max_paths > 512:
            raise ValueError(f"本轮最大为 {max_paths} 条路径，批大小最多 {512 // max_paths}")
        groups = {d:g.index.tolist() for d,g in selected.groupby("date")}
        table = m.benchmark(frame,groups,future,cfg,progress)
        write(table,out/"benchmark.csv")
        budget=len(groups)
        if cfg["source"]=="user":
            budget=frame.loc[(frame.date>=pd.Timestamp("2024-06-01")) &
                             (frame.date<pd.Timestamp(cfg["experience"]+"-01")),"date"].nunique()
        summary["benchmark"] = performance(table,budget)
        if cfg["source"]=="user" and dates.min()>=pd.Timestamp(cfg["experience"]+"-01"):
            m.save_json(LOCK/("speed_"+evidence_key(cfg,identity)+".json"),
                        dict(run=out.name,rows=summary["benchmark"]))
        summary["note"]=f"按 {budget} 日估算模型时间，另留读写和重试余量。"
        return summary
    if mode=="freeze":
        if lock.exists():
            raise ValueError("已有冻结计划，不得覆盖")
        if cfg["confirmed"] is not True or not cfg["hypothesis"].strip():
            raise ValueError("请填写研究假设并确认留出及预算")
        if "available_at" not in frame or selected.date.nunique()!=len(future):
            raise ValueError("需提供 available_at，且每个信号日必须有候选股票")
        if any(rule["field"] not in frame and rule["field"]!="score" for rule in cfg["rules"]):
            raise ValueError("冻结条件缺少对应数据列")
        if (selected.groupby("date").size()>=100).sum()<120:
            raise ValueError("至少需要 120 个有 100 只候选股票的交易日")
        has_pattern = any(cfg.get("pattern",{}).get(k) for k in ("entry","exit"))
        if not cfg["rules"] and not has_pattern and cfg["switch"]=="off" and cfg["exposure"]==100:
            raise ValueError("请为 B 线设置至少一项改动")
        if cfg["switch"]=="external" and frame.external.isna().all():
            raise ValueError("情绪指标全部缺失")
        if "custom" in [rule["field"] for rule in cfg["rules"]] and selected.custom.isna().all():
            raise ValueError("自定义因子全部缺失")
        evidence=verify_benchmark(cfg,identity)
        snapshot = dict(config=cfg,identity=identity,benchmark=evidence,created=datetime.now().astimezone().isoformat())
        snapshot["id"] = m.digest(snapshot)
        m.save_json(lock,snapshot)
        m.save_json(out/"plan.json",snapshot)
        summary["note"]="已冻结 "+snapshot["id"]
        return summary
    if mode in ("gate","evaluate","shadow"):
        if m.digest({k:v for k,v in plan.items() if k!="id"})!=plan["id"]:
            raise ValueError("冻结计划校验失败")
        if mode=="shadow":
            from shadow import record
            return record(frame,pool,dates,cfg,identity,plan,out,progress)
        if identity!=plan["identity"]:
            raise ValueError("冻结后的行情、模型或程序发生变化，请使用冻结快照")
        done = LOCK/(mode+".json")
        if done.exists():
            raise ValueError("本关已执行，查看历史记录 "+load(done)["run"])
        if mode=="evaluate":
            if not (LOCK/"gate.json").exists():
                raise ValueError("先运行第 0 关")
            allowed = [int(k) for k,v in load(LOCK/"gate.json")["gate"].items() if v["status"]=="通过"]
            if not allowed:
                raise ValueError("无通过第 0 关的期限，停止历史验收")
    else:
        allowed = [1] if aligned else [1,5]
    if mode=="emotion":
        signals = selected.assign(score=0.)
    else:
        signals = prediction(frame,selected,future,cfg,identity,progress)
    if mode=="prepare":
        summary["note"]=f"已缓存 {len(signals)} 条打分，未计算收益"
        return summary
    if mode in ("research","gate","historical_gate"):
        progress("检验十组收益和分块置信区间")
        summary["gate"]={str(h):gate(frame,signals,dates,h,out) for h in ([1] if aligned else (1,5))}
        if aligned:
            reference=signals.assign(score=signals.reference_score)
            summary["ranking_reference"]=gate(frame,reference,dates,1,out,filename="gate_reference_1d.csv")
            summary["ranking_comparison"]=compare_rankings(out/"gate_1d.csv",out/"gate_reference_1d.csv")
            summary["note"]="1 日探索。第 2 日预测开盘 ÷ 第 1 日预测开盘 − 1；对照为第 1 日预测收盘 ÷ 当日收盘 − 1。"
    if mode=="historical_gate":
        write(signals[["date","code","score","momentum"]],out/"scores.csv")
        summary["note"]="使用用户明确登记的历史可用时点假设。历史交付时点未经核验，本轮独立于终极前瞻留出。"
    if mode not in ("gate","historical_gate"):
        write(signals[["date","code","score","momentum"]+(["reference_score"] if aligned else [])],out/"scores.csv")
        progress("写入 Qlib 并核对行情")
        with tempfile.TemporaryDirectory(dir=m.LOCAL) as temp:
            exchange = provider(frame[frame.date.isin(dates)],Path(temp)/"provider")
            summary["tracks"]=backtest(frame,signals,dates,cfg,out,progress,exchange,allowed,
                                      formal=mode=="evaluate",emotion=mode=="emotion")
    if mode in ("gate","evaluate"):
        m.save_json(done,dict(run=out.name,**summary))
    return summary


def performance(table,n):
    results = []
    for sample,g in table.groupby("samples"):
        median=g.seconds.median()
        p90=g.seconds.quantile(.9)
        corr=g.rank_corr.median()
        overlap=g.overlap.median()
        results.append(dict(samples=int(sample),median=median,p90=p90,days=g.date.nunique(),
            stocks=g.stocks.min(),corr=corr,overlap=overlap,worst=g.rank_corr.min(),
            hours=median*n/3600,p90_hours=p90*n/3600,peak=g.peak_mb.max(),
            stable=bool(g.date.nunique()>=10 and g.rank_corr.notna().all() and corr>=.9 and overlap>=.8)))
    return results
