"""Historical T+1 scenarios from daily OHLCV, evaluated in trading-date order."""
from datetime import date, time
from statistics import fmean

from analytics import avg_at, bbi_at

MIN_SAMPLE = 30
CHECK_WINDOW = 60
OPEN_GAP = 0.01
VOLUME_RATIO = 1.2
# Leave time for the fixed-price post-close session and the feed to settle.
CLOSE_READY = time(15, 35)
STOCK_PREFIXES = {"SH": ("60", "688"), "SZ": ("00", "30"), "BJ": ("43", "83", "87", "88", "92")}


def is_stock(code):
    digits, exchange = code.split(".")
    return digits.startswith(STOCK_PREFIXES.get(exchange, ()))


def adjacent(first, second):
    """Only pair dates known to have no intervening market weekday."""
    gap = (second - first).days
    return first.weekday() < 5 and second.weekday() < 5 and (
        gap == 1 or (gap == 3 and first.weekday() == 4)
    )


def confirmed(row, checked):
    observed = checked.date().isoformat()
    return row["t"] < observed or (row["t"] == observed and checked.time() >= CLOSE_READY)


def setup(rows, dates, closes, volumes, index, phase):
    """Opening features end at the prior close, with only today's open added."""
    trend_index = index - (phase == "open")
    bbi = bbi_at(closes, trend_index)
    if bbi is None:
        return None
    if phase == "open":
        if not adjacent(dates[index-1], dates[index]) or volumes[index-1] <= 0:
            return None
        ratio = rows[index]["o"] / closes[index-1] - 1
        regime = "flatGap"
        if abs(ratio) > OPEN_GAP + 1e-12:
            regime = "upGap" if ratio > 0 else "downGap"
    else:
        base = avg_at(volumes, index-1, 5)
        if not base or volumes[index] <= 0:
            return None
        regime = "activeVolume" if volumes[index] / base >= VOLUME_RATIO else "normalVolume"
    return closes[trend_index] >= bbi, regime


def examples(rows, dates, setups, checked):
    records = []
    for index, (row, outcome) in enumerate(zip(rows, rows[1:])):
        current = setups[index]
        if (current is None or row["v"] <= 0 or outcome["v"] <= 0 or
                not confirmed(outcome, checked) or not adjacent(dates[index], dates[index+1])):
            continue
        trend, regime = current
        # Rebase next-session moves to the completed entry-day close. At a live
        # opening this close is unknown, so the UI supplies an explicit scenario price.
        close = row["c"]
        records.append((index, trend, regime, outcome["o"]/close, outcome["c"]/close, outcome["l"]/close))
    return records


def cohort(records, trend, regime):
    similar = [row for row in records if row[1] == trend]
    matched = [row for row in similar if row[2] == regime]
    if len(matched) >= MIN_SAMPLE:
        return matched, "matched"
    if len(similar) >= MIN_SAMPLE:
        return similar, "trend"
    return records, "all"


def walk_forward(records, phase):
    check = []
    for offset, (index, trend, regime, _, close, _) in enumerate(records):
        # At the opening, today's close (the previous example's outcome) is still unknown.
        history = records[:offset]
        if phase == "open" and history and history[-1][0] == index-1:
            history = history[:-1]
        if len(history) < MIN_SAMPLE:
            continue
        selected, _ = cohort(history, trend, regime)
        baseline = fmean(row[4] > 1 for row in history)
        conditional = fmean(row[4] > 1 for row in selected)
        observed = close > 1
        check.append(((conditional-observed)**2, (baseline-observed)**2))
    check = check[-CHECK_WINDOW:]
    if not check:
        return {"count": 0}
    return {"count": len(check), "error": fmean(pair[0] for pair in check),
            "baseline": fmean(pair[1] for pair in check)}


def scenarios(code, rows, checked, quote, first_five=None):
    if not is_stock(code):
        return {"eligible": False, "reason": "T+1 推演适用于沪、深、北交易所普通 A 股。"}
    result = {"eligible": True, "minSample": MIN_SAMPLE}
    if not quote:
        return {**result, "reason": "暂无报价，无法确定推演参考日。"}
    reference_date = quote["t"][:10]
    rows = [row for row in rows if row["t"] <= reference_date]
    if not rows:
        return {**result, "reason": "缺少用于推演的前复权日线。"}
    last = rows[-1]
    if last["t"] != reference_date:
        if not first_five:
            return {**result, "reason": "等待与报价日期一致的日线或开盘分钟线。"}
        # Only the opening price is read from this placeholder for today's setup.
        rows.append({"t": reference_date, "o": first_five["o"], "c": quote["c"], "v": 0})
        phase = "open"
    else:
        phase = "close" if confirmed(last, checked) else "open"

    dates = [date.fromisoformat(row["t"]) for row in rows]
    closes = [row["c"] for row in rows]
    volumes = [row["v"] for row in rows]
    setups = [setup(rows, dates, closes, volumes, i, phase) for i in range(len(rows))]
    result.update({"date": reference_date, "phase": phase})
    current = setups[-1]
    if current is None:
        return {**result, "reason": "需要至少 24 根已完成日线计算 BBI，盘中还需要相邻有成交日的前收数据。"}

    trend, regime = current
    reference_price = rows[-1]["o" if phase == "open" else "c"]
    records = examples(rows, dates, setups, checked)
    selected, basis = cohort(records, trend, regime)
    result.update({"referencePrice": reference_price, "trend": trend, "regime": regime, "basis": basis,
                   "sampleCount": len(selected), "totalCount": len(records)})
    if len(selected) < MIN_SAMPLE:
        return {**result, "reason": f"可用历史样本 {len(selected)} 组，达到 {MIN_SAMPLE} 组后显示推演。"}
    return {**result, "samples": [row[3:] for row in selected],
            "begin": rows[selected[0][0]]["t"], "through": rows[selected[-1][0]+1]["t"],
            "check": walk_forward(records, phase)}
