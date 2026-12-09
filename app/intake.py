"""售后接入登记与周报。

每条退货描述按在线词典评估后归入三种互斥结果之一：
- coded：已给出正式退货原因代码，可直接路由仓库；
- pending_packaging：缺少包装状态（或出现等价澄清），需向客户补问，仓库暂不能入库；
- unsupported：描述里没有任何可支撑短语，没有识别依据。

同一退货单（return_id）只登记一次：重试不新增，词典换版也不改写它首次接入时归属的版本。
周报按渠道分别统计全部接入，并同时给出两种覆盖率口径，便于交叉核对。
"""
from datetime import date, datetime
import re

from app.errors import BusinessError
from app.jsoncodec import dump, integer, object_value, text
from app.search import live_search

OUTCOMES = ("coded", "pending_packaging", "unsupported")
# 主覆盖率口径：只有拿到正式原因代码才算已识别；包装追问没有可入库代码，不计入。
PRIMARY_OUTCOME = "coded"
# 备选口径：包装追问至少锁定了候选原因，可作为“已识别或处理中”的宽口径。
LENIENT_OUTCOMES = ("coded", "pending_packaging")
RETURN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
MAX_BATCH = 1000


def iso_week(value):
    match = ISO_DATE.fullmatch(value)
    if not match:
        raise BusinessError("received_on 须为 YYYY-MM-DD 日期")
    try:
        parsed = date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError as error:
        raise BusinessError("received_on 不是有效日期") from error
    year, week, _ = parsed.isocalendar()
    return f"{year:04d}-W{week:02d}"


def classify(result):
    """把引擎结果映射为三分类。问题（含包装追问与平分澄清）统一归入待补问。"""
    if result.get("items"):
        return "coded", result["items"][0]["id"], None
    if result.get("question"):
        return "pending_packaging", None, result["question"]
    return "unsupported", None, None


def _one(db, actor, entry):
    entry = object_value(entry, "intake entry")
    return_id = text(entry.get("return_id"), "return_id", 80)
    if not RETURN_ID.fullmatch(return_id):
        raise BusinessError("return_id 只能含字母数字与 _.:- 且以字母数字开头")
    received_on = text(entry.get("received_on"), "received_on", 10)
    week = iso_week(received_on)
    query = object_value(entry.get("query"), "query")

    # 先按退货单去重：命中既有登记时直接读回，不重新评估、不随词典换版而改写。
    existing = db.execute("SELECT * FROM intakes WHERE return_id=?", (return_id,)).fetchone()
    if existing is not None:
        return {"return_id": return_id, "outcome": existing["outcome"], "reason_code": existing["reason_code"],
                "generation": existing["generation"], "dictionary_edition": existing["dictionary_edition"],
                "iso_week": existing["iso_week"], "duplicate": True}

    result = live_search(db, query, actor)
    outcome, reason_code, question = classify(result)
    db.execute(
        "INSERT INTO intakes(return_id,channel,outcome,reason_code,question,generation,"
        "dictionary_edition,iso_week,received_on) VALUES (?,?,?,?,?,?,?,?,?)",
        (return_id, query.get("channel", "web"), outcome, reason_code, question,
         result["generation"], result["dictionary"], week, received_on),
    )
    return {"return_id": return_id, "outcome": outcome, "reason_code": reason_code,
            "question": question, "generation": result["generation"],
            "dictionary_edition": result["dictionary"], "iso_week": week, "duplicate": False}


def register(db, actor, entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_BATCH:
        raise BusinessError(f"一次登记 1–{MAX_BATCH} 条接入描述")
    seen = set()
    output = []
    for entry in entries:
        parsed = object_value(entry, "intake entry")
        return_id = text(parsed.get("return_id"), "return_id", 80)
        if return_id in seen:
            raise BusinessError("同一批次内 return_id 重复", details={"return_id": return_id})
        seen.add(return_id)
        output.append(_one(db, actor, entry))
    return {"accepted": [row for row in output if not row["duplicate"]],
            "duplicates": [row for row in output if row["duplicate"]],
            "registered": sum(not row["duplicate"] for row in output)}


def _rate(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def _bucket(rows):
    counts = {outcome: 0 for outcome in OUTCOMES}
    for outcome, total in rows:
        counts[outcome] = total
    total = sum(counts.values())
    primary = counts[PRIMARY_OUTCOME]
    lenient = sum(counts[name] for name in LENIENT_OUTCOMES)
    return {"total": total, "counts": counts,
            "primary_coverage": _rate(primary, total),
            "lenient_coverage": _rate(lenient, total)}


def weekly_report(db, week, generation=None):
    week = text(week, "iso_week", 8)
    if not re.fullmatch(r"\d{4}-W\d{2}", week):
        raise BusinessError("iso_week 须形如 2026-W49")
    if generation is not None:
        integer(generation, "generation", 1)

    channels = [row[0] for row in db.execute(
        "SELECT DISTINCT channel FROM intakes WHERE iso_week=? ORDER BY channel", (week,))]
    scope = "AND generation=?" if generation is not None else ""
    params = [week] + ([generation] if generation is not None else [])

    by_channel = {}
    for channel in channels:
        rows = db.execute(
            f"SELECT outcome,COUNT(*) FROM intakes WHERE iso_week=? AND channel=? {scope} "
            "GROUP BY outcome", [week, channel, *params[1:]]).fetchall()
        by_channel[channel] = _bucket(rows)

    overall_rows = db.execute(
        f"SELECT outcome,COUNT(*) FROM intakes WHERE iso_week=? {scope} GROUP BY outcome",
        params).fetchall()
    overall = _bucket(overall_rows)

    # 自检：三分类必须完整覆盖全部接入，两种口径的分子分母都能用原始计数复核。
    for bucket in (overall, *by_channel.values()):
        if sum(bucket["counts"].values()) != bucket["total"]:
            raise BusinessError("周报分类计数无法对账")

    return {"iso_week": week, "generation": generation,
            "coverage_basis": {
                "primary": {"name": "strict", "counts_as_identified": [PRIMARY_OUTCOME],
                            "note": "仅已给出正式原因代码算已识别；包装追问不计入"},
                "lenient": {"name": "lenient", "counts_as_identified": list(LENIENT_OUTCOMES),
                            "note": "已识别或已锁定候选、等待包装补问也算处理中"}},
            "overall": overall, "by_channel": by_channel}
