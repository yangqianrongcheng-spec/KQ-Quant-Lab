"""Explain ranking-gate results without changing the acceptance criteria."""
def display_status(result):
    status = result.get("status", "证据不足")
    if status != "证据不足":
        return status
    if result.get("days", 0) < 120 or result.get("full_quarters") == 0:
        return "样本不足"
    return "排序未达标" if result.get("bounds") else status


def explain(result):
    days=result.get("days",0)
    reasons=[]
    if days<120:
        reasons.append(f"有效交易日 {days} / 120。每日需要至少 100 只有完整收益标签且可排序的股票")
    quarters=result.get("full_quarters")
    if quarters==0:
        reasons.append("区间没有可纳入完整季度检验的季度")
    elif quarters:
        good=result.get("positive_full_quarters")
        observed=list(sorted(result.get("quarters",{}).items()))
        # Older records only stored quarterly means. Infer the interior if its
        # count agrees with the archived complete-quarter count.
        if good is None and len(observed)==quarters+2 and all(
                x is not None and y is not None for _,(x,y) in observed):
            good=sum(x>0 and y>0 for _,(x,y) in observed[1:-1])
        if good is None:
            good=quarters
        if good/quarters<=.5:
            reasons.append(f"完整季度两项都为正的只有 {good} / {quarters}，要求超过一半")
    if result.get("ordering") is not None and result["ordering"]<=0:
        reasons.append(f"十组收益未随排名正向排列（组序相关 {result['ordering']:.3f}）")
    for i,label in enumerate(("RankIC","最高组减最低组")):
        blocked=[]
        for block,metrics in result.get("bounds",{}).items():
            lo,hi=metrics[i]
            if lo is not None and hi is not None and lo<=0:
                blocked.append((block,lo,hi))
        if blocked:
            block,lo,hi=next((v for v in blocked if str(v[0])=="10"),blocked[0])
            if i==0:
                interval=f"{lo:+.4f} 至 {hi:+.4f}"
            else:
                interval=f"{lo*100:+.2f}% 至 {hi*100:+.2f}%"
            reasons.append(f"{label}的 {block} 日分块 95% 区间为 {interval}，下界未高于 0")
    if not reasons and result.get("status")!="通过":
        reasons.append("已有记录缺少完整诊断字段，可查看本轮逐日分组数据")
    return reasons
