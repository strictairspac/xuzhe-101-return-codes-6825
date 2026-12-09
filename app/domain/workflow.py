from .engine import evaluate, term_index
from .terms import build_rules, clean_phrase


def proposal(payload, policy, records, retire=False):
    edition = payload.get("edition")
    if type(edition) is not int or edition != policy["edition"]:
        raise ValueError("词典版号已变化，请重新读取")
    channel = payload.get("channel")
    if not isinstance(channel, str) or channel not in [*policy["channels"], "*"]:
        raise ValueError("选择词条生效的渠道")
    original = clean_phrase(payload.get("from"))
    retained = [entry for entry in policy["rules"] if (entry["channel"], entry["from"]) != (channel, original)]
    if retire:
        if len(retained) == len(policy["rules"]):
            raise ValueError("当前词典没有这条渠道规则")
        next_rules = retained
    else:
        target = clean_phrase(payload.get("to"))
        index, _ = term_index(records)
        if target not in index:
            raise ValueError("规范词未注册到正式退货代码")
        if original in index:
            raise ValueError("已有规范词不能改写为其他原因")
        next_rules = [*retained, {"from": original, "to": target, "channel": channel}]
    candidate = {**policy, "edition": edition + 1, "rules": next_rules}
    build_rules(candidate)
    return candidate


def apply(command, payload, records, policy, context):
    if command not in {"preview_terms", "activate_term", "retire_term"}:
        raise ValueError("未知退货词典操作")
    next_policy = proposal(payload, policy, records, retire=command == "retire_term")
    channel = payload["channel"]
    affected = policy["channels"] if channel == "*" else [channel]
    comparisons = []
    for affected_channel in affected:
        for sealed in (True, False, None):
            request = {"text": payload["from"], "channel": affected_channel, "sealed": sealed}
            before = evaluate(request, records, policy, context)
            after = evaluate(request, records, next_policy, context)
            comparisons.append({"channel": affected_channel, "sealed": sealed,
                                "before": [row["id"] for row in before["items"]],
                                "after": [row["id"] for row in after["items"]],
                                "question": after.get("question")})
    result = {"response": {"dictionary": next_policy["edition"], "comparisons": comparisons}}
    if command != "preview_terms":
        result["policy"] = next_policy
    return result
