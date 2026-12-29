"""Local data contract and reproducible Kronos inference."""
import hashlib
import json
import operator
import os
import sys
import time
from datetime import date
from pathlib import Path
from itertools import combinations

import numpy as np
import pandas as pd

from patterns import DEFAULT_PATTERN, normalize

ROOT = Path(__file__).resolve().parents[1]
# Application code can be moved independently from downloaded models and experiment data.
HOME = Path(os.environ.get("WORKBENCH_HOME", ROOT)).expanduser().resolve()
RUNTIME = Path(os.environ.get("KRONOS_RUNTIME", HOME / "runtime")).expanduser().resolve()
INBOX = HOME / "data/inbox"
OUTPUT = HOME / "outputs"
LOCAL = HOME / "local"
TEMPLATE = ROOT / "data/inbox/bars.example.csv"
for directory in (INBOX, OUTPUT, LOCAL / "cache", LOCAL / "frozen", LOCAL / "shadow"):
    directory.mkdir(parents=True, exist_ok=True)
PRICE = ["open", "high", "low", "close"]
FIELDS = PRICE + ["volume", "amount"]
COLUMNS = ["date", "code"] + FIELDS + ["factor", "member", "suspended", "upper", "lower", "lot"]
DEFAULT = dict(score_mode="close", pattern=DEFAULT_PATTERN, dataset="inbox", source="synthetic", mode="research", start="", end="", experience="", next_day="",
               capital=100000, count=5, pool=150, cap=20, exposure=100, commission=2.5,
               minimum=5, tax=5, slip=10, window=32, samples=1, seed=42, batch=16,
               temperature=1.0, top_p=0.9, top_k=0, rules=[], rule_match="all", switch="off", switch_op=">=", threshold=40,
               risk=20, improve=1, sacrifice=2, hypothesis="检验个人过滤规则是否改善回撤",
               confirmed=False)
FEATURE_GROUPS = {
    "价格与收益": {"open":"开盘价（元）","high":"最高价（元）","low":"最低价（元）","close":"收盘价（元）",
        "change":"当日涨幅（%）","return_5":"5 日涨幅（%）","return_10":"10 日涨幅（%）","momentum":"20 日涨幅（%）",
        "gap":"开盘缺口（%）","amplitude":"日内振幅（%）"},
    "量能与流动性": {"volume":"成交量（股）","amount":"成交额（元）","liquidity":"20 日均成交额（元）",
        "ratio":"成交量比（相对前 5 日）","amount_ratio":"成交额倍数（相对前 5 日）","volume_ratio_20":"成交量比（相对前 20 日）"},
    "均线与突破": {"ma5":"距 MA5（%）","ma10":"距 MA10（%）","ma20":"距 MA20（%）","ma60":"距 MA60（%）",
        "ma_spread":"MA5/10/20 最大间距（%）","high_20":"距此前 20 日最高价（%）","low_20":"距此前 20 日最低价（%）"},
    "强弱与 K 线形态": {"rsi14":"14 日 RSI（简单均值）","volatility_20":"20 日涨幅波动率（%）",
        "body":"有方向实体占振幅（%）","wick_up":"上影占振幅（%）","wick_down":"下影占振幅（%）"},
    "模型与自定义": {"score":"当前模型打分（%）","custom":"自定义因子"},
}
FEATURES = {k:v for group in FEATURE_GROUPS.values() for k,v in group.items()}
OPS = {">=":"ge","<=":"le",">":"gt","<":"lt"}
SENTIMENT = {
    "off": dict(label="不启用"),
    "broken": dict(label="炸板率", unit="%", op=">=", example=40, detail="触及涨停但收盘未封板的家数 ÷ 触及涨停的家数。"),
    "down": dict(label="跌停家数", unit="家", op=">=", example=10, detail="收盘处于跌停价的股票家数。"),
    "decline_pct": dict(label="下跌家数占比", unit="%", op=">=", example=60, detail="复权收盘下跌的家数 ÷ 可计算涨跌幅的股票数。"),
    "advance_pct": dict(label="上涨家数占比", unit="%", op="<=", example=40, detail="复权收盘上涨的家数 ÷ 可计算涨跌幅的股票数。"),
    "market_return": dict(label="市场等权涨跌幅", unit="%", op="<=", example=-1, detail="所有可计算股票的当日复权涨跌幅算术平均，可填负数。"),
    "above_ma20_pct": dict(label="站上 MA20 的家数占比", unit="%", op="<=", example=40, detail="复权收盘高于 MA20 的家数 ÷ 有完整 MA20 的股票数。"),
    "market_amount_ratio": dict(label="市场成交额倍数", unit="倍", op="<=", example=0.8, detail="当日总成交额 ÷ 此前 5 个交易日的日均总成交额。"),
    "external": dict(label="自定义市场指标", unit="原始单位", op=">=", example=40, detail="读取日线附带的当日 external 值，单位由数据定义。"),
}
MODES = {"audit":"数据体检","benchmark":"采样测时","prepare":"预计算预测","emotion":"长期情绪对照",
         "research":"探索回测","freeze":"冻结实验","gate":"第 0 关","evaluate":"第 1 关与双轨","shadow":"前瞻记账",
         "historical_gate":"18:00 假设下的历史排序验收"}


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def clean(obj):
    if isinstance(obj,dict):
        return {str(k):clean(v) for k,v in obj.items()}
    if isinstance(obj,(tuple,list)):
        return [clean(v) for v in obj]
    if isinstance(obj,np.generic):
        return clean(obj.item())
    if isinstance(obj,float) and not np.isfinite(obj):
        return None
    return obj


