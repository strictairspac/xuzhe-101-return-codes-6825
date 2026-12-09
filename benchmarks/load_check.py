"""五万条目录下的并发查询性能与内存基准（独立脚本，不进 unittest 收集）。

验证两条硬性 SLO：
- 48 个问法并发时，查询时延的第 95 百分位不超过 800 毫秒；
- 在线查询服务进程的峰值常驻内存（RSS）不超过 256 MiB。

建库/发版与在线压测放在两个独立进程：发版要对全量快照做一次序列化，属于一次性
建库成本，不应计入查询服务的运行期内存红线。默认命令先建库再压测，最终判定只看
压测进程；另用 --build-db 复用已建好的库反复压测。

用法：
    python3 -I benchmarks/load_check.py                 # 全量 50000 条，建库+压测
    python3 -I benchmarks/load_check.py --docs 2000     # 小规模快速自检
退出码非 0 表示未达标。脚本只依赖标准库，并在独立临时 SQLite 文件上运行。
"""
import argparse
import os
import resource
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.access import Actor  # noqa: E402
from app.service import CatalogService  # noqa: E402

P95_LIMIT_MS = 800.0
MEMORY_LIMIT_MIB = 256.0
CONCURRENCY = 48
ROUTES = ["damage-inspection", "open-box-review", "sealed-restock",
          "outbound-audit", "order-adjustment"]
# 48 个固定问法，混合命中、需澄清与无依据，覆盖三种接入结果。
QUESTIONS = [
    "外箱裂角需要退货", "客户说寄错型号了", "买多了重复下单怎么处理", "发错型号请拦截",
    "运输破裂有照片", "箱角碎了一大块", "断裂成两截", "尺寸偏差不合适",
    "码不对想换货", "错款收到的不是这个", "爆边影响使用", "没有破裂但是寄错",
    "不合适能退吗", "重复下单取消一个", "外箱完好但发错", "柜台反馈裂角",
    "电话里说码不对", "网店留言箱角碎", "商品断裂要求退款", "错款寄回流程",
    "完全无法理解的陌生描述甲", "另一句查无依据的说法乙", "第三条没有任何术语丙",
    "莫名其妙的反馈内容丁", "运输破裂加上发错", "买多并且尺寸偏差", "裂角又错款",
    "寄错还重复下单", "不合适但外箱裂角", "断裂和箱角碎同时出现", "码不对且买多",
    "客户只说要退", "东西不想要了", "这个退货怎么办", "帮我登记一下退货",
    "外箱裂角，麻烦尽快", "发错型号，订单号另附", "重复下单请勿重复发货", "尺寸偏差严重",
    "运输途中破裂", "开封后发现不合适", "未拆封但不想要", "寄错颜色的款",
    "买多了一份", "柜台当面说箱角碎", "电话反馈断裂", "网店申请发错型号", "纯无依据问法戊",
]


def build_catalog(service, total):
    service.seed()
    batch = 2000
    actor = Actor("bench-editor", "publisher")
    for start in range(0, total, batch):
        size = min(batch, total - start)
        events = []
        for offset in range(size):
            index = start + offset
            code = f"RT-{index:06d}"
            events.append({
                "id": code,
                "sequence": 1,
                "record": {
                    "id": code,
                    "label": f"退货原因{index}",
                    "terms": [f"原因词{index}", f"裂角{index}", f"寄错{index}", f"买多{index}"],
                    "route": ROUTES[index % len(ROUTES)],
                    "sealed": None,
                },
            })
        service.edit(actor, "ingest", {"events": events}, f"bench-ingest-{start}")
    publisher = Actor("bench-publisher", "publisher")
    info = service.info(publisher)
    current = info["current"]["generation"]
    revision = info["current"]["revision"]
    service.edit(publisher, "publish",
                 {"revision": revision, "expected_generation": current}, "bench-publish")


