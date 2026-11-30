"use strict";

const byId = (id) => document.getElementById(id);
const setText = (id, value) => { byId(id).textContent = value; };
const isNumber = Number.isFinite;
const dash = "—";
const colors = {
  ink: "#405a50", muted: "#64756d", grid: "#e4ebe1", rise: "#be483d",
  fall: "#117864", teal: "#197970", blue: "#316c9d", warm: "#9e630d", indigo: "#6659a7",
};
const periods = {day: "日线", week: "周线", month: "月线", "1m": "1 分钟", "5m": "5 分钟", "15m": "15 分钟", "30m": "30 分钟", "60m": "60 分钟"};
const entry = new URLSearchParams(location.search);
const inTerminal = entry.get("switchrefresh") === "1";
const state = { code: "600000.SH", period: "day", source: "tdx", block: 30, profile: null, data: null, shown: [], hover: null, history: false, controller: null };
const planFields = {entry: "overnight-entry", cost: "overnight-cost", loss: "overnight-loss", target: "overnight-target"};
const overnightState = {code: null, date: null, saved: null, refreshFailed: false};
const favorites = {personal: [], revision: 0, saving: false, loadFailed: false};
const aiState = {mode: "ivp", config: null, busy: false, error: null, reports: {}, rendered: null, quoteFailed: false};
let research = null;
let researchRevision = 0;
const sourceKey = "market-desk-source";
let view = null;
let lastRequest = 0;
let ivpReport = null;
let ivpLoading = false;

function lastOf(items) { return items[items.length - 1]; }
function replaceContent(parent, ...items) {
  parent.textContent = "";
  parent.append(...items);
}

function node(tag, className, value) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (value !== undefined) item.textContent = value;
  return item;
}
function fixed(value, precision = 2) { return isNumber(value) ? value.toFixed(precision) : dash; }
function price(value) { return fixed(value, state.data?.decimal ?? 2); }
function pct(value, signed = false) {
  return isNumber(value) ? (signed && value > 0 ? "+" : "") + value.toFixed(2) + "%" : dash;
}
function compact(value, digits = 2) {
  if (!isNumber(value)) return dash;
  const size = Math.abs(value);
  if (size >= 1e8) return (value/1e8).toFixed(digits) + "亿";
  if (size >= 1e4) return (value/1e4).toFixed(digits) + "万";
  return value.toLocaleString("zh-CN", {maximumFractionDigits: digits});
}
function signedMoney(value) { return (value > 0 ? "+" : "") + compact(value); }
function changeLabel(change, showPercent = true) {
  if (!change) return dash;
  const relative = showPercent && isNumber(change.pct) ? " (" + pct(change.pct, true) + ")" : "";
  return signedMoney(change.delta) + relative;
}
function direction(value) { return value > 0 ? "rise" : value < 0 ? "fall" : ""; }
function valueTone(id, value, added = "") { byId(id).className = [added, direction(value)].filter(Boolean).join(" "); }
function timeText(iso) { return iso ? iso.slice(0, 19).replace("T", " ") : dash; }
function messages(text) {
  setText("message", text);
  byId("message").hidden = !text;
}
function deltaPercent(value) { return isNumber(value) ? fixed(value, 2) + "×" : dash; }
function sourceLabel(meta) {
  const status = meta?.mode === "cache" ? "（本地缓存）" : "";
  return meta ? meta.source + status : "暂无数据";
}
function status(label, type = "") {
  byId("connection").className = "connection " + type;
  setText("connection-label", label);
}

function renderFunds(funds) {
  const ready = funds?.amount || funds?.volume;
  const dates = funds ? funds.date + " 对比 " + funds.previousDate : "";
  const basis = ready ? (funds.through ? " · 同截至 " + funds.through : " · 全天") : " · 缺少可比数据";
  setText("funds-dates", funds ? dates + basis : "暂无上一交易日数据");
  for (const key of ["amount", "volume"]) {
    const change = funds?.[key];
    setText("funds-" + key, change ? compact(change.current) + " / " + compact(change.previous) : dash);
    const id = "funds-" + key + "-change";
    setText(id, change ? "较上日 " + changeLabel(change) : "暂无可比数据");
    valueTone(id, change?.delta);
  }
}

function renderTradeDirection(data) {
  const report = data.direction;
  const totals = report?.totals;
  byId("direction-content").hidden = !totals;
  byId("direction-empty").hidden = !!totals;
  setText("direction-source", totals ? sourceLabel(report) : "");
  setText("direction-asof", totals ? report.date + " 截至 " + report.asOf : "");
  if (!totals) {
    let message = "暂未读到与行情日期一致的分笔成交。";
    if (report?.eligible === false) message = "主动买卖量支持普通 A 股。";
    else if (data.sourceMode === "tdx") message = "本机通达信暂未提供带买卖方向的分笔成交。";
    setText("direction-empty", message);
    return;
  }

  const comparison = report.comparison;
  const hasDirection = totals.buy + totals.sell > 0;
  for (const key of ["buy", "sell", "net", "other"]) {
    const id = "direction-" + key;
    const ready = hasDirection || key === "other";
    const format = key === "net" ? signedMoney : compact;
    setText(id, ready ? format(totals[key]) + "股" : dash);
    const amount = totals[key + "Amount"];
    setText(id + "-amount", !ready ? "等待方向数据" : isNumber(amount) ? "约 " + format(amount) + "元" : "");
    const change = comparison?.changes[key];
    const relative = key !== "net" && isNumber(change?.pct) ? "（" + pct(change.pct, true) + "）" : "";
    const changeNote = change ? "同段 " + format(change.current) + " / " + format(change.previous) + "股 · 较上日 " +
      signedMoney(change.delta) + "股" + relative : "";
    setText(id + "-compare", changeNote);
  }
  valueTone("direction-net", totals.net);
  setText("direction-compare", comparison ? report.date + " / " + report.previousDate + " · 同截至 " + comparison.through :
    report.snapshot ? "当前为累计快照，待取得分时分笔后提供同时段比较。" :
      "暂无" + (report.previousDate ? " " + report.previousDate + " " : "上一交易日") + "可比较分笔。已采集的分时汇总保存在本机。");
  setText("direction-method", report.snapshot ? "按行情源内外盘统计累计股数。" :
    "按公开分笔方向统计。集合竞价和方向未知的成交单列。金额按分笔价格估算。");

  const select = byId("direction-slot");
  const slotKey = data.code + " " + report.date;
  const previous = select.dataset.session === slotKey ? select.value : "";
  select.dataset.session = slotKey;
  replaceContent(select, new Option("最新时段", ""), ...[...report.bars].reverse().map((bar) => new Option(bar.time, bar.time)));
  select.value = report.bars.some((bar) => bar.time === previous) ? previous : "";
  byId("direction-detail").hidden = !report.bars.length;
  drawTradeDirection();
}

function signalPercent(value) {
  if (!isNumber(value)) return dash;
  const digits = value !== 0 && Math.abs(value) < .005 ? 4 : 2;
  return (value > 0 ? "+" : "") + value.toFixed(digits) + "%";
}

function signalSummary(report, stale = false) {
  const staleMessage = "行情未更新 · 买入条件待确认";
  if (!report?.eligible) return {
    message: report ? "暂不适用" : stale ? staleMessage : "等待行情数据",
    tone: "unknown",
    reasons: report ? ["适用于普通 A 股"] : [],
  };
  if (report.missingFeeds?.length && !stale) {
    return {
      message: "等待最新分时",
      tone: "unknown",
      reasons: report.missingFeeds.map(({name, latest}) => name + (latest ? "截至 " + latest : "暂无行情")),
    };
  }
  const checks = [
    ["price", "股价", "股价未高于前收"],
    ["volume", "成交量", "累计成交量未高于上日同段"],
    ["technical", "技术指标", "技术指标还差 " + (report.needed - report.up) + " 项向上"],
    ["bond", "国债 ETF", "国债 ETF 未低于前收"],
    ["bank", "银行 ETF", "银行 ETF 未低于前收"],
  ];
  const reasons = checks.filter(([key]) => report.gates[key] === false).map(([, , reason]) => reason);
  const pending = checks.filter(([key]) => report.gates[key] == null).map(([, name]) => name);
  const decided = report.available || reasons.length > 0;
  const matched = report.available && report.matched;
  const decision = matched ? "买入条件已满足" : "买入条件未满足";
  let message = staleMessage;
  if (!stale) message = decided ? (report.live ? decision : "复盘 · " + decision) : "买入条件待确认";
  if (pending.length) reasons.push("待确认 " + pending.join("、"));
  if (stale) reasons.unshift("当前显示上次行情");
  const tone = !stale && matched ? (report.live ? "yes" : "review-yes") :
    !stale && report.live && decided ? "no" : "unknown";
  return {message, reasons, tone};
}

function renderBuySignal(report, stale = false) {
  const status = byId("signal-status");
  const summary = signalSummary(report, stale);
  const shown = !!report?.eligible;
  status.dataset.state = summary.tone;
  if (status.textContent !== summary.message) status.textContent = summary.message;
  byId("signal-content").hidden = !shown;
  byId("signal-empty").hidden = shown || !report;
  if (!shown) {
    setText("signal-asof", "技术指标跟随图表周期 · " + periods[state.period]);
    setText("signal-empty", summary.reasons.join(" · "));
    return;
  }

  const flag = (value) => value === true ? "yes" : value === false ? "no" : "unknown";
  const cycle = periods[report.technicalPeriod ?? "5m"];
  const expected = report.expectedThrough ? " · 核对至 " + report.expectedThrough : "";
  const timing = report.missingFeeds?.length ? expected + " · 分时未齐" :
    report.through ? " · 量价与 ETF 截至 " + report.through + "（已收 5 分钟线）" : " · 等待首根 5 分钟 K 线";
  setText("signal-asof", report.date + timing);
  byId("signal-reason").hidden = !summary.reasons.length;
  setText("signal-reason", summary.reasons.join(" · "));

  const {price: upPrice, volume: upVolume, technical} = report.gates;
  const tapeGate = upPrice === false || upVolume === false ? false : upPrice && upVolume;
  byId("signal-tape").dataset.state = flag(tapeGate);
  setText("signal-tape-value", "价 " + signalPercent(report.price) + " · 量 " + signalPercent(report.volume));
  setText("signal-tape-note", report.previousDate ? "价较前收 · 量较 " + report.previousDate.slice(5) + " 同段" : "等待上一交易日行情");
  const indicators = Object.entries(report.directions);
  const labels = {KDJ: "KDJ", MACD: "MACD 柱", BBI: "BBI", BOLL: "BOLL 中轨"};
  byId("signal-trend").dataset.state = flag(technical);
  setText("signal-trend-threshold", "至少需要 " + report.needed + " 项向上");
  setText("signal-trend-value", indicators.length + " 项中有 " + report.up + " 项向上");
  let bars = "等待两根已收线 K 线";
  if (report.technicalBar) {
    bars = report.technicalPrevious ? "已收线 " + report.technicalPrevious + " → " + report.technicalBar :
      "已收线 " + report.technicalBar + " · 等待可比上一根";
  }
  setText("signal-trend-bars", cycle + " · " + bars);
  replaceContent(byId("signal-indicators"), ...indicators.map(([name, value]) => {
    const item = node("li", "signal-indicator");
    item.dataset.state = flag(value);
    item.append(node("span", "", labels[name] ?? name),
      node("span", "", value === true ? "↑ 向上" : value === false ? "未向上" : "待确认"));
    return item;
  }));
  for (const reference of report.benchmarks) {
    const id = "signal-" + reference.kind;
    byId(id).dataset.state = flag(report.gates[reference.kind]);
    setText(id + "-value", signalPercent(reference.change));
    setText(id + "-note", reference.name + " " + reference.code.slice(0, 6));
  }
  setText("signal-source", report.benchmarks.map((ref) => ref.name + " " + ref.code.slice(0, 6) + " · " +
    (ref.source ? sourceLabel(ref) : "暂无数据")).join(" ｜ "));

  const result = report.history;
  let history = "T+1 回看 · 按" + cycle + "技术方向 · 可比行情覆盖 " + result.days + " 个交易日 · " + result.triggers + " 日触发";
  if (result.resolved) {
    history += " · 次日收盘高于估算买入价 " + result.upCount + " / " + result.resolved + " 组" +
      " · 毛收益中位数 开盘 " + signalPercent(result.openMedian) + "、收盘 " + signalPercent(result.closeMedian);
  } else {
    history += " · 暂无可核对的次日结果";
  }
  setText("signal-history", history + "。");
}

function renderHeader(data) {
  const quote = data.quote;
  const flow = data.flow?.date === quote?.t.slice(0, 10) ? data.flow : null;
  setText("name", data.name);
  setText("code", data.code);
  byId("code").hidden = data.name === data.code;
  setText("price", price(quote?.c));
  setText("change", pct(quote?.move, true));
  valueTone("price", quote?.move);
  valueTone("change", quote?.move, "change");
  let quoteNote = "暂无该代码的行情";
  if (quote) {
    const checking = "取数 " + timeText(quote.checked);
    const forming = quote.t.length > 10 ? quote.t.slice(11) + " K 线形成中" : "日线形成中";
    const changeBasis = quote.rawChange ? " · 涨跌按未复权前收" : "";
    quoteNote = (quote.snapshot ? "客户端报价 " + quote.t : quote.partial ? checking + " · " + forming : "行情截至 " + quote.t) + " · " + sourceLabel(quote) + changeBasis;
  }
  setText("quote-note", quoteNote);
  setText("amount", compact(quote?.a));
  setText("amount-note", quote ? quote.t.slice(0, 10) + " · 元" : "按行情日期");
  setText("volume-ratio", deltaPercent(flow?.ratio));
  setText("volume-note", flow?.ratio != null ? "截至 " + flow.through + " · 对比近 " + flow.referenceDays + " 日" :
    (flow?.through ? "可对比的历史时段不足" : "等待已结束的 5 分钟 K 线"));
  setText("vwap", price(flow?.vwap));
  setText("vwap-note", flow?.vwap != null ? "以该日现有 5 分钟行情计算" : "需要从开盘开始的分时数据");
  renderFunds(data.funds);
  setText("last-check", "检查时间 " + timeText(data.now));
  const chart = data.sources.chart;
  const basis = ["day", "week", "month"].includes(data.period) ? (chart?.adjusted ? "前复权" : "未复权") :
    ["15m", "30m", "60m"].includes(data.period) ? "由 5 分钟线合成" : "原始价格";
  const partial = lastOf(data.bars)?.partial ? " · 最后一根未结束" : "";
  setText("chart-source", periods[data.period] + " · " + basis + " · " + sourceLabel(chart) + partial);
  setText("decision-scope", periods[data.period] + "量价 · 完整日 TPO · 披露日融资");
  const native = data.sourceMode === "tdx";
  const usesLocalFile = [quote?.mode, chart?.mode].includes("local");
  const chartLag = !!(quote && chart && !["day", "week", "month"].includes(data.period) && (
    chart.latest.slice(0, 10) < quote.t.slice(0, 10) ||
    (quote.t.length === 10 && !quote.partial && chart.latest < quote.t + " 15:00")
  ));
  const live = data.liveFeed;
  if (native && data.marketOpen && live && live.state !== "live") {
    const lastMinute = live.minuteAt ? "已收 5 分钟线截至 " + live.minuteAt + "。" : "暂无已收 5 分钟线。";
    const details = {
      "disconnected": ["通达信 TQ 未连通", "未连到客户端行情接口，当前画面供复盘。"],
      "waiting-quote": ["等待客户端实时报价", "等待带有效更新时间的客户端报价。"],
      "quote-only": ["客户端报价已更新", live.expected ? "等待通达信 5 分钟收线至 " + live.expected + "。" : "等待第一根 5 分钟线收盘。"],
    };
    const [label, message] = details[live.state] ?? ["行情待核对", ""];
    status(label, "stale");
    messages(message + lastMinute);
  } else if (native && live?.state === "live") {
    status("通达信盘中行情");
    messages("报价 " + live.quoteAt + " · 已收 5 分钟线 " + live.minuteAt);
  } else if (!quote && native) {
    status("通达信历史行情待补", "stale");
    messages("本机暂无该证券可用的历史行情。");
  } else if (!quote) {
    status("暂无行情", "stale");
    messages("没有读到该证券的行情。请检查代码、交易所和网络，再点刷新。");
  } else if (quote.lag || [quote.mode, chart?.mode].includes("cache")) {
    status(usesLocalFile ? "通达信盘后数据" : "部分数据滞后", "stale");
    messages("行情可能滞后，请核对图表和各面板的时间戳。");
  } else {
    status(usesLocalFile ? "通达信盘后数据" : quote.source === "通达信 · TQ" ? "通达信 TQ" : "公开行情");
    messages(chartLag ? "此周期只更新到 " + chart.latest + "。" :
      !data.bars.length ? "此周期暂无 K 线，可切换周期查看。" : "");
  }
}

