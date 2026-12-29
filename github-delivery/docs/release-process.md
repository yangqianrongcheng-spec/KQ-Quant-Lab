# 发布流程

1. 按 `VERSION` 确认候选版本，核对 `CHANGELOG.md`、用户手册与变更一致。
2. 只把这个交付目录作为 GitHub 仓库根目录，确认忽略条目覆盖运行目录、私有行情、报告和账户配置。
3. 仓库所有者确认 `LICENSE` 中的版权主体与拟采用的 MIT 许可。保留 [第三方说明](../THIRD_PARTY.md) 和上游引用。
4. 在 GitHub 的 Windows、Linux、Apple Silicon 三个平台完成工作流。核对三组单元测试、固定模型下载和真实 CPU 最小回测状态。
5. 对依赖、可下载源码、文档与演示配置做一次复核，通过后登记版本并生成 Release。发布验证只使用合成行情。

[本次验证](verification.md)
