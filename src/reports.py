from plotly.offline import get_plotlyjs
from qlib.contrib.report.analysis_position import report_graph


def _ensure_plotly_js(destination):
    asset = destination.parent.parent / "_assets" / "plotly.min.js"
    if not asset.is_file():
        asset.parent.mkdir(parents=True, exist_ok=True)
        temp = asset.with_suffix(".writing")
        temp.write_text(get_plotlyjs(), encoding="utf-8")
        temp.replace(asset)
    return "../_assets/plotly.min.js"

def save_chinese_report(report, destination, title):
    labels = {
        "cum_bench": "基准累计收益",
        "cum_return_wo_cost": "策略累计收益（未扣费）",
        "cum_return_w_cost": "策略累计收益（扣费后）",
        "return_wo_mdd": "策略回撤（未扣费）",
        "return_w_cost_mdd": "策略回撤（扣费后）",
        "cum_ex_return_wo_cost": "累计超额收益（未扣费）",
        "cum_ex_return_w_cost": "累计超额收益（扣费后）",
        "turnover": "日换手率",
        "cum_ex_return_w_cost_mdd": "超额收益回撤（扣费后）",
        "cum_ex_return_wo_cost_mdd": "超额收益回撤（未扣费）",
    }
    toolbar = {
        "Download plot as a png": "下载为 PNG",
        "Zoom": "缩放",
        "Pan": "平移",
        "Box Select": "框选",
        "Lasso Select": "套索选择",
        "Zoom in": "放大",
        "Zoom out": "缩小",
        "Autoscale": "自动缩放",
        "Reset axes": "重置坐标轴",
        "Show closest data on hover": "显示最近数据点",
        "Compare data on hover": "对比数据",
        "Toggle Spike Lines": "切换辅助线",
    }
    config = {
        "locale": "zh-CN",
        "locales": {"zh-CN": {"dictionary": toolbar}},
        "displaylogo": False,
        "toImageButtonOptions": {"filename": "双轨研究_Qlib_回测"},
    }
    figures = report_graph(report, show_notebook=False)
    for figure in figures:
        figure.update_layout(
            title=title,
            font_family="Microsoft YaHei, Noto Sans CJK SC, sans-serif",
            legend_title_text="指标",
        )
        figure.update_yaxes(tickformat=".1%")
        figure.update_xaxes(title_text="交易日期", row=7, col=1)
        for trace in figure.data:
            name = labels[trace.name.replace(" ", "_")]
            trace.update(
                name=name,
                hovertemplate=f"{name}：%{{y:.2%}}<br>交易日期：%{{x}}<extra></extra>",
            )

    plotly_ref = _ensure_plotly_js(destination)
    html = "\n".join(
        figure.to_html(
            full_html=False,
            include_plotlyjs=plotly_ref if index == 0 else False,
            config=config,
        )
        for index, figure in enumerate(figures)
    )
    destination.write_text(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        "<title>双轨研究｜Qlib 中文回测报告</title>"
        "<body><p>收益和回撤采用 Qlib 原生口径，累计收益按日收益加总。</p>"
        f"{html}</body></html>",
        encoding="utf-8",
    )