def save_json(path, obj):
    obj = clean(obj)
    temp = path.with_suffix(".writing")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False,
                               default=lambda x: x.item()), encoding="utf-8")
    for i in range(6):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if i==5:
                raise
            time.sleep(.05)


def settings(raw):
    cfg = {k: raw.get(k,v) for k,v in DEFAULT.items()}
    if cfg["source"] not in ("synthetic","user") or cfg["mode"] not in MODES:
        raise ValueError("请选择数据和运行模式")
    if cfg["dataset"] != "inbox":
        raise ValueError("未知日线文件")
    if cfg["mode"]=="historical_gate" and cfg["source"]!="user":
        raise ValueError("历史假设验收需要用户日线")
    for key,label in (("start","起始日期"),("end","截止日期"),("next_day","下一交易日")):
        value=cfg[key]
        if value and (not isinstance(value,str) or date.fromisoformat(value).isoformat()!=value):
            raise ValueError(f"{label}使用 YYYY-MM-DD 格式")
    if cfg["start"] and cfg["end"] and cfg["start"]>cfg["end"]:
        raise ValueError("起始日期不能晚于截止日期")
    if cfg["experience"]:
        value=cfg["experience"]
        if not isinstance(value,str) or date.fromisoformat(value+"-01").isoformat()[:7]!=value:
            raise ValueError("经验月份使用 YYYY-MM 格式")
    cfg["pattern"] = normalize(cfg["pattern"])
    if cfg["score_mode"] not in ("close","open_open"):
        raise ValueError("未知预测打分口径")
    if cfg["score_mode"]=="open_open" and cfg["mode"]!="research":
        raise ValueError("开盘到开盘打分仅用于 1 日探索对照")
    bounds = {"capital":(1,1e11),"pool":(1,10000),"count":(1,10000),"cap":(0.01,100),
              "exposure":(0,100),"commission":(0,500),"minimum":(0,1000),"tax":(0,500),
              "slip":(0,500),"window":(20,512),"samples":(1,32),"batch":(1,256),
              "temperature":(0.01,10),"top_p":(0.001,1),"top_k":(0,1024),
              "seed":(0,2147483647),"threshold":(-100000,100000),"risk":(0.01,100),
              "improve":(0,100),"sacrifice":(0,100)}
    for key,(low,high) in bounds.items():
        number = float(cfg[key])
        if not low <= number <= high:
            raise ValueError(f"{key} 应在 {low} 到 {high} 之间")
        if key in ("pool","count","window","samples","batch","seed","top_k"):
            if not number.is_integer():
                raise ValueError(f"{key} 必须是整数")
            number = int(number)
        cfg[key] = number
    if cfg["count"] > cfg["pool"] or cfg["batch"]*cfg["samples"] > 512:
        raise ValueError("持仓数不能超过股票池，批大小 × 采样数不能超过 512")
    if cfg["switch"] not in SENTIMENT:
        raise ValueError("未知情绪指标")
    if cfg["switch_op"] not in OPS:
        raise ValueError("请选择有效的市场情绪关闭条件")
    if cfg["rule_match"] not in ("all","any"):
        raise ValueError("请选择全部满足或任一满足")
    rules = cfg["rules"]
    if not isinstance(rules,list) or len(rules)>20:
        raise ValueError("买入条件最多 20 条")
    cfg["rules"]=[]
    for rule in rules:
        if not isinstance(rule,dict) or set(rule)!={"field","op","value"}:
            raise ValueError("请检查选股条件的字段")
        if rule["field"] not in FEATURES or rule["op"] not in OPS or type(rule["value"]) is bool:
            raise ValueError("请检查选股条件")
        value=float(rule["value"])
        if not np.isfinite(value):
            raise ValueError("阈值必须是有限数字")
        cfg["rules"].append(dict(rule,value=value))
    return cfg