function plotContext(canvas, options = {}) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return null;
  const dpr = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width*dpr);
  const pixelHeight = Math.round(height*dpr);
  if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
  if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.font = '10px "Segoe UI", "Microsoft YaHei UI", sans-serif';
  ctx.lineWidth = 1;
  const left = 13;
  const right = width-(options.wideAxis ? 67 : 60);
  const top = options.top ?? 7;
  const bottom = height-(options.dates ? 21 : 6);
  return {ctx, width, height, left, right, top, bottom};
}

function grid(plot, rows, min, max, options = {}) {
  const {ctx, left, right, top, bottom} = plot;
  const ticks = options.ticks ?? 3;
  const format = options.format ?? ((v) => fixed(v, 2));
  const step = (right-left)/Math.max(rows.length, 1);
  plot.x = (i) => left+(i+.5)*step;
  plot.y = (v) => bottom-(v-min)/(max-min)*(bottom-top);
  plot.step = step;
  plot.zero = plot.y(0);
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  for (let i = 0; i < ticks; i++) {
    const fraction = i/(ticks-1);
    const mark = max-(max-min)*fraction;
    const py = Math.min(bottom-1, Math.max(top+1, plot.y(mark)));
    ctx.strokeStyle = colors.grid;
    ctx.beginPath();
    ctx.moveTo(left, py+.5);
    ctx.lineTo(right, py+.5);
    ctx.stroke();
    ctx.fillStyle = colors.muted;
    ctx.fillText(format(mark), right+7, py);
  }
  if (!rows.length) return;
  const divisions = Math.min(rows.length-1, Math.max(2, Math.floor((right-left)/124)));
  const indices = [...new Set(Array.from({length: divisions+1}, (_, i) => Math.round(i*(rows.length-1)/Math.max(divisions, 1))))];
  indices.forEach((index, i) => {
    const px = plot.x(index);
    ctx.strokeStyle = colors.grid;
    ctx.beginPath();
    ctx.moveTo(px, top);
    ctx.lineTo(px, bottom);
    ctx.stroke();
    if (options.dates) {
      const stamp = rows[index].t;
      ctx.textBaseline = "top";
      ctx.textAlign = i === 0 ? "left" : i === indices.length-1 ? "right" : "center";
      ctx.fillStyle = colors.muted;
      ctx.fillText(stamp.slice(5), px, bottom+7);
    }
  });
}

function drawLine(plot, rows, name, color, width = 1.35) {
  const {ctx, x, y} = plot;
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.beginPath();
  let active = false;
  rows.forEach((row, i) => {
    const value = row[name];
    if (!isNumber(value)) {
      active = false;
    } else {
      if (active) ctx.lineTo(x(i), y(value)); else ctx.moveTo(x(i), y(value));
      active = true;
    }
  });
  ctx.stroke();
  ctx.lineWidth = 1;
}

function drawCross(plot) {
  if (!Number.isInteger(state.hover)) return;
  const {ctx, x, top, bottom} = plot;
  ctx.strokeStyle = "#6b8980";
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(x(state.hover), top);
  ctx.lineTo(x(state.hover), bottom);
  ctx.stroke();
  ctx.setLineDash([]);
}

function baseline(plot, value, color, dashed = false) {
  const {ctx, left, right, y, top, bottom} = plot;
  const py = y(value);
  if (py < top || py > bottom) return;
  ctx.strokeStyle = color;
  if (dashed) ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(left, py+.5);
  ctx.lineTo(right, py+.5);
  ctx.stroke();
  ctx.setLineDash([]);
}

function emptyPlot(plot, message) {
  const {ctx, left, right, top, bottom} = plot;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = colors.muted;
  ctx.font = '12px "Microsoft YaHei UI", sans-serif';
  ctx.fillText(message, (left+right)/2, (top+bottom)/2);
}

function strategyOverlay(data) {
  const result = {marks: [], notes: [], line: null};
  if (!data) return result;
  const {period, positionResearch: position, intradayStrategies: intraday, buySignal: custom} = data;
  if (period === "day" || period === "week") {
    const wave = position?.waves?.[period];
    for (const turn of wave?.turns ?? []) {
      result.marks.push({t: turn.confirmedOn, text: turn.kind === "low" ? "低点确认" : "高点确认",
        color: turn.kind === "low" ? "#197970" : "#9e630d", below: turn.kind === "low"});
    }
    const latest = wave?.latestTurn;
    if (latest) result.notes.push(latest.confirmedOn + " 确认" + (latest.kind === "low" ? "低点" : "高点") + " · 转折日 " + latest.date);
    if (position?.asOf) {
      result.notes.push(position.asOf + " · " + position.action);
      if (period === "day" && ["review", "weak"].includes(position.state)) {
        result.marks.push({t: position.asOf, text: position.state === "review" ? "估值复核" : "持有复核",
          color: position.state === "review" ? "#197970" : "#6659a7", below: false});
      }
    }
    return result;
  }
  if (!period.endsWith("m")) return result;
  const date = intraday?.date || custom?.date;
  for (const [name, status, through, live, color] of [
    ["自定义策略", custom?.available && custom.matched && !custom.missingFeeds?.length, custom?.through, custom?.live, "#6659a7"],
    ["趋势延续", intraday?.trend?.status === "matched", intraday?.through, intraday?.live, "#197970"],
    ["超跌反弹", intraday?.reversal?.status === "matched", intraday?.through, intraday?.live, "#9e630d"],
  ]) {
    if (!date || !through || !status) continue;
    const confirmed = data.marketOpen && live && !data.quote?.lag;
    result.marks.push({t: date + " " + through, text: name, color: confirmed ? color : "#70847e", below: true});
    result.notes.push((confirmed ? "盘中确认" : "复盘") + " " + through + " · " + name);
  }
  const profile = data.profiles?.find((item) => item.date === date);
  if (isNumber(profile?.pocHold?.referenceRange?.[1])) {
    result.line = {p: profile.pocHold.referenceRange[1], text: "参考 POC 上沿"};
    result.notes.push("POC 上沿 " + price(result.line.p) + " · " + profile.pocHold.label);
  }
  if (!result.marks.length) result.notes.unshift("暂无本时点的策略达标标记");
  return result;
}

function drawStrategyOverlay(plot, rows, overlay) {
  const {ctx, x, y, top, bottom, left, right} = plot;
  if (overlay.line) {
    baseline(plot, overlay.line.p, "#6659a7", true);
    const at = y(overlay.line.p);
    if (top + 4 <= at && at <= bottom - 8) {
      ctx.fillStyle = "#6659a7";
      ctx.textAlign = "left";
      ctx.textBaseline = "bottom";
      ctx.fillText(overlay.line.text, left + 3, at - 3);
    }
  }
  const anchors = new Map(rows.map((row, index) => [row.t, index]));
  const stacked = new Map();
  for (const mark of overlay.marks) {
    const i = anchors.get(mark.t);
    if (i === undefined || rows[i].partial) continue;
    const key = i + (mark.below ? "down" : "up");
    const depth = stacked.get(key) ?? 0;
    stacked.set(key, depth + 1);
    const a = x(i);
    const turn = mark.below ? 1 : -1;
    const b = Math.min(bottom - 7, Math.max(top + 8, y(mark.below ? rows[i].l : rows[i].h) + turn * (8 + 11 * depth)));
    ctx.fillStyle = mark.color;
    ctx.beginPath();
    ctx.moveTo(a, b - 5 * turn);
    ctx.lineTo(a - 4, b + 3 * turn);
    ctx.lineTo(a + 4, b + 3 * turn);
    ctx.closePath();
    ctx.fill();
    if (i > rows.length - 6 && depth === 0) {
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ctx.fillText(mark.text, a - 8, b);
    }
  }
}

function renderStrategyLegend(data, rows) {
  const panel = byId("chart-strategies");
  panel.hidden = !byId("overlay-strategies").checked;
  if (panel.hidden) return;
  const overlay = strategyOverlay(data);
  if (overlay.marks.length && !overlay.marks.some((mark) => rows.some((row) => row.t === mark.t && !row.partial))) {
    overlay.notes.push("当前周期或窗口暂无与信号同一时点的已收 K 线");
  }
  replaceContent(panel, ...overlay.notes.map((note) => node("span", "", note)));
}

function drawPrice(rows) {
  const plot = plotContext(byId("price-chart"), {top: 13});
  if (!plot) return;
  if (!rows.length) return emptyPlot(plot, "当前周期暂无 K 线");
  const showBBI = byId("overlay-bbi").checked;
  const showBoll = byId("overlay-boll").checked;
  const values = rows.flatMap((r) => [r.h, r.l, ...(showBBI ? [r.bbi] : []), ...(showBoll ? [r.up, r.dn] : [])]).filter(isNumber);
  const min = Math.min(...values), max = Math.max(...values);
  const padding = Math.max((max-min)*.06, max*.0015);
  grid(plot, rows, min-padding, max+padding, {ticks: 5, format: price});
  const {ctx, x, y, step, right} = plot;
  if (showBoll) {
    const band = rows.map((row, i) => [row, i]).filter(([row]) => isNumber(row.up) && isNumber(row.dn));
    if (band.length > 1) {
      ctx.beginPath();
      band.forEach(([row, i], j) => j ? ctx.lineTo(x(i), y(row.up)) : ctx.moveTo(x(i), y(row.up)));
      band.reverse().forEach(([row, i]) => ctx.lineTo(x(i), y(row.dn)));
      ctx.closePath();
      ctx.fillStyle = "#497f9912";
      ctx.fill();
    }
    drawLine(plot, rows, "up", "#7d9bab");
    drawLine(plot, rows, "dn", "#7d9bab");
    drawLine(plot, rows, "mb", colors.blue, 1.0);
  }
  if (showBBI) drawLine(plot, rows, "bbi", colors.warm, 1.65);
  const w = Math.min(12, Math.max(1.2, step*.63));
  rows.forEach((row, i) => {
    const tone = row.c >= row.o ? colors.rise : colors.fall;
    ctx.strokeStyle = ctx.fillStyle = tone;
    ctx.globalAlpha = row.partial ? .64 : 1;
    ctx.beginPath();
    ctx.moveTo(x(i), y(row.h));
    ctx.lineTo(x(i), y(row.l));
    ctx.stroke();
    ctx.fillRect(x(i)-w/2, Math.min(y(row.o), y(row.c)), w, Math.max(1.4, Math.abs(y(row.o)-y(row.c))));
  });
  ctx.globalAlpha = 1;
  const last = lastOf(rows);
  const tone = last.c >= last.o ? colors.rise : colors.fall;
  baseline(plot, last.c, tone, true);
  ctx.fillStyle = tone;
  ctx.fillRect(right+2, y(last.c)-7, 55, 14);
  ctx.fillStyle = "#ffffff";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(price(last.c), right+29, y(last.c));
  if (byId("overlay-strategies").checked) drawStrategyOverlay(plot, rows, strategyOverlay(state.data));
  drawCross(plot);
}

function drawVolume(rows) {
  const plot = plotContext(byId("vol-chart"));
  if (!plot || !rows.length) return;
  const top = Math.max(1, ...rows.flatMap((r) => [r.v, r.ma5 ?? 0, r.ma10 ?? 0]));
  grid(plot, rows, 0, top*1.06, {ticks: 2, format: (v) => compact(v, 0)});
  const {ctx, x, step, y, bottom} = plot;
  const w = Math.min(12, Math.max(1, step*.67));
  rows.forEach((row, i) => {
    ctx.globalAlpha = row.partial ? .44 : .78;
    ctx.fillStyle = row.c >= row.o ? colors.rise : colors.fall;
    ctx.fillRect(x(i)-w/2, y(row.v), w, bottom-y(row.v));
  });
  ctx.globalAlpha = 1;
  drawLine(plot, rows, "ma5", colors.warm);
  drawLine(plot, rows, "ma10", colors.indigo);
  drawCross(plot);
}

function drawTradeDirection() {
  const rows = state.data?.direction?.bars ?? [];
  const chosen = byId("direction-slot").value;
  const selected = rows.find((row) => row.time === chosen) ?? lastOf(rows);
  if (!selected) return;
  setText("direction-slot-readout", selected.time + " · 买 " + compact(selected.buy) + "股 / 卖 " + compact(selected.sell) +
    "股 · 未标记 " + compact(selected.other) + "股");
  if (!byId("direction-detail").open) return;
  const plot = plotContext(byId("direction-chart"), {dates: true});
  if (!plot) return;

  const intervals = Array(48).fill(null);
  for (const row of rows) {
    const [h, m] = row.time.split(":").map(Number);
    const minute = h*60 + m;
    const elapsed = minute <= 690 ? minute - 570 : minute - 780 + 120;
    intervals[elapsed/5-1] = row;
  }
  const limit = 1.05 * Math.max(1, ...rows.flatMap((row) => [row.buy, row.sell]));
  grid(plot, intervals, -limit, limit, {format: (v) => compact(Math.abs(v), 1)});
  const {ctx, x, step, y, zero, top, bottom, left, right} = plot;
  baseline(plot, 0, "#a1b2aa");
  const w = Math.max(1, step * .65);
  intervals.forEach((row, index) => {
    if (!row) return;
    if (row === selected) {
      ctx.fillStyle = "#e6eee6";
      ctx.fillRect(x(index)-step/2, top, step, bottom-top);
    }
    ctx.fillStyle = colors.rise;
    ctx.fillRect(x(index)-w/2, y(row.buy), w, zero-y(row.buy));
    ctx.fillStyle = colors.fall;
    ctx.fillRect(x(index)-w/2, zero, w, y(-row.sell)-zero);
  });
  ctx.fillStyle = colors.muted;
  ctx.textBaseline = "top";
  for (const [stamp, pos, align] of [["09:30", left, "left"], ["11:30 / 13:00", (left+right)/2, "center"], ["15:00", right, "right"]]) {
    ctx.textAlign = align;
    ctx.fillText(stamp, pos, bottom+7);
  }
}

