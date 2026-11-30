# 股票监测 · 量价观察台
整理不好，思路不对，希望能得到大家的帮助

面向 A 股投资者的本地股票监测与决策辅助工具，支持通达信行情与外盘风险观察。决策页优先展示中长线趋势和外盘风险。详细分析可以核对 K 线、浪型确认日期、四度空间 TPO 和策略条件。

## 功能

- **中长线**使用约 3、6、12 个月的收盘变化和周线结构，日线与周线可切换，标出高低点确认日期。
- **盘中辅助**包含自定义买入观察、趋势延续、超跌反弹和价格失效条件。已收线与历史复盘带各自的时点。
- **四度空间**显示上午、下午、全天 POC、价档覆盖时段和站稳状态。
- **恐慌指数与外盘**可开启公开收盘数据，结合 VIX、标普 500、纳斯达克综合与 A 股盘面给出风险提示。
- **IVP 与 AI 研判**支持本地研究配置及可选模型服务。程序提供观察与复核提示，交易由使用者决定。

## 页面预览

所有截图均使用合成演示数据。

### 中长线决策

![股票报价、中长线判断与外盘联判](docs/screenshots/01-decision.png)

### 中长线趋势与浪型

![周线浪型、已确认转折和进行中的一浪](docs/screenshots/02-trend-waves.png)

### K 线与四度空间

![K 线、策略标记与上午、下午及全天 POC](docs/screenshots/03-price-and-tpo.png)

### 恐慌指数与外盘

![VIX 走势、风险档位和分档统计](docs/screenshots/04-overseas-risk.png)


## 快速启动

需要 Windows、Python 3.10 或以上。通达信安装目录可用环境变量指定。默认路径为 `C:\new_tdx`。

```powershell
git clone https://github.com/wangfd2012/stock-monitor.git
cd stock-monitor
python -m pip install -r requirements.txt
$env:MARKET_DESK_TDX = 'C:\new_tdx'
python server.py --open
```

打开 [本机决策页](http://127.0.0.1:18765/#decision)。也可以运行 `start-helper.cmd browser`。服务仅监听 IPv4 回环地址。

## 数据和本地配置

| 模块 | 数据和配置 |
| --- | --- |
| A 股行情 | 默认读取通达信。支持 TQ 的客户端可通过本机 `127.0.0.1:17709` 提供盘中报价和 K 线。接口未连通时，现有本地行情用于复盘。 |
| 外盘 | 按需开启「外盘公开收盘」，读取 Cboe VIX 及 FRED 的美股指数收盘序列。页面显示美东交易日与数据状态。 |
| 可选 A 股公开补充 | 可在页面选择「公开补充」。行情来源和时间显示在页面上。 |
| IVP | 本地 `data/ivp.json` 按证券代码填写 `name`、`sector`，以及可选的 `fair`（合理价）、`entry`（首次评估线）、`value`（重点复核线）。本地 `data/ivp-research.json` 可参考 `examples/ivp-research.json`。 |
| 本地数据目录 | 行情缓存和运行日志默认在 `data/`。可以用 `MARKET_DESK_CACHE` 指定运行数据目录。 |
| AI 模型 | 可选。读取 `%LOCALAPPDATA%\MarketDesk\ai.json` 中的 `baseUrl`、`model`、`encryptedKey`。密钥应由当前 Windows 用户用 DPAPI 加密，按 Base64 保存。无配置时仍可使用看盘功能。 |

调试本地服务可运行 `python server.py`，并访问 `http://127.0.0.1:18765/api/health`。

## 方法与许可

中长线趋势和浪型确认的研究背景见[时间序列动量](https://doi.org/10.1016/j.jfineco.2011.11.003)与[方向变化事件](https://doi.org/10.5018/economics-ejournal.ja.2012-36)。VIX 的读法见 [Cboe](https://www.cboe.com/tradable-products/volatility-trading/)。页面标注观察阈值、样本范围和数据可用性。

项目源码使用 [MIT 许可证](LICENSE)。通达信、行情和第三方服务适用各提供方的使用条款。
