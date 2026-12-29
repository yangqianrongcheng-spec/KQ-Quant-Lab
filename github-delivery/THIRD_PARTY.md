# 第三方项目与数据

- [Kronos 原项目](https://github.com/shiyu-coder/Kronos) 的推理代码采用 MIT 许可。安装时下载固定提交中的推理文件及上游许可。模型来自 [Kronos-small](https://huggingface.co/NeoQuasar/Kronos-small) 和 [Kronos-Tokenizer-base](https://huggingface.co/NeoQuasar/Kronos-Tokenizer-base)。仓库保留来源、提交和 SHA-256 清单，并在安装时核验。用外部环境时，模型布局为 `model/*.py`、`weights/Kronos-small/`、`weights/Kronos-Tokenizer-base/`，两份权重目录都含 `config.json` 和 `model.safetensors`。
- [Microsoft Qlib](https://github.com/microsoft/qlib) 用于本地报价和持仓组件及统计图表。Flask、PyTorch、Plotly 等依赖由安装过程分别获取，各自许可随原始包。
- 用户自行取得市场数据并遵循来源条款。仓库内 CSV 是合成格式示例，演示日线也由程序生成。