def rule_pass(values, rule):
    return getattr(values,OPS[rule["op"]])(rule["value"]) & np.isfinite(values)


def sentiment_state(group, cfg):
    key = cfg["switch"]
    if key == "off":
        return "开启", None
    value = group[key].iloc[0] if key in group and not group.empty else np.nan
    if not np.isfinite(value):
        return "缺失", None
    compare = getattr(operator, OPS[cfg.get("switch_op", ">=")])
    return ("关闭" if compare(value, cfg["threshold"]) else "开启"), float(value)


def make_demo():
    rng = np.random.default_rng(33)
    days = pd.bdate_range("2023-11-01", periods=248)
    records = []
    for i in range(120):
        close = (10+i/5)*np.exp(np.cumsum(rng.normal(0,0.02,len(days))))
        prev = np.r_[close[0],close[:-1]]
        op = prev*(1+rng.normal(0,0.003,len(days)))
        volume = rng.integers(100000,1000000,len(days))
        records.append(pd.DataFrame(dict(date=days, code=f"DEMO{i:03}",open=op, close=close,
            high=np.maximum(op,close)*1.005,low=np.minimum(op,close)*0.995,volume=volume,
            amount=volume*close, factor=1,member=1,suspended=0,upper=prev*1.1,lower=prev*.9,lot=100)))
    frame = pd.concat(records,ignore_index=True)
    frame["external"] = frame.date.dt.day
    return frame