function drawMacd(rows) {
  const plot = plotContext(byId("macd-chart"));
  if (!plot || !rows.length) return;
  const values = rows.flatMap((r) => [r.dif, r.dea, r.macd]).filter(isNumber);
  if (!values.length) return emptyPlot(plot, "需要至少 26 根 K 线");
  const limit = Math.max(.001, ...values.map(Math.abs))*1.1;
  grid(plot, rows, -limit, limit, {format: (v) => fixed(v, 3)});
  const {ctx, x, step, y, zero} = plot;
  baseline(plot, 0, "#a1b2aa");
  const w = Math.min(12, Math.max(1, step*.62));
  rows.forEach((row, i) => {
    if (!isNumber(row.macd)) return;
    ctx.fillStyle = row.macd >= 0 ? colors.rise : colors.fall;
    ctx.globalAlpha = row.partial ? .45 : .7;
    ctx.fillRect(x(i)-w/2, Math.min(zero, y(row.macd)), w, Math.abs(zero-y(row.macd)));
  });
  ctx.globalAlpha = 1;
  drawLine(plot, rows, "dif", colors.warm);
  drawLine(plot, rows, "dea", colors.blue);
  drawCross(plot);
}

function drawKdj(rows) {
  const plot = plotContext(byId("kdj-chart"), {dates: true});
  if (!plot || !rows.length) return;
  const values = rows.flatMap((r) => [r.k, r.d, r.j]).filter(isNumber);
  if (!values.length) return emptyPlot(plot, "需要至少 9 根 K 线");
  grid(plot, rows, Math.min(0, ...values)-2, Math.max(100, ...values)+2, {dates: true, format: (v) => fixed(v, 0)});
  baseline(plot, 20, "#c1cec4", true);
  baseline(plot, 80, "#c1cec4", true);
  drawLine(plot, rows, "k", colors.warm);
  drawLine(plot, rows, "d", colors.blue);
  drawLine(plot, rows, "j", colors.indigo);
  drawCross(plot);
}

function legend(id, entries) {
  replaceContent(byId(id), ...entries.map(([label, value, color]) => node("span", "tone-" + color, label + " " + value)));
}

function renderTape() {
  const row = state.shown[state.hover] ?? lastOf(state.shown);
  const detail = byId("cross-details");
  if (!row) {
    detail.textContent = "暂无可显示的量价数据。";
    for (const id of ["vol-legend", "macd-legend", "kdj-legend"]) replaceContent(byId(id));
    return;
  }
  const pieces = [
    [row.t, row.partial ? "形成中" : ""], ["开", price(row.o)], ["高", price(row.h)],
    ["低", price(row.l)], ["收", price(row.c)], ["涨跌", pct(row.lastPct, true)],
    ["成交额", compact(row.a)], ["BBI", price(row.bbi)],
    ["BOLL 上 / 中 / 下", [row.up, row.mb, row.dn].map(price).join(" / ")],
  ];
  replaceContent(detail, ...pieces.map(([label, value]) => {
    const cell = node("span", "item", label + " ");
    cell.append(node("b", "", value));
    return cell;
  }));
  legend("vol-legend", [["量", compact(row.v), "teal"], ["MA5", compact(row.ma5), "warm"],
    ["MA10", compact(row.ma10), "indigo"], ["前 5 根", deltaPercent(row.vr), "teal"]]);
  legend("macd-legend", [["DIF", fixed(row.dif, 3), "warm"], ["DEA", fixed(row.dea, 3), "blue"],
    ["柱", fixed(row.macd, 3), "teal"]]);
  legend("kdj-legend", [["K", fixed(row.k, 1), "warm"], ["D", fixed(row.d, 1), "blue"], ["J", fixed(row.j, 1), "indigo"]]);
}

function redrawCharts() {
  drawPrice(state.shown);
  drawVolume(state.shown);
  drawMacd(state.shown);
  drawKdj(state.shown);
}
function renderChart() {
  state.shown = (state.data?.bars ?? []).slice(-Number(byId("window").value));
  state.hover = null;
  renderTape();
  renderStrategyLegend(state.data, state.shown);
  redrawCharts();
}

function bandLabel(low, high) { return price(low) + (price(low) === price(high) ? "" : "–" + price(high)); }

function profileRow(label, magnitude, width, classes, fillClasses, marks, title) {
  const container = node("div", "profile-row " + classes);
  container.title = title;
  container.append(node("span", "label", label));
  const track = node("div", "track");
  const fill = node("div", "fill " + fillClasses);
  fill.style.setProperty("--fill", Math.min(100, width*100) + "%");
  if (marks) fill.append(node("span", "letters", marks));
  track.append(fill);
  container.append(track, node("span", "count", magnitude));
  return container;
}

for (const method of document.querySelectorAll(".tpo-method-copy")) {
  method.append(byId("tpo-method-copy").content.cloneNode(true));
}

function renderSessionPoc(id, rows = []) {
  const emptySessions = [["am", "上午"], ["pm", "下午"], ["full", "全天"]];
  const sessions = rows.length ? rows : emptySessions.map(([key, label]) => ({key, label}));
  replaceContent(byId(id), ...sessions.map((row) => {
    const times = {am: "09:30–11:30", pm: "13:00–15:00", full: "09:30–15:00"};
    const item = node("li", "");
    const head = node("div", "tpo-session-head");
    head.append(node("strong", "", row.label + " POC"), node("small", "", times[row.key]));
    const hasPoc = isNumber(row.poc);
    const value = node("strong", "tpo-session-price", hasPoc ? price(row.poc) + " 元" : "暂无数据");
    const detail = hasPoc ? "价档 " + bandLabel(...row.pocRange) + " · 覆盖 " + row.pocMarks + "/" + row.slots + " 个时段" :
      "等待该时段已收分时";
    const stamp = hasPoc ? (row.complete ? "完整" : "已收 " + row.completeBars + "/" + row.expectedBars + " 根") + " · 截至 " + row.lastTime.slice(0, 5) : "";
    item.append(head, value, node("small", "", detail));
    if (stamp) item.append(node("small", "", stamp));
    return item;
  }));
}

function renderPocHold(id, hold, {historical = false, quote, expected = "", stale = false} = {}) {
  const card = byId(id);
  const title = card.querySelector("strong");
  const note = card.querySelector("p");
  const levels = card.querySelector("small");
  const expired = hold?.status !== "waiting" && hold?.asOf && expected > hold.asOf;
  const upper = hold?.referenceRange?.[1];
  const fellBack = !historical && hold?.status === "confirmed" && isNumber(quote?.c) && quote.c <= upper;
  let label = hold?.label || "等待分时确认";
  let reason = hold?.reason || "该交易日暂无已收 5 分钟线。";
  let tone = historical ? "review" : hold?.status || "waiting";
  if (!historical && (expired || stale)) {
    label = "等待核对最新行情";
    reason = expired ? "已到新一根分时的核对时点，更新后重新判断。" : "报价待更新，收线结果供回看。";
    tone = "waiting";
  } else if (fellBack) {
    label = "报价回到 POC 上沿或下方";
    reason = "此前两根收线曾确认站稳，当前报价需等新收线复核。";
    tone = "testing";
  }
  if (hold?.status === "confirmed" && tone === "confirmed") {
    reason += " 可继续核对策略与买入区间。";
  }
  card.dataset.state = tone;
  title.textContent = (historical && hold?.asOf ? "复盘 · " : "") + label;
  note.textContent = reason;
  levels.textContent = isNumber(upper) ? hold.asOf + " · 参考上沿 " + price(upper) + " 元（" +
    hold.referenceThrough.slice(0, 5) + " 锁定） · 两根收盘 " + hold.closes.map(price).join(" / ") +
    " · 最新低点 " + price(hold.low) : hold?.asOf ? "已收分时截至 " + hold.asOf : "";
}

function renderTpo() {
  const profiles = state.data?.profiles ?? [];
  const selection = byId("tpo-date");
  const frame = byId("tpo-profile");
  const priorScroll = frame.scrollTop;
  const sameDay = frame.dataset.date === (state.profile ?? profiles[0]?.date);
  const selected = profiles.find((row) => row.date === state.profile) ?? profiles[0];
  selection.disabled = !selected;
  replaceContent(selection, ...(selected ? profiles.map((p) => new Option(p.date.slice(5), p.date)) : [new Option("暂无数据", "")]));
  const activeDate = state.data?.quote?.t.slice(0, 10);
  setText("tpo-caption", selected ? selected.date + " · 每 " + selected.blockMinutes + " 分钟计一次" : "按时段统计价位");
  renderSessionPoc("tpo-session-poc", selected?.sessionPoc);
  const live = state.data?.marketOpen && selected?.date === activeDate && selected?.date === state.data?.now?.slice(0, 10);
  renderPocHold("tpo-poc-hold", selected?.pocHold, {
    historical: !live, quote: state.data?.quote,
    stale: !!state.data?.quote?.lag || state.data?.quote?.mode === "cache",
  });
  if (!selected) {
    for (const id of ["vah", "poc", "val"]) setText(id, dash);
    replaceContent(frame, node("p", "empty", "需要 5 分钟行情来生成 TPO。"));
    setText("tpo-note", "");
    return;
  }
  selection.value = selected.date;
  setText("vah", price(selected.vah));
  setText("poc", price(selected.poc));
  setText("val", price(selected.val));
  const max = Math.max(...selected.rows.map((row) => row.count), 1);
  replaceContent(frame, ...selected.rows.slice().reverse().map((row) => {
    const labels = bandLabel(row.p, row.hi);
    return profileRow(labels, row.count, row.count ? Math.max(row.count/max, (row.letters.length*7+6)/165) : 0,
      [row.va ? "va" : "", row.poc ? "poc" : ""].join(" "), "", row.letters,
      labels + " 元 · " + row.count + " 个时段" + (row.poc ? " · POC 档" : row.va ? " · 70% 价值区" : ""));
  }));
  frame.dataset.date = selected.date;
  const pocRow = frame.querySelector(".poc");
  frame.scrollTop = sameDay ? priorScroll : (pocRow ? pocRow.offsetTop-frame.offsetTop-frame.clientHeight*.48 : 0);
  const profileStamp = selected.date + " " + selected.lastTime;
  const completeness = selected.complete ? "完整时段" : "阶段剖面 · 已结束 " + selected.completeBars + "/48 根";
  setText("tpo-note", (selected.complete ? profileStamp : selected.date + " · 末根标记 " + selected.lastTime) +
    " · " + completeness + " · 价阶 " + price(selected.step) +
    " 元 · " + selected.slots + " 个时段 · 70% 价值区");
  byId("poc").title = "POC 档 " + bandLabel(...selected.pocRange) + " 元";
}

function renderDecision(data) {
  replaceContent(byId("observations"), ...(data.observations.length ? data.observations.map((item) => {
    const li = node("li", item.tone);
    li.append(node("strong", "", item.name), node("p", "", item.detail));
    return li;
  }) : [node("li", "muted", "等有可比较的数据后显示观察条件。")]));
}

function drawFinance(data) {
  const plot = plotContext(byId("finance-chart"), {dates: true, wideAxis: true});
  if (!plot || !data) return;
  const rows = data.rows.slice(-20);
  const magnitude = Math.max(1, ...rows.map((r) => Math.abs(r.net ?? 0)))*1.12;
  grid(plot, rows, -magnitude, magnitude, {format: (v) => compact(v, 1), dates: true});
  baseline(plot, 0, "#9cb1a7");
  const {ctx, x, y, zero, step} = plot;
  const w = Math.min(22, step*.68);
  rows.forEach((row, i) => {
    if (!isNumber(row.net)) return;
    ctx.fillStyle = row.net >= 0 ? colors.rise : colors.fall;
    ctx.fillRect(x(i)-w/2, Math.min(y(row.net), zero), w, Math.max(1, Math.abs(y(row.net)-zero)));
  });
}

function renderFinance(data) {
  const finance = data.finance;
  const native = data.sourceMode === "tdx";
  byId("finance-content").hidden = !finance;
  byId("finance-empty").hidden = !!finance;
  const link = byId("finance-link");
  link.hidden = native;
  if (!native) link.href = "https://data.eastmoney.com/rzrq/stock/" + data.code.slice(0, 6) + ".html";
  if (!finance) {
    setText("finance-note", "个股每日披露");
    let message = "暂无该证券的融资披露。";
    if (data.isIndex) message = "指数没有个股融资披露。请选择个股或 ETF。";
    else if (native) message = "本机通达信暂未提供该证券的融资买入披露。";
    setText("finance-empty", message);
    return;
  }
  const latest = finance.latest;
  const previous = finance.previous;
  setText("finance-note", "已披露 " + latest.t + (previous ? " 对比 " + previous.t : " · 暂无上一披露日"));
  for (const key of ["buy", "repay", "net", "balance"]) {
    const formatter = key === "net" ? signedMoney : compact;
    setText("finance-" + key, formatter(latest[key]));
    setText("finance-" + key + "-prev", previous ? "上日 " + formatter(previous[key]) : "");
    const change = finance.change?.[key];
    const id = "finance-" + key + "-change";
    setText(id, change ? "较上日 " + changeLabel(change, key !== "net") : "");
    valueTone(id, change?.delta);
  }
  valueTone("finance-net", latest.net);
  const share = finance.change?.share;
  const points = share ? "（较上日 " + (share.delta > 0 ? "+" : "") + fixed(share.delta) + " 个百分点）" : "";
  setText("finance-share", "融资买入占成交额 " + pct(latest.share) +
    (isNumber(previous?.share) ? " / 上日 " + pct(previous.share) : "") + points);
  setText("finance-net5", "近 5 个披露日净额 " + signedMoney(finance.net5));
  const limit = state.history ? finance.rows.length : 10;
  replaceContent(byId("finance-table"), ...finance.rows.slice(-limit).reverse().map((r) => {
    const tr = node("tr");
    tr.append(node("td", "", r.t), node("td", "", compact(r.buy)), node("td", "", compact(r.repay)),
      node("td", direction(r.net), signedMoney(r.net)), node("td", "", compact(r.balance)), node("td", "", pct(r.share)));
    return tr;
  }));
  byId("finance-more").hidden = finance.rows.length <= 10;
  byId("finance-more").setAttribute("aria-expanded", String(state.history));
  setText("finance-more", state.history ? "收起" : "查看 " + finance.rows.length + " 个披露日");
  drawFinance(finance);
}

