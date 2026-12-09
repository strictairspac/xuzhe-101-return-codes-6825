from collections import OrderedDict, defaultdict
from dataclasses import asdict
from threading import Lock

from app.jsoncodec import digest

from .terms import extract, normalized

# 已发布快照不可变，可按其内容指纹复用倒排，避免每条查询都重建全量索引。
# 容量封顶保证词典反复发布时缓存不会无限增长（满足峰值内存上限要求）。
_INDEX_CACHE_LIMIT = 8
_index_cache = OrderedDict()
_index_lock = Lock()


def cached_term_index(records, cache_key=None):
    key = cache_key if cache_key is not None else digest(records)
    with _index_lock:
        cached = _index_cache.get(key)
        if cached is not None:
            _index_cache.move_to_end(key)
            return cached
    terms, skipped = term_index(records)
    with _index_lock:
        _index_cache[key] = (terms, skipped)
        _index_cache.move_to_end(key)
        while len(_index_cache) > _INDEX_CACHE_LIMIT:
            _index_cache.popitem(last=False)
    return terms, skipped


def term_index(records):
    terms = defaultdict(list)
    skipped = 0
    for row in records:
        values = row.get("terms")
        valid = isinstance(values, list) and bool(values) and all(isinstance(value, str) and value.strip() for value in values)
        if not valid or not isinstance(row.get("route"), str) or not isinstance(row.get("label"), str):
            skipped += 1
            continue
        if row.get("sealed") is not None and type(row["sealed"]) is not bool:
            skipped += 1
            continue
        for value in set(map(normalized, values)):
            terms[value].append(row)
    return terms, skipped


def evaluate(query, records, policy, context, cache_key=None):
    channel = query.get("channel", "web")
    if channel not in policy["channels"]:
        raise ValueError("未知退货渠道")
    text = normalized(query.get("text", ""))
    if len(text) > 400:
        raise ValueError("退货短句过长")
    sealed = query.get("sealed")
    if sealed is not None and type(sealed) is not bool:
        raise ValueError("包装状态须是布尔值")
    terms, skipped = cached_term_index(records, cache_key)
    hits = extract(text, channel, policy, terms,
                   cache_key=(cache_key, digest(policy), channel) if cache_key is not None else None)
    matching = defaultdict(list)
    candidates = {}
    pending = set()
    for hit in hits:
        for row in terms.get(hit.canonical, ()):
            flag = row.get("sealed")
            if sealed is None and flag is not None:
                pending.add(row["id"])
                continue
            if flag is not None and sealed != flag:
                continue
            candidates[row["id"]] = row
            matching[row["id"]].append(hit)
    if pending and not candidates:
        return {"items": [], "question": "外箱是否仍有原封贴？", "pending_codes": sorted(pending),
                "dictionary": policy["edition"], "bad_rows": skipped}
    edges = []
    for key, matches in matching.items():
        unique = {hit.canonical for hit in matches}
        edges.append((-len(unique), -max(len(term) for term in unique), key))
    edges.sort()
    if len(edges) > 1 and edges[0][:2] == edges[1][:2]:
        tied = [key for coverage, size, key in edges if (coverage, size) == edges[0][:2]]
        return {"items": [], "question": "哪一种情况先被发现？", "pending_codes": tied,
                "dictionary": policy["edition"], "bad_rows": skipped}
    result = []
    for _, _, key in edges:
        row = candidates[key]
        result.append({"id": key, "label": row["label"], "route": row["route"],
                       "evidence": [asdict(hit) for hit in matching[key]]})
    if not result:
        return {"items": [], "reason": "no_supported_phrase", "dictionary": policy["edition"], "bad_rows": skipped}
    return {"items": result, "dictionary": policy["edition"], "bad_rows": skipped}
