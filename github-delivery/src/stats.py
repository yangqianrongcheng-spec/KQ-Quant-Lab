"""Cross-sectional ranking, matched comparisons and block-bootstrap intervals."""
import numpy as np
import pandas as pd


def resample(n, block=10):
    rng = np.random.default_rng(2027)
    starts = rng.integers(0,n,(2000,(n+block-1)//block))
    return ((starts[:,:,None]+np.arange(block))%n).reshape(2000,-1)[:,:n]


def interval(values):
    return [float(x) for x in np.quantile(values,[.025,.975])]


def gate(frame, signals, dates, horizon, folder,filename=None):
    quotes = frame.pivot(index="date",columns="code",values="adj_open").reindex(dates)
    quotes = quotes.mask(frame.pivot(index="date",columns="code",values="suspended").reindex(dates).eq(1))
    # Signal is produced after close. The label begins at the next opening auction.
    labels = quotes.shift(-1-horizon)/quotes.shift(-1)-1
    daily = []
    for date,group in signals.groupby("date"):
        if date not in dates[:-1-horizon]:
            continue
        ordered = group.sort_values(["score","code"])
        score = ordered.set_index("code").score
        ret = labels.loc[date].reindex(score.index)
        ranks = np.arange(len(ret))*10//len(ret)+1
        valid = ret.dropna()
        row = dict(date=date,eligible=len(ret),observed=len(valid),offset=dates.get_loc(date)%horizon)
        entry = quotes.iloc[dates.get_loc(date)+1].reindex(score.index)
        row["missing_entry"] = entry.isna().sum()
        row["missing_exit_only"] = (entry.notna() & ret.isna()).sum()
        for k in range(1,11):
            sub = ret[ranks==k]
            row[f"G{k}"] = sub.mean()
            row[f"missing{k}"] = sub.isna().mean()
        if len(valid)>=100 and score.loc[valid.index].nunique()>1 and valid.nunique()>1:
            row["ic"] = score.loc[valid.index].corr(valid,method="spearman")
            row["spread"] = row["G10"]-row["G1"]
        daily.append(row)
    table = pd.DataFrame(daily) if daily else pd.DataFrame(columns=["date"])
    table.to_csv(folder/(filename or f"gate_{horizon}d.csv"),index=False)
    valid = table.dropna(subset=["ic","spread"]) if "ic" in table else table.iloc[:0]
    result = dict(days=len(valid),invalid=len(table)-len(valid),status="证据不足")
    if valid.empty:
        return result
    values = valid[["ic","spread"]].to_numpy()
    bounds = {}
    for block in (5,10,20):
        sampled = values[resample(len(values),block)].mean(axis=1)
        bounds[str(block)] = [interval(sampled[:,0]),interval(sampled[:,1])]
    group_mean = valid[[f"G{i}" for i in range(1,11)]].mean()
    ordering = group_mean.rank().corr(pd.Series(np.arange(10),index=group_mean.index))
    quarters = valid.groupby(valid.date.dt.to_period("Q"))[["ic","spread"]].mean()
    periods = dates[:-1-horizon].to_period("Q")
    complete = quarters.loc[(quarters.index>periods.min())&(quarters.index<periods.max())]
    monthly = valid.date.dt.to_period("M")
    best = valid.groupby(monthly).spread.sum().idxmax()
    excluded = valid[monthly!=best]
    nonoverlap = valid[valid.offset==0]
    result.update(ic=values[:,0].mean(),spread=values[:,1].mean(),positive=(valid.ic>0).mean(),
                  bounds=bounds,groups=group_mean.tolist(),inversions=int((group_mean.diff()<0).sum()),
                  ordering=ordering,quarters={str(q):v.tolist() for q,v in quarters.iterrows()},
                  full_quarters=len(complete),positive_full_quarters=int((complete>0).all(axis=1).sum()),nonoverlap=len(nonoverlap),
                  fixed_means=nonoverlap[["ic","spread"]].mean().tolist(),
                  excluded=str(best),excluding=excluded[["ic","spread"]].mean().tolist())
    if len(valid)>=120 and len(complete):
        if all(b[0]>0 for pair in bounds.values() for b in pair) and ordering>0 and (complete>0).all(axis=1).mean()>.5:
            result["status"]="通过"
        elif any(all(pair[i][1]<0 for pair in bounds.values()) for i in (0,1)):
            result["status"]="反向，暂停"
    return result


def compare_rankings(candidate, reference):
    left,right=(pd.read_csv(p) for p in (candidate,reference))
    fields=["ic","spread"]
    if any(not set(fields).issubset(x.columns) for x in (left,right)):
        return dict(days=0)
    delta=(left.set_index("date")[fields]-right.set_index("date")[fields]).dropna()
    if delta.empty:
        return dict(days=0)
    values=delta.to_numpy()
    result=dict(days=len(values),ic=float(values[:,0].mean()),spread=float(values[:,1].mean()))
    if len(values)>=20:
        boot=values[resample(len(values),10)].mean(axis=1)
        result.update(ic_ci=interval(boot[:,0]),spread_ci=interval(boot[:,1]))
    return result


def drawdown(returns):
    path = np.cumprod(1+returns,axis=-1)
    peak = np.maximum(np.maximum.accumulate(path,axis=-1),1.)
    return (1-path/peak).max(axis=-1)


def metrics(report, capital):
    net = report.account.pct_change().fillna(report.account.iloc[0]/capital-1)
    indexed = report.account/capital
    underwater = indexed < indexed.cummax().clip(lower=1)-1e-10
    gross = (1+report["return"]).prod()-1
    cost = gross-(indexed.iloc[-1]-1)
    months = (1+net).groupby(report.index.to_period("M")).prod()-1
    return dict(net=indexed.iloc[-1]-1,gross=gross,cost_drag=cost,
                drawdown=drawdown(net.to_numpy()),underwater=int(underwater.groupby((~underwater).cumsum()).sum().max()),
                worst_month=months.min(),turnover=report.turnover.mean(),fees=report.fees.sum(),
                tax=report.tax.sum(),commission=report.commission.sum(),slippage=report.slippage.sum(),
                closed=int(report.closed.sum()),rejects=int(report.rejected.sum()),attempts=int(report.attempts.sum()),
                exposure=report.exposure.mean(),cash_days=(report.exposure<1e-8).mean(),
                concentration=report.largest.max())


def compare(a,b,capital):
    left = a.account.pct_change().fillna(a.account.iloc[0]/capital-1).to_numpy()
    right = b.account.pct_change().fillna(b.account.iloc[0]/capital-1).to_numpy()
    sensitivity = {}
    for block in (5,10,20):
        diff, risk = [],[]
        for samples in np.array_split(resample(len(left),block),20):
            x,y = left[samples],right[samples]
            diff.extend((1+y).prod(axis=1)-(1+x).prod(axis=1))
            risk.extend(drawdown(x)-drawdown(y))
        sensitivity[str(block)] = dict(net=interval(diff),risk=interval(risk))
    monthly = pd.Series(right-left,index=a.index).groupby(a.index.to_period("M")).sum()
    open_days = 0
    retreats = 0
    for state in b.switch:
        if state=="关闭" and open_days>=5:
            retreats += 1
        open_days = open_days+1 if state=="开启" else 0
    return dict(net_delta=(b.account.iloc[-1]-a.account.iloc[-1])/capital,
                risk_delta=drawdown(left)-drawdown(right),net_ci=sensitivity["10"]["net"],risk_ci=sensitivity["10"]["risk"],sensitivity=sensitivity,
                different=int(((a.target!=b.target)&(b.switch!="缺失")).sum()),retreats=retreats,
                paired=int((b.switch!="缺失").sum()),best_month=str(monthly.idxmax()))
