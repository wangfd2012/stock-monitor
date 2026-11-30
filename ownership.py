"""Summarize dated shareholder disclosures without inferring underlying owners."""
import re
from datetime import timedelta
from unicodedata import normalize

from analytics import comparison

FINANCIAL_TYPES = {
    "证券投资基金": "基金", "基金": "基金", "私募基金": "私募基金",
    "集合理财计划": "资管产品", "基金资产管理计划": "资管产品", "资产管理计划": "资管产品",
    "保险产品": "保险产品", "保险公司": "保险机构", "保险": "保险机构",
    "社保基金": "社保基金", "养老金": "养老基金", "基本养老保险基金": "养老基金",
    "证券公司": "券商", "券商": "券商", "信托计划": "信托产品", "信托公司": "信托机构",
    "合格境外机构投资者": "境外投资机构", "QFII": "境外投资机构", "RQFII": "境外投资机构",
}


def name_key(text):
    text = re.sub(r"[‐‑‒–—―]", "-", normalize("NFKC", text))
    return re.sub(r"\s+", "", text).casefold()


def classify(name, detailed, broad):
    key = name_key(name)
    if key in ("香港中央结算有限公司", "香港中央结算(代理人)有限公司"):
        return "名义持有人", False
    if detailed in ("个人", "自然人", "境内自然人", "境外自然人") or broad == "个人":
        return "自然人", False
    category = FINANCIAL_TYPES.get(detailed) or FINANCIAL_TYPES.get(broad)
    if category == "基金" and ("交易型开放式" in name or "etf" in key) and "联接" not in name:
        return "ETF", True
    return (category, True) if category else (detailed or "未分类", False)


def concert_label(value):
    label = normalize("NFKC", value).strip() if isinstance(value, str) else ""
    return label if re.fullmatch(r"一致行动人\([1-9]\d*\)", label) else None


def household_summary(group):
    current = group["rows"][-1]
    previous = group["rows"][-2] if len(group["rows"]) > 1 else None
    return {"asOf": current["t"], "announced": current["notice"], "count": current["count"],
            "previousDate": previous["t"] if previous else None,
            "change": comparison(current["count"], previous["count"]) if previous else None,
            "source": group["source"], "mode": group["mode"]}


def monthly_households(group, today):
    limit = today.isoformat()
    current_month = limit[:7]
    previous_month = (today.replace(day=1) - timedelta(days=1)).isoformat()[:7]
    months = {}
    for row in reversed(group["rows"] if group else ()):
        as_of, notice = row["t"], row["notice"]
        month = as_of[:7]
        if month in (current_month, previous_month) and as_of <= limit and (not notice or notice <= limit):
            months.setdefault(month, {"asOf": as_of, "announced": notice, "count": row["count"]})
    current, previous = months.get(current_month), months.get(previous_month)
    change = comparison(current["count"], previous["count"]) if current and previous else None
    return {"currentMonth": current_month, "previousMonth": previous_month,
            "current": current, "previous": previous, "change": change}


def combined_ratio(rows):
    if any(entry["ratio"] is None for entry in rows):
        return None
    value = sum(entry["ratio"] for entry in rows)
    return value if value <= 100.00001 else None


def complete_list(entries):
    return (len(entries) == 10 and {item["rank"] for item in entries} == set(range(1, 11)) and
            len({(name_key(entry["name"]), entry["sharesType"]) for entry in entries}) == 10)


def latest_relationship(snapshots):
    for snapshot in reversed(snapshots):
        groups = {}
        for row in snapshot["members"]:
            if row["concert"]:
                groups.setdefault(row["concert"], {}).setdefault(name_key(row["name"]), row["name"])
        names = [list(members.values()) for members in groups.values() if len(members) > 1]
        if names:
            return {"asOf": snapshot["t"], "announced": snapshot["notice"], "groups": names}
    return None


def holder_summary(group):
    current = group["rows"][-1]
    previous = group["rows"][-2] if len(group["rows"]) > 1 else None
    entries = current["members"]
    earlier = previous["members"] if previous else []
    complete = complete_list(entries)
    earlier_complete = complete_list(earlier)
    total = combined_ratio(entries) if complete else None
    prior_total = combined_ratio(earlier) if earlier_complete else None
    earlier_rows = {(name_key(row["name"]), row["sharesType"]): row for row in earlier}
    output = []
    for row in entries:
        before = earlier_rows.get((name_key(row["name"]), row["sharesType"]))
        change = None
        if before and before["ratio"] is not None and row["ratio"] is not None:
            change = round(row["ratio"] - before["ratio"], 5)
        status = "matched" if before else "listed" if earlier_complete else None
        output.append({**row, "change": change, "comparison": status})
    identified = [row for row in output if row["institution"]]
    comparable = [row for row in identified if row["change"] is not None]
    foreign = any(row["sharesType"] and row["sharesType"] != "A股" for row in (*entries, *earlier))
    return {"asOf": current["t"], "announced": current["notice"], "complete": complete,
            "previousDate": previous["t"] if previous else None, "totalRatio": total, "previousRatio": prior_total,
            "ratioChange": total - prior_total if total is not None and prior_total is not None else None,
            "institutions": {"count": len(identified), "ratio": combined_ratio(identified) if identified else None,
                             "comparable": len(comparable), "up": sum(row["change"] > 0 for row in comparable)},
            "containsNonA": foreign, "members": output, "relationships": latest_relationship(group["rows"]),
            "source": group["source"], "mode": group["mode"]}


def report(eligible, disclosures, today):
    accounts = disclosures.get("accounts")
    holders = disclosures.get("holders")
    return {"eligible": eligible, "accounts": household_summary(accounts) if accounts else None,
            "monthlyAccounts": monthly_households(accounts, today) if eligible else None,
            "holders": holder_summary(holders) if holders else None}
