# Harness Bench Agent

面向 [Harness Bench](https://bench.ainami.tech) 的轻量级 headless 解题 Agent：通过 Runner 提供的临时模型网关进行多轮工具调用，完成联网检索、网页/PDF/图片阅读、本地计算和密文分析，并输出 Runner 要求的 `<hb_result>` 与 `trace.jsonl`。

## 文件说明

- `main.py`：Agent 主程序。实现模型网关调用、搜索/抓取/图片/本地 Python/文件写出等工具、时间预算管理、<code>trace.jsonl</code> 记录和最终答案提交。
- `hill_solver.py`：Hill 密码（UTF-8 字节分组、模 256）的已知明文线索攻击辅助模块。
- `crypto_solver.py`：通用密文任务分析模块，尝试识别/破解 Hill、Affine、Vigenère、Columnar 等编码。
- `launcher.cs`：Windows 启动器源码，负责把 Runner 传入的参数原样转发给 Python 解释器执行 `main.py`。

## 主要设计

- **多引擎检索**：并行搜索 Bing RSS / Baidu / 360 / Toutiao，去重后按相关度提供摘要。
- **网页与文档读取**：支持 HTML 正文抽取、PDF 文本抽取（pdftotext）、图片链接提取与视觉查看、页内相关链接提示及多语言页面内容。
- **本地计算**：内置 `run_python` 工具，可执行数据分析、统计、格式转换与密码学计算，生成的轨迹保存在每题工作目录。
- **时间与稳定性控制**：按题目时限设置模型调用/tool 执行预算，保留最终答题时间；对空响应、超时、DSML 工具调用标记、重复工具调用等进行兜底处理，避免提交空答案或因超时中断。
- **评测协议兼容**：严格生成符合 Runner 要求的 `<hb_result>`（answer / outputs / trace）和连续 `seq` 的 JSONL 轨迹文件。

## 运行方式

Agent 由 Harness Bench Runner 调用，通常不需要单独运行：

```bash
harness-bench run --data-id <bench-data-id> -- agent.exe
```

Runner 会通过 `--baseurl`、`--key`、`prompt` 参数向 Agent 传入临时模型网关地址、凭据和题目文本。本仓库不包含任何真实凭据、登录态或评测平台数据。
