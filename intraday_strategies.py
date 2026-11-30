"""Rules for trend continuation and intraday oversold rebounds."""
from statistics import fmean, median

import analytics
import buy_signal

FIRST_SLOT = 30
RELATIVE_MIN = 0.5
VOLUME_MIN = 1.2
DRAWDOWN_MAX = -3.0
RECOVERY_MIN = 1.5
TOLERANCE = 1e-9

MARKET_REFERENCES = {"SH": ("999999.SH", "上证指数"), "SZ": ("399001.SZ", "深证成指")}
NAMES = {"trend": "趋势延续", "reversal": "超跌反弹"}


def reference(code):
    return MARKET_REFERENCES.get(code.split(".")[1])


def flag(label, rule, value, unit="", *, op=">", threshold=0):
    # All comparisons use unrounded values. A small tolerance protects exact decimal boundaries.
    if value is None:
        passed = None
    elif op == ">=":
        passed = value >= threshold - TOLERANCE
    elif op == "<=":
        passed = value <= threshold + TOLERANCE
    else:
        passed = value > threshold + TOLERANCE
    return {"label": label, "rule": rule, "value": value, "unit": unit, "passed": passed}


def result(key, gates=(), *, status=None, note=""):
    if status is None:
        status = ("pending" if any(gate["passed"] is None for gate in gates) else
                  "matched" if all(gate["passed"] for gate in gates) else "unmatched")
    return {"name": NAMES[key], "status": status, "note": note, "checks": list(gates)}


def vwap(prefix):
    amount = analytics.total_amount(prefix)
    volume = sum(row["v"] for row in prefix)
    if amount is None or volume <= 0:
        return None
    value = amount / volume
    return value if 0.98 * min(row["l"] for row in prefix) <= value <= 1.02 * max(row["h"] for row in prefix) else None


def relative_return(stock_return, peers, market_feed, market_name, sector, date, prior, slot, now):
    peer_moves = [value for feed in peers if
                  (value := buy_signal.session_move(buy_signal.indexed(buy_signal.closed_rows(feed, now)),
                                                    date, prior, slot)) is not None]
    if len(peer_moves) >= 2:
        base = median(peer_moves)
        label = f"{sector}研究池同类股中位数（{len(peer_moves)} 只）"
    else:
        label = market_name or "无宽基"
        benchmark = buy_signal.indexed(buy_signal.closed_rows(market_feed, now))
        base = buy_signal.session_move(benchmark, date, prior, slot)
    return stock_return - base if stock_return is not None and base is not None else None, label


def report(eligible, feed, market_feed, market_name, sector, peers, days, now, market_open):
    context = {"date": None, "through": None, "expectedThrough": None, "live": False}

    def waiting(note, status="pending"):
        return {**context, **{key: result(key, status=status, note=note) for key in NAMES}}

    if not eligible:
        return waiting("适用于普通 A 股", "ineligible")
    rows = buy_signal.closed_rows(feed, now)
    stock = buy_signal.indexed(rows)
    calendar = sorted(set(days).union(stock))
    date, slot = buy_signal.signal_window(now, market_open, calendar)
    expected = buy_signal.slot_label(slot)
    context.update(date=date, expectedThrough=expected)
    if slot < FIRST_SLOT:
        return waiting("等开盘满 30 分钟后的已收 5 分钟线")
    session = stock.get(date, {})
    slots = buy_signal.SLOTS[:slot // 5]
    if not all(point in session for point in slots) or not session[slot]["v"]:
        context["minuteIncomplete"] = True
        latest = rows[-1]["t"] if rows else None
        note = "等待截至该时点的完整 5 分钟成交数据"
        return waiting(note + (" · 最后已收 " + latest if latest else " · 暂无已收 5 分钟线"))
    context.update(through=expected, live=market_open)
    prefix = [session[point] for point in slots]
    current = prefix[-1]["c"]
    earlier = [day for day in calendar if day < date]
    prior = earlier[-1] if earlier else None
    prior_close = stock.get(prior, {}).get(buy_signal.CLOSE_SLOT, {}).get("c")
    average = vwap(prefix)
    above_vwap = buy_signal.move(average, current)
    current_return = buy_signal.move(prior_close, current)
    relative, reference_name = relative_return(current_return, peers, market_feed, market_name, sector,
                                               date, prior, slot, now)
    sample = [volume for day in earlier[-5:]
              if (volume := buy_signal.session_volume(stock.get(day, {}), slot)) is not None and volume > 0]
    current_volume = sum(row["v"] for row in prefix)
    volume_ratio = current_volume / fmean(sample) if len(sample) >= 3 else None
    low = min(row["l"] for row in prefix)
    recent = prefix[-6:]
    before = prefix[-7:-1]
    context["prices"] = {"last": current, "vwap": average, "high": max(row["h"] for row in recent),
                         "low": min(row["l"] for row in recent), "priorHigh": max(row["h"] for row in before),
                         "priorLow": min(row["l"] for row in before), "previousHigh": before[-1]["h"], "dayLow": low}

    trend = (
        flag("股价对昨收", "高于昨收", current_return, "%"),
        flag("股价对 VWAP", "站上日内均价", above_vwap, "%"),
        flag("相对强度", "跑赢基准至少 0.5 个百分点", relative, " 个百分点", op=">=", threshold=RELATIVE_MIN),
        flag("同段量比", "最近 5 日至少有 3 日可比，量比 ≥ 1.2", volume_ratio, "×", op=">=", threshold=VOLUME_MIN),
    )
    reversal = (
        flag("日内低点对昨收", "盘中曾跌至少 3%", buy_signal.move(prior_close, low), "%", op="<=", threshold=DRAWDOWN_MAX),
        flag("从日内低点回升", "回升至少 1.5%", buy_signal.move(low, current), "%", op=">=", threshold=RECOVERY_MIN),
        flag("股价对 VWAP", "收复日内均价", above_vwap, "%"),
        flag("最近两根 5 分钟线", "最新收盘价高于上一根", buy_signal.move(prefix[-2]["c"], current), "%"),
    )
    return {**context, "trend": result("trend", trend, note="相对基准 " + reference_name),
            "reversal": result("reversal", reversal)}