function renderChips(data) {
  const chips = data.chips;
  byId("chip-content").hidden = !chips;
  byId("chip-empty").hidden = !!chips;
  if (!chips) {
    setText("chip-note", "按日线换手率估算");
    setText("chip-empty", data.isIndex ? "指数用于观察整体量价。筹码模型适用于有换手率的个股或 ETF。" :
      "没有足够的前复权日线和换手率来估算筹码。");
    return;
  }
  const checked = data.sources.chips?.fetched || data.now;
  const partial = chips.date === checked.slice(0, 10) && checked.slice(11, 16) < "15:00";
  const derived = data.sources.chips?.turnoverBasis === "floatShares";
  setText("chip-note", "截至 " + chips.date + " · " + chips.samples + " 根日线" +
    (derived ? " · 按流通 A 股估算换手率" : "") + (partial ? " · 含当日未收盘数据" : ""));
  setText("chip-peak", price(chips.peak));
  setText("chip-median", price(chips.median));
  setText("chip-below", pct(chips.below));
  setText("chip70", "70% 成本 " + bandLabel(chips.c15, chips.c85));
  setText("chip90", "90% 成本 " + bandLabel(chips.c05, chips.c95) + " · 集中度 " + pct(chips.concentration90));
  setText("chip-reference", "参考现价 " + price(chips.price));
  const max = Math.max(...chips.rows.map((row) => row.share), 1);
  replaceContent(byId("chip-profile"), ...chips.rows.slice().reverse().map((row) => {
    const kind = row.hi < chips.price ? "below" : row.p >= chips.price ? "above" : "crosses";
    const label = bandLabel(row.p, row.hi);
    return profileRow(label, pct(row.share), row.share/max, "", kind, "", label + " 元 · 估算 " + pct(row.share));
  }));
  setText("chip-quality", "样本始于 " + chips.begin + " · " +
    (chips.missing ? "跳过 " + chips.missing + " 根缺换手率的日线 · " : "") +
    "初始分布残留 " + pct(chips.seed*100) + (chips.seed >= .20 ? "，对起点较敏感。" : "。"));
}

function ownershipPoints(value) {
  if (!isNumber(value)) return dash;
  const digits = value !== 0 && Math.abs(value) < .005 ? 5 : 2;
  return (value > 0 ? "+" : "") + fixed(value, digits) + " 个百分点";
}

function renderMonthlyHouseholds(monthly, integer, disclosed) {
  byId("holder-monthly").hidden = !monthly;
  if (!monthly) return;
  const monthName = (value) => value.slice(0, 4) + " 年 " + Number(value.slice(5)) + " 月";
  const spans = [["current", "本月", monthly.currentMonth], ["previous", "上月", monthly.previousMonth]];
  const missing = [];
  for (const [key, label, month] of spans) {
    const entry = monthly[key];
    const id = "ownership-month-" + key;
    const dateLabel = monthName(month);
    setText(id + "-title", label + " · " + dateLabel);
    setText(id, entry ? integer(entry.count) + " 户" : "暂无记录");
    setText(id + "-date", entry ? disclosed(entry) : "");
    if (!entry) missing.push(dateLabel);
  }
  const change = monthly.change;
  let heading = "暂无法判断增减";
  if (change) {
    if (change.delta === 0) heading = "持平";
    else heading = (change.delta > 0 ? "增加 " : "减少 ") + integer(Math.abs(change.delta)) + " 户";
  }
  setText("ownership-month-change", heading);
  setText("ownership-month-change-note", change ? pct(change.pct, true) : "缺少 " + missing.join("、") + " 数据");
}

function renderOwnership(data) {
  const report = data.ownership;
  const accounts = report?.accounts;
  const holders = report?.holders;
  const available = !!(accounts || holders);
  const integer = (value) => value.toLocaleString("zh-CN", {maximumFractionDigits: 0});
  const disclosed = (summary) => "截至 " + summary.asOf + (summary.announced ? " · 披露 " + summary.announced : "");
  renderMonthlyHouseholds(report?.monthlyAccounts, integer, disclosed);
  const link = byId("ownership-link");
  link.hidden = !report?.eligible || data.sourceMode === "tdx";
  if (!link.hidden) link.href = "https://www.cninfo.com.cn/new/fulltextSearch?keyWord=" + encodeURIComponent(data.code.split(".")[0]);
  byId("ownership-content").hidden = !available;
  byId("ownership-empty").hidden = available;
  if (!available) {
    let message = "暂无可核对的股东披露。";
    if (report?.eligible === false) message = "股东披露适用于普通 A 股。";
    else if (data.sourceMode === "tdx") message = "本机通达信暂未提供股东户数和持股披露。";
    setText("ownership-empty", message);
    return;
  }

  const change = accounts?.change;
  setText("ownership-accounts", accounts ? integer(accounts.count) + " 户" : dash);
  setText("ownership-accounts-date", accounts ? disclosed(accounts) : "股东户数披露暂缺");
  setText("ownership-accounts-change", change ? "上一统计日 " + accounts.previousDate + " · " + integer(change.previous) + " 户 · " +
    (change.delta > 0 ? "+" : "") + integer(change.delta) + " 户（" + pct(change.pct, true) + "）" : "");

  setText("ownership-top", pct(holders?.totalRatio));
  setText("ownership-top-date", holders ? disclosed(holders) + (holders.containsNonA ? " · 名单含其他股类" : "") : "流通股东披露暂缺");
  let comparison = "";
  if (holders) {
    if (!holders.complete) comparison = "已读到 " + holders.members.length + " 条记录，等待完整名单";
    else if (isNumber(holders.ratioChange)) comparison = "上期 " + holders.previousDate + " · " + pct(holders.previousRatio) + " · " + ownershipPoints(holders.ratioChange);
    else if (!isNumber(holders.totalRatio)) comparison = "名单的流通占比字段不全";
  }
  setText("ownership-top-change", comparison);
  const institutions = holders?.institutions;
  setText("ownership-institutions", institutions ? institutions.count + " 席" +
    (isNumber(institutions.ratio) ? " · 占流通股本 " + pct(institutions.ratio) : "") : dash);
  setText("ownership-institutions-note", institutions?.comparable ? "两期均在名单的 " + institutions.comparable + " 位中，有 " + institutions.up +
    " 位流通持股占比上升" : "暂无两期均上榜且有可比占比的机构或产品");

  const relationships = holders?.relationships;
  byId("ownership-relations").hidden = !relationships;
  setText("ownership-relations", relationships ? "来源标注一致行动 · 截至 " + relationships.asOf + " · " +
    relationships.groups.map((names) => names.join("、")).join(" ｜ ") : "");
  byId("ownership-list").hidden = !holders;
  replaceContent(byId("ownership-rows"), ...(holders?.members ?? []).map((entry) => {
    const row = node("tr");
    const name = node("th", "", entry.name);
    name.scope = "row";
    if (entry.concert) name.title = entry.concert;
    const shares = entry.sharesType ? " · " + entry.sharesType : "";
    row.append(name, node("td", "", entry.category + shares), node("td", "", integer(entry.shares)),
      node("td", "", pct(entry.ratio)), node("td", direction(entry.change),
        entry.comparison === "listed" ? "本期列入" : ownershipPoints(entry.change)));
    return row;
  }));
  setText("ownership-source", [accounts, holders].filter(Boolean).map(sourceLabel).join(" ｜ "));
}

function renderSources(data) {
  const list = byId("source-list");
  const fields = [["数据来源", data.sourceMode === "tdx" ? "本机通达信" : "公开补充"],
    ["TQ 连接", data.sources.tq ? "本机接口有响应" : "本机端口暂无行情响应"]];
  for (const [label, key] of [["K 线", "chart"], ["TPO 分钟线", "minute"], ["融资", "finance"], ["筹码换手率", "chips"]]) {
    const meta = data.sources[key];
    const stampLabel = meta?.mode === "local" ? " · 行情时间 " : " · 取数 ";
    fields.push([label, sourceLabel(meta) + (meta ? " · 数据 " + meta.latest + (meta.fetched ? stampLabel + timeText(meta.fetched) : "") : "")]);
  }
  replaceContent(list, ...fields.flatMap(([label, value]) => [node("dt", "", label), node("dd", "", value)]));
}

function aiContext(record) {
  return record?.code === state.code && record.period === state.period && record.sourceMode === state.source;
}

function syncAiPanel() {
  const data = aiContext(state.data) ? state.data : null;
  const config = aiState.config;
  const ivp = aiState.mode === "ivp";
  byId("ivp-context").hidden = !ivp;
  byId("ai-industry-field").hidden = !ivp;
  const contextReady = ivp ? research?.code === state.code : !!data?.quote;
  byId("ai-run").disabled = !config?.configured || !contextReady || aiState.busy;
  setText("ai-run", ivp ? "生成基本面研判" : "生成技术面研判");
  const report = aiState.reports[aiState.mode];
  byId("ai-report").hidden = !aiContext(report);
  if (aiContext(report)) {
    if (report !== aiState.rendered) {
      renderAiReport(report);
      aiState.rendered = report;
    }
    renderAiSnapshotNotice(report, data);
    if (report.mode === "technical") {
      renderTechnicalTradePlan(report.decision?.tradePlan, data);
      const minute = data?.intradayStrategies;
      const hold = report.technicalEvidence?.pocHold;
      renderPocHold("ai-poc-hold", hold, {
        historical: !(data?.marketOpen ?? report.marketOpen),
        quote: data?.quote,
        expected: minute?.date && minute.expectedThrough ? minute.date + " " + minute.expectedThrough : "",
        stale: aiState.quoteFailed || !!data?.quote?.lag || data?.quote?.mode === "cache",
      });
    }
  }
  setText("ai-model", config?.model || (config ? "模型配置不可用" : "检查模型配置"));
  setText("ai-context", data ? [data.name, data.name === data.code ? "" : data.code, periods[data.period]].filter(Boolean).join(" · ") : research?.code === state.code ? (research.valuation.name || state.code) + " · " + state.code : "等待证券资料");
  let feedback = config?.message || "";
  if (aiState.busy) feedback = "正在生成研判，请稍候。";
  else if (aiContext(aiState.error) && aiState.error.mode === aiState.mode) feedback = aiState.error.message;
  setText("ai-feedback", feedback);
}

async function loadAiConfig() {
  try {
    const response = await fetch("/api/ai/status", {cache: "no-store"});
    if (!response.ok) throw new Error();
    aiState.config = await response.json();
  } catch {
    aiState.config = {message: "暂时无法读取本机模型配置。"};
  }
  syncAiPanel();
}

function renderAiSnapshotNotice(report, data) {
  const notice = byId("ai-snapshot-notice");
  notice.hidden = true;
  if (report.mode !== "technical") return;
  const minute = data?.intradayStrategies;
  if (!minute?.through || !minute.date) return;
  const current = minute.date + " " + minute.through;
  const periods = report.technicalEvidence?.periods || [];
  const five = periods.find((row) => row.period === "5m");
  const last = five?.asOf || five?.historicalAsOf;
  const oldOther = periods.some((row) => {
    const used = row.asOf || row.historicalAsOf;
    return row.period.endsWith("m") && used && used.slice(0, 10) < minute.date;
  });
  if ((last && last < current) || oldOther) {
    const text = "当前个股 5 分钟已收到 " + current + "。这份报告仍是生成时的快照，点上方「生成技术面研判」更新。";
    if (notice.textContent !== text) notice.textContent = text;
    notice.hidden = false;
  }
}

function renderTechnicalEvidence(evidence, checked) {
  byId("ai-technical-evidence").hidden = !evidence;
  if (!evidence) return;
  const {periods: cycles, tpo, behavior, rotation, target} = evidence;
  const targetProfile = tpo.find((row) => row.date === target?.date);
  renderSessionPoc("ai-tpo-session-poc", targetProfile?.sessionPoc);
  const generated = checked ? "报告取数 " + checked.slice(0, 19).replace("T", " ") : "";
  const asOf = target?.date ? "分时核对 " + target.date + (target.through ? " " + target.through : "") : "";
  setText("ai-technical-snapshot", [generated, asOf].filter(Boolean).join(" · "));
  const prior = tpo.find((row) => row.date !== target?.date);
  const structure = targetProfile ? targetProfile.date + " · 每 " + targetProfile.blockMinutes + " 分钟计一次" +
    " · 价值区 " + price(targetProfile.val) + "–" + price(targetProfile.vah) + " 元" :
    (target?.date ? target.date + " · " : "") + "暂无可核对的分时结构";
  setText("ai-tpo-summary", structure + (prior ? " ｜ " + prior.date + " 参考 POC " + price(prior.poc) + " 元" : ""));
  const sampleWindow = behavior.begin && behavior.end ? "历史样本期 " + behavior.begin + " 至 " + behavior.end : "";
  const history = behavior.frequency != null ? pct(behavior.frequency * 100) : "样本不足，暂不给频率";
  setText("ai-behavior-summary", behavior.state ?
    [behavior.asOf + " · " + behavior.state, behavior.outcome + " " + history,
      "同类 " + behavior.wins + "/" + behavior.count + " 组（最低 " + behavior.minSamples + " 组）", sampleWindow,
      behavior.baseline != null ? "基线 " + pct(behavior.baseline * 100) + "（" + behavior.baselineCount + " 组）" : "",
      behavior.adjusted ? "前复权" : "未复权，可能受除权影响"].filter(Boolean).join(" · ") :
    "缺少足够的日线指标，暂无法估计历史条件频率。");
  const latest = rotation.basis ? [rotation.date + " " + rotation.through, rotation.basis,
    "科技 ETF 515000 " + pct(rotation.moves.tech, true), "红利 ETF 510880 " + pct(rotation.moves.dividend, true),
    rotation.leader, isNumber(rotation.spread) ? "科技减红利 " + fixed(rotation.spread) + " 个百分点" : "",
    rotation.switched ? "较上日领先方切换" : ""].filter(Boolean).join(" · ") : "缺少同一时点的两只 ETF 报价。";
  const five = isNumber(rotation.spread5) ? "近 5 个共同交易日科技减红利 " + fixed(rotation.spread5) + " 个百分点，至 " + rotation.fiveDate : "";
  setText("ai-rotation-summary", [latest, five].filter(Boolean).join(" ｜ "));
  replaceContent(byId("ai-period-matrix"), ...cycles.map((row) => {
    const tr = node("tr");
    const cycle = node("th", "", periods[row.period]);
    cycle.scope = "row";
    const time = row.historicalAsOf ? "历史截止 " + row.historicalAsOf : (row.asOf || dash);
    const stamp = node("td", "", time);
    if (row.source) stamp.title = row.source;
    const vol = row.c == null ? dash : "收 " + fixed(row.c) + " · " + pct(row.lastPct, true) +
      " · 量 " + (row.v != null ? compact(row.v) : dash) + " · 较前五均量 " + (isNumber(row.vr) ? fixed(row.vr) + "×" : dash);
    tr.append(cycle, stamp, node("td", "", vol), node("td", "", fixed(row.rsi, 1)),
      node("td", "", [row.up, row.mb, row.dn].map((value) => fixed(value)).join(" / ")),
      node("td", "", fixed(row.bbi)), node("td", "", [row.k, row.d, row.j].map((value) => fixed(value, 1)).join(" / ")),
      node("td", "", fixed(row.macd, 3)), node("td", "", row.status));
    return tr;
  }));
}