def read_data(cfg):
    if cfg["source"] == "synthetic":
        frame = make_demo()
    else:
        src = INBOX / "bars.csv"
        if not src.exists():
            raise ValueError(f"请先将日线放到 {src}")
        frame = pd.read_csv(src,dtype={"code":str},encoding="utf-8-sig")
    missing = set(COLUMNS)-set(frame)
    if missing:
        raise ValueError("日线缺少字段 " + ", ".join(sorted(missing)))
    frame = frame.copy()
    frame["date"] = pd.to_datetime(frame.date,format="%Y-%m-%d",errors="raise")
    reservation=LOCAL/"final-holdout-reservation.json"
    if cfg["source"]=="user" and reservation.is_file():
        sealed=json.loads(reservation.read_text(encoding="utf-8"))
        frame=frame.loc[~frame.date.between(pd.Timestamp(sealed["start"]),pd.Timestamp(sealed["end"]))].copy()
    if frame.empty or frame.date.isna().any() or not frame.code.str.fullmatch("[A-Z0-9]{2,16}").fillna(False).all():
        raise ValueError("日期缺失或代码无效，请使用大写字母和数字")
    if frame.duplicated(["date","code"]).any():
        raise ValueError("同一日期和代码有重复记录")
    numeric = COLUMNS[2:]
    for k in numeric + [x for x in ("external","custom","tax_bps") if x in frame]:
        frame[k] = pd.to_numeric(frame[k],errors="raise")
    if not np.isfinite(frame[numeric]).all().all() or (frame[numeric]<0).any().any():
        raise ValueError("必填字段有空值、无穷值或负数。无涨跌幅限制用双零")
    if not frame[["member","suspended"]].isin([0,1]).all().all():
        raise ValueError("member 与 suspended 只能填 0 或 1")
    if (frame[PRICE+["factor","lot"]] <= 0).any().any() or (frame.lot%1 != 0).any():
        raise ValueError("价格、复权因子及交易单位必须为正，交易单位取整数")
    if ((frame.high < frame[PRICE].max(axis=1)) | (frame.low > frame[PRICE].min(axis=1))).any():
        raise ValueError("日线高低价与开收盘不符")
    limited = frame.upper.gt(0)
    if (limited != frame.lower.gt(0)).any() or (limited & ((frame.upper<=frame.lower) |
        (frame.high > frame.upper+1e-6) | (frame.low < frame.lower-1e-6))).any():
        raise ValueError("涨跌停价不完整或价格越界，请检查原始未复权报价")
    for name in ("external","custom"):
        if name in frame and np.isinf(frame[name]).any():
            raise ValueError(f"{name} 不能含无穷值")
    if ((frame.suspended==0)&((frame.volume<=0)|(frame.amount<=0))).any():
        raise ValueError("非停牌日成交量和成交额必须为正")
    if "tax_bps" in frame and not frame.tax_bps.between(0,500).all():
        raise ValueError("tax_bps 超范围或缺失")
    frame = frame.sort_values(["code","date"]).reset_index(drop=True)
    if "external" in frame and frame.groupby("date").external.nunique(dropna=False).gt(1).any():
        raise ValueError("同一天 external 必须一致")
    if "available_at" in frame:
        available = pd.to_datetime(frame.available_at)
        if available.isna().any() or (available.dt.normalize()!=frame.date).any() or (available>frame.date+pd.Timedelta(hours=20)).any():
            raise ValueError("available_at 缺失、跨日或超过当天 20:00")
    return frame


