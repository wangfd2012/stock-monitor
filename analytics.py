"""Indicator, profile and observation calculations shared by the dashboard."""
import math
from calendar import monthrange
from datetime import datetime, time, timedelta
from statistics import fmean, stdev

CALENDAR_PERIODS = ("day", "week", "month")
PERIODS = {"day": "日线", "week": "周线", "month": "月线", "1m": "1 分钟", "5m": "5 分钟", "15m": "15 分钟",
           "30m": "30 分钟", "60m": "60 分钟"}


def avg_at(values, end, count):
    return fmean(values[end-count+1:end+1]) if end >= count-1 else None


def bbi_at(closes, end):
    return fmean(avg_at(closes, end, n) for n in (3, 6, 12, 24)) if end >= 23 else None


def minute_of(row):
    stamp = row["t"]
    return int(stamp[11:13]) * 60 + int(stamp[14:16])


def trading_minute(row):
    """Position of the ending minute, 1..240; auction and lunch do not form bars."""
    minute = minute_of(row)
    if 570 < minute <= 690:
        return minute - 570
    if 780 < minute <= 900:
        return minute - 780 + 120
    return None


def bar_end(label, period):
    value = datetime.fromisoformat(label)
    if period not in CALENDAR_PERIODS:
        return value
    day = value.date()
    if period == "week":
        day += timedelta(days=4 - day.weekday())
    elif period == "month":
        day = day.replace(day=monthrange(day.year, day.month)[1])
        day -= timedelta(days=max(0, day.weekday() - 4))
    # On a shortened week/month, wait for the scheduled boundary before using the full bar.
    return datetime.combine(day, time(15))


def incomplete(row, stamp, period):
    return bar_end(row["t"], period) > stamp.replace(tzinfo=None)


def combine_minutes(rows, period, stamp):
    groups = {}
    for row in rows:
        minute = trading_minute(row)
        if minute is None:
            continue
        slot = (minute-1) // period
        groups.setdefault((row["t"][:10], slot), []).append(row)
    result = []
    for (day, slot), group in groups.items():
        end = (slot+1)*period
        close_minute = 570 + end if end <= 120 else 780 + end - 120
        when = f"{day} {close_minute//60:02d}:{close_minute%60:02d}"
        assembling = (day, slot) == next(reversed(groups)) and incomplete({"t": when}, stamp, "5m")
        if len(group) != period // 5 and not assembling:
            continue
        amount = [row["a"] for row in group]
        result.append({
            "t": when, "o": group[0]["o"], "h": max(row["h"] for row in group),
            "l": min(row["l"] for row in group), "c": group[-1]["c"], "v": sum(row["v"] for row in group),
            "a": sum(amount) if all(x is not None for x in amount) else None,
            "turn": None, "pct": None,
        })
    return result


def indicators(rows, stamp, period):
    closes = [row["c"] for row in rows]
    volumes = [row["v"] for row in rows]
    k = d = 50.0
    e12 = e26 = closes[0] if closes else 0.0
    dea = 0.0
    average_gain = average_loss = 0.0
    output = []
    for i, row in enumerate(rows):
        close = closes[i]
        rsi = None
        if i:
            change = close - closes[i-1]
            gain, loss = max(change, 0), max(-change, 0)
            if i <= 14:
                average_gain += gain/14
                average_loss += loss/14
            else:
                average_gain = (13*average_gain + gain)/14
                average_loss = (13*average_loss + loss)/14
            if i >= 14:
                movement = average_gain + average_loss
                rsi = 100*average_gain/movement if movement else 50.0
        e12 += (close-e12)*2/13
        e26 += (close-e26)*2/27
        dif = e12-e26
        dea += (dif-dea)*2/10
        k_out = d_out = j_out = None
        if i >= 8:
            sample = rows[i-8:i+1]
            low, high = min(x["l"] for x in sample), max(x["h"] for x in sample)
            rsv = (close-low)/(high-low)*100 if high > low else 50.0
            k += (rsv-k)/3
            d += (k-d)/3
            k_out, d_out, j_out = k, d, 3*k-2*d
        bbi = bbi_at(closes, i)
        mb = avg_at(closes, i, 20)
        band = 2*stdev(closes[i-19:i+1]) if mb is not None else None
        v_base = avg_at(volumes, i-1, 5)
        active = incomplete(row, stamp, period)
        output.append({
            **row, "partial": active, "bbi": bbi, "mb": mb, "rsi": rsi,
            "up": mb+band if mb is not None else None,
            "dn": mb-band if mb is not None else None,
            "k": k_out, "d": d_out, "j": j_out,
            "dif": dif if i >= 25 else None,
            "dea": dea if i >= 25 else None,
            "macd": 2*(dif-dea) if i >= 25 else None,
            "ma5": avg_at(volumes, i, 5), "ma10": avg_at(volumes, i, 10),
            "vr": row["v"]/v_base if v_base and not active else None,
            "lastPct": row["pct"] if row["pct"] is not None else (
                (close/closes[i-1]-1)*100 if i and (period in CALENDAR_PERIODS or row["t"][:10] == rows[i-1]["t"][:10]) else None
            ),
        })
    return output