function renderTechnicalTradePlan(plan, data) {
  const card = byId("ai-trade-plan");
  card.hidden = !plan;
  if (!plan) return;
  let signal = plan.signal;
  let tone = plan.state;
  let note = plan.note;
  const intraday = data?.intradayStrategies;
  const expected = intraday?.date && intraday?.expectedThrough ? intraday.date + " " + intraday.expectedThrough : "";
  const expired = plan.asOf && (expected > plan.asOf || (plan.state === "ready" && data && !data.marketOpen));
  const spot = data?.quote?.c;
  if (expired) {
    signal = "信号已到复核时点";
    note = "有新一根待核对的分时或已休市。下方为上次研判价位，请重新生成。";
    tone = "wait";
  } else if (plan.state === "ready" && (aiState.quoteFailed || data?.quote?.lag || data?.quote?.mode === "cache")) {
    signal = "等待核对最新报价";
    note = "当前行情待更新，下方价位仅供回看。";
    tone = "wait";
  } else if (plan.state === "ready" && overseas.report?.state === "high") {
    signal = "等待外盘风险复核";
    note = "美东 " + overseas.report.target + " 收盘风险升高。" + overseas.report.note;
    tone = "wait";
  } else if (plan.state === "ready" && isNumber(plan.pocUpper) && isNumber(spot) && spot <= plan.pocUpper) {
    signal = "报价回到 POC 上沿或下方";
    note = "等待报价重新站上参考 POC 上沿，并用新收线复核。";
    tone = "wait";
  } else if (plan.state === "ready" && plan.levels && isNumber(spot) && (spot < plan.levels.trigger || spot > plan.levels.limit)) {
    signal = "当前报价已离开买入区间";
    note = "下方为上次研判价位，等新收线复核。";
    tone = "wait";
  }
  card.dataset.state = tone;
  if (byId("ai-trade-title").textContent !== signal) setText("ai-trade-title", signal);
  byId("ai-trade-strategy").hidden = !plan.strategy;
  setText("ai-trade-strategy", plan.strategy || "");
  setText("ai-trade-time", [
    plan.asOf ? "分时截至 " + plan.asOf : "",
    plan.targetBasis,
    Number.isFinite(plan.riskRatio) ? "预计回报 / 风险 " + fixed(plan.riskRatio) + " 倍（按双边费用 0.20% 估算）" : "",
  ].filter(Boolean).join(" · "));
  const levels = plan.levels;
  byId("ai-trade-levels").hidden = !levels;
  if (levels) {
    setText("ai-trade-trigger", fixed(levels.trigger) + " 元");
    setText("ai-trade-limit", fixed(levels.trigger) + (levels.limit === levels.trigger ? "" : "–" + fixed(levels.limit)) + " 元");
    setText("ai-trade-target", fixed(levels.target) + " 元");
    setText("ai-trade-stop", fixed(levels.stop) + " 元");
  }
  setText("ai-trade-note", note);
  setText("ai-trade-exit", plan.exit || "");
}

function renderAiReport(report) {
  const decision = report.decision;
  if (report.mode !== "technical") renderTechnicalTradePlan(null);
  const ivp = report.mode === "ivp";
  byId("ai-decision").hidden = !decision;
  setText("ai-conclusion", "AI " + report.conclusion);
  if (decision) {
    setText("ai-action", decision.action);
    setText("ai-trigger", decision.trigger);
    setText("ai-invalidation", decision.invalidation);
    replaceContent(byId("ai-levels"), ...decision.levels.map(({label, price}) => {
      const item = node("div");
      item.append(node("dt", "", label), node("dd", "", fixed(price) + " 元"));
      return item;
    }));
    const blocked = ["pocGate", "overseasGate"].some((key) => decision.tradePlan?.[key] === false);
    byId("ai-decision").dataset.state = decision.confirmed && !blocked ? "yes" : "unknown";
    replaceContent(byId("ai-strategies"), ...decision.strategies.map(({name, status}) => {
      const active = status === "已满足";
      const item = node("li", "", (active ? "✓ " : "") + name + " · " + status);
      if (active) item.dataset.state = decision.confirmed ? "yes" : "review-yes";
      return item;
    }));
  }
  byId("ai-ivp-findings").hidden = !ivp;
  byId("ai-technical-findings").hidden = ivp;
  renderTechnicalEvidence(ivp ? null : report.technicalEvidence, report.checked);
  if (ivp) {
    setText("ai-asof", (report.marketAsOf ? "行情 " + report.marketAsOf + " · " : "") + "检查 " + timeText(report.checked));
    for (const field of ["businessModel", "base", "upside", "team", "industry", "valuation", "risks", "nextChecks"]) {
      setText("ai-ivp-" + field, report[field]);
    }
  } else {
    const signalDate = report.signalDate ? " · 策略核对日 " + report.signalDate + (report.signalThrough ? " " + report.signalThrough : " · 缺已收分时") : "";
    const levelsAsOf = decision?.asOf ? " · 5 分钟价位截至 " + decision.asOf : "";
    setText("ai-asof", "行情 " + report.marketAsOf + signalDate + levelsAsOf + " · 检查 " + timeText(report.checked));
    for (const [field, id] of [["technical", "ai-technical"], ["behavior", "ai-technical-behavior"], ["rotation", "ai-technical-rotation"], ["policy", "ai-policy"], ["news", "ai-news"],
                               ["nextSession", "ai-next-session"], ["risks", "ai-risks"]]) {
      setText(id, report[field]);
    }
  }
  replaceContent(byId("ai-evidence"), ...report.evidence.map((item) => {
    const link = node("a", "text-link", item.date + " " + item.title + " ↗");
    link.href = item.url;
    link.target = "_blank";
    link.rel = "noreferrer";
    const row = node("li");
    row.append(link);
    return row;
  }));
}

