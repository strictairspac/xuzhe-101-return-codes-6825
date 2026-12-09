from threading import Lock

from app.errors import Conflict, Missing
from app.inventory import change_number, rows_at_head, snapshot_digest
from app.jsoncodec import dump, integer, load
from app.policies import get
from app.postings import build

# 已发布代次的文档快照不可变；按 (generation, checksum) 缓存解析结果，
# 让在线查询不必每条都把整代快照反序列化一遍，目录放大后时延保持平稳。
_SNAPSHOT_CACHE_LIMIT = 6
_snapshot_cache = {}
_snapshot_order = []
_snapshot_lock = Lock()


def active(db):
    row = db.execute("SELECT releases.* FROM releases JOIN live USING(generation)").fetchone()
    return dict(row) if row else None


def _cached_materialized(db, generation, checksum):
    key = (generation, checksum)
    with _snapshot_lock:
        cached = _snapshot_cache.get(key)
        if cached is not None:
            _snapshot_order.remove(key)
            _snapshot_order.append(key)
            # 入库前已按 checksum 校验过；已发布代次不可变，命中即可信，省去整代重算。
            return cached
    rows = materialized(db, generation)
    if snapshot_digest(rows) != checksum:
        raise Conflict("Published snapshot does not match its checksum")
    with _snapshot_lock:
        _snapshot_cache[key] = rows
        _snapshot_order.append(key)
        while len(_snapshot_order) > _SNAPSHOT_CACHE_LIMIT:
            _snapshot_cache.pop(_snapshot_order.pop(0), None)
    return rows


def require_generation(db, expected):
    integer(expected, "expected_generation")
    current = active(db)
    observed = current["generation"] if current else 0
    if observed != expected:
        raise Conflict("Publication changed", details={"generation": observed})
    return current


def get_release(db, generation):
    integer(generation, "generation", 1)
    row = db.execute("SELECT * FROM releases WHERE generation=?", (generation,)).fetchone()
    if row is None:
        raise Missing("Release does not exist")
    return dict(row)


def all_releases(db):
    return [dict(row) for row in db.execute("SELECT * FROM releases ORDER BY generation DESC LIMIT 100")]


def materialized(db, generation):
    return [(row["document_id"], row["sequence"], load(row["body"])) for row in db.execute(
        "SELECT * FROM release_documents WHERE generation=? ORDER BY document_id", (generation,))]


def checked_snapshot(db, release):
    # 显式校验路径：每次都重新装载并比对 checksum，能发现存储被篡改。
    rows = materialized(db, release["generation"])
    if snapshot_digest(rows) != release["checksum"]:
        raise Conflict("Published snapshot does not match its checksum")
    return rows


def live_snapshot(db, release):
    # 在线搜索热路径：已发布代次不可变，首次装载校验后缓存，命中即复用。
    return _cached_materialized(db, release["generation"], release["checksum"])


def publish(db, revision, expected, actor, reason="publish", target=None):
    previous = require_generation(db, expected)
    get(db, revision)
    if target is None:
        records = rows_at_head(db)
    else:
        template = checked_snapshot(db, get_release(db, target))
        current_by_id = {key: (seq, body) for key, seq, body in rows_at_head(db)}
        # A new value, ACL or withdrawal supersedes the historical value even during rollback.
        records = [(key, *current_by_id[key]) for key, _, _ in template if key in current_by_id]
    signature = snapshot_digest(records)
    high_water = change_number(db)
    if previous and reason == "publish" and all(
        previous[key] == value for key, value in
        (("checksum", signature), ("revision", revision), ("high_water", high_water))
    ):
        return previous
    generation = db.execute(
        "INSERT INTO releases(revision,parent,high_water,checksum,reason,actor) VALUES (?,?,?,?,?,?)",
        (revision, previous["generation"] if previous else None, high_water, signature, reason, actor)
    ).lastrowid
    db.executemany("INSERT INTO release_documents VALUES (?,?,?,?)",
                   ((generation, key, sequence, dump(body)) for key, sequence, body in records))
    build(db, generation, previous["generation"] if previous else None, records)
    db.execute("INSERT INTO live VALUES (1,?) ON CONFLICT(singleton) DO UPDATE SET generation=excluded.generation",
               (generation,))
    return get_release(db, generation)
