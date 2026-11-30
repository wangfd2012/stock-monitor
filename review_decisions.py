"""Local execution boundaries attached to both AI reports."""
from datetime import datetime, time

STATUS = {"matched": "已满足", "unmatched": "未满足", "pending": "待确认", "ineligible": "暂不适用"}


def fundamental(valuation, quote):
    fair = valuation.get("fair")
    entry = valuation.get("entry")
    value = valuation.get("value")
    levels = []
    if all(isinstance(price, (int, float)) and price > 0 for price in (fair, entry, value)):
        levels = [{"label": label, "price": price} for label, price in
                  (("合理价值", fair), ("85% 评估线", entry), ("70% 复核线", value))]
    fallback = {"levels": levels, "strategies": [],
                "invalidation": "盈利预期、现金流、订单兑现或实际权益发生实质变化时，先复核假设和合理价。"}
    if not levels:
        reason = "待复核估值" if valuation.get("valuation") == "待复核" else "待补可核验估值"
        return {**fallback, "action": reason,
                "trigger": "先核实正常化归母利润、股本、估值倍数和权益归属，再确定价格边界。"}
    if not quote or not quote.get("c") or quote.get("lag"):
        return {**fallback, "action": "等待有效报价",
                "trigger": "核对可用报价后再和合理价、85% 评估线、70% 复核线比较。"}

    price = quote["c"]
    levels.insert(0, {"label": "比较用报价", "price": price})
    if price <= value:
        action = "重点复核价值机会"
        trigger = "报价已到 70% 复核线。核对盈利、现金流及权益假设，尤其要排查价格下跌是否由基本面变化引起。"
    elif price <= entry:
        action = "考虑首次建仓的条件"
        trigger = "报价已到 85% 评估线。先验证利润与回款，再决定是否进入仓位评估。"
    elif price <= fair:
        action = "重新研究"
        trigger = "报价已到合理价值。检查盈利预测及风险，继续观察 85% 和 70% 两档。"
    else:
        action = "等待合理价"
        trigger = "报价高于合理价。回到合理价即启动复核。"
    return {**fallback, "action": action, "trigger": trigger}


def technical(data, user_rule):
    signals = data["buySignal"]
    report = data.get("intradayStrategies") or {}
    quote = data.get("quote") or {}
    quote_date = (quote.get("t") or "")[:10]
    corroborated = bool(quote_date and not quote.get("lag"))
    if data["marketOpen"] and (quote.get("mode") == "cache" or quote_date != data["now"][:10]):
        corroborated = False
    custom = "ineligible" if signals.get("eligible") is False else {
        "条件满足": "matched", "条件未满足": "unmatched",
    }.get(user_rule, "pending")
    strategies = [{"name": "自定义策略", "status": STATUS[custom] if corroborated or custom == "ineligible" else STATUS["pending"]}]
    current_report = corroborated and report.get("date") == quote_date
    live_report = data["marketOpen"] and current_report and report.get("live")
    matches = ["自定义策略"] if data["marketOpen"] and corroborated and signals.get("live") and custom == "matched" else []
    for key, name in (("trend", "趋势延续"), ("reversal", "超跌反弹")):
        status = report.get(key, {}).get("status", "pending")
        if not current_report and status != "ineligible":
            status = "pending"
        if live_report and status == "matched":
            matches.append(name)
        strategies.append({"name": name, "status": STATUS[status]})

    refs = report.get("prices", {}) if current_report else {}
    levels = [{"label": label, "price": refs[key]} for key, label in
              (("last", "最近 5 分钟收盘"), ("vwap", "VWAP 确认线"),
               ("high", "近六根高点 · 突破观察"), ("low", "近六根低点 · 失效观察"))
              if refs.get(key) is not None]
    if custom == "ineligible":
        action, trigger = "规则暂不适用", "当前三套策略用于普通 A 股。"
    elif not corroborated:
        action, trigger = "等待有效行情", "等有效报价和对应时点的已收 5 分钟线后重新判断。"
    elif report.get("minuteIncomplete") and signals.get("missingFeeds"):
        action = "等待最新分时"
        missing = "、".join(item["name"] + ("截至 " + item["latest"] if item["latest"] else "暂无行情")
                          for item in signals["missingFeeds"])
        trigger = "策略核对日 " + (signals.get("date") or quote_date) + "。缺少同一时点的分时数据：" + missing + "。"
    elif not data["marketOpen"]:
        current = datetime.fromisoformat(data["now"])
        if quote_date == current.date().isoformat() and time(11, 30) <= current.time() < time(13):
            action, trigger = "午间复核，午后重验", "午后用新收线的量价和最新策略状态复核。"
        else:
            action, trigger = "复盘，下一交易日重验", "下一交易日用新收线的量价和最新策略状态复核。"
    elif matches:
        action = "进入交易评估"
        trigger = "已满足 " + "、".join(matches) + "。用下一根已收 5 分钟线复核触发条件，并核对挂单可成交性。"
    elif all(item["status"] == STATUS["pending"] for item in strategies):
        action, trigger = "等待信号证据", "等待可用的已收线、相对强度和量比数据，再复核策略。"
    else:
        action, trigger = "继续观察", "等任一策略完整通过。接近突破参考价时，继续核对 VWAP、量比和相对强度。"

    invalidation = ("量化策略收盘跌回 VWAP 或不再满足原触发条件时，撤回复核结论。近六根低点用于观察结构是否失守。"
                    if levels else "原触发条件失效、数据过期或关键数据缺失时，重新评估。")
    return {"action": action, "trigger": trigger, "invalidation": invalidation, "levels": levels,
            "strategies": strategies, "confirmed": bool(matches), "asOf": report.get("through") if current_report else None}
