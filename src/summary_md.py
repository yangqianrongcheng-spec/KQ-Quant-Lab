"""Write a concise local experiment card without interpreting returns as validation."""
from market import MODES
from gate_diagnostics import display_status, explain


def pct(value):
    return "无" if value is None else f"{100*value:.2f}%"


def save_card(out,cfg,r):
    label = "合成行情演示" if r["source"]=="synthetic" else "用户日线"
    text=[f'# {MODES[r["mode"]]} · {label}',"",f'记录 {out.name}　|　{r["start"]} 至 {r["end"]}',"",
          "## 实验设置","","> "+cfg["hypothesis"].replace("\n"," "),"",
          "实际配置见同目录的 effective.json 或 config.json。详细统计见 result.json。",""]
    if r["source"]!="user":
        text+=["演示数据只验证工程流程，不能用于判断 A 股选股能力。",""]
    if "note" in r:
        text+=[r["note"],""]
    if "audit" in r:
        a=r["audit"]
        text+=[f'共 {a["stocks"]} 只证券、{a["sessions"]} 个日期，检测到 {a["gaps"]} 处证券记录断档。详见 coverage.csv 和 gaps.csv。',""]
    for x in r.get("benchmark",[]):
        text+=[f'- {x["samples"]} 条路径的中位耗时为 {x["median"]:.2f} 秒，排名相关 {x["corr"]}，前 K 重合率 {pct(x["overlap"])}。']
    for h,v in r.get("gate",{}).items():
        text+=[f'## {h} 日排序检验',"",f'{display_status(v)}。有效截面 {v["days"]} 日，平均 RankIC 为 {v.get("ic","无")}，最高组减最低组为 {pct(v.get("spread"))}。',""]
        text.extend("- "+line for line in explain(v))
        text.append("")
    if "ranking_reference" in r:
        alternate=r["ranking_reference"]
        comparison=r["ranking_comparison"]
        text+=["## 开盘打分与原打分对照","",
            f'原打分平均 RankIC {alternate.get("ic","无")}，最高组减最低组 {pct(alternate.get("spread"))}。']
        if comparison["days"]:
            note=("区间见 result.json。" if "ic_ci" in comparison else "少于 20 个同日样本，暂不报告分块区间。")
            text+=[f'同日配对 {comparison["days"]} 日，RankIC 差 {comparison["ic"]:+.4f}，'
                   f'组差变化 {100*comparison["spread"]:+.3f} 个百分点。{note}',""]
    for h,x in r.get("tracks",{}).items():
        text+=[f"## {h} 日调仓","",x["decision"],"",
               "|组合|毛收益|净收益|最大回撤|日均换手|日均仓位|费用合计|完整平仓|拒单|",
               "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for name,y in x["metrics"].items():
            label={"equal":"同池等权","simple":"20 日动量","rule_only":"仅规则 · 流动性排序"}.get(name,name)
            text.append(f'|{label}|{pct(y["gross"])}|{pct(y["net"])}|{pct(y["drawdown"])}|{pct(y["turnover"])}|{pct(y["exposure"])}|{y["fees"]:.2f}|{y["closed"]}|{y["rejects"]}|')
        if any(not y["turnover"] for y in x["metrics"].values()):
            text+=["","存在未成交的组合，需核对交易单位、资金和规则。"]
        if "pair" in x:
            p=x["pair"]
            text+=["",f'配对 {p["paired"]} 天，目标不同 {p["different"]} 天，独立退潮 {p["retreats"]} 次。',
                   f'回撤改善 {100*p["risk_delta"]:.2f} 个百分点，净收益差 {100*p["net_delta"]:.2f} 个百分点。分块区间见 result.json。']
        if "ranking_increment" in x:
            inc=x["ranking_increment"]
            text += ["", "### Kronos 排序增量", "",
                     f'配对 {inc["paired"]} 日，目标不同 {inc["different"]} 日。',
                     f'B 减仅规则的扣费收益差 {100*inc["net_delta"]:+.2f} 个百分点，回撤改善 {100*inc["risk_delta"]:+.2f} 个百分点。']
            if inc["paired"] >= 20:
                lo,hi=inc["net_ci"]
                risk_lo,risk_hi=inc["risk_ci"]
                text.append(f'10 日分块 95% 区间为收益差 {100*lo:+.2f} 至 {100*hi:+.2f} 个百分点，回撤改善 {100*risk_lo:+.2f} 至 {100*risk_hi:+.2f} 个百分点。')
            else:
                text.append("少于 20 个配对日，暂不展示区间。")
        if "ranking_increment_skip" in x:
            text += ["",x["ranking_increment_skip"]]
        text+=[""]
        for track in ("A","B","rule_only"):
            path=out/f"{track}_{h}d.html"
            if path.exists():
                label="仅规则" if track=="rule_only" else f"{track} 线"
                text.append(f"- [{label} Qlib 中文图]({path.name})")
        text+=[""]
    text+=["历史、合成和前瞻结果分开计数。账户收益按净值复合，Qlib 原生图按日收益相加。"]
    (out/"summary.md").write_text("\n".join(text)+"\n",encoding="utf-8")

