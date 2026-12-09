from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    original: str
    canonical: str
    channel: str


def normalized(value):
    if not isinstance(value, str):
        raise ValueError("退货短句须为字符串")
    return unicodedata.normalize("NFKC", value).casefold().strip()


def clean_phrase(value):
    value = normalized(value)
    if not 2 <= len(value) <= 48 or not all(char.isalnum() or char == " " for char in value):
        raise ValueError("词条包含非法拼写")
    return value


def build_rules(policy):
    channels = policy.get("channels", [])
    if not isinstance(channels, list) or any(not isinstance(channel, str) for channel in channels):
        raise ValueError("渠道列表无效")
    rules = {}
    for entry in policy.get("rules", []):
        origin = clean_phrase(entry["from"])
        target = clean_phrase(entry["to"])
        channel = entry["channel"]
        if channel != "*" and channel not in channels:
            raise ValueError("词义适用渠道无效")
        key = channel, origin
        if key in rules:
            raise ValueError("同一渠道短语重复")
        if origin == target:
            raise ValueError("不能将词条改写为自身")
        rules[key] = target
    for channel in channels:
        effective = {text: value for (scope, text), value in rules.items() if scope == "*"}
        effective.update({text: value for (scope, text), value in rules.items() if scope == channel})
        for target in effective.values():
            if target in effective:
                raise ValueError("规范词必须是直接指向的终点")
    return rules


def extract(text, channel, policy, canonical):
    rules = build_rules(policy)
    scoped = {name: (name, "catalog") for name in canonical}
    scoped.update({name: (target, scope) for (scope, name), target in rules.items() if scope == "*"})
    scoped.update({name: (target, scope) for (scope, name), target in rules.items() if scope == channel})
    if not scoped:
        return []
    negators = tuple(normalized(word) for word in policy.get("negators", []))
    expression = "|".join(re.escape(term) for term in sorted(scoped, key=lambda value: (-len(value), value)))
    spans = []
    for clause in re.finditer(r"[^，,；;。!?！？]+", text):
        for match in re.finditer(expression, clause.group()):
            start, end = match.span()
            if any(clause.group()[:start].rstrip().endswith(prefix) for prefix in negators):
                continue
            official, scope = scoped[match.group()]
            spans.append(Hit(clause.start() + start, clause.start() + end, match.group(), official, scope))
    return spans