def percentile(samples, pct):
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    fraction = rank - low
    return ordered[low] * (1 - fraction) + ordered[high] * fraction


def run_build(database, total):
    def rss_mib():
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    service = CatalogService(Path(database))
    started = time.perf_counter()
    build_catalog(service, total)
    return {"build_seconds": round(time.perf_counter() - started, 3),
            "build_peak_rss_mib": round(rss_mib(), 1)}


def run_load(database, total, rounds):
    def rss_mib():
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0

    service = CatalogService(Path(database))
    viewer = Actor("bench-viewer", "viewer")

    # 全局预热：建立快照、索引与每渠道匹配器缓存。
    for channel in ("web", "phone", "counter"):
        service.search(viewer, {"text": QUESTIONS[0], "channel": channel})
    warm_rss = rss_mib()

    latencies = []
    lock = threading.Lock()
    barrier = threading.Barrier(CONCURRENCY)

    def worker(worker_id):
        channel = ["web", "phone", "counter"][worker_id % 3]
        # 屏障外预热本线程只读连接，避免 48 路同一刻冷启动造成瞬时高水位。
        service.search(viewer, {"text": QUESTIONS[worker_id % len(QUESTIONS)], "channel": channel})
        local = []
        barrier.wait()
        for round_no in range(rounds):
            question = QUESTIONS[(worker_id + round_no) % len(QUESTIONS)]
            begin = time.perf_counter()
            service.search(viewer, {"text": question, "channel": channel})
            local.append((time.perf_counter() - begin) * 1000.0)
        with lock:
            latencies.extend(local)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(CONCURRENCY)]
    measure_start = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    measure_seconds = time.perf_counter() - measure_start

    p95 = percentile(latencies, 95)
    peak_mib = rss_mib()
    return {
        "documents": total, "concurrency": CONCURRENCY, "requests": len(latencies),
        "p95_latency_ms": round(p95, 3), "p95_limit_ms": P95_LIMIT_MS,
        "max_latency_ms": round(max(latencies), 3),
        "throughput_qps": round(len(latencies) / measure_seconds, 1),
        "warm_rss_mib": round(warm_rss, 1), "peak_rss_mib": round(peak_mib, 1),
        "memory_limit_mib": MEMORY_LIMIT_MIB,
        "p95_ok": p95 <= P95_LIMIT_MS, "memory_ok": peak_mib <= MEMORY_LIMIT_MIB,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--docs", type=int, default=50000)
    parser.add_argument("--rounds", type=int, default=20, help="每问法重复轮数")
    parser.add_argument("--build-db", help="复用已建好的 SQLite 目录文件，跳过建库进程")
    parser.add_argument("--keep-db", action="store_true", help="结束后保留临时库文件路径")
    parser.add_argument("--internal-build", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.internal_build:
        info = run_build(args.build_db, args.docs)
        for key, value in info.items():
            print(f"{key}: {value}")
        return 0

    if args.build_db:
        database = args.build_db
        build_info = {"build_seconds": None, "build_peak_rss_mib": None}
        cleanup = None
    else:
        temporary = tempfile.TemporaryDirectory(prefix="catalog-bench-")
        database = str(Path(temporary.name) / "bench.sqlite3")
        # 建库在独立子进程进行，其发版序列化高水位不会污染压测进程的 RSS 读数。
        subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()),
                        "--build-db", database, "--docs", str(args.docs), "--internal-build"],
                       check=True, cwd=str(ROOT))
        build_info = {"build_seconds": "see build process", "build_peak_rss_mib": "see build process"}
        cleanup = temporary.cleanup

    result = run_load(database, args.docs, args.rounds)
    result = {**build_info, **result}
    for key, value in result.items():
        print(f"{key}: {value}")
    if cleanup and not args.keep_db:
        cleanup()
    elif args.keep_db:
        print(f"database: {database}")
    return 0 if result["p95_ok"] and result["memory_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