def daily_sessions(rows):
    groups = {}
    for row in rows:
        if trading_minute(row) is not None:
            groups.setdefault(row["t"][:10], []).append(row)
    return groups


def comparison(current, previous):
    if current is None or previous is None:
        return None
    delta = current - previous
    return {"current": current, "previous": previous, "delta": delta,
            "pct": delta/previous*100 if previous > 0 and current >= 0 else None}


def total_amount(rows):
    amounts = [row["a"] for row in rows]
    return sum(amounts) if amounts and all(value is not None for value in amounts) else None


def aligned_flow(groups, stamp):
    if not groups:
        return None
    current_date = next(reversed(groups))
    current = groups[current_date]
    complete = [r for r in current if not incomplete(r, stamp, "5m")]
    slots = {trading_minute(row) for row in complete}
    current_volume = sum(row["v"] for row in complete)
    expected_slots = set(range(5, (max(slots) if slots else 0)+1, 5))
    baseline = []
    earlier = list(groups.items())[:-1]
    previous_date = earlier[-1][0] if earlier else None
    previous_match = None
    if slots and slots == expected_slots:
        for day, rows in earlier[-5:]:
            matched = {trading_minute(row): row for row in rows if trading_minute(row) in slots}
            if set(matched) == slots:
                baseline.append(sum(row["v"] for row in matched.values()))
                if day == previous_date:
                    previous_match = list(matched.values())
    volumes, amount = sum(r["v"] for r in current), total_amount(current)
    # The daily VWAP is only labeled when coverage starts with the first trading interval.
    full_prefix = sorted(trading_minute(r) for r in current) == list(range(5, trading_minute(current[-1])+1, 5))
    vwap = amount/volumes if full_prefix and volumes > 0 and amount is not None else None
    if vwap is not None and not 0.98*min(r["l"] for r in current) <= vwap <= 1.02*max(r["h"] for r in current):
        vwap = None
    return {
        "date": current_date, "ratio": current_volume/fmean(baseline) if len(baseline) >= 3 and fmean(baseline) else None,
        "referenceDays": len(baseline), "through": complete[-1]["t"][11:] if complete else None,
        "vwap": vwap, "amount": amount if full_prefix else None, "previousDate": previous_date,
        "amountComparison": comparison(total_amount(complete), total_amount(previous_match)) if previous_match else None,
        "volumeComparison": comparison(current_volume, sum(row["v"] for row in previous_match)) if previous_match else None,
    }


