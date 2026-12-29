# 开发与源码介绍

```mermaid
flowchart LR
  U[浏览器] --> A[Flask 本机 API]
  A --> W[独立任务进程]
  T[用户日线或合成行情] --> D[字段校验与过去数据特征]
  D --> K[Kronos CPU 推理与逐日缓存]
  W --> D
  K --> E[排序检验]
  K --> B[A、B、仅规则目标]
  B --> Q[Qlib 组件与开盘撮合账本]
  E --> O[诊断 JSON 与 CSV]
  Q --> O
  Q --> H[中文 Qlib HTML]
  O --> U
  H --> U
```

| 文件 | 职责 |
|---|---|
| `src/app.py`、`src/worker.py` | 本机 API、后台任务状态、终止请求、结果下载。浏览器独立于长耗时任务。 |
| `src/market.py` | 配置边界、读取 CSV、计算过去窗口特征、依日期取样、原版推理。 |
| `src/patterns.py`、`src/strategy_inspector.py` | 形态条件与当日边界预览。 |
| `src/engine.py` | 切分研究区间、测时、缓存身份、A/B 编排、冻结与诊断。 |
| `src/ledger.py` | 同池选股、Qlib 数据和持仓组件、开盘撮合、费用、拒单、委托及持仓账本。 |
| `src/stats.py`、`src/gate_diagnostics.py` | 横截面 RankIC、分组、分块置信区间与验收原因。 |
| `src/reports.py`、`src/summary_md.py` | 中文图表与本轮报告。 |
| `src/shadow.py` | 冻结计划下的手动影子记账与顺序校验。 |
| `src/strategy_codex.py`、`src/pattern_codex.py` | 可选 Codex CLI 参数翻译。 |
| `src/templates/`、`src/static/` | 中文页面、表单校验、图表与进度刷新。 |

## 关键时间约定

信号在第 `t` 日收盘后计算。回看窗口的最后一条行情属于该日。实际成交从下一交易日开盘开始。检验标签取 `t+1+h` 开盘除以 `t+1` 开盘减一，价格使用同口径复权。模拟成交受整手、限价和停牌约束。形态退出只对已有持仓触发。

设为空规则的 B 线逐笔对齐 A 线。仅规则组合共享 B 线过滤、仓位和退出条件，候选按当日可知的 20 日均成交额排序。输入、引擎、模型和采样设置共同构成预测缓存的标识。单次文件以临时文件原子替换，重新运行相同配置时按天复用已落盘预测。

## 运行验证

在有依赖的解释器中运行 `python -B -X utf8 -m unittest discover -s tests`。下载模型后运行 `python -B -X utf8 scripts/smoke.py`。后者启动隔离看板提交合成回测，核对双线账本、1 日和 5 日三组中文图，以及报告下载。跨系统流水线执行同一组验证。[CI 配置](../.github/workflows/verify.yml)
