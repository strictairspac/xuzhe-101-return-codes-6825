from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
import re
import unicodedata

from app.jsoncodec import digest


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    original: str
    canonical: str
    channel: str


# 仅用于按标点切分小句；不再把全部词条拼成巨型正则，避免目录放大后编译出常驻的大 Pattern。
CLAUSE = re.compile(r"[^，,；;。!?！？]+")
_RULE_CACHE_LIMIT = 8
_MATCHER_CACHE_LIMIT = 8
_rule_cache = OrderedDict()
_matcher_cache = OrderedDict()
_cache_lock = Lock()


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
    key = digest(policy)
    with _cache_lock:
        cached = _rule_cache.get(key)
        if cached is not None:
            _rule_cache.move_to_end(key)
            return cached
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
        pair = channel, origin
        if pair in rules:
            raise ValueError("同一渠道短语重复")
        if origin == target:
            raise ValueError("不能将词条改写为自身")
        rules[pair] = target
    for channel in channels:
        effective = {text: value for (scope, text), value in rules.items() if scope == "*"}
        effective.update({text: value for (scope, text), value in rules.items() if scope == channel})
        for target in effective.values():
            if target in effective:
                raise ValueError("规范词必须是直接指向的终点")
    with _cache_lock:
        _rule_cache[key] = rules
        _rule_cache.move_to_end(key)
        while len(_rule_cache) > _RULE_CACHE_LIMIT:
            _rule_cache.popitem(last=False)
    return rules


class _Matcher:
    """对短查询按位置做最长子串匹配，时间只与查询长度有关，与目录词条总数无关。"""

    __slots__ = ("catalog", "overrides", "max_len", "negators")

    def __init__(self, catalog, overrides, negators):
        self.catalog = catalog              # frozenset，目录规范词面
        self.overrides = overrides          # 词面 -> (规范词, 作用域)
        self.max_len = max(
            (len(term) for term in (*catalog, *overrides)), default=0)
        self.negators = negators

    def _resolve(self, surface):
        override = self.overrides.get(surface)
        if override is not None:
            return override
        if surface in self.catalog:
            return surface, "catalog"
        return None

    def scan(self, text):
        spans = []
        for clause in CLAUSE.finditer(text):
            body, base = clause.group(), clause.start()
            index = 0
            while index < len(body):
                found = None
                upper = min(self.max_len, len(body) - index)
                for length in range(upper, 0, -1):
                    surface = body[index:index + length]
                    resolved = self._resolve(surface)
                    if resolved is not None:
                        found = (index + length, surface, resolved)
                        break
                if found is None:
                    index += 1
                    continue
                end, surface, (official, scope) = found
                if not any(body[:index].rstrip().endswith(prefix) for prefix in self.negators):
                    spans.append(Hit(base + index, base + end, surface, official, scope))
                index = end
        return spans


def _build_matcher(canonical, channel, policy, rules):
    overrides = {}
    for (scope, origin), target in rules.items():
        if scope == "*" or scope == channel:
            overrides[origin] = (target, scope)
    catalog = frozenset(canonical)
    negators = tuple(normalized(word) for word in policy.get("negators", []))
    return _Matcher(catalog, overrides, negators)


def extract(text, channel, policy, canonical, cache_key=None):
    rules = build_rules(policy)
    key = cache_key if cache_key is not None else (id(canonical), digest(policy), channel)
    with _cache_lock:
        matcher = _matcher_cache.get(key)
        if matcher is not None:
            _matcher_cache.move_to_end(key)
            return matcher.scan(text)
    matcher = _build_matcher(canonical, channel, policy, rules)
    with _cache_lock:
        _matcher_cache[key] = matcher
        _matcher_cache.move_to_end(key)
        while len(_matcher_cache) > _MATCHER_CACHE_LIMIT:
            _matcher_cache.popitem(last=False)
    return matcher.scan(text)
