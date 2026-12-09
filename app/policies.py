from app.errors import BusinessError, Missing
from app.jsoncodec import digest, dump, integer, load, object_value

# 策略修订一经写入即不可变（新版另起 revision），可按 revision 缓存解析结果。
_policy_cache = {}


def stage(db, document, actor):
    policy = object_value(document, "policy")
    raw = dump(policy)
    if len(raw.encode("utf-8")) > 64_000:
        raise BusinessError("Policy is larger than 64 KiB")
    row = db.execute("SELECT revision FROM policies WHERE body=? ORDER BY revision DESC LIMIT 1", (raw,)).fetchone()
    if row:
        revision = row["revision"]
    else:
        revision = db.execute("INSERT INTO policies(body,author) VALUES (?,?)", (raw, actor)).lastrowid
    _policy_cache[revision] = policy
    return {"revision": revision, "checksum": digest(policy)}


def get(db, revision):
    integer(revision, "revision", 1)
    cached = _policy_cache.get(revision)
    if cached is not None:
        return cached
    row = db.execute("SELECT body FROM policies WHERE revision=?", (revision,)).fetchone()
    if row is None:
        raise Missing("Policy revision does not exist")
    policy = load(row["body"])
    _policy_cache[revision] = policy
    return policy


def inventory(db):
    return [{"revision": row["revision"], "author": row["author"], "checksum": digest(load(row["body"]))}
            for row in db.execute("SELECT * FROM policies ORDER BY revision DESC LIMIT 100")]