async function runAiReview(event) {
  event.preventDefault();
  if (byId("ai-run").disabled) return;
  const context = {code: state.code, period: state.period, sourceMode: state.source, mode: aiState.mode};
  const body = {code: context.code, period: context.period, source: context.sourceMode, block: state.block, mode: context.mode,
    policy: byId("ai-policy-input").value, news: byId("ai-news-input").value, publicOverseas: overseas.enabled};
  if (context.mode === "ivp") {
    body.industry = byId("ai-industry-input").value;
    body.includeContact = byId("ivp-include-contact").checked;
    if (body.includeContact) body.contact = byId("ivp-contact").value;
    byId("ivp-include-contact").checked = false;
  }
  aiState.busy = true;
  aiState.error = null;
  syncAiPanel();
  try {
    const response = await fetch("/api/ai", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const report = await response.json();
    if (!response.ok) {
      aiState.error = {...context, message: report.error || "模型暂时无法生成研判。"};
    } else {
      aiState.reports[context.mode] = report;
    }
  } catch {
    aiState.error = {...context, message: "未收到本机研判结果，请重试。"};
  } finally {
    aiState.busy = false;
    syncAiPanel();
  }
}

function planLevels(plan) {
  const {entry, cost, loss, target} = plan;
  if (![entry, cost, loss, target].every(isNumber) || entry < .01 || cost < 0 || loss <= 0 || target <= 0) return null;
  const breakEven = entry * (1 + cost/100);
  const lossPrice = entry * (1 + (cost-loss)/100);
  const targetPrice = entry * (1 + (cost+target)/100);
  if (![breakEven, lossPrice, targetPrice].every(isNumber)) return null;
  return {breakEven, lossPrice, targetPrice};
}

function netAt(quote, plan) { return (quote / plan.entry - 1) * 100 - plan.cost; }

function linePrice(value, roundUp = true) {
  const tick = roundUp ? Math.ceil(value * 100 - 1e-8) : Math.floor(value * 100 + 1e-8);
  return tick < 1 ? "低于最小报价" : fixed(tick / 100);
}

function planKey(code) { return "market-desk.tplus.v1." + code; }

function readPlan(code) {
  try {
    const saved = JSON.parse(localStorage.getItem(planKey(code)));
    return saved && /^\d{4}-\d{2}-\d{2}$/.test(saved.date) && planLevels(saved) ? saved : null;
  } catch { return null; }
}

function draftPlan(quote) {
  const values = {};
  for (const [field, id] of Object.entries(planFields)) {
    const input = byId(id);
    if (!input.validity.valid) return null;
    values[field] = field === "entry" && input.value === "" ? quote.c : input.valueAsNumber;
  }
  return planLevels(values) ? values : null;
}

function canSavePlan(data) {
  const quote = data?.quote;
  const chinaDate = new Date(Date.now() + 8*60*60*1000).toISOString().slice(0, 10);
  return !!(data?.overnight?.eligible && quote && data.code === state.code && !overnightState.refreshFailed &&
    !quote.lag && ["online", "local"].includes(quote.mode) && quote.t.slice(0, 10) === chinaDate);
}

function renderSavedPlan(data) {
  const plan = overnightState.saved;
  byId("overnight-clear").hidden = !plan;
  setText("overnight-save", plan && plan.date !== overnightState.date ? "替换为今日买入观察" : "保存今日买入观察");
  if (!plan) {
    setText("overnight-plan", canSavePlan(data) ? "保存后可在后续交易日查看估算净收益和触价状态。" : "待取得当日报价后可保存买入观察。");
    setText("overnight-plan-lines", "");
    return;
  }
  const levels = planLevels(plan);
  setText("overnight-plan-lines", "已保存的亏损观察线 " + linePrice(levels.lossPrice, false) + " · 目标收益线 " +
    linePrice(levels.targetPrice) + " · 双边费用 " + pct(plan.cost));
  const prefix = plan.date + " 记录价 " + price(plan.entry) + " 元";
  const quote = data.quote;
  if (!quote || quote.t.slice(0, 10) < plan.date) {
    setText("overnight-plan", prefix + " · 等待该笔记录的后续报价。");
    return;
  }
  if (quote.t.slice(0, 10) === plan.date) {
    setText("overnight-plan", prefix + " · 买入日，等待下一交易日行情。");
    return;
  }
  const net = netAt(quote.c, plan);
  const condition = net <= -plan.loss + 1e-9 ? "报价触及亏损观察线" : net >= plan.target - 1e-9 ? "报价达到目标收益线" : "报价在两条观察线之间";
  const quoteTime = quote.partial ? timeText(quote.checked) : quote.t;
  const freshness = overnightState.refreshFailed || quote.lag || quote.mode !== "online" ? "（可能滞后）" : "";
  setText("overnight-plan", prefix + " · " + quoteTime + " 报价 " + price(quote.c) + freshness +
    " · 估算净收益 " + pct(net, true) + " · " + condition + "。");
}

function quantile(sorted, fraction) {
  const pos = (sorted.length - 1) * fraction;
  const lower = Math.floor(pos);
  return sorted[lower] + (sorted[Math.ceil(pos)] - sorted[lower]) * (pos - lower);
}

function renderOvernightEvidence(model, plan, levels, quote) {
  const regimes = {upGap: "高开超 1%", flatGap: "开盘涨跌介于 −1% 和 +1%", downGap: "低开超 1%",
    activeVolume: "成交量至少为前 5 日均量的 1.2 倍", normalVolume: "成交量低于前 5 日均量的 1.2 倍"};
  const phase = model.phase === "open" ? "盘中开盘口径" : "已完成日线口径";
  const trend = (model.phase === "open" ? "前收" : "当日收盘") + (model.trend ? "在 BBI 上方或等于 BBI" : "低于 BBI");
  const group = {matched: "匹配趋势和量价情景", trend: "量价情景样本不足，采用同趋势样本", all: "同趋势样本不足，采用全体样本"};
  const assumption = byId("overnight-close-assumption");
  const inProgress = model.phase === "open";
  byId("overnight-assumption").hidden = !(inProgress && model.samples?.length);
  assumption.placeholder = price(quote.c);
  const base = inProgress ? (assumption.value === "" ? quote.c : assumption.valueAsNumber) : model.referencePrice;
  const validBase = isNumber(base) && base > 0 && (!inProgress || assumption.validity.valid);
  const usable = !!(model.samples?.length && plan && levels && validBase);
  byId("overnight-estimates").hidden = !usable;
  setText("overnight-basis", model.reason || (phase + " · " + trend + " · " + regimes[model.regime] + "。" +
    (usable ? " " + group[model.basis] + "，共 " + model.sampleCount + " 组。" : " 请检查买入价、观察阈值和假设收盘价。")));
  if (!usable) return;

  const count = model.samples.length;
  const opening = model.samples.map(([open]) => open * base).sort((a, b) => a - b);
  const low = quantile(opening, .25), high = quantile(opening, .75);
  setText("overnight-open", price(low) + " – " + price(high) + " 元");
  setText("overnight-open-net", (inProgress ? "按假设收盘 " + price(base) + " 元推演 · " : "") +
    "相对买入价的净收益 " + pct(netAt(low, plan), true) + " 至 " + pct(netAt(high, plan), true));
  const cover = model.samples.filter(([, close]) => close * base >= levels.breakEven - 1e-9).length;
  const touch = model.samples.filter(([, , low]) => low * base <= levels.lossPrice + 1e-9).length;
  const hit = model.samples.filter(([, close]) => close * base >= levels.targetPrice - 1e-9).length;
  for (const [key, result] of [["cover", cover], ["touch", touch], ["hit", hit]]) {
    setText("overnight-" + key, fixed(result/count*100, 1) + "%");
    setText("overnight-" + key + "-n", result + " / " + count + " 组");
  }
  const check = model.check;
  let performance = "不足 " + model.minSample + " 次逐日检验，暂无法判断预测能力。";
  if (check.count >= model.minSample) {
    const summary = check.error < check.baseline - .0001 ? "逐日检验的误差低于基线" : "逐日检验未显示比基线更准";
    performance = check.count + " 次逐日检验 · 概率误差 " + fixed(check.error, 4) + " / 基线 " + fixed(check.baseline, 4) + "。" + summary + "。";
  }
  setText("overnight-skill", performance);
  setText("overnight-source", "选用 " + count + " / " + model.totalCount + " 组 · " + model.begin + " 至 " + model.through +
    " · " + sourceLabel(model.source) + "（前复权）。");
}

function renderOvernight(data) {
  const model = data.overnight ?? {reason: "等待本地服务提供 T+1 数据。"};
  const quote = data.quote;
  const available = !!(model.eligible && quote);
  const date = quote?.t.slice(0, 10);
  const ref = model.date || date;
  const latest = date === data.now.slice(0, 10);
  setText("overnight-date", (available ? (latest ? "参考日 " : "最近报价日 ") + ref + " · " : "") +
    "普通 A 股当日买入，最早下一交易日可卖。");
  byId("overnight-content").hidden = !available;
  byId("overnight-unavailable").hidden = available;
  if (!available) {
    setText("overnight-unavailable", model.reason || "暂无可用于推演的报价。");
    return;
  }

  if (overnightState.code !== data.code || overnightState.date !== date) {
    overnightState.code = data.code;
    overnightState.date = date;
    overnightState.saved = readPlan(data.code);
    const sameDate = overnightState.saved?.date === date;
    for (const [field, id] of Object.entries(planFields)) {
      byId(id).value = sameDate ? fixed(overnightState.saved[field], 2) : byId(id).defaultValue;
    }
    byId("overnight-close-assumption").value = "";
    setText("overnight-feedback", "");
  }
  byId("overnight-entry").placeholder = price(quote.c);
  const plan = draftPlan(quote);
  const levels = plan && planLevels(plan);
  byId("overnight-save").disabled = !levels || !canSavePlan(data);
  setText("overnight-break", levels ? linePrice(levels.breakEven) : dash);
  setText("overnight-loss-price", levels ? linePrice(levels.lossPrice, false) : dash);
  setText("overnight-target-price", levels ? linePrice(levels.targetPrice) : dash);

  const amount = data.funds?.amount?.pct;
  const vwap = data.flow?.date === date ? data.flow.vwap : null;
  const flowLabel = isNumber(amount) ? (data.funds.through ? "截至 " + data.funds.through + " 同时段" : "全天") +
    "成交额较上日 " + pct(amount, true) : "暂无可比成交额";
  const priceLabel = vwap > 0 ? " · 报价较成交均价 " + pct((quote.c/vwap-1)*100, true) : "";
  setText("overnight-tape", flowLabel + priceLabel);
  renderSavedPlan(data);
  renderOvernightEvidence(model, plan, levels, quote);
}

function researchSourceList(id, sources = []) {
  replaceContent(byId(id), ...sources.map(({label, url}) => {
    const link = node("a", "text-link", label + " ↗");
    link.href = url;
    link.target = "_blank";
    link.rel = "noreferrer";
    const li = node("li");
    li.append(link);
    return li;
  }));
}

function contactKey(code) { return "market-desk.ivp.contact.v1." + code; }

function switchResearchContact(code) {
  const input = byId("ivp-contact");
  if (input.dataset.code === code) return;
  input.dataset.code = code;
  byId("ivp-include-contact").checked = false;
  setText("ivp-contact-status", "");
  try { input.value = localStorage.getItem(contactKey(code)) || ""; }
  catch { input.value = ""; }
}

function renderResearch() {
  if (!research) return;
  const {framework, industry, team, code} = research;
  replaceContent(byId("ivp-models"), ...(framework.models || []).map(({title, checks, scope, weights}) => {
    const model = node("article");
    model.append(node("h3", "", title), node("p", "", checks));
    if (scope) model.append(node("p", "muted", scope));
    if (weights) {
      const list = node("ul");
      list.append(...weights.map(({name, weight}) => node("li", "", name + " " + weight + "%")));
      model.append(list);
    }
    return model;
  }));
  replaceContent(byId("ivp-principles"), ...framework.principles.map((item) => node("li", "", item)));
  replaceContent(byId("ivp-weights"), ...framework.weights.map(({name, weight}) => {
    const item = node("div");
    item.append(node("dt", "", name), node("dd", "", weight + "%"));
    return item;
  }));
  setText("ivp-model-source", framework.source);
  setText("ivp-team-evidence", team ? team.status + " · " + team.date + " · " + team.summary :
    "暂无已核对的公开团队资料。可记录负责人及核心成员的相关行业经历、分工和研发交付证据。");
  researchSourceList("ivp-team-sources", team?.sources);
  setText("ivp-industry-title", industry ? industry.sector + " · " + industry.status : "行业增长 · 待核验");
  setText("ivp-industry-note", industry ? [industry.period, industry.basis, industry.evidence, industry.check].join(" · ") :
    "此证券尚无匹配的 IVP 行业资料。");
  researchSourceList("ivp-industry-sources", industry?.sources);
  switchResearchContact(code);
  renderIvp();
  syncAiPanel();
}

async function loadResearch() {
  const code = state.code;
  const revision = ++researchRevision;
  try {
    const response = await fetch("/api/research?" + new URLSearchParams({code}), {cache: "no-store"});
    if (!response.ok) throw new Error();
    const current = await response.json();
    if (revision !== researchRevision) return;
    research = current;
    renderResearch();
  } catch {
    if (revision !== researchRevision) return;
    research = null;
    setText("ivp-industry-note", "暂时无法读取行业或 IVP 模型资料。");
    syncAiPanel();
  }
}

const quantitativeLabels = {matched: "条件满足", unmatched: "条件未满足", pending: "待确认", ineligible: "暂不适用"};

function renderQuantitative(data, stale = false) {
  const report = data?.intradayStrategies;
  const outdated = stale || !!data?.quote?.lag;
  const stamp = report?.through ? report.date + " " + report.through + " · 已收 5 分钟线" :
    report?.expectedThrough ? "核对 " + report.date + " " + report.expectedThrough : "";
  const cards = [];
  for (const [key, title] of [["trend", "趋势延续"], ["reversal", "超跌反弹"]]) {
    const signal = report?.[key];
    const label = outdated ? "行情待更新" : signal ? quantitativeLabels[signal.status] : "等待行情数据";
    const historical = signal && !report.live && ["matched", "unmatched"].includes(signal.status);
    const text = historical && !outdated ? "复盘 · " + label : label;
    const headline = byId("quick-" + key + "-signal");
    const tone = signal?.status === "matched" && !outdated ? (historical ? "review-yes" : "yes") : "unknown";
    spotlight(headline, tone, text);
    const checks = signal?.checks ?? [];
    const pending = checks.filter((item) => item.passed === null).map((item) => item.label);
    const failed = checks.filter((item) => item.passed === false).map((item) => item.label);
    const explanation = [
      pending.length ? "待核对 " + pending.join("、") : "",
      failed.length ? "未通过 " + failed.join("、") : "",
      signal?.status === "matched" ? "各项通过" : "",
      signal?.note,
    ].filter(Boolean).join(" · ");
    setText("quick-" + key + "-reason", [stamp, explanation].filter(Boolean).join(" · "));
    const card = node("article");
    card.append(node("h3", "", title), node("p", "muted", text));
    if (signal?.note) card.append(node("p", "muted", signal.note));
    if (checks.length) {
      const rows = checks.map((item) => {
        const check = node("li", "", item.rule);
        const value = item.value == null ? "待取数" : fixed(item.value) + item.unit;
        const status = item.passed === true ? "通过" : item.passed === false ? "未通过" : "待确认";
        check.append(node("small", "muted", value + " · " + status));
        return check;
      });
      const list = node("ul");
      list.append(...rows);
      card.append(list);
    }
    cards.push(card);
  }
  setText("quant-strategies-asof", [stamp, "初版阈值待回测"].filter(Boolean).join(" · "));
  replaceContent(byId("quant-strategies-details"), ...cards);
}

function spotlight(element, tone, text) {
  element.dataset.state = tone;
  element.closest(".quick-card").dataset.state = tone;
  if (element.textContent !== text) element.textContent = text;
}

const wavePeriods = {day: "日线", week: "周线"};
const waveStructures = {rising: "近两组高低点同步抬升", falling: "近两组高低点同步下移",
  mixed: "近两组高低点方向分化", limited: "已确认高低点样本较少"};
let selectedWave = "week";
let positionWaveData = null;

function positionAsOf(report, stale) {
  return [report?.asOf ? "日线收至 " + report.asOf : "等待已收日线", report?.source, report?.basis,
    report?.actionsAsOf ? "除权资料 " + report.actionsAsOf : "", stale ? "刷新失败 · 显示上次数据" : ""].filter(Boolean).join(" · ");
}

function positionBehavior(report) {
  if (report?.state === "review") return "自查：如果这家公司最近没有上涨，行业增长和估值依据仍足以让你继续研究吗？";
  if (report?.state === "weak") return "自查：假设现在空仓，原来的行业、盈利和估值依据还成立吗？";
  return "自查：有新的公告、估值假设变化或已收周线证据吗？";
}

function renderPositionSummary(prefix, report, stale) {
  const action = byId(prefix + "-action");
  action.dataset.state = stale ? "pending" : report?.state || "pending";
  action.textContent = stale ? "刷新待恢复" : report?.action || "等待已收日线";
  setText(prefix + "-reason", report?.reason ? (stale ? "上次判断 · " : "") + report.reason : "");
  setText(prefix + "-asof", positionAsOf(report, stale));
  setText(prefix + "-behavior", report ? positionBehavior(report) : "");
  const horizons = report?.horizons?.length === 3 ? report.horizons : [{label:"3 个月"}, {label:"6 个月"}, {label:"12 个月"}];
  replaceContent(byId(prefix + "-horizons"), ...horizons.map((item) => {
    const wrap = node("div");
    const figure = node("dd", "", isNumber(item.return) ? pct(item.return, true) : "数据不足");
    if (isNumber(item.return) && item.return !== 0) figure.dataset.direction = item.return > 0 ? "up" : "down";
    wrap.append(node("dt", "", item.label), figure);
    return wrap;
  }));
}

function waveCheckpoint(wave, period, unit = "元") {
  if (!wave) return "";
  const label = wavePeriods[period];
  if (!wave.direction) return label + "截至 " + wave.asOf + " · 等首个 " + wave.threshold + "% 反向转折确认。";
  const rising = wave.direction === "up";
  const tick = 10 ** (state.data?.decimal ?? 2);
  const edge = wave.trigger * tick;
  const level = price((rising ? Math.floor(edge + 1e-8) : Math.ceil(edge - 1e-8)) / tick);
  const action = rising ? "收于 " + level + " " + unit + "或以下，确认高点" :
    "收于 " + level + " " + unit + "或以上，确认低点";
  return label + "截至 " + wave.asOf + " · " + (rising ? "上行段" : "下行段") +
    " · " + waveStructures[wave.structure] + "。按当前极值，后续" + label + action + "。确认幅度 " + wave.threshold + "%。";
}

function drawPositionWave() {
  const wave = positionWaveData?.waves?.[selectedWave];
  const canvas = byId("wave-canvas");
  if (!wave?.series?.length || !canvas.clientWidth || !canvas.clientHeight) return;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const density = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * density);
  canvas.height = Math.round(height * density);
  const ctx = canvas.getContext("2d");
  ctx.scale(density, density);

  const rows = wave.series;
  const start = width < 480 ? 50 : 62;
  const end = width - 18;
  const top = 12;
  const bottom = height - 29;
  const values = rows.map((row) => row.price);
  const high = Math.max(...values);
  const low = Math.min(...values);
  const padding = Math.max((high - low) * .08, high * .006);
  const scale = high - low + 2 * padding;
  const x = (index) => start + index * (end - start) / (rows.length - 1);
  const y = (value) => bottom - (value - low + padding) * (bottom - top) / scale;

  ctx.font = "11px Segoe UI, Microsoft YaHei UI, sans-serif";
  ctx.strokeStyle = "#dfe6de";
  ctx.fillStyle = "#5f6e68";
  ctx.textBaseline = "middle";
  ctx.textAlign = "right";
  for (let i = 0; i <= 4; i += 1) {
    const level = low - padding + i * scale / 4;
    const line = y(level);
    ctx.beginPath();
    ctx.moveTo(start, line);
    ctx.lineTo(end, line);
    ctx.stroke();
    ctx.fillText(price(level), start - 5, line);
  }
  ctx.textBaseline = "top";
  const ticks = width < 500 ? 3 : 5;
  for (let i = 0; i < ticks; i += 1) {
    const index = Math.round(i * (rows.length - 1) / (ticks - 1));
    ctx.textAlign = i === 0 ? "left" : i === ticks - 1 ? "right" : "center";
    ctx.fillText(rows[index].date.slice(2), x(index), bottom + 8);
  }

  const indices = new Map(rows.map((row, index) => [row.date, index]));
  const turns = wave.turns.filter((turn) => indices.has(turn.date));
  const path = (points, color, weight, dashPattern = []) => {
    if (points.length < 2) return;
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = weight;
    ctx.setLineDash(dashPattern);
    points.forEach((point, index) => {
      const left = x(indices.get(point.date));
      const vertical = y(point.price);
      if (index === 0) ctx.moveTo(left, vertical);
      else ctx.lineTo(left, vertical);
    });
    ctx.stroke();
    ctx.setLineDash([]);
  };
  path(rows, "#758f88", 1);
  path(turns, "#197970", 2.2);
  if (wave.latestTurn) {
    const activeStart = turns.at(-1) ?? rows[0];
    const tail = [activeStart];
    if (wave.extreme?.date > activeStart.date && indices.has(wave.extreme.date)) tail.push(wave.extreme);
    if (tail.at(-1).date !== rows.at(-1).date) tail.push(rows.at(-1));
    path(tail, "#9e630d", 2, [6, 4]);
  }
  for (const turn of turns) {
    ctx.beginPath();
    ctx.fillStyle = "#197970";
    ctx.arc(x(indices.get(turn.date)), y(turn.price), 3.25, 0, 2 * Math.PI);
    ctx.fill();
    const confirmation = indices.get(turn.confirmedOn);
    if (confirmation !== undefined) {
      ctx.beginPath();
      ctx.strokeStyle = "#6659a7";
      ctx.lineWidth = 1.6;
      ctx.arc(x(confirmation), y(rows[confirmation].price), 4.1, 0, 2 * Math.PI);
      ctx.stroke();
    }
  }
}

function renderPositionWave() {
  const wave = positionWaveData?.waves?.[selectedWave];
  const ready = wave?.series?.length > 1;
  byId("wave-chart").hidden = !ready;
  byId("wave-turns").hidden = !wave?.turns?.length;
  setText("wave-empty", ready ? "" : "暂无足够的已收盘" + wavePeriods[selectedWave] + "用来绘图。");
  setText("wave-checkpoint", waveCheckpoint(wave, selectedWave, positionWaveData?.unit));
  byId("wave-canvas").setAttribute("aria-label", wavePeriods[selectedWave] + "收盘与确认的价格浪型");
  replaceContent(byId("wave-turn-rows"), ...(wave?.turns ?? []).slice().reverse().map((turn) => {
    const tr = node("tr");
    const label = node("th", "", turn.kind === "high" ? "高点" : "低点");
    label.scope = "row";
    tr.append(label, node("td", "", turn.date), node("td", "", price(turn.price)), node("td", "", turn.confirmedOn));
    return tr;
  }));
  if (ready) drawPositionWave();
}

byId("wave-periods").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-wave]");
  if (!button) return;
  selectedWave = button.dataset.wave;
  for (const item of byId("wave-periods").querySelectorAll("button")) {
    item.setAttribute("aria-pressed", String(item === button));
  }
  renderPositionWave();
});
const waveResize = new ResizeObserver(drawPositionWave);
waveResize.observe(byId("wave-chart"));

function renderPositionDetails(data, stale = false) {
  positionWaveData = data?.positionResearch || null;
  renderPositionSummary("position", positionWaveData, stale);
  renderPositionWave();
}

const overseasPreference = "market-desk-public-overseas";
const overseas = {enabled: entry.get("overseas") === "1", report: null, pending: false, failed: false, checked: 0, revision: 0};
try {
  overseas.enabled ||= localStorage.getItem(overseasPreference) === "1";
  if (entry.get("overseas") === "1") {
    localStorage.setItem(overseasPreference, "1");
    const clean = new URL(location.href);
    clean.searchParams.delete("overseas");
    history.replaceState(null, "", clean);
  }
} catch {}

const overseasLabels = [["vix", "恐慌指数 VIX"], ["nasdaq", "纳斯达克综合"], ["sp500", "标普 500"]];

function overseasChange(item) {
  if (!isNumber(item?.change)) return dash;
  if (item.key !== "vix") return pct(item.change, true);
  return (item.change > 0 ? "+" : "") + fixed(item.change) + " 点";
}

