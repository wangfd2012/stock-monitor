"""Read-only market sources. Prices are yuan, volume shares/units, amount yuan."""
import json
import math
import os
import re
import struct
import threading
import time
import urllib.parse
import urllib.request
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import tradeflow
import ownership
from analytics import CALENDAR_PERIODS, bar_end

CN = timezone(timedelta(hours=8), "Asia/Shanghai")
ROOT = Path(__file__).resolve().parent
TDX_ROOT = Path(os.environ.get("MARKET_DESK_TDX", r"C:\new_tdx"))
CACHE_ROOT = Path(os.environ.get("MARKET_DESK_CACHE", str(ROOT / "data")))
TQ_URL = "http://127.0.0.1:17709/"
EAST_K = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EAST_K_BACKUP = "https://7.push2his.eastmoney.com/api/qt/stock/kline/get"
EAST_M = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EAST_FLOAT = "https://emweb.securities.eastmoney.com/PC_HSF10/CapitalStockStructure/PageAjax"
EAST_TICKS = "https://push2.eastmoney.com/api/qt/stock/details/get"
EAST_QUOTE = "https://push2.eastmoney.com/api/qt/stock/get"
SINA_K = "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20data=/CN_MarketDataService.getKLineData"
TENCENT_K = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
TENCENT_QUOTE = "https://qt.gtimg.cn/q="
EAST = "东方财富 · 公开行情"
EAST_DIRECTION = "东方财富 · 公开分笔"
FINANCE = "东方财富 · 融资融券披露"
FLOAT_SHARES = "东方财富 · A股股本披露"
HOLDER_COUNTS = "东方财富 · 股东户数披露"
FREE_HOLDERS = "东方财富 · 前十大流通股东披露"
SINA = "新浪财经 · 公开行情"
TENCENT = "腾讯自选股 · 公开行情"
TENCENT_DIRECTION = "腾讯自选股 · 内外盘快照"
TDX = "通达信 · TQ"
LOCAL = "通达信 · 本地盘后文件"
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SOURCE_ERRORS = (OSError, ValueError, AttributeError, KeyError, TypeError, IndexError)
SOURCE_MODES = ("tdx", "mixed")
_pool = ThreadPoolExecutor(max_workers=12)
_tq_lock = threading.Lock()
_tq_status = (-60.0, False)
_cache_guard = threading.Lock()
_cache_locks = {}
_watchlist_guard = threading.Lock()


def now_cn():
    return datetime.now(CN)


def number(value):
    if value is None or value == "":
        return None
    try:
        value = float(str(value).replace(",", ""))
    except (ValueError, TypeError):
        return None
    return value if math.isfinite(value) else None


def symbol(value):
    raw = str(value).strip().upper()
    suffix = re.fullmatch(r"(\d{6})(?:\.?(SH|SZ|BJ))?", raw)
    prefix = re.fullmatch(r"(SH|SZ|BJ)(\d{6})", raw)
    if prefix:
        return f"{prefix[2]}.{prefix[1]}"
    if not suffix:
        raise ValueError("请输入六位证券代码，例如 600000、000001.SZ 或 920002.BJ。")
    code, exchange = suffix.groups()
    if not exchange:
        exchange = "BJ" if code.startswith(("4", "8", "92")) else "SH" if code.startswith(("5", "6", "9")) else "SZ"
    return f"{code}.{exchange}"


def is_index(code):
    digits, exchange = code.split(".")
    return (exchange == "SH" and digits.startswith(("000", "999999"))) or (
        exchange == "SZ" and digits.startswith("399")
    )


@lru_cache(maxsize=3)
def read_terminal_names(path, _modified, size):
    # The terminal stores a 50-byte header followed by fixed-width instrument records.
    header = 50
    record = 360 if (size - header) % 360 == 0 else 180
    if size <= header or size > 32 * 1024 * 1024 or (size - header) % record:
        return {}
    data = path.read_bytes()
    if len(data) != size:
        return {}
    names = {}
    for start in range(header, size, record):
        digits = data[start:start + 6]
        if digits.isdigit():
            label = data[start + 31:start + 63].split(b"\x00", 1)[0].decode("gb18030", errors="replace").strip()
            if label.isprintable() and "\ufffd" not in label:
                names[digits.decode("ascii")] = label
    return names