def features(df):
    df = df.copy()
    df["adj"] = df.close*df.factor
    df["adj_open"] = df.open*df.factor
    by = df.groupby("code",sort=False)
    df["liquidity"] = by.amount.transform(lambda x:x.rolling(20).mean())
    df["momentum"] = by.adj.pct_change(20,fill_method=None)*100
    df["change"] = by.adj.pct_change(fill_method=None)*100
    df["ratio"] = df.volume/by.volume.transform(lambda x:x.shift().rolling(5).mean()).replace(0,np.nan)
    df["adj_high"]=df.high*df.factor
    df["adj_low"]=df.low*df.factor
    previous=by.adj.shift()
    spread=(df.high-df.low).where(df.high.gt(df.low))
    df["gap"]=100*(df.adj_open/previous-1)
    df["amplitude"]=100*(df.adj_high-df.adj_low)/previous
    df["body"]=100*(df.close-df.open)/spread
    df["wick_up"]=100*(df.high-df[["open","close"]].max(axis=1))/spread
    df["wick_down"]=100*(df[["open","close"]].min(axis=1)-df.low)/spread
    for n in (5,10):
        df[f"return_{n}"]=100*by.adj.pct_change(n,fill_method=None)
    averages={}
    for n in (5,10,20,60):
        averages[n]=by.adj.transform(lambda v:v.rolling(n).mean())
        df[f"ma{n}"]=100*(df.adj/averages[n]-1)
    envelope=pd.concat([averages[n] for n in (5,10,20)],axis=1)
    df["ma_spread"]=100*(envelope.max(axis=1,skipna=False)/envelope.min(axis=1,skipna=False)-1)
    df["high_20"]=100*(df.adj/by.adj_high.transform(lambda v:v.shift().rolling(20).max())-1)
    df["low_20"]=100*(df.adj/by.adj_low.transform(lambda v:v.shift().rolling(20).min())-1)
    df["amount_ratio"]=df.amount/by.amount.transform(lambda v:v.shift().rolling(5).mean()).replace(0,np.nan)
    df["volume_ratio_20"]=df.volume/by.volume.transform(lambda v:v.shift().rolling(20).mean()).replace(0,np.nan)
    changes=by.adj.diff()
    gain=changes.clip(lower=0).groupby(df.code).transform(lambda v:v.rolling(14).mean())
    loss=(-changes.clip(upper=0)).groupby(df.code).transform(lambda v:v.rolling(14).mean())
    df["rsi14"]=100*gain/(gain+loss).where(gain+loss>0)
    df.loc[gain.eq(0)&loss.eq(0),"rsi14"]=50
    df["volatility_20"]=df.change.groupby(df.code).transform(lambda v:v.rolling(20).std(ddof=0))
    df["history"] = by.cumcount()+1
    df["blockbuy"] = (df.suspended.eq(1) | (df.upper.gt(0)&df.open.ge(df.upper-1e-7)))
    df["blocksell"] = (df.suspended.eq(1) | (df.lower.gt(0)&df.open.le(df.lower+1e-7)))
    touched = df.upper.gt(0)&df.high.ge(df.upper-1e-7)&df.suspended.eq(0)
    broken = touched & df.close.lt(df.upper-1e-7)
    down = df.lower.gt(0)&df.close.le(df.lower+1e-7)&df.suspended.eq(0)
    df["down"] = down.groupby(df.date).transform("sum")
    df["broken"] = 100*broken.groupby(df.date).transform("sum")/touched.groupby(df.date).transform("sum").replace(0,np.nan)

    tradable = df.member.eq(1) & df.suspended.eq(0) & df.close.gt(0) & np.isfinite(df.close)
    returns = df.change.where(tradable & np.isfinite(df.change))
    breadth = (returns.notna().groupby(df.date).transform("sum")).replace(0,np.nan)
    df["decline_pct"] = 100*returns.lt(0).groupby(df.date).transform("sum")/breadth
    df["advance_pct"] = 100*returns.gt(0).groupby(df.date).transform("sum")/breadth
    df["market_return"] = returns.groupby(df.date).transform("mean")
    ma20 = df.ma20.where(tradable & np.isfinite(df.ma20))
    ma_count = ma20.notna().groupby(df.date).transform("sum").replace(0,np.nan)
    df["above_ma20_pct"] = 100*ma20.gt(0).groupby(df.date).transform("sum")/ma_count
    amount = df.amount.where(tradable & df.amount.gt(0) & np.isfinite(df.amount))
    daily_amount = amount.groupby(df.date,sort=True).sum(min_count=1)
    amount_baseline = daily_amount.shift(1).rolling(5).mean()
    df["market_amount_ratio"] = df.date.map(daily_amount/amount_baseline)
    return df


def universe(df, cfg):
    valid = (df.member==1)&(df.suspended==0)&(df.history>=max(21,cfg["window"]))
    return df[valid].sort_values(["date","liquidity","code"],ascending=[True,False,True]).groupby("date").head(cfg["pool"])


def model_files():
    paths = [RUNTIME / "model" / name for name in ("__init__.py", "kronos.py", "module.py")]
    for model in ("Kronos-Tokenizer-base", "Kronos-small"):
        paths.extend(RUNTIME / "weights" / model / name for name in ("config.json", "model.safetensors"))
    if any(not path.is_file() for path in paths):
        raise ValueError("缺少 Kronos 模型。先执行 scripts/fetch_model.py，或设置 KRONOS_RUNTIME 指向已安装环境。")
    return paths