function drawVixHistory() {
  const rows = overseas.report?.series ?? [];
  const canvas = byId("vix-history-chart");
  if (!rows.length || canvas.hidden) return;
  const plot = plotContext(canvas, {dates: true, top: 11});
  if (!plot) return;
  const levels = rows.map((item) => item.vix);
  const lower = Math.min(20, ...levels);
  const upper = Math.max(30, ...levels);
  grid(plot, rows, lower - 2, upper + 2, {dates: true, ticks: 4, format: (value) => fixed(value, 0)});
  baseline(plot, 20, "#aa956f", true);
  baseline(plot, 30, "#b96758", true);
  drawLine(plot, rows, "vix", "#356b92", 1.7);
  const {ctx, x, y, right} = plot;
  ctx.textAlign = "right";
  ctx.textBaseline = "bottom";
  for (const level of [20, 30]) {
    ctx.fillStyle = level === 30 ? "#9c4739" : "#826328";
    ctx.fillText(String(level), right - 4, y(level) - 2);
  }
  rows.forEach((item, i) => {
    if (!item.mark) return;
    ctx.beginPath();
    ctx.fillStyle = item.mark === "pressure" ? "#af4e3d" : "#127761";
    ctx.arc(x(i), y(item.vix), 3.5, 0, Math.PI * 2);
    ctx.fill();
  });
}

function vixFrequency(item, minimum) {
  if (!item?.count) return "暂无样本";
  if (item.count < minimum) return "样本仅 " + item.count + "，暂略";
  const percent = (count) => Math.round(count * 100 / item.count) + "%";
  const flat = item.count - item.up - item.down;
  return "涨 " + percent(item.up) + " / 跌 " + percent(item.down) +
    (flat ? " / 平 " + percent(flat) : "") + " · " + item.count + " 例";
}

function renderVixReview(result) {
  const marker = result?.marker;
  const text = marker ? marker.label + " · VIX " + overseasChange({key: "vix", change: marker.vixChange}) +
    " · " + marker.benchmark + " " + pct(marker.benchmarkChange, true) :
    result?.metrics?.length ? "本次收盘未触发方向观察标记" : "";
  for (const prefix of ["overseas-quick", "overseas-detail"]) {
    const item = byId(prefix + "-marker");
    item.textContent = text;
    item.dataset.tone = marker?.tone ?? "none";
  }
  const chart = byId("vix-history-chart");
  const points = result?.series ?? [];
  chart.hidden = !points.length;
  byId("vix-chart-panel").hidden = !points.length;
  if (points.length) drawVixHistory();

  const study = result?.study;
  byId("vix-study").hidden = !study?.start;
  if (!study?.start) return;
  setText("vix-study-dates", "起始样本 " + study.start + " 至 " + study.end +
    " · 跟踪收盘截至 " + study.outcomesThrough);
  replaceContent(byId("vix-study-rows"), ...study.buckets.map((row) => {
    const item = node("tr");
    const title = node("th", "", row.label);
    title.scope = "row";
    item.append(title, ...["sp5", "sp20", "vix5"].map((key) =>
      node("td", "", vixFrequency(row[key], study.minCount))));
    return item;
  }));
}

new ResizeObserver(drawVixHistory).observe(byId("vix-history-chart"));

function overseasAdvice(result, local, trend, stale) {
  const wait = {label: "等待外盘数据", note: "等到有效的美东收盘数据，再联判买入、持有或减仓。", tone: "wait"};
  const vix = result?.metrics?.find((item) => item.key === "vix");
  if (!["normal", "elevated", "high"].includes(result?.state) || vix?.state !== "current" || !isNumber(vix.close)) return wait;
  const extreme = vix.close >= 40;
  const high = result.state === "high" || vix.close >= 30;
  const low = vix.close < 20 && result.state === "normal";
  const level = extreme ? "极度恐慌" : vix.close >= 30 ? "高风险" : vix.close >= 20 ? "波动偏高" : "低波动";
  const benchmark = ["sp500", "nasdaq"].map((key) => result.metrics.find((item) => item.key === key))
    .find((item) => item?.state === "current" && item.comparable && isNumber(item.change));
  const usStrength = high && benchmark?.change >= 1 ? benchmark.label + "同日上涨 " + pct(benchmark.change, true) +
    "，美股收高与期权市场的高波动预期同时出现。" : "";
  const aligned = !stale && local && (local.state === "strong" || local.state === "weak" || local.state === "mixed") &&
    Date.parse(local.asOf) >= Date.parse(result.availableAfter);
  const tapeLabel = {strong:"A 股盘面偏强", weak:"A 股盘面偏弱", mixed:"A 股盘面分化"}[local?.state];
  const evidence = aligned ? [(local.live ? "盘中 " : "已收线 ") + local.asOf.slice(0, 16).replace("T", " "),
    tapeLabel, local.benchmark + " " + pct(local.benchmarkMove, true), "个股 " + pct(local.stockMove, true),
    "收盘 " + fixed(local.price) + " / 成交均价 " + fixed(local.vwap)].join(" · ") :
    "等待这次美东收盘之后的 A 股已收 5 分钟线";
  const context = {level, evidence, usStrength};
  if (!aligned) {
    return {...context, label: high ? "暂停加仓 · 等 A 股确认" : low ? "低风险 · 等 A 股确认" : "持有观察 · 等 A 股确认",
      note: high ? "隔夜避险预期升高。等 A 股开盘后的宽基和个股进一步确认，再评估仓位。" :
        "先看本轮外盘收盘后的 A 股走势，再复核买点或持有理由。",
      tone: high ? "caution" : "wait"};
  }
  if (local.state === "weak" && trend?.state === "weak") {
    return {...context, label: "卖出／减仓评估", tone: "reduce",
      note: "宽基和个股同步走弱，个股跌在成交均价下方，中长线也偏弱。优先核对原持有理由与失效位。"};
  }
  if (high && local.state === "strong") {
    return {...context, label: "逆势偏强 · 持有观察", tone: "caution",
      note: "外盘风险高，A 股宽基与个股仍偏强。持有者先观察强势能否维持，新增仓位等日线收盘复核。"};
  }
  if (high) {
    return {...context, label: "暂停加仓 · 复核持有", tone: "caution",
      note: "隔夜避险预期升高，新增仓位先等日线收盘。持有者核对本地趋势和失效位。"};
  }
  if (low && local.state === "strong" && trend?.state === "review") {
    return {...context, label: "买入候选 · 等买点", tone: "buy",
      note: "外盘波动低，A 股盘面和中长线都偏强。估值与原买点条件达标后再评估。"};
  }
  return {...context, label: local.state === "weak" ? "持有复核 · 等企稳" : "持有观察 · 等买点",
    tone: "wait", note: local.state === "weak" ? "A 股盘面偏弱，先复核持有理由，等走势企稳。" :
      "现有持有理由可继续核对，新增仓位等待估值和本地买点条件。"};
}

function renderOverseasAdvice() {
  const data = state.data?.code === state.code && state.data?.sourceMode === state.source ? state.data : null;
  const result = overseas.report;
  const advice = overseasAdvice(result, data?.domesticTape, data?.positionResearch, overseas.domesticStale);
  for (const id of ["overseas-quick", "overseas-detail"]) {
    const panel = byId(id + "-advice");
    panel.hidden = !overseas.enabled;
    panel.dataset.tone = advice.tone;
    setText(id + "-action", [advice.level, advice.label].filter(Boolean).join(" · "));
    setText(id + "-action-note", advice.note);
    setText(id + "-action-data", [advice.evidence, advice.usStrength].filter(Boolean).join("。"));
  }
  setText("position-overseas-check", advice.level ? "外盘联判 · " + advice.label : "");
}

function renderOverseas() {
  const result = overseas.report;
  const label = overseas.failed ? "外盘暂未更新" : result?.label ||
    (overseas.enabled ? "正在读取外盘收盘" : "通达信外盘数据未接通");
  const note = overseas.failed ? "公开行情获取失败，等待重新核对收盘数据。" : result?.note ||
    (overseas.enabled ? "" : "可单独开启外盘公开收盘，A 股沿用原行情来源。");
  const dated = result?.target ? "美东预期收盘日 " + result.target : "";
  const values = new Map((result?.metrics ?? []).map((item) => [item.key, item]));
  for (const id of ["overseas-quick", "overseas-detail"]) {
    const heading = byId(id + "-label");
    heading.textContent = label;
    heading.dataset.state = result?.state || "pending";
    byId(id + "-toggle").checked = overseas.enabled;
    setText(id + "-note", note);
  }
  setText("overseas-detail-date", dated);
  renderVixReview(result);
  renderOverseasAdvice();
  replaceContent(byId("overseas-quick-values"), ...overseasLabels.map(([key, name]) => {
    const row = values.get(key);
    const item = node("div");
    item.append(node("dt", "", name), node("dd", "", isNumber(row?.close) ? fixed(row.close) : dash));
    if (row?.date) {
      item.append(node("small", "", row.state === "current" ? overseasChange(row) + " · " + row.date.slice(5) : row.date.slice(5) + " · 待更新"));
    }
    return item;
  }));
  replaceContent(byId("overseas-detail-values"), ...overseasLabels.map(([key, name]) => {
    const row = values.get(key);
    const tr = node("tr");
    const th = node("th", "", name);
    th.scope = "row";
    const time = row?.date ? row.date + (row.state === "current" ? "" : " · 待更新") : dash;
    const change = overseasChange(row);
    tr.append(th, node("td", "", isNumber(row?.close) ? fixed(row.close) : dash),
      node("td", "", change === dash ? dash : change + (row.previousDate ? "（较 " + row.previousDate + "）" : "")),
      node("td", "", time), node("td", "", row?.source ? row.source + (row.cached ? " · 缓存" : "") : dash));
    return tr;
  }));
}

async function loadOverseas(force = false) {
  if (!overseas.enabled || overseas.pending || (!force && Date.now() - overseas.checked < 300000)) return;
  const revision = ++overseas.revision;
  overseas.pending = true;
  overseas.checked = Date.now();
  try {
    const response = await fetch("/api/overseas-risk?public=1", {cache: "no-store"});
    if (!response.ok) throw new Error("外盘收盘更新失败");
    const result = await response.json();
    if (overseas.revision !== revision) return;
    overseas.report = result;
    overseas.failed = false;
  } catch {
    if (overseas.revision !== revision) return;
    overseas.report = null;
    overseas.failed = true;
  } finally {
    if (overseas.revision === revision) {
      overseas.pending = false;
      renderOverseas();
      if (view === "research") syncAiPanel();
    }
  }
}

for (const id of ["overseas-quick-toggle", "overseas-detail-toggle"]) {
  byId(id).addEventListener("change", (event) => {
    overseas.enabled = event.target.checked;
    overseas.revision += 1;
    Object.assign(overseas, {report: null, pending: false, failed: false, checked: 0});
    try { localStorage.setItem(overseasPreference, overseas.enabled ? "1" : "0"); } catch {}
    renderOverseas();
    loadOverseas(true);
  });
}
renderOverseas();

function renderQuick(data, stale = false) {
  const position = data?.positionResearch;
  renderPositionSummary("position-quick", position, stale);
  setText("position-quick-week", waveCheckpoint(position?.waves?.week, "week", position?.unit));
  renderQuantitative(data, stale);
  const minute = data?.sources.minute;
  const strategy = data?.intradayStrategies;
  const signal = data?.buySignal;
  const through = strategy?.through || signal?.through;
  const expected = strategy?.expectedThrough || signal?.expectedThrough;
  const day = strategy?.date || signal?.date;
  let timing = dash;
  if (day && through) timing = (data.marketOpen ? "盘中 " : "复盘 ") + day + " " + through;
  if (day && !through && expected) timing = "待补 " + day + " " + expected;
  setText("decision-checked", data ? timeText(data.now) + (stale ? " · 刷新失败" : "") : dash);
  setText("decision-quote-time", data?.quote?.t || dash);
  setText("decision-signal-time", timing);
  setText("decision-minute-source", minute ? sourceLabel(minute) + " · " + minute.latest : "暂无 5 分钟行情");
  const {message, tone, reasons} = signalSummary(data?.buySignal, stale || !!data?.quote?.lag);
  const status = byId("quick-signal");
  spotlight(status, tone, message);
  const when = signal?.missingFeeds?.length ? "核对 " + signal.date + " " + signal.expectedThrough :
    signal?.through ? signal.date + " " + signal.through + " · " + periods[data.period] : "";
  setText("quick-reason", [when, ...reasons].filter(Boolean).join(" · "));
  const plan = data ? readPlan(data.code) : null;
  const levels = plan ? planLevels(plan) : null;
  setText("quick-break", levels ? linePrice(levels.breakEven) : dash);
  setText("quick-loss", levels ? linePrice(levels.lossPrice, false) : dash);
  setText("quick-target", levels ? linePrice(levels.targetPrice) : dash);
  setText("quick-plan", plan ? plan.date + " 保存 · 参考买入价 " + fixed(plan.entry) + " 元" :
    "在 T+1 计划保存买入观察后显示。");
}

function render(data) {
  state.data = data;
  overseas.domesticStale = false;
  renderOverseasAdvice();
  aiState.quoteFailed = false;
  overnightState.refreshFailed = false;
  renderHeader(data);
  if (view === "research") {
    if (research?.code !== data.code) loadResearch();
    syncAiPanel();
    return;
  }
  if (view === "decision") {
    renderQuick(data);
    return;
  }
  if (view === "overnight") {
    renderOvernight(data);
    return;
  }
  renderPositionDetails(data);
  renderTradeDirection(data);
  renderChart();
  renderTpo();
  renderDecision(data);
  renderBuySignal(data.buySignal);
  renderQuantitative(data);
  renderFinance(data);
  renderChips(data);
  renderOwnership(data);
  renderSources(data);
  syncAiPanel();
}

async function load({quiet = false} = {}) {
  if (state.controller) {
    if (quiet) return;
    state.controller.abort();
  }
  const controller = new AbortController();
  state.controller = controller;
  lastRequest = Date.now();
  const query = new URLSearchParams({code: state.code, period: state.period, block: state.block, source: state.source,
    view: view === "research" ? "decision" : view});
  byId("refresh").disabled = true;
  if (!quiet) {
    status("取数中", "pending");
    messages("正在读取 " + state.code + " · " + periods[state.period] + "…");
  }
  try {
    const response = await fetch("/api/analysis?" + query, {signal: controller.signal, cache: "no-store"});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "数据服务暂不可用");
    if (state.controller !== controller) return;
    state.code = data.code;
    syncFavoriteControls();
    render(data);
  } catch (error) {
    if (error.name === "AbortError" || state.controller !== controller) return;
    if (view === "research") {
      aiState.quoteFailed = true;
      syncAiPanel();
    }
    status("刷新失败", "stale");
    overseas.domesticStale = true;
    renderOverseasAdvice();
    messages((state.data ? "保留上一次画面。 " : "") + (error.message === "Failed to fetch" ? "本地服务暂不可用，请重新启动助手。" : error.message));
    const previous = state.data?.code === state.code && state.data.period === state.period ? state.data : null;
    if (view === "decision") renderQuick(previous, true);
    if (view === "analysis") {
      renderPositionDetails(previous, true);
      renderBuySignal(previous?.buySignal, true);
      renderQuantitative(previous, true);
    }
    if (view === "overnight" && previous?.overnight) {
      overnightState.refreshFailed = true;
      renderOvernight(previous);
    }
  } finally {
    if (state.controller === controller) {
      state.controller = null;
      byId("refresh").disabled = false;
    }
  }
}