def session_comparison(date, flow, daily_feeds):
    "Compare two complete days, or identical completed minutes within the two days."
    aligned = flow if flow and flow["date"] == date else {}
    previous = aligned.get("previousDate")
    for rows, _ in daily_feeds:
        candidate = next((row["t"] for row in reversed(rows) if row["t"] < date), None)
        if candidate and (not previous or candidate > previous):
            previous = candidate
    if not previous:
        return None
    result = {"date": date, "previousDate": previous}
    for rows, stamp in daily_feeds:
        by_date = {row["t"]: row for row in rows if row["t"] in (date, previous)}
        if len(by_date) != 2 or incomplete(by_date[date], stamp, "day"):
            continue
        amount = comparison(by_date[date]["a"], by_date[previous]["a"])
        if amount is not None:
            return {**result, "through": None, "amount": amount,
                    "volume": comparison(by_date[date]["v"], by_date[previous]["v"])}
    if aligned.get("previousDate") == previous and aligned.get("volumeComparison") is not None:
        through = aligned["through"] if aligned["through"] != "15:00" else None
        return {**result, "through": through, "amount": aligned["amountComparison"],
                "volume": aligned["volumeComparison"]}
    return {**result, "through": None, "amount": None, "volume": None}


def tpo(rows, block, decimal, stamp, *, expected_bars=48):
    # A price row gets at most one mark per 15/30/60-minute block.
    # Within each block the 5-minute high-low intervals mark the rows touched.
    traded = [row for row in rows if row["v"] > 0]
    if not traded:
        return None
    scale = 10**decimal
    bottom = round(min(row["l"] for row in traded)*scale)
    top = round(max(row["h"] for row in traded)*scale)
    step = max(1, math.ceil((top-bottom+1)/38))
    marks = [set() for _ in range((top-bottom)//step+1)]
    for row in traded:
        slot = (trading_minute(row)-1)//block
        lo = (round(row["l"]*scale)-bottom)//step
        hi = (round(row["h"]*scale)-bottom)//step
        for index in range(lo, hi+1):
            marks[index].add(slot)
    num = [len(x) for x in marks]
    center = (len(num)-1)/2
    poc = max(range(len(num)), key=lambda i: (num[i], -abs(i-center), i))
    left = right = poc
    weight = num[poc]
    target = sum(num)*0.70
    while weight < target and (left or right < len(num)-1):
        lower = (num[left-1], -abs(left-1-poc)) if left else (-1, 0)
        upper = (num[right+1], -abs(right+1-poc)) if right < len(num)-1 else (-1, 0)
        if upper >= lower:
            right += 1
            weight += num[right]
        else:
            left -= 1
            weight += num[left]

    def limits(i):
        return bottom+i*step, min(top, bottom+(i+1)*step-1)

    items = []
    for index, content in enumerate(marks):
        lo, hi = limits(index)
        items.append({"p": lo/scale, "hi": hi/scale, "letters": "".join(chr(65+j) for j in sorted(content)),
                      "count": num[index], "va": left <= index <= right, "poc": index == poc})
    date = rows[-1]["t"][:10]
    total_slots = len({trading_minute(row) for row in rows if not incomplete(row, stamp, "5m")})
    return {
        "date": date, "lastTime": rows[-1]["t"][11:], "last": rows[-1]["c"], "step": step/scale,
        "poc": (sum(limits(poc))//2)/scale, "pocRange": [value/scale for value in limits(poc)],
        "val": limits(left)[0]/scale, "vah": limits(right)[1]/scale, "rows": items,
        "markCount": sum(num), "slots": len(set().union(*marks)), "pocMarks": num[poc],
        "complete": total_slots == expected_bars, "completeBars": total_slots,
    }


def poc_hold(rows, block, decimal, stamp, expected_through):
    """Check two settled bars against a POC computed before both of them."""
    waiting = {"status": "waiting", "label": "等待分时确认"}
    if not rows:
        return {**waiting, "reason": "该交易日暂无已收 5 分钟线。"}

    last = rows[-1]
    through = last["t"][11:16]
    waiting["asOf"] = last["t"]
    if expected_through and through < expected_through:
        return {**waiting, "reason": f"5 分钟线截至 {through}，待补齐至 {expected_through}。"}
    slots = [trading_minute(row) for row in rows]
    if slots != list(range(5, slots[-1] + 1, 5)):
        return {**waiting, "reason": "当日 5 分钟线有缺档，补齐后再确认。"}
    if len(rows) < max(30, block) // 5 + 2:
        return {**waiting, "reason": f"先积累 {max(30, block)} 分钟参考数据，再等两根 5 分钟线收盘。"}
    previous = rows[-2]
    if slots[-2] <= 120 < slots[-1] or min(previous["v"], last["v"]) <= 0:
        return {**waiting, "reason": "等同一半天连续两根有成交的 5 分钟线收盘。"}

    reference = tpo(rows[:-2], block, decimal, stamp)
    if not reference:
        return {**waiting, "reason": "缺少可计算参考 POC 的成交数据。"}
    edge = reference["pocRange"][1]
    scale = 10**decimal
    edge_ticks = round(edge * scale)
    above = [round(row["c"] * scale) > edge_ticks for row in (previous, last)]
    low_ticks = round(last["l"] * scale)
    low_holds = low_ticks >= edge_ticks
    # A retest has to get within 0.5% of the edge. Compare in ticks to avoid float rounding.
    tested_edge = low_ticks * 1000 <= edge_ticks * 1005
    if not above[-1]:
        status, label, reason = "below", "未站上 POC 上沿", "最新收盘仍在参考 POC 上沿或下方。"
    elif not above[0]:
        status, label, reason = "testing", "已站上，待确认", "目前只有最后一根收盘高于参考 POC 上沿。"
    elif not low_holds:
        status, label, reason = "testing", "已站上，待确认", "两根收盘在上沿之上，但最后一根低点跌破上沿。"
    elif not tested_edge:
        status, label, reason = "testing", "已在上方，待回踩", "两根收盘均在参考 POC 上方，最新低点距上沿超过 0.5%。等待回踩确认。"
    else:
        status, label, reason = "confirmed", "已站稳 POC 上沿", "两根收盘均在参考 POC 上方，最后一根回踩到上沿 0.5% 内并守住。"
    return {"status": status, "label": label, "reason": reason, "asOf": last["t"],
            "referenceThrough": reference["lastTime"], "referenceRange": reference["pocRange"],
            "closes": [previous["c"], last["c"]], "low": last["l"]}


def tpo_details(rows, block, decimal, stamp, expected_through):
    """Summarize the two half-sessions and the developing full day from settled bars."""
    if not rows:
        return None
    profile = tpo(rows, block, decimal, stamp)
    if not profile:
        return None

    morning = [row for row in rows if trading_minute(row) <= 120]
    afternoon = [row for row in rows if trading_minute(row) > 120]
    breakdown = []
    fields = ("poc", "pocRange", "pocMarks", "slots", "complete", "completeBars", "lastTime")
    for key, label, part in (("am", "上午", morning), ("pm", "下午", afternoon), ("full", "全天", rows)):
        expected_bars = 48 if key == "full" else 24
        item = profile if key == "full" else tpo(part, block, decimal, stamp, expected_bars=expected_bars)
        breakdown.append({"key": key, "label": label, "expectedBars": expected_bars,
                          **({field: item[field] for field in fields} if item else {})})
    return {**profile, "sessionPoc": breakdown, "blockMinutes": block,
            "pocHold": poc_hold(rows, block, decimal, stamp, expected_through)}


def add_cost(weights, lo, hi, center, size, origin, mass):
    """Distribute replacement turnover across a triangular daily price range."""
    if mass == 0:
        return
    first = min(len(weights)-1, max(0, int((lo-origin)/size)))
    last = min(len(weights)-1, max(first, int((hi-origin)/size)))
    if first == last or hi <= lo:
        weights[first] += mass
        return
    center = min(hi, max(lo, center))

    def cdf(x):
        if x <= lo:
            return 0.0
        if x >= hi:
            return 1.0
        if x < center:
            return (x-lo)**2 / ((hi-lo)*(center-lo))
        return 1-(hi-x)**2 / ((hi-lo)*(hi-center))

    for i in range(first, last+1):
        a = origin+i*size
        weights[i] += mass*(cdf(a+size)-cdf(a))


def cost_profile(rows, last_price):
    positives = [r for r in rows if r["turn"] is not None and r["v"] > 0]
    if len(positives) < 8 or not any(r["turn"] > 0 for r in positives):
        return None
    lo = min(r["l"] for r in positives)
    hi = max(r["h"] for r in positives)
    size = max(0.001, (hi-lo)/42)
    weights = [0.0]*43
    first = positives[0]
    add_cost(weights, first["l"], first["h"], first["c"], size, lo, 1.0)
    seed = 1.0
    for row in positives[1:]:
        turnover = min(1.0, row["turn"]/100)
        if turnover <= 0:
            continue
        weights = [value*(1-turnover) for value in weights]
        seed *= 1-turnover
        center = (row["o"]+row["h"]+row["l"]+row["c"])/4
        add_cost(weights, row["l"], row["h"], center, size, lo, turnover)
    total = sum(weights)
    if total <= 0:
        return None
    weights = [w/total for w in weights]

    def quantile(q):
        accum = 0.0
        for i, weight in enumerate(weights):
            if weight > 0 and accum+weight >= q:
                return min(hi, lo+size*(i+(q-accum)/weight))
            accum += weight
        return hi

    c05, median, c95 = quantile(.05), quantile(.50), quantile(.95)
    c15, c85 = quantile(.15), quantile(.85)
    price = last_price if last_price is not None else positives[-1]["c"]
    below = sum(w*min(1.0, max(0, (price-lo-size*i)/size)) for i, w in enumerate(weights))
    peak = max(range(len(weights)), key=weights.__getitem__)
    return {
        "date": positives[-1]["t"], "begin": first["t"], "samples": len(positives),
        "missing": sum(r["turn"] is None and r["v"] > 0 for r in rows),
        "seed": seed, "price": price, "peak": min(hi, lo+size*(peak+.5)), "median": median,
        "c05": c05, "c15": c15, "c85": c85, "c95": c95, "below": below*100,
        "concentration90": (c95-c05)/(c95+c05)*100,
        "rows": [{"p": lo+i*size, "hi": max(lo+i*size, min(hi, lo+(i+1)*size)), "share": w*100}
                 for i, w in enumerate(weights) if lo+i*size <= hi+1e-9],
    }


def margin_summary(rows, daily, sessions=None, minute_checked=None):
    if not rows:
        return None
    amounts = {r["t"]: r["a"] for r in daily}
    out = []
    for row in rows:
        amount = amounts.get(row["t"])
        if amount is None and sessions:
            intraday = sessions.get(row["t"], [])
            if len(intraday) == 48 and not incomplete(intraday[-1], minute_checked, "5m") and (
                [trading_minute(item) for item in intraday] == list(range(5, 241, 5))
            ):
                amount = total_amount(intraday)
        out.append({**row, "share": row["buy"]/amount*100 if amount and row["buy"] <= amount else None})
    five = out[-5:]
    last, previous = out[-1], out[-2] if len(out) >= 2 else None
    change = {field: comparison(last[field], previous[field]) if previous else None
              for field in ("buy", "repay", "net", "balance", "share")}
    return {
        "rows": out, "latest": last, "previous": previous, "change": change,
        "balanceDelta": change["balance"]["delta"] if change["balance"] else None,
        "net5": sum(item["net"] for item in five) if len(five) == 5 and all(r["net"] is not None for r in five) else None,
    }


def observation(name, detail, tone="neutral"):
    return {"name": name, "detail": detail, "tone": tone}


def observations(rows, flow, profile, margin, chips, quote, period):
    result = []
    completed = [row for row in rows if not row["partial"]]
    confirmed = completed[-1] if completed else None
    shown = rows[-1] if rows else None
    price = quote["c"] if quote else None
    text_price = lambda v: f"{v:.{quote['decimal'] if quote else 2}f}"

    if shown and confirmed:
        status = "。指标基于上一根已结束 K 线" if shown["partial"] else ""
        ratio = confirmed["vr"]
        change = confirmed["lastPct"]
        volume = (f"成交量为前 5 根均量的 {ratio:.2f} 倍" if ratio is not None else "可比成交量不足")
        direction = (f"涨跌幅 {change:+.2f}%" if change is not None else "跨日分时涨跌幅省略")
        if period == "day" and shown["partial"] and flow and flow["date"] == shown["t"][:10]:
            if flow["ratio"] is not None:
                volume += f"。盘中截至 {flow['through']}，同一时段成交量为近 {flow['referenceDays']} 日均量的 {flow['ratio']:.2f} 倍"
        alignment = "量价观察"
        if change and ratio and ratio >= 1.5:
            alignment = "放量上涨" if change > 0 else "放量下跌"
        result.append(observation(alignment, f"{confirmed['t']} · {direction}，{volume}{status}。",
                                  "up" if alignment == "放量上涨" else "down" if alignment == "放量下跌" else "neutral"))

        if confirmed["bbi"] is not None and confirmed["dif"] is not None:
            above = confirmed["c"] >= confirmed["bbi"]
            positive = confirmed["dif"] >= confirmed["dea"]
            tone = "up" if above and positive else "down" if not above and not positive else "neutral"
            headline = {"up": "趋势与动能同向偏强", "down": "趋势与动能同向偏弱", "neutral": "趋势与动能分歧"}[tone]
            sentence = (f"收盘位于 BBI {text_price(confirmed['bbi'])} {'上方或持平' if above else '下方'}，"
                        f"MACD 柱 {confirmed['macd']:+.3f}")
            if confirmed["k"] is not None:
                sentence += f"，K/D/J 为 {confirmed['k']:.1f}/{confirmed['d']:.1f}/{confirmed['j']:.1f}"
            if confirmed["up"] is not None:
                visit = "上轨外" if confirmed["c"] > confirmed["up"] else "下轨外" if confirmed["c"] < confirmed["dn"] else "轨道内"
                sentence += f"，收盘在 BOLL {visit}"
            if len(completed) > 1:
                prior = completed[-2]
                crosses = []
                for indicator, a, b in (("MACD", "dif", "dea"), ("KDJ", "k", "d")):
                    if all(row[key] is not None for row in (prior, confirmed) for key in (a, b)):
                        before, now = prior[a]-prior[b], confirmed[a]-confirmed[b]
                        if before <= 0 < now or now < 0 <= before:
                            crosses.append(indicator + ("向上交叉" if now > 0 else "向下交叉"))
                if crosses:
                    sentence += "。本根出现 " + "、".join(crosses)
            result.append(observation(headline, sentence + status + "。", tone))

    if profile and price is not None and quote["t"][:10] >= profile["date"]:
        low, high = text_price(profile["val"]), text_price(profile["vah"])
        if price > profile["vah"]:
            state, idea = "在参考价值区上方", "观察后续 K 线能否留在上沿之上，以及回踩时的成交量。"
        elif price < profile["val"]:
            state, idea = "在参考价值区下方", "观察能否收回下沿，以及回收时是否有成交量配合。"
        else:
            state, idea = "在参考价值区内", "观察区间上下沿和 POC 附近的价格反复。"
        result.append(observation(state, f"参考 {profile['date']} 的完整 TPO，价值区 {low}–{high}，"
                                         f"POC {text_price(profile['poc'])}。{idea}"))

    if margin:
        row = margin["latest"]
        net = row["net"]
        if net is not None:
            way = "净买入" if net > 0 else "净偿还" if net < 0 else "买入与偿还相抵"
            net5 = margin["net5"]
            change = margin["change"]["net"]
            versus = f"，较 {margin['previous']['t']} 变动 {change['delta']/10000:+,.0f} 万元" if change else ""
            extra = f"，近 5 个披露日净额 {net5/10000:+,.0f} 万元" if net5 is not None else ""
            result.append(observation(f"融资 · {way}", f"{row['t']} 披露口径，净额 {net/10000:+,.0f} 万元{versus}{extra}。",
                                      "up" if net > 0 else "down" if net < 0 else "neutral"))

    if chips and chips["seed"] < .5:
        chip_position = ("高于" if chips["price"] > chips["c85"] else
                         "低于" if chips["price"] < chips["c15"] else "处于")
        result.append(observation("筹码 · 成本区间", f"{chips['date']} 模型估算的 70% 成本区间为 "
                                  f"{text_price(chips['c15'])}–{text_price(chips['c85'])}，"
                                  f"现价{chip_position}该区间，现价下方估算筹码 {chips['below']:.1f}%。"
                                  "观察成本峰附近的量价变化。"))
    return result