def terminal_name(code):
    digits, exchange = code.split(".")
    path = TDX_ROOT / "T0002" / "hq_cache" / f"{exchange.lower()}s.tnf"
    try:
        stat = path.stat()
        return read_terminal_names(path, stat.st_mtime_ns, stat.st_size).get(digits)
    except OSError:
        return None


def block_symbols(path):
    try:
        lines = path.read_bytes()[:16384].decode("gb18030", errors="ignore").splitlines()
    except OSError:
        return []
    symbols = []
    for line in lines:
        entry = line.strip()
        match = re.fullmatch(r"([012])(\d{6})", entry)
        if match:
            value = f"{match[2]}.{dict(zip('012', ('SZ', 'SH', 'BJ')))[match[1]]}"
        else:
            try:
                value = symbol(entry)
            except ValueError:
                continue
        if value not in symbols:
            symbols.append(value)
        if len(symbols) >= 200:
            break
    return symbols


def watchlist():
    return block_symbols(TDX_ROOT / "T0002" / "blocknew" / "zxg.blk")


def ivp_watchlists():
    folder = TDX_ROOT / "T0002" / "blocknew"
    return [
        {"id": key, "name": name, "codes": block_symbols(folder / (key + ".blk"))}
        for key, name in (
            ("IVPCORE", "IVP核心研究池"),
            ("IVPALL", "IVP全量研究池"),
            ("IVPWARN", "IVP价值买入预警"),
        )
    ]


