"""Read-only rule checks against the same indicator calculations as the ledger."""
import numpy as np
import pandas as pd

import market as m
from patterns import flags

STRATEGY_KEYS=("rules","rule_match","pattern","switch","switch_op","threshold","exposure")


def strategy(raw):
    if not isinstance(raw,dict) or set(raw)-set(STRATEGY_KEYS):
        raise ValueError("策略参数超出 B 线可编辑范围")
    cfg=m.settings(raw)
    return {k:cfg[k] for k in STRATEGY_KEYS}


def rule_spec(rule):
    value=rule["value"]
    delta=max(abs(value)*.0001,.0001)
    inputs=[value-delta,value,value+delta]
    results=m.rule_pass(pd.Series(inputs),rule).tolist()
    return dict(label=m.FEATURES[rule["field"]],op=rule["op"],threshold=value,
                boundary=[dict(position=label,value=x,passed=y)
                          for label,x,y in zip(("低于","等于","高于"),inputs,results)])


def preview(raw, target="", code=""):
    cfg=m.settings(raw)
    frame=m.features(m.read_data(cfg))
    calendar=pd.DatetimeIndex(sorted(frame.date.unique()))
    if cfg["source"]=="user":
        # Preserve the project's reserved historical evaluation window, including for inbox data.
        if not cfg["experience"]:
            raise ValueError("检查自备行情前请填写经验月份")
        release=pd.Timestamp(cfg["experience"]+"-01")
        calendar=calendar[calendar>=release]
    if target:
        day=pd.Timestamp(target)
        if day not in calendar:
            raise ValueError("请选择当前数据源的有效研究交易日")
    else:
        if cfg["start"]:
            calendar=calendar[calendar>=pd.Timestamp(cfg["start"])]
        if cfg["end"]:
            calendar=calendar[calendar<=pd.Timestamp(cfg["end"])]
        if not len(calendar):
            raise ValueError("日期区间没有可用研究行情，请检查数据源与日期")
        day=calendar[-1]
    frame=frame[frame.date.le(day)]
    snapshot=frame[frame.date.eq(day)]
    pool=m.universe(frame,cfg)
    pool=pool[pool.date.eq(day)]
    match_all=cfg["rule_match"]=="all"
    checks=[]
    missing=set()
    for rule in cfg["rules"]:
        column=rule["field"]
        if column not in snapshot:
            missing.add(column)
            values=pd.Series(np.nan,index=snapshot.index)
        else:
            values=snapshot[column]
        passed=m.rule_pass(values,rule).where(np.isfinite(values),None).astype(object)
        # Keep unknowns distinct from failed rules in the preview.
        checks.append((values,passed))
    passed_any=np.zeros(len(snapshot),dtype=bool)
    failed_any=np.zeros(len(snapshot),dtype=bool)
    known_all=np.ones(len(snapshot),dtype=bool)
    for values,passed in checks:
        known=np.isfinite(values.to_numpy())
        decisions=passed.eq(True).to_numpy()
        passed_any|=known & decisions
        failed_any|=known & ~decisions
        known_all&=known
    passes=(~failed_any&known_all if match_all else passed_any) if checks else np.ones(len(snapshot),dtype=bool)
    unknown=(~known_all&(~failed_any if match_all else ~passed_any))
    entry=exit_signal=None
    pattern=cfg["pattern"]
    if pattern["entry"] or pattern["exit"]:
        entry,exit_signal=flags(frame,pattern)
        if pattern["entry"]:
            entry_day=entry.loc[snapshot.index].to_numpy()
            passes &= entry_day
            unknown &= entry_day
    membership=snapshot.index.isin(pool.index)
    switch_state, switch_value=m.sentiment_state(snapshot,cfg)
    switch_state={"开启":"开放","缺失":"缺少数据","关闭":"关闭"}[switch_state]
    if cfg["switch"]=="off":
        switch_state="未启用"
    if code:
        sample=snapshot[snapshot.code.eq(code)]
        if sample.empty:
            raise ValueError("该日期在当前数据源中找不到指定证券代码")
    else:
        mask=pd.Series(passes&membership,index=snapshot.index)
        sample=pd.concat([pool[mask.reindex(pool.index)].head(3),pool[~mask.reindex(pool.index)].head(3)])
    evaluated=pd.Series(np.where(passes,"通过",np.where(unknown,"待核","未通过")),index=snapshot.index)
    sample_rows=[]
    for idx,row in sample.iterrows():
        decisions=[]
        for values,passed in checks:
            v=values.loc[idx]
            decisions.append(dict(value=None if not np.isfinite(v) else float(v),
                                  passed=None if not np.isfinite(v) else bool(passed.loc[idx])))
        sample_rows.append(dict(code=row.code,pool=idx in pool.index,buy=evaluated.loc[idx],
                                entry=None if not pattern["entry"] else bool(entry.loc[idx]),
                                exit=None if not pattern["exit"] else bool(exit_signal.loc[idx]),checks=decisions))
    return dict(date=day.strftime("%Y-%m-%d"),pool=len(pool),passed=int((membership&passes).sum()),
                unknown=int((membership&unknown).sum()),switch_state=switch_state,switch_value=switch_value,
                missing=sorted(missing),rules=[rule_spec(r) for r in cfg["rules"]],sample=sample_rows)
