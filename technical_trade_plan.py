"""Price plan for a confirmed technical setup. All prices are in CNY."""
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

TICK = Decimal("0.01")
ENTRY_BUFFER = Decimal("0.2")
TARGET_R = Decimal("2")
MIN_R = Decimal("1.5")
FEE_RATE = Decimal("0.002")
ORDER = ("趋势延续", "超跌反弹", "自定义策略")
EXIT_NOTE = "持仓可卖时，到目标价评估止盈；跌到失效价评估退出。A 股当日新买仓位从下一交易日起评估卖出。"


def price_at(value, rounding):
    return value.quantize(TICK, rounding=rounding)


def build(data, decision, evidence=None):
    output = {"signal": "继续观察", "state": "wait", "strategy": None, "levels": None}
    matched = {item["name"] for item in decision["strategies"] if item["status"] == "已满足"}
    if not matched:
        if decision["action"].startswith("等待"):
            return {**output, "signal": "等待行情或策略确认", "note": decision["trigger"]}
        return {**output, "note": "等待至少一套策略达标后计算买卖价位。"}
    if data["marketOpen"] and not decision["confirmed"]:
        return {**output, "signal": "等待盘中确认", "note": "等待当日同一时点的有效报价和策略。"}
    strategy = next((item for item in ORDER if item in matched), None)
    if strategy is None:
        return {**output, "note": "暂无适用的策略。"}

    bars = data.get("intradayStrategies") or {}
    refs = bars.get("prices") or {}
    quote = data.get("quote") or {}
    quote_date = (quote.get("t") or "")[:10]
    if not quote_date or bars.get("date") != quote_date or not decision["asOf"] or quote.get("lag"):
        return {**output, "signal": "等待最新分时", "note": "买卖价位需要与报价同日的已收 5 分钟线。"}
    trigger_key = "previousHigh" if strategy == "超跌反弹" else "priorHigh"
    stop_key = "dayLow" if strategy == "超跌反弹" else "priorLow"
    values = (refs.get("vwap"), refs.get(trigger_key), refs.get(stop_key), refs.get("last"), quote.get("c"))
    if any(not isinstance(x, (int, float)) or x <= 0 for x in values):
        return {**output, "signal": "等待完整价格结构", "note": "需要 VWAP、已收分时高低点和有效报价。"}
    vwap, high, low, last, spot = map(lambda x: Decimal(str(x)), values)
    if strategy != "超跌反弹" and high <= low:
        return {**output, "signal": "等待区间打开", "note": "前几根分时高低价重合，待出现可确认的突破与支撑后重算。"}
    entry = price_at(max(vwap, high), ROUND_FLOOR) + TICK
    stop_anchor = low if strategy == "超跌反弹" else max(vwap, low)
    # VWAP/structure loss is strictly below support, even if support is quoted to the tick.
    stop = price_at(stop_anchor, ROUND_CEILING) - TICK
    if not 0 < stop < entry:
        return {**output, "signal": "价格结构未确认", "note": "当前失效价无法与买入区间形成有效的风险边界。"}
    limit = price_at(entry + (entry-stop)*ENTRY_BUFFER, ROUND_FLOOR)
    fees = limit * FEE_RATE
    risk = limit - stop + fees
    target = price_at(limit + fees + TARGET_R*risk, ROUND_CEILING)
    target_basis = "按限价上沿计算 2 倍风险"

    evidence = evidence or {}
    resistances = [("四度空间 VAH", item["vah"]) for item in evidence.get("tpo", ())
                   if item.get("complete") and item.get("vah") is not None]
    resistances.extend(("日线 BOLL 上轨", item["up"]) for item in evidence.get("periods", ())
                       if item.get("period") == "day" and item.get("up") is not None)
    ahead = [(price_at(Decimal(str(value)), ROUND_FLOOR), label) for label, value in resistances
             if Decimal(str(value)) > entry]
    if ahead:
        obstacle, label = min(ahead)
        if obstacle < target:
            target, target_basis = obstacle, "最近上方" + label
    ratio = (target-limit-fees)/risk
    output.update(strategy=strategy, asOf=quote_date + " " + decision["asOf"],
                  levels={"trigger": float(entry), "limit": float(limit), "stop": float(stop), "target": float(target)},
                  riskRatio=float(ratio), targetBasis=target_basis, exit=EXIT_NOTE)
    confirmation = "5 分钟收盘站上 VWAP，并突破" + ("上一根 5 分钟高点" if strategy == "超跌反弹" else "此前最多六根 5 分钟高点") + "。"
    if ratio < MIN_R:
        return {**output, "signal": "观望，卖出空间不足", "note": "按限价上沿和默认费用估算，目标空间低于 1.5 倍风险。"}
    if not data["marketOpen"]:
        return {**output, "signal": "复盘价位，开盘后重验", "state": "review",
                "note": confirmation + " 上述价位用于复盘，下一交易日按新分时重算。"}
    if spot <= stop:
        return {**output, "signal": "已到失效线，重新评估", "note": "当前报价已到失效价。"}
    hold = evidence.get("pocHold")
    if hold and hold["status"] != "confirmed":
        return {**output, "signal": "等待 POC 站稳", "pocGate": False,
                "note": hold["reason"] + " 站稳后再核对策略与买入区间。"}
    if hold and spot <= Decimal(str(hold["referenceRange"][1])):
        return {**output, "signal": "报价回到 POC 上沿或下方", "pocGate": False,
                "note": "等待报价重新站上参考 POC 上沿，并用新收线复核。"}
    if hold:
        output["pocUpper"] = hold["referenceRange"][1]
    if spot > limit:
        return {**output, "signal": "超过限价，等回落复核", "note": confirmation + " 报价已越过入场区间。"}
    if last < entry or spot < entry:
        return {**output, "signal": "等待突破确认", "note": confirmation + " 当前尚未在入场区间确认。"}
    risk = data.get("overseasRisk") or {}
    if risk.get("state") == "high":
        return {**output, "signal": "等待外盘风险复核", "overseasGate": False,
                "note": "美东 " + risk["target"] + " 收盘风险升高。" + risk["note"]}
    return {**output, "signal": "买入观察已触发", "state": "ready",
            "note": confirmation + (" 已站稳参考 POC 上沿。" if hold else "") +
                    " 只在区间内评估限价，下一根收线重新核对。"}
