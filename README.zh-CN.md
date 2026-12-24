# Agent Token Ledger · AI 算力账本

[English](README.md) | [简体中文](README.zh-CN.md)

这周写代码用了多少 Token？哪款工具用得最多？如果把这些用量按 API 单价折算，和月费差多少？

AI 算力账本把 Claude Code、Codex CLI、Gemini CLI、Cursor 等工具的用量汇总到本机。打开浏览器就能看趋势，点进模型明细，还能分清哪些是新输入，哪些来自缓存。

![AI 算力账本的七天用量、缓存复用比例和十四天趋势](docs/dashboard.png)

*图中均为模拟数据。示例里，7 天的 966 万 Token 中有 628 万来自缓存。*

## 先试用，再接入自己的数据

需要 Python 3.9 或更高版本。直接从源码运行，无需安装第三方 Python 包。

```sh
git clone https://github.com/Xiamuxuxu/agent-token-ledger.git
cd agent-token-ledger
python3 tracker.py demo --port 8766
```

浏览器会打开 [演示看板](http://127.0.0.1:8766)，展示 14 天模拟记录。试试切到「7 天」，再点趋势图上的某一天。演示使用独立数据库。点击「刷新」会扫描本机日志并写入当前库，只想看示例时可跳过这一步。

在终端按 Control + C 结束演示。要查看自己的用量，运行以下命令，打开 [本机看板](http://127.0.0.1:8765)。

```sh
python3 tracker.py web
```

macOS 用户也可以双击项目里的 `Agent Token Ledger.app` 或 `start.command`。两者都会在后台启动看板，需要保留整个项目文件夹。若系统拦截未签名的启动器，可直接使用上面的终端命令。

## 怎样读这张账单

- **看用量**　切换今天、近 7 天或近 30 天。下方折线始终展示近 14 天，点击圆点可查看当天的用量。
- **找出最常用的工具**　打开「模型明细」比较工具占比，再点击表格里的模型，查看单次平均用量和缓存占比。
- **对比月费**　在「我的月费」填入美元金额。看板用近 30 天所有已记录工具的折合费用除以这笔月费。若同时使用多个订阅，填入它们的月费总和更有参考价值。
- **保存结果**　「生成晒图」可下载 [1200 × 675 的账单卡片](docs/card.png)。「导出」可保存当前时段的 CSV 明细。

![按工具比较七天 Token 用量和折合费用](docs/models.png)

费用按 [pricing.json](pricing.json) 中的模型单价和汇率估算，未匹配的模型使用默认费率。单价单位为美元／百万 Token。不同工具对缓存、推理和输出的统计口径可能不同，实际收费请以服务商账单为准。

## 数据从哪里来

| 来源 | 使用方式 |
| --- | --- |
| 本机工具 | 启动看板时扫描支持的日志和数据库。打开「本机工具」查看检测结果。能否统计取决于工具版本、日志格式和用量字段。 |
| 网页对话 | 点「补录」粘贴对话，或在 Chrome / Edge 的扩展管理页打开开发者模式，选择「加载已解压的扩展程序」，选中 [browser_extension](browser_extension/)。扩展需要本机看板运行在 8765 端口。 |
| CSV 账单 | 点「补录」→「拖入平台账单」。可用列包括 `date`、`agent`、`model`、`input_tokens`、`output_tokens` 和 `cache_read_tokens`。同一批用量请避免从多个渠道重复导入。 |
| 自建 API 客户端 | 可选运行 `python3 tracker.py proxy`，将兼容客户端的 API 基础地址设为 `http://127.0.0.1:8787/v1`。默认上游为 OpenAI，统计依赖非流式 JSON 响应中的用量字段。 |

### 隐私与边界

- 普通看板在本机解析日志，将用量、模型、时间和可能包含项目名、会话标识及来源路径的记录写入 `~/.agent_token_tracker/ledger.db`。分享 CSV 前请检查项目和会话列。
- 网页扩展在支持的页面读取输入和回复文字，按字符估算用量，再将数值、模型标签和从页面路径提取的会话标识发送给本机看板。网页估算可能漏计或重复计入。
- 代理是可选功能，会把请求正文和认证信息转发给上游。只连接可信服务，避免把密钥放在 URL 中。看板和代理默认只监听本机，请勿将端口暴露到公网。

## 命令与开发

```sh
python3 tracker.py report --days 7 --currency CNY
python3 tracker.py import-csv usage.csv
python3 tracker.py export-csv report.csv --days 30
python3 -m unittest discover -s tests -v
```

[tracker.py](tracker.py) 提供命令行入口。[token_ledger](token_ledger/) 包含日志适配器、SQLite 账本、计价逻辑、本地代理和看板。前端使用原生 JavaScript 和 Canvas。[测试](tests/) 使用模拟日志、临时数据库和本机 HTTP 服务。

## 许可证

[MIT](LICENSE)
