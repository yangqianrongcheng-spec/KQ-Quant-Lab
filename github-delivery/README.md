# Kronos × Qlib 双轨研究台

本地浏览器看板，用 Kronos-small 做日线推理，用 Qlib 组件做模拟成交。A 线按模型打分选股，B 线在同一候选池内加上你的规则。两线共用预测、开盘撮合、资金和费用设置，同时提供「仅规则」组合用于比较模型打分的增量。单轮产出包含配置、信号、逐笔订单、持仓、诊断和中文交互图。

![合成行情示范的中文回测看板](docs/dashboard.png)

## 安装与启动

需要 CPython **3.12**、可访问 PyPI、PyTorch、GitHub 和 Hugging Face 的网络，以及可写的项目工作目录。目标平台是 Windows x64、Linux x64 和 macOS 14+ Apple Silicon。使用 CPU，显卡可选。实际验证状态见 [交付验证](docs/verification.md)。

| 系统 | 首次安装 | 日常启动 |
|---|---|---|
| Windows x64 | 双击 `setup.cmd`，或执行 `py -3.12 scripts/setup_env.py --model` | 双击 `start.cmd` |
| Linux x64 | `python3.12 scripts/setup_env.py --model` | `sh start.sh` |
| macOS 14+ Apple Silicon | `python3.12 scripts/setup_env.py --model` | `sh start.sh` |

安装脚本创建 `.venv` 并下载固定版本的官方 Kronos 推理代码和权重。下载校验通过后保存在 `runtime/`。打开 [本机看板](http://127.0.0.1:8765/)，保留启动进程。如果端口已占用，使用 `start.cmd --port 8766` 或 `sh start.sh --port 8766`。模型下载或其他安装问题见 [使用手册](docs/user-guide.md)。

## 第一次使用

1. 选「合成行情」和「探索回测」，保留出厂配置，点击运行。行情是程序生成的，预测会真实调用 CPU 模型。
2. 打开报告或任一中文 Qlib 图。空规则时 A/B 逐笔一致。
3. 把自行取得的日线转换为模板口径，放入 `data/inbox/bars.csv`。切换「自备日线」，先跑「数据体检」，再填研究日期和选股条件。[CSV 模板](data/inbox/bars.example.csv) · [数据说明](docs/data-contract.md)
4. 运行结果在 `outputs/<任务编号>/`。保留该目录即可复核资金、费用、榜单和成交，也可以通过看板载入本次参数。

## 文档与项目文件

| 内容 | 入口 |
|---|---|
| 运行步骤、界面选项、故障排查 | [使用手册](docs/user-guide.md) |
| 用户自行获取数据后的接入、时点和复权约定 | [数据说明](docs/data-contract.md) |
| 源码导航、架构、缓存和模拟撮合 | [开发与源码介绍](docs/architecture.md) |
| 研究、冻结、第 0 关、前瞻留出 | [实验流程](docs/research-workflow.md) |
| 验证记录和跨平台流水线 | [交付验证](docs/verification.md) · [CI](.github/workflows/verify.yml) |
| 贡献、版本和发布检查 | [贡献指南](CONTRIBUTING.md) · [变更记录](CHANGELOG.md) · [发布流程](docs/release-process.md) |

代码为本地模拟研究用途。手动编辑在本机可用。自然语言助手可选，需要另外安装并登录 Codex CLI。市场数据由使用者选择有权使用的来源自行获取。项目的许可证与外部依赖见 [LICENSE](LICENSE) 和 [第三方说明](THIRD_PARTY.md)。
