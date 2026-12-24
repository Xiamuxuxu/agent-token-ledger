# Agent Token Ledger · AI 算力账本

[English](README.md) | [简体中文](README.zh-CN.md)

How many tokens did you use this week? Which tool accounted for the most? How does that usage compare with your monthly subscriptions?

Agent Token Ledger brings usage from Claude Code, Codex CLI, Gemini CLI, Cursor and other tools into one local dashboard. Follow daily trends, then drill into a model to see how much input came from the cache.

![Seven days of token usage, cache reuse and a 14-day trend](docs/dashboard.png)

*All screenshots use sample data. In this example, cache reads account for 6.28 million of the 9.66 million tokens recorded over seven days.*

## Quick start

Run from source with Python 3.9 or later. The dashboard uses the Python standard library. The interface and command output are in Simplified Chinese.

```sh
git clone https://github.com/Xiamuxuxu/agent-token-ledger.git
cd agent-token-ledger
python3 tracker.py demo --port 8766
```

The [demo](http://127.0.0.1:8766) opens with 14 days of sample activity in a separate database. Choose **7 天** and click a point on the trend line. Skip **刷新** (rescan) to keep the demo limited to sample data. A rescan imports local logs into the active database.

Press Control + C to stop the demo. Run the following command to open [your own dashboard](http://127.0.0.1:8765).

```sh
python3 tracker.py web
```

On macOS, double-click `Agent Token Ledger.app` or `start.command` to run the dashboard in the background. Keep the launcher in the project folder alongside the Python files. If macOS blocks the unsigned launcher, use the terminal command above.

## Reading the dashboard

- **Usage** — Switch between today, the last 7 days and the last 30 days. The trend line always covers 14 days. Select a point to inspect a single day.
- **Tools and models** — Open **模型明细** to compare tools. Select a model row for average tokens per call and the share of tokens read from cache.
- **Subscription comparison** — Enter your monthly spend in USD under **我的月费**. The dashboard divides the estimated API cost of all recorded activity over 30 days by that amount. If you track several subscriptions together, enter their combined monthly cost.
- **Export** — Choose **生成晒图** to download a [1200 × 675 summary card](docs/card.png) or **导出** to save the selected period as CSV.

![Token volume and estimated cost by tool](docs/models.png)

[pricing.json](pricing.json) defines rates in USD per million tokens and the CNY exchange rate. Unmatched models use fallback rates. Providers may count cached input, reasoning and output differently. Check your provider’s invoice for actual charges.

## Data sources

| Source | How to use it |
| --- | --- |
| Local tools | The dashboard scans supported logs and databases at startup. Open **本机工具** to see what it detected. Coverage depends on the tool version, log format and available usage fields. |
| Browser chats | Paste a conversation under **补录**, or enable developer mode in Chrome or Edge and load [browser_extension](browser_extension/) as an unpacked extension. Keep the dashboard running on port 8765. |
| CSV files | Choose **补录 → 拖入平台账单**. Supported columns include `date`, `agent`, `model`, `input_tokens`, `output_tokens` and `cache_read_tokens`. Avoid counting the same activity through multiple sources. |
| API clients | Optionally run `python3 tracker.py proxy` and point a compatible client at `http://127.0.0.1:8787/v1`. The default upstream is OpenAI. Usage tracking requires a non-streaming JSON response with usage metadata. |

### Privacy and limitations

- The dashboard parses logs locally. It stores usage, models and timestamps in `~/.agent_token_tracker/ledger.db`. Records may include project names, session IDs and source paths. Review the project and session columns before sharing a CSV.
- The extension reads prompts and replies on supported pages to estimate tokens from text length. It sends counts, model labels and a session identifier derived from the page path to the local dashboard. Estimates can miss or double-count turns.
- The optional proxy forwards request bodies and authentication headers to the upstream service. Use trusted upstreams and keep keys out of URLs. Both servers bind to localhost by default. Keep those ports private.

## Commands and development

```sh
python3 tracker.py report --days 7 --currency CNY
python3 tracker.py import-csv usage.csv
python3 tracker.py export-csv report.csv --days 30
python3 -m unittest discover -s tests -v
```

[tracker.py](tracker.py) provides the CLI. [token_ledger](token_ledger/) contains the log adapters, SQLite ledger, pricing engine, proxy and dashboard. The front end uses JavaScript and Canvas. The [tests](tests/) use synthetic logs, a temporary database and a local HTTP server.

## License

[MIT](LICENSE)