function viewSymbol(code) {
  if (!code.trim()) { byId("symbol").focus(); return; }
  if (code.trim() !== state.code) {
    byId("ai-policy-input").value = "";
    byId("ai-news-input").value = "";
    byId("ai-industry-input").value = "";
    byId("ivp-include-contact").checked = false;
    if (view === "research") {
      setText("ivp-team-evidence", "正在读取本证券团队资料。");
      setText("ivp-industry-title", "行业增长");
      setText("ivp-industry-note", "正在读取本证券的行业数据。");
      researchSourceList("ivp-team-sources");
      researchSourceList("ivp-industry-sources");
      switchResearchContact("");
    }
  }
  state.code = code.trim();
  renderOverseasAdvice();
  state.profile = null;
  state.history = false;
  syncFavoriteControls();
  renderBuySignal(null);
  renderQuick(null);
  if (view === "analysis") renderPositionDetails(null);
  syncAiPanel();
  byId("overnight-save").disabled = true;
  if (view === "research") loadResearch();
  load();
}

function syncFavoriteControls() {
  const list = byId("favorites");
  list.value = Array.from(list.options).some((option) => option.value === state.code) ? state.code : "";
  byId("favorite-add").disabled = favorites.saving;
  byId("favorite-remove").disabled = favorites.saving;
  byId("favorite-remove").hidden = !favorites.personal.includes(state.code);
}

function renderFavorites({codes, terminal, personal, groups: ivpGroups = [], names = {}, personalError}) {
  const list = byId("favorites");
  const choices = new Set([...codes, ...ivpGroups.flatMap((group) => group.codes)]);
  const groups = [new Option(choices.size ? "自选与 IVP" : "自选股为空", "")];
  favorites.personal = personal;
  const ivp = ivpGroups.map((group) => [group.name, group.codes]);
  for (const [label, values] of [["桌面通达信", terminal], ["我的自选", personal.filter((code) => !terminal.includes(code))], ...ivp]) {
    if (!values.length) continue;
    const group = document.createElement("optgroup");
    group.label = label;
    group.append(...values.map((code) => new Option(names[code] ? names[code] + "　" + code : code, code)));
    groups.push(group);
  }
  replaceContent(list, ...groups);
  replaceContent(byId("watchlist"), ...Array.from(choices, (code) => new Option(names[code] || code, code)));
  list.disabled = !choices.size;
  syncFavoriteControls();
  if (personalError || favorites.loadFailed) setText("watchlist-status", personalError || "");
  favorites.loadFailed = !!personalError;
}

function renderIvp() {
  if (!ivpReport) return;
  const select = byId("ivp-group");
  const chosen = ivpReport.groups.find((group) => group.id === select.value) || ivpReport.groups.at(-1);
  replaceContent(select, ...ivpReport.groups.map((group) => new Option(group.name + "（" + group.codes.length + "）", group.id)));
  select.value = chosen.id;
  const byCode = new Map(ivpReport.rows.map((row) => [row.code, row]));
  const industries = new Map((research?.industries || []).map((item) => [item.sector, item]));
  const rows = chosen.codes.map((code) => {
    const item = byCode.get(code);
    const row = node("tr");
    const stock = node("th");
    stock.scope = "row";
    const button = node("button", "ivp-stock", item.name);
    button.type = "button";
    button.addEventListener("click", () => {
      byId("symbol").value = code;
      viewSymbol(code);
      location.hash = "#ai-review";
    });
    stock.append(button, node("small", "muted", code));
    const quote = node("td", "ivp-quote", fixed(item.quote?.price));
    if (item.quote) {
      const stamp = item.quote.time.slice(0, item.quote.current ? 19 : 16).replace("T", " ");
      quote.append(node("small", "muted", stamp));
      quote.title = item.quote.source;
    }
    const status = node("td", item.level ? "ivp-hit" : "", item.status);
    if (item.note) status.title = item.note;
    const industry = industries.get(item.sector);
    const growth = node("td", "ivp-sector", industry?.status || dash);
    if (industry) growth.title = industry.period + " · " + industry.evidence;
    row.append(stock, node("td", "ivp-sector", item.sector || dash), growth, quote,
      node("td", "ivp-fair", fixed(item.fair)), node("td", "", fixed(item.entry)),
      node("td", "", fixed(item.value)), status);
    return row;
  });
  replaceContent(byId("ivp-rows"), ...rows);
  const waiting = ivpReport.rows.filter((row) => row.status === "等待盘中报价").length;
  setText("ivp-status", !rows.length ? "该板块暂无证券" : !ivpReport.marketOpen ?
    "休市 · 报价为最近可用记录" : waiting ? "盘中 · " + waiting + " 只等待有效报价" : "盘中 · 按实际成交价比较");
}

async function loadIvp() {
  if (ivpLoading) return;
  lastRequest = Date.now();
  ivpLoading = true;
  try {
    const response = await fetch("/api/value-watch?source=" + encodeURIComponent(state.source), {cache: "no-store"});
    if (!response.ok) throw new Error();
    ivpReport = await response.json();
    renderIvp();
  } catch {
    ivpReport = null;
    replaceContent(byId("ivp-rows"));
    setText("ivp-status", "暂时无法读取 IVP，请刷新重试");
  } finally {
    ivpLoading = false;
  }
}

byId("ivp-group").addEventListener("change", renderIvp);

async function loadFavorites() {
  if (favorites.saving) return;
  const revision = ++favorites.revision;
  try {
    const response = await fetch("/api/watchlist", {cache: "no-store"});
    if (!response.ok) throw new Error();
    const report = await response.json();
    if (revision === favorites.revision) renderFavorites(report);
  } catch {
    if (revision === favorites.revision) {
      favorites.loadFailed = true;
      setText("watchlist-status", "暂时读不到自选股，请刷新重试。");
    }
  }
}

async function saveFavorite(action) {
  if (favorites.saving) return;
  const input = byId("symbol");
  const code = action === "add" ? input.value.trim() : state.code;
  if (!code) {
    input.focus();
    setText("watchlist-status", "请输入证券代码。");
    return;
  }
  favorites.saving = true;
  favorites.revision++;
  syncFavoriteControls();
  try {
    const response = await fetch("/api/watchlist", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({action, code})});
    const report = await response.json();
    if (!response.ok) throw new Error(report.error || "暂时无法保存自选。");
    renderFavorites(report);
    if (action === "add") {
      setText("watchlist-status", report.code + (report.changed ? " 已加入我的自选。" : " 已在我的自选中。"));
    } else {
      setText("watchlist-status", report.code + " 已从我的自选移除。");
    }
  } catch (error) {
    setText("watchlist-status", error.message === "Failed to fetch" ? "本地服务暂不可用，请刷新重试。" : error.message);
  } finally {
    favorites.saving = false;
    syncFavoriteControls();
  }
}

byId("symbol-form").addEventListener("submit", (event) => {
  event.preventDefault();
  viewSymbol(byId("symbol").value);
});
byId("favorites").addEventListener("change", (event) => {
  const code = event.target.value;
  if (code) {
    byId("symbol").value = code;
    viewSymbol(code);
  }
});
byId("favorite-add").addEventListener("click", () => saveFavorite("add"));
byId("favorite-remove").addEventListener("click", () => saveFavorite("remove"));
byId("symbol").addEventListener("input", () => setText("watchlist-status", ""));
byId("source-mode").addEventListener("change", (event) => {
  const choice = event.target.value;
  const destination = new URL(location.href);
  destination.searchParams.set("code", state.code);
  destination.searchParams.set("period", state.period);
  destination.searchParams.set("source", choice);
  try { sessionStorage.setItem(sourceKey, choice); } catch {}
  location.assign(destination.toString());
});
byId("periods").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-period]");
  if (!button || state.period === button.dataset.period) return;
  state.period = button.dataset.period;
  renderBuySignal(null);
  syncAiPanel();
  if (inTerminal) {
    try { sessionStorage.setItem("tdx-period", state.period); } catch {}
  }
  byId("periods").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
  load();
});
function refresh({quiet = false} = {}) {
  if (view === "research") {
    loadIvp();
    if (!quiet && research?.code !== state.code) loadResearch();
  }
  load({quiet});
  loadFavorites();
  loadOverseas(!quiet);
}

function showView() {
  const target = byId(location.hash.slice(1));
  const next = target?.closest("[data-view]")?.dataset.view || "decision";
  const changed = view !== next;
  view = next;
  document.querySelectorAll("[data-view]").forEach((panel) => { panel.hidden = panel.dataset.view !== view; });
  document.querySelectorAll("#main-nav a").forEach((link) => {
    if (link.hash === "#" + view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  byId("quote-summary").hidden = view === "research";
  byId("quote-funds").hidden = view !== "analysis";
  byId("periods").hidden = view === "overnight";
  if (changed) {
    if (view === "decision" && state.data?.code === state.code) renderQuick(state.data);
    if (view === "research" && !aiState.config) loadAiConfig();
    refresh();
  }
  requestAnimationFrame(() => {
    if (target?.closest("[data-view]") && !target.hasAttribute("data-view")) target.scrollIntoView();
    else window.scrollTo(0, 0);
  });
}

window.addEventListener("hashchange", showView);
byId("refresh").addEventListener("click", () => refresh());
byId("ai-form").addEventListener("submit", runAiReview);
byId("ai-modes").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-review-mode]");
  if (!button || button.dataset.reviewMode === aiState.mode) return;
  aiState.mode = button.dataset.reviewMode;
  byId("ai-modes").querySelectorAll("button").forEach((item) =>
    item.setAttribute("aria-pressed", String(item === button)));
  syncAiPanel();
});
byId("ivp-contact-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = byId("ivp-contact");
  if (!research || input.dataset.code !== research.code || research.code !== state.code) {
    setText("ivp-contact-status", "请先选定证券并等候资料加载。");
    return;
  }
  try {
    localStorage.setItem(contactKey(research.code), input.value.trim());
    setText("ivp-contact-status", "已按证券保存到此浏览器。");
  } catch {
    setText("ivp-contact-status", "此浏览器暂时无法保存记录。");
  }
});
byId("direction-detail").addEventListener("toggle", drawTradeDirection);
byId("direction-slot").addEventListener("change", drawTradeDirection);
byId("overnight-form").addEventListener("input", () => {
  setText("overnight-feedback", "");
  if (state.data?.code === state.code) renderOvernight(state.data);
});
byId("overnight-close-assumption").addEventListener("input", () => {
  if (state.data?.code === state.code) renderOvernight(state.data);
});
byId("overnight-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const data = state.data;
  if (!canSavePlan(data)) return;
  const draft = draftPlan(data.quote);
  if (!draft) return;
  const plan = {...draft, date: data.quote.t.slice(0, 10)};
  try {
    localStorage.setItem(planKey(data.code), JSON.stringify(plan));
    overnightState.saved = plan;
    renderSavedPlan(data);
    setText("overnight-feedback", "已保存到当前浏览器。");
  } catch { setText("overnight-feedback", "当前浏览器无法保存记录。"); }
});
byId("overnight-clear").addEventListener("click", () => {
  if (!state.data || state.data.code !== state.code) return;
  try {
    localStorage.removeItem(planKey(state.data.code));
    overnightState.saved = null;
    renderSavedPlan(state.data);
    setText("overnight-feedback", "已删除这只股票的本机记录。");
  } catch { setText("overnight-feedback", "当前浏览器无法删除记录。"); }
});
byId("tpo-date").addEventListener("change", (event) => { state.profile = event.target.value; renderTpo(); });
byId("tpo-block").addEventListener("change", (event) => { state.block = Number(event.target.value); load(); });
for (const id of ["overlay-bbi", "overlay-boll"]) byId(id).addEventListener("change", redrawCharts);
byId("overlay-strategies").addEventListener("change", () => {
  renderStrategyLegend(state.data, state.shown);
  drawPrice(state.shown);
});
byId("window").addEventListener("change", renderChart);
byId("finance-more").addEventListener("click", () => {
  state.history = !state.history;
  if (state.data) renderFinance(state.data);
});
for (const id of ["price-chart", "vol-chart", "macd-chart", "kdj-chart"]) {
  const canvas = byId(id);
  const point = (event) => {
    if (!state.shown.length) return;
    const bounds = canvas.getBoundingClientRect();
    const index = Math.floor((event.clientX-bounds.left-13)/(bounds.width-73)*state.shown.length);
    const next = Math.max(0, Math.min(state.shown.length-1, index));
    if (next !== state.hover) {
      state.hover = next;
      renderTape();
      redrawCharts();
    }
  };
  canvas.addEventListener("pointermove", point);
  canvas.addEventListener("pointerdown", point);
  canvas.addEventListener("pointerleave", () => {
    state.hover = null;
    renderTape();
    redrawCharts();
  });
}
let resizeId;
const observer = new ResizeObserver(() => {
  cancelAnimationFrame(resizeId);
  resizeId = requestAnimationFrame(() => {
    redrawCharts();
    drawFinance(state.data?.finance);
    drawTradeDirection();
  });
});
observer.observe(document.querySelector(".workspace"));
observer.observe(document.querySelector(".finance"));
observer.observe(byId("direction-funds"));
setInterval(() => {
  if (!byId("auto").checked || document.hidden) return;
  const trading = view === "research" ? ivpReport?.marketOpen : state.data?.marketOpen;
  const nativeLive = ["live", "quote-only"].includes(state.data?.liveFeed?.state);
  const delay = trading ? (nativeLive ? 9500 : 24000) : 65000;
  if (Date.now()-lastRequest > delay) refresh({quiet: true});
}, 5000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && byId("auto").checked && Date.now()-lastRequest > 24000) refresh({quiet: true});
});
let initial = entry.get("code");
if (inTerminal && initial && /^\d{6}$/.test(initial)) {
  const market = ({0: "SZ", 1: "SH", 2: "BJ"})[entry.get("setcode")];
  if (typeof market === "string") initial += "." + market;
}
if (initial && /^(?:[A-Z]{2})?\d{6}(?:\.?[A-Z]{2})?$/i.test(initial)) {
  state.code = initial;
  byId("symbol").value = initial;
}
if (inTerminal) {
  document.documentElement.classList.add("terminal-mode");
  try {
    const saved = sessionStorage.getItem("tdx-period");
    if (Object.keys(periods).includes(saved)) state.period = saved;
  } catch {}
}
const requestedPeriod = entry.get("period");
if (Object.keys(periods).includes(requestedPeriod)) state.period = requestedPeriod;
let requestedSource = entry.get("source");
if (!requestedSource) {
  try { requestedSource = sessionStorage.getItem(sourceKey); } catch {}
}
if (requestedSource === "mixed") state.source = requestedSource;
byId("source-mode").value = state.source;
byId("periods").querySelectorAll("button").forEach((button) =>
  button.setAttribute("aria-pressed", String(button.dataset.period === state.period)));
showView();