def personal_watchlist(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (ValueError, UnicodeError) as error:
        raise ValueError("观察台自选文件暂时无法读取。") from error
    if not isinstance(data, list) or not all(isinstance(code, str) for code in data):
        raise ValueError("观察台自选文件格式无效。")
    return list(dict.fromkeys(symbol(code) for code in data))


def watchlists():
    terminal = watchlist()
    error = None
    with _watchlist_guard:
        try:
            personal = personal_watchlist(CACHE_ROOT / "watchlist.json")
        except (OSError, ValueError):
            personal = []
            error = "观察台自选暂时无法读取。"
    codes = list(dict.fromkeys([*terminal, *personal]))
    groups = ivp_watchlists()
    suggestions = dict.fromkeys([*codes, *(code for group in groups for code in group["codes"])])
    names = {code: name for code in suggestions if (name := terminal_name(code))}
    return {"codes": codes, "terminal": terminal, "personal": personal, "names": names,
            "groups": groups, "personalError": error}


def change_watchlist(action, value):
    if action not in ("add", "remove") or not isinstance(value, str):
        raise ValueError("请选择自选操作并输入证券代码。")
    code = symbol(value)
    path = CACHE_ROOT / "watchlist.json"
    with _watchlist_guard:
        personal = personal_watchlist(path)
        changed = (code not in personal) if action == "add" else (code in personal)
        if changed:
            if action == "add":
                personal.append(code)
            else:
                personal.remove(code)
            path.parent.mkdir(parents=True, exist_ok=True)
            pending = path.with_suffix(".tmp")
            pending.write_text(json.dumps(personal, ensure_ascii=False), encoding="utf-8")
            pending.replace(path)
    return {**watchlists(), "code": code, "changed": changed}


def request(url, *, query=None, body=None, timeout=6, loopback=False, encoding="utf-8-sig"):
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json, */*"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    open_request = NO_PROXY.open if loopback else urllib.request.urlopen
    with open_request(req, timeout=timeout) as result:
        payload = result.read(2_000_001)
    if len(payload) > 2_000_000:
        raise ValueError("数据响应过大")
    return payload.decode(encoding)


def market_open(stamp):
    hhmm = stamp.hour * 60 + stamp.minute
    return stamp.weekday() < 5 and (570 <= hhmm < 690 or 780 <= hhmm < 900)


def post_tq(method, params, timeout=3):
    envelope = {"id": 1, "method": method, "params": params}
    result = json.loads(request(TQ_URL, body=json.dumps(envelope).encode(), timeout=timeout, loopback=True))
    obj = result.get("result") or {}
    error = obj.get("ErrorId")
    if error is not None and str(error) != "0":
        raise ValueError("TQ 未返回可用数据")
    return obj


def tq_available():
    global _tq_status
    with _tq_lock:
        current = time.monotonic()
        when, ready = _tq_status
        if 0 <= current - when < 25:
            return ready
        try:
            result = post_tq("get_market_data", {
                "stock_list": ["600000.SH"], "period": "1d", "count": 1, "dividend_type": "none",
            }, timeout=0.8)
            ready = bool(result.get("Value"))
        except SOURCE_ERRORS:
            ready = False
        _tq_status = (time.monotonic(), ready)
        return ready


def bar(when, op, hi, lo, cl, vol, amount=None, turnover=None, move=None, volume_factor=1):
    op, hi, lo, cl, vol, amount, turnover, move = (
        number(v) for v in (op, hi, lo, cl, vol, amount, turnover, move)
    )
    if any(v is None or v <= 0 for v in (op, hi, lo, cl)):
        return None
    if vol is None or vol < 0 or hi < max(op, lo, cl) or lo > min(op, cl):
        return None
    return {
        "t": when, "o": op, "h": hi, "l": lo, "c": cl, "v": vol * volume_factor,
        "a": amount if amount is not None and amount >= 0 else None,
        "turn": turnover if turnover is not None and 0 <= turnover <= 1000 else None,
        "pct": move,
    }


def series(rows, source, *, name=None, decimal=2, adjusted=False, mode="online"):
    values = {row["t"]: row for row in rows if row}
    if not values:
        return None
    return {
        "rows": [values[k] for k in sorted(values)], "source": source, "name": name,
        "decimal": decimal, "adjusted": adjusted, "mode": mode,
    }


def east_bars(code, period, endpoint=EAST_K):
    digits, exchange = code.split(".")
    if code == "999999.SH":
        digits = "000001"
    calendar = period in CALENDAR_PERIODS
    response = json.loads(request(endpoint, query={
        "secid": f"{int(exchange == 'SH')}.{digits}", "klt": {"day": 101, "week": 102, "month": 103, "1m": 1, "5m": 5}[period],
        "fqt": int(calendar), "lmt": {"1m": 360, "5m": 850}.get(period, 300), "end": 20500101,
        "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
    }, timeout=4))
    data = response.get("data") or {}
    if str(data.get("code")) != digits or str(data.get("market")) != str(int(exchange == "SH")):
        return None
    rows = []
    for line in data.get("klines") or ():
        parts = line.split(",")
        if len(parts) < 11 or not valid_time(parts[0], calendar):
            continue
        when, op, cl, hi, lo, vol, amount, _, pct, _, turnover = parts[:11]
        rows.append(bar(when, op, hi, lo, cl, vol, amount, turnover, pct, volume_factor=100))
    precision = int(data.get("decimal", 2))
    return series(rows, EAST, name=data.get("name"), decimal=min(4, max(0, precision)), adjusted=calendar)


def sina_bars(code, period):
    digits, exchange = code.split(".")
    if code == "999999.SH":
        digits = "000001"
    if exchange == "BJ":
        return None
    data = request(SINA_K, query={
        "symbol": exchange.lower() + digits, "scale": {"1m": 1, "5m": 5}[period],
        "ma": "no", "datalen": 500,
    })
    start, stop = data.find("["), data.rfind("]")
    rows = json.loads(data[start:stop+1]) if 0 <= start <= stop else []
    parsed = []
    for row in rows:
        when = str(row.get("day", ""))[:16]
        if valid_time(when, False):
            parsed.append(bar(when, row.get("open"), row.get("high"), row.get("low"),
                              row.get("close"), row.get("volume"), row.get("amount")))
    decimal = 3 if digits.startswith(("5", "15", "16", "18")) else 2
    return series(parsed, SINA, decimal=decimal)


def tencent_calendar(code, period):
    digits, exchange = code.split(".")
    if exchange == "BJ":
        return None
    ticker = exchange.lower() + ("000001" if code == "999999.SH" else digits)
    response = json.loads(request(TENCENT_K, query={"param": f"{ticker},{period},,,300,qfq"}, timeout=4))
    item = (response.get("data") or {}).get(ticker) or {}
    adjusted = item.get("qfq" + period)
    values = adjusted or item.get(period) or []
    quote = (item.get("qt") or {}).get(ticker) or []
    rows = []
    for values_row in values[-300:]:
        if len(values_row) < 6 or not valid_time(values_row[0], True):
            continue
        when, op, cl, hi, lo, vol = values_row[:6]
        rows.append(bar(when, op, hi, lo, cl, vol, volume_factor=100))
    precision = 3 if digits.startswith(("5", "15", "16", "18")) else 2
    return series(rows, TENCENT, name=quote[1] if len(quote) > 1 else None,
                  decimal=precision, adjusted=bool(adjusted))


def valid_time(text, day):
    if not isinstance(text, str):
        return False
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}" if day else r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text):
        return False
    try:
        date.fromisoformat(text) if day else datetime.fromisoformat(text)
        return True
    except ValueError:
        return False


def tq_snapshot(code, stamp, dated_feeds):
    """Accept a snapshot only when its refresh time and a dated TQ bar corroborate today."""
    date_text = stamp.date().isoformat()
    if not any(group and group["source"] == TDX and group["mode"] == "online"
               and group["rows"][-1]["t"][:10] == date_text for group in dated_feeds):
        return None
    result = post_tq("get_market_snapshot", {"stock_code": code}, timeout=1.5)
    item = result.get("Value") or result
    item = item.get(code, item)
    now, previous = number(item.get("Now")), number(item.get("LastClose"))
    raw_clock = str(item.get("RefreshTime", ""))
    if not now or now <= 0 or not re.fullmatch(r"\d{5,6}|\d{2}:\d{2}:\d{2}", raw_clock):
        return None
    clock = raw_clock.replace(":", "").zfill(6)
    tick = datetime.strptime(date_text + " " + clock, "%Y-%m-%d %H%M%S").replace(tzinfo=stamp.tzinfo)
    if not market_open(tick) or not -2 <= (stamp - tick).total_seconds() <= 90:
        return None
    return {"c": now, "t": tick.isoformat(sep=" ", timespec="seconds")[:19],
            "move": (now / previous - 1) * 100 if previous and previous > 0 else None,
            "source": TDX, "mode": "online", "checked": stamp.isoformat(timespec="seconds"),
            "partial": False, "lag": False, "snapshot": True}


def tq_bars(code, period):
    calendar = period in CALENDAR_PERIODS
    result = post_tq("get_market_data", {
        "stock_list": [code], "period": {"day": "1d", "week": "1w", "month": "1mon"}.get(period, period),
        "count": {"1m": 400, "5m": 850}.get(period, 300),
        "dividend_type": "front" if calendar else "none", "fill_data": False,
    })
    data = (result.get("Value") or {}).get(code) or {}
    keys = ("Date", "Time", "Open", "High", "Low", "Close", "Volume", "Amount")
    rows = []
    for ymd, hm, op, hi, lo, cl, vol, amount in zip(*(data.get(k, ()) for k in keys)):
        stamp = str(ymd)
        if re.fullmatch(r"\d{8}", stamp):
            stamp = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
        if not calendar:
            digits = re.sub(r"\D", "", str(hm))
            if len(digits) in (5, 6):
                digits = digits.zfill(6)[:4]
            else:
                digits = digits.zfill(4)
            stamp += f" {digits[:2]}:{digits[2:]}"
        if valid_time(stamp, calendar):
            amount = number(amount)
            rows.append(bar(stamp, op, hi, lo, cl, vol, None if amount is None else amount * 10000))
    precision = 3 if code.startswith(("5", "15", "16", "18")) else 2
    return series(rows, TDX, adjusted=calendar, decimal=precision)


def local_bars(code, period):
    digits, exchange = code.split(".")
    market = exchange.lower()
    fund = (exchange == "SH" and digits.startswith("5")) or (exchange == "SZ" and digits.startswith(("15", "16", "18")))
    precision = 3 if fund else 2
    scale = 10 ** precision
    higher = period in ("week", "month")
    input_period = "day" if higher else period
    directory, suffix, fmt, limit = {
        "day": ("lday", "day", "<IIIIIfII", 300),
        "1m": ("minline", "lc1", "<HHfffffII", 400),
        "5m": ("fzline", "lc5", "<HHfffffII", 850),
    }[input_period]
    if higher:
        limit = 6000
    path = TDX_ROOT / "vipdoc" / market / directory / f"{market}{digits}.{suffix}"
    if code == "999999.SH" and not path.is_file():
        path = path.with_name(f"sh000001.{suffix}")
    record = struct.Struct(fmt)
    rows = []
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        length = stream.tell() // record.size
        stream.seek(max(0, length - limit) * record.size)
        payload = stream.read(min(length, limit) * record.size)
    usable = len(payload) // record.size * record.size
    for group in record.iter_unpack(payload[:usable]):
        try:
            if input_period == "day":
                ymd, op, hi, lo, cl, amount, vol, _ = group
                when = datetime.strptime(str(ymd), "%Y%m%d").date().isoformat()
                op, hi, lo, cl = [v / scale for v in (op, hi, lo, cl)]
            else:
                packed, minute, op, hi, lo, cl, amount, vol, _ = group
                m_d = packed % 2048
                ymd = date(2004 + packed // 2048, m_d // 100, m_d % 100).isoformat()
                when = f"{ymd} {minute // 60:02d}:{minute % 60:02d}"
                if not valid_time(when, False):
                    continue
        except ValueError:
            continue
        rows.append(bar(when, op, hi, lo, cl, vol, amount))
    data = series(rows, LOCAL, mode="local", decimal=precision)
    if not data:
        return None
    latest = datetime.fromisoformat(data["rows"][-1]["t"]).replace(tzinfo=CN)
    if input_period == "day":
        latest = latest.replace(hour=15, minute=5)
    else:
        latest += timedelta(seconds=6)
    data["fetched"] = min(latest, now_cn()).isoformat(timespec="seconds")
    if higher:
        buckets = {}
        for row in data["rows"]:
            buckets.setdefault(bar_end(row["t"], period), []).append(row)
        aggregated = []
        for group in buckets.values():
            amounts = [row["a"] for row in group]
            aggregated.append({"t": group[-1]["t"], "o": group[0]["o"], "h": max(row["h"] for row in group),
                               "l": min(row["l"] for row in group), "c": group[-1]["c"],
                               "v": sum(row["v"] for row in group),
                               "a": sum(amounts) if all(amount is not None for amount in amounts) else None,
                               "turn": None, "pct": None})
        data["rows"] = aggregated[-300:]
    return data


def margin_rows(code):
    digits = code.split(".")[0]
    if is_index(code):
        return None
    response = json.loads(request(EAST_M, query={
        "reportName": "RPTA_WEB_RZRQ_GGMX", "columns": "DATE,SCODE,SECNAME,RZYE,RZMRE,RZCHE,RZJME,SPJ,ZDF",
        "sortColumns": "DATE", "sortTypes": "-1", "pageSize": 60, "pageNumber": 1,
        "filter": f'(SCODE="{digits}")',
    }))
    data = (response.get("result") or {}).get("data") or []
    rows = []
    name = None
    for item in data:
        stamp = str(item.get("DATE", ""))[:10]
        buy, repay, net, bal = (number(item.get(k)) for k in ("RZMRE", "RZCHE", "RZJME", "RZYE"))
        if item.get("SCODE") != digits or not valid_time(stamp, True) or buy is None or buy < 0:
            continue
        if net is None and repay is not None:
            net = buy - repay
        rows.append({"t": stamp, "buy": buy, "repay": repay, "net": net, "balance": bal,
                     "close": number(item.get("SPJ")), "pct": number(item.get("ZDF"))})
        name = name or item.get("SECNAME")
    return series(rows, FINANCE, name=name)


def disclosure_rows(code, report_name, columns, limit):
    digits = code.split(".")[0]
    response = json.loads(request(EAST_M, query={
        "reportName": report_name, "columns": columns, "sortColumns": "END_DATE", "sortTypes": "-1",
        "pageSize": limit, "pageNumber": 1, "filter": f'(SECURITY_CODE="{digits}")',
    }, timeout=4))
    return [row for row in (response.get("result") or {}).get("data") or () if row.get("SECUCODE") == code]


def disclosure_dates(row, notice_key, today):
    date = str(row.get("END_DATE", ""))[:10]
    notice = str(row.get(notice_key, ""))[:10]
    if not valid_time(date, True) or date > today:
        return None
    if valid_time(notice, True):
        if notice < date or notice > today:
            return None
    else:
        notice = None
    return date, notice


def shareholder_counts(code):
    data = disclosure_rows(code, "RPT_HOLDERNUM_DET", "SECUCODE,END_DATE,HOLD_NOTICE_DATE,HOLDER_NUM", 16)
    today = now_cn().date().isoformat()
    rows = []
    for item in data:
        dates = disclosure_dates(item, "HOLD_NOTICE_DATE", today)
        count = number(item.get("HOLDER_NUM"))
        if dates and count and count > 0 and count.is_integer():
            date, notice = dates
            rows.append({"t": date, "notice": notice, "count": int(count)})
    return series(sorted(rows, key=lambda row: row["notice"] or ""), HOLDER_COUNTS)


def shareholder_lists(code):
    columns = ("SECUCODE,END_DATE,NOTICE_DATE,HOLDER_RANK,HOLDER_NAME,HOLDER_TYPE,HOLDER_NEWTYPE,"
               "SHARES_TYPE,HOLD_NUM,FREE_HOLDNUM_RATIO,CAMRELATION_GROUP_LABEL")
    data = disclosure_rows(code, "RPT_F10_EH_FREEHOLDERS", columns, 50)
    today = now_cn().date().isoformat()
    snapshots = {}
    for item in data:
        dates = disclosure_dates(item, "NOTICE_DATE", today)
        rank = number(item.get("HOLDER_RANK"))
        shares = number(item.get("HOLD_NUM"))
        ratio = number(item.get("FREE_HOLDNUM_RATIO"))
        name = (item.get("HOLDER_NAME") or "").strip()
        if not dates or not name or not rank or not rank.is_integer() or not 1 <= rank <= 10 or not shares or shares <= 0:
            continue
        category, institution = ownership.classify(name, item.get("HOLDER_TYPE"), item.get("HOLDER_NEWTYPE"))
        row = {"rank": int(rank), "name": name, "category": category, "institution": institution,
               "shares": round(shares), "sharesType": item.get("SHARES_TYPE"),
               "ratio": ratio if ratio is not None and 0 <= ratio <= 100 else None,
               "concert": ownership.concert_label(item.get("CAMRELATION_GROUP_LABEL"))}
        snapshots.setdefault(dates, {})[(row["rank"], ownership.name_key(name), row["sharesType"])] = row
    rows = [{"t": date, "notice": notice, "members": sorted(members.values(), key=lambda row: row["rank"])}
            for (date, notice), members in snapshots.items()]
    return series(sorted(rows, key=lambda row: row["notice"] or ""), FREE_HOLDERS)


def float_share_events(code):
    digits, exchange = code.split(".")
    response = json.loads(request(EAST_FLOAT, query={"code": exchange + digits}, timeout=5))
    events = []
    for item in response.get("lngbbd") or []:
        stamp = str(item.get("END_DATE", ""))[:10]
        free = number(item.get("LISTED_A_SHARES"))
        total = number(item.get("TOTAL_SHARES"))
        if item.get("SECUCODE") != code or not valid_time(stamp, True) or not free or not total:
            continue
        if 0 < free <= total:
            events.append({"t": stamp, "shares": free})
    return series(events, FLOAT_SHARES)


def derived_turnover(day, capital):
    if not day or not day["adjusted"] or not capital:
        return None
    events = capital["rows"]
    dates = [event["t"] for event in events]
    bars = []
    usable = 0
    for row in day["rows"]:
        event = bisect_right(dates, row["t"]) - 1
        # Disclosures before the first available change cannot be reconstructed.
        estimate = row["v"]/events[event]["shares"]*100 if event >= 0 else None
        if estimate is not None and not 0 <= estimate <= 1000:
            estimate = None
        usable += int(estimate is not None and row["v"] > 0)
        bars.append({**row, "turn": estimate})
    if usable < 8:
        return None
    return {
        **day, "rows": bars, "source": day["source"] + " + " + capital["source"],
        "mode": "cache" if "cache" in (day["mode"], capital["mode"]) else day["mode"],
        "turnoverBasis": "floatShares",
    }


def safe_call(fn, *args):
    try:
        return fn(*args)
    except SOURCE_ERRORS:
        return None


def cache_path(key):
    return CACHE_ROOT / f"{key}.json"


def read_cache(key):
    try:
        box = json.loads(cache_path(key).read_text(encoding="utf-8"))
        if isinstance(box, dict) and box.get("version") == 1:
            return box
    except SOURCE_ERRORS:
        pass
    return {}


def write_cache(key, value, checked):
    path = cache_path(key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "checked": checked.isoformat(), "value": value},
                                  ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def with_cache(key, ttl, loader):
    with _cache_guard:
        lock = _cache_locks.setdefault(key, threading.Lock())
    with lock:
        saved = read_cache(key)
        value = saved.get("value")
        stamp = now_cn()
        if value:
            try:
                aged = (stamp - datetime.fromisoformat(saved["checked"])).total_seconds()
                if 0 <= aged < ttl:
                    return value
            except SOURCE_ERRORS:
                pass
        fresh = loader()
        if fresh:
            fresh.setdefault("fetched", now_cn().isoformat(timespec="seconds"))
            if value and value["rows"][-1]["t"] > fresh["rows"][-1]["t"]:
                return {**value, "mode": "cache"}
            if fresh["mode"] == "online":
                write_cache(key, fresh, now_cn())
            return fresh
        if value:
            return {**value, "mode": "cache"}
        return None


def archived_direction(code, date):
    if date:
        data = read_cache(f"dir-v1-{code}-{date}").get("value")
        if isinstance(data, dict) and data.get("date") == date:
            return data
    return None


def direction_data(code):
    digits, exchange = code.split(".")
    secid = f"{int(exchange == 'SH')}.{digits}"
    now = now_cn()
    active = now.weekday() < 5 and (9 * 60 + 25 <= now.hour * 60 + now.minute <= 15 * 60 + 5)

    def load():
        raw = json.loads(request(EAST_TICKS, query={"secid": secid, "pos": "-0", "invt": 2,
                         "fields1": "f1,f2,f3,f4", "fields2": "f51,f52,f53,f54,f55"}, timeout=3))
        if not raw.get("data"):
            return None
        quote = json.loads(request(EAST_QUOTE, query={"secid": secid,
                           "fields": "f46,f47,f48,f57,f59,f86"}, timeout=3))
        checked = now_cn()
        value = tradeflow.east_snapshot(code, raw["data"], quote.get("data") or {}, checked, number, EAST_DIRECTION)
        if value:
            date = value["date"]
            earlier = archived_direction(code, date)
            if earlier and earlier["asOf"] > value["asOf"]:
                return {**earlier, "mode": "cache"}
            write_cache(f"dir-v1-{code}-{date}", value, checked)
        return value

    ttl = 22 if active else 180
    detail = with_cache(f"dir-v1-{code}-latest", ttl, lambda: safe_call(load))
    if detail and detail["mode"] == "online":
        return detail
    if exchange == "BJ":
        return detail

    def load_snapshot():
        text = request(TENCENT_QUOTE + exchange.lower() + digits, timeout=3, encoding="gb18030")
        return tradeflow.tencent_snapshot(code, text, now_cn(), number, TENCENT_DIRECTION)

    snapshot = with_cache(f"dir-v1-{code}-snapshot", ttl, lambda: safe_call(load_snapshot))
    if detail and snapshot:
        detail_time = datetime.fromisoformat(detail["date"] + " " + detail["asOf"])
        snapshot_time = datetime.fromisoformat(snapshot["date"] + " " + snapshot["asOf"])
        return snapshot if snapshot_time - detail_time > timedelta(seconds=45) else detail
    return detail or snapshot


def native_chart_series(code, period, prefer_tq):
    key = f"native-k-{code}-{period}"
    if prefer_tq:
        ttl = (16 if period == "1m" else 22) if market_open(now_cn()) else 180
        tq = with_cache(key, ttl, lambda: safe_call(tq_bars, code, period))
    else:
        saved = read_cache(key).get("value")
        tq = {**saved, "mode": "cache"} if saved and saved.get("source") == TDX else None
    local = safe_call(local_bars, code, period)
    return max((item for item in (tq, local) if item),
               key=lambda item: item["rows"][-1]["t"], default=None)


def chart_series(code, period, prefer_tq, east_day=None):
    ttl = (16 if period == "1m" else 22) if market_open(now_cn()) else 180
    calendar = period in CALENDAR_PERIODS
    extends_daily = period in ("week", "month")

    def load():
        tq = safe_call(tq_bars, code, period) if prefer_tq else None
        if tq:
            stamp = now_cn()
            latest_bar = tq["rows"][-1]["t"]
            latest, today = latest_bar[:10], stamp.date().isoformat()
            current = bar_end(latest, period) == bar_end(today, period) if extends_daily else latest == today
            if current and not calendar:
                if market_open(stamp):
                    age = (stamp - datetime.fromisoformat(latest_bar).replace(tzinfo=CN)).total_seconds()
                    interval = int(period[:-1]) * 60
                    current = -interval <= age <= interval + 10
                elif stamp.hour >= 15:
                    current = latest_bar.endswith("15:00")
            tq_min = 27 if extends_daily else 24 if period == "day" else 35
            if len(tq["rows"]) >= tq_min and current:
                return tq
        online = east_day if period == "day" else safe_call(east_bars, code, period)
        if calendar and (not online or online["mode"] == "cache"):
            alternative = safe_call(tencent_calendar, code, period)
            if alternative and (not online or alternative["rows"][-1]["t"] >= online["rows"][-1]["t"]):
                online = alternative
        if extends_daily and not online:
            online = safe_call(east_bars, code, period, EAST_K_BACKUP)
        if not calendar and (not online or (period == "1m" and len(online["rows"]) < 60)):
            alternative = safe_call(sina_bars, code, period)
            if alternative and (not online or alternative["rows"][-1]["t"][:10] >= online["rows"][-1]["t"][:10]):
                if not online or len(alternative["rows"]) > len(online["rows"]):
                    online = alternative
        local = safe_call(local_bars, code, period)
        candidates = [candidate for candidate in (tq, local, online) if candidate]
        return max(candidates, key=lambda item: item["rows"][-1]["t"]) if candidates else None

    return with_cache(f"k-{code}-{period}-{'tq' if prefer_tq else 'public'}", ttl, load)


def daily_data(code, prefer_tq, detail=True):
    def exact():
        return safe_call(east_bars, code, "day") or safe_call(east_bars, code, "day", EAST_K_BACKUP)

    previous_public = read_cache(f"k-{code}-day-public").get("value")
    east_day = with_cache(f"e-{code}-day", 22 if market_open(now_cn()) else 180, exact)
    selected = chart_series(code, "day", prefer_tq, east_day)
    if is_index(code):
        return selected, None
    if not detail:
        return selected, east_day or previous_public
    turnover = east_day
    if not turnover and previous_public and previous_public["source"] == EAST:
        turnover = {**previous_public, "mode": "cache"}
    if selected and selected["adjusted"] and (
        not turnover or turnover["rows"][-1]["t"] < selected["rows"][-1]["t"]
    ):
        capital = with_cache(f"float-{code}", 12 * 3600, lambda: safe_call(float_share_events, code))
        turnover = derived_turnover(selected, capital) or turnover
    return selected, turnover


def get_data(code, period, *, with_direction, benchmarks=(), source_mode="tdx", detail=True):
    prefer_tq = tq_available()
    mixed = source_mode == "mixed"
    loader = chart_series if mixed else native_chart_series
    daily = _pool.submit(daily_data, code, prefer_tq, detail) if mixed else _pool.submit(loader, code, "day", prefer_tq)
    five = _pool.submit(loader, code, "5m", prefer_tq)
    selected = _pool.submit(loader, code, period, prefer_tq) if period in ("1m", "week", "month") else None
    finance = _pool.submit(with_cache, f"m-{code}", 420, lambda: safe_call(margin_rows, code)) if mixed and detail else None
    direction = _pool.submit(direction_data, code) if mixed and detail and with_direction else None
    refs = {label: _pool.submit(native_chart_series if label.startswith("sector-") else loader,
                                symbol, "5m", prefer_tq) for label, symbol in benchmarks}
    disclosure_jobs = {}
    if mixed and detail and with_direction:
        for label, loader in (("accounts", shareholder_counts), ("holders", shareholder_lists)):
            disclosure_jobs[label] = _pool.submit(with_cache, f"ownership-{label}-{code}", 1800,
                                                   lambda loader=loader: safe_call(loader, code))
    day, turnover = daily.result() if mixed else (daily.result(), None)
    return (day, five.result(), selected.result() if selected else None, finance.result() if finance else None, turnover, prefer_tq,
            direction.result() if direction else None, {label: value.result() for label, value in refs.items()},
            {label: value.result() for label, value in disclosure_jobs.items()})


def get_review_feeds(code, source_mode, style_references):
    prefer_tq = tq_available()
    loader = chart_series if source_mode == "mixed" else native_chart_series
    requests = {period: (code, period) for period in ("1m", "5m", "day", "week", "month")}
    requests.update({kind + "-" + period: (symbol, period) for kind, symbol in style_references.items()
                     for period in ("5m", "day")})
    jobs = {key: _pool.submit(loader, symbol, period, prefer_tq) for key, (symbol, period) in requests.items()}
    return {key: task.result() for key, task in jobs.items()}
