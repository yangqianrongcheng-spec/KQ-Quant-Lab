"""Close-of-session B-line entry and exit patterns."""
import math

import pandas as pd

BOUNDS = {
    "days": (1, 60), "spread": (0.01, 30), "volume": (1, 20),
    "change_min": (-30, 30), "change_max": (-30, 30), "wick": (1, 100),
}
DEFAULT_PATTERN = dict(entry=False, exit=False, days=5, spread=2, volume=1.5,
                       change_min=0, change_max=1, wick=50)


def normalize(raw):
    if not isinstance(raw, dict) or set(raw) - set(DEFAULT_PATTERN):
        raise ValueError("形态参数格式无效")
    pattern = DEFAULT_PATTERN | raw
    for name in ("entry", "exit"):
        if type(pattern[name]) is not bool:
            raise ValueError("形态开关必须为布尔值")
    for name, (lo, hi) in BOUNDS.items():
        number = float(pattern[name])
        if not math.isfinite(number) or not lo <= number <= hi or (name == "days" and not number.is_integer()):
            raise ValueError(f"形态参数 {name} 应在 {lo} 至 {hi} 之间，天数须为整数")
        pattern[name] = int(number) if name == "days" else number
    if pattern["change_min"] > pattern["change_max"]:
        raise ValueError("滞涨下限不能高于上限")
    return pattern


def flags(frame, pattern):
    # Split each history at missing market sessions or suspensions.
    day_no = frame.date.map({d: i for i, d in enumerate(sorted(frame.date.unique()))})
    gap = day_no.groupby(frame.code).diff().ne(1)
    interrupted = gap | frame.suspended.eq(1) | frame.suspended.groupby(frame.code).shift().eq(1)
    segment = interrupted.cumsum()
    close = frame.adj.where(frame.suspended.eq(0))
    groups = close.groupby(segment)
    averages = [groups.transform(lambda s: s.rolling(n).mean()) for n in (5, 10, 20)]
    averages = pd.concat(averages, axis=1)
    spread = 100 * (averages.max(axis=1, skipna=False) / averages.min(axis=1, skipna=False) - 1)
    tight = spread.le(pattern["spread"])
    streak = tight.groupby(segment).transform(lambda s: s.rolling(pattern["days"]).sum())
    volume_base = frame.volume.groupby(segment).transform(lambda s: s.shift().rolling(5).mean())
    change = groups.pct_change(fill_method=None)*100
    wick = 100 * (frame.high-frame[["open","close"]].max(axis=1)) / (frame.high-frame.low).where(frame.high.gt(frame.low))
    exit_signal = (frame.suspended.eq(0) & volume_base.gt(0) & frame.volume.ge(pattern["volume"]*volume_base)
                   & change.between(pattern["change_min"],pattern["change_max"]) & wick.ge(pattern["wick"]))
    return streak.eq(pattern["days"]), exit_signal


def pattern_inputs(frame, signals, dates, pattern):
    exits = frame.iloc[:0][["date","code"]]
    if pattern.get("entry") or pattern.get("exit"):
        entry, exit_flag = flags(frame, pattern)
        if pattern["entry"]:
            signals = signals.assign(pattern_entry=entry.reindex(signals.index))
        if pattern["exit"]:
            exits = frame.loc[exit_flag & frame.date.isin(dates),["date","code"]]
    return signals,exits
