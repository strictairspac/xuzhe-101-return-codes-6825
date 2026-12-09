import sqlite3
from contextlib import contextmanager
from pathlib import Path
import threading

from app.errors import Unavailable
from app.schema import SCHEMA, VERSION

# 只读连接每线程复用（WAL 下多读不互斥）。单连接页缓存压到约 2 MiB，
# 使 48 路并发时连接缓存的合计占用仍守住 256 MiB 红线；写事务走独立即时连接。
_READ_CACHE_KIB = 0
_WRITE_CACHE_KIB = -4096


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self._read_local = threading.local()

    def connect(self, cache_kib=_WRITE_CACHE_KIB):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=4)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=4000")
        db.execute(f"PRAGMA cache_size={cache_kib}")
        # 禁用内存映射，避免把整库映射进进程地址空间推高高水位 RSS。
        db.execute("PRAGMA mmap_size=0")
        return db

    def read_connection(self):
        db = getattr(self._read_local, "db", None)
        if db is None:
            try:
                db = self.connect(_READ_CACHE_KIB)
            except sqlite3.Error as error:
                raise Unavailable("Database cannot be opened") from error
            self._read_local.db = db
        return db

    def initialize(self):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with self.transaction(write=True, prepare=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > VERSION:
                raise Unavailable("Database was written by a newer version")
            if version != VERSION:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(f"PRAGMA user_version={VERSION}")

    @contextmanager
    def transaction(self, write=False, prepare=False):
        if not write:
            db = self.read_connection()
            try:
                db.execute("BEGIN")
                yield db
                db.commit()
            except sqlite3.OperationalError as error:
                db.rollback()
                raise Unavailable("Database is busy or unavailable") from error
            except BaseException:
                db.rollback()
                raise
            return
        try:
            db = self.connect()
        except sqlite3.Error as error:
            raise Unavailable("Database cannot be opened") from error
        try:
            if prepare:
                db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except sqlite3.OperationalError as error:
            db.rollback()
            raise Unavailable("Database is busy or unavailable") from error
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def check(self):
        with self.transaction() as db:
            db.execute("SELECT 1 FROM live").fetchone()
            return db.execute("PRAGMA journal_mode").fetchone()[0]