def predictor():
    model_files()
    sys.path.insert(0,str(RUNTIME))
    import torch
    from model import Kronos, KronosTokenizer, KronosPredictor
    torch.set_num_threads(4)
    weights = RUNTIME / "weights"
    tok = KronosTokenizer.from_pretrained(str(weights/"Kronos-Tokenizer-base"),local_files_only=True).eval()
    model = Kronos.from_pretrained(str(weights/"Kronos-small"),local_files_only=True).eval()
    return KronosPredictor(model,tok,device="cpu",max_context=512)


def infer(model, frame, indices, next_date, cfg, samples, seed):
    import torch
    future = pd.Series(list(next_date) if isinstance(next_date,tuple) else [next_date])
    aligned=cfg.get("score_mode","close")=="open_open"
    if len(future)!=(2 if aligned else 1):
        raise ValueError("预测交易日期数与打分口径不同")
    torch.manual_seed(seed + int(future.iloc[0].strftime("%Y%m%d")))
    result = []
    for start in range(0,len(indices),cfg["batch"]):
        histories, stamps = [], []
        for idx in indices[start:start+cfg["batch"]]:
            window = frame.iloc[idx-cfg["window"]+1:idx+1]
            values = window[FIELDS].copy()
            values[PRICE] = values[PRICE].mul(window.factor/window.factor.iloc[-1],axis=0)
            histories.append(values)
            stamps.append(window.date.reset_index(drop=True))
        with torch.inference_mode():
            paths = model.predict_batch(histories,stamps,[future]*len(stamps),pred_len=len(future),
                        T=cfg["temperature"],top_p=cfg["top_p"],top_k=cfg["top_k"],
                        sample_count=samples,verbose=False)
        if aligned:
            opens=np.asarray([path.open.to_numpy() for path in paths])
            if not np.isfinite(opens).all() or (opens<=0).any():
                raise ValueError("模型返回了无效开盘价")
            result.extend(100*(opens[:,1]/opens[:,0]-1))
        else:
            result.extend(float(path.close.iloc[0]) for path in paths)
    scores=np.asarray(result)
    if not aligned:
        scores=100*(scores/frame.loc[indices,"close"].to_numpy()-1)
    if not np.isfinite(scores).all():
        raise ValueError("模型返回了无效打分")
    return scores


def benchmark_paths(cfg):
    return sorted({1, 4, 8, cfg["samples"]})


def benchmark(frame, groups, future, cfg, progress):
    import psutil
    model = predictor()
    rows = []
    dates = list(groups)[-10:]
    for i,date in enumerate(dates):
        idx = groups[date]
        for n in benchmark_paths(cfg):
            scores,times = [],[]
            for k in range(3):
                progress(f"采样测时 {i+1}/{len(dates)} 日 · {n} 条路径 · 种子 {k+1}/3")
                start = time.perf_counter()
                scores.append(pd.Series(infer(model,frame,idx,future[date],cfg,n,cfg["seed"]+k)))
                times.append(time.perf_counter()-start)
            for rep,(a,b) in enumerate(combinations(range(3),2)):
                left,right = scores[a],scores[b]
                top = min(cfg["count"],len(idx))
                overlap = len(set(left.nlargest(top).index)&set(right.nlargest(top).index))/top
                rows.append(dict(date=date,samples=n,seed=cfg["seed"]+a,other_seed=cfg["seed"]+b,
                    stocks=len(idx),rank_corr=left.corr(right,method="spearman") if len(idx)>1 else np.nan,
                    overlap=overlap,timed_seed=cfg["seed"]+rep,seconds=times[rep],peak_mb=psutil.Process().memory_info().peak_wset/2**20))
    return pd.DataFrame(rows)
