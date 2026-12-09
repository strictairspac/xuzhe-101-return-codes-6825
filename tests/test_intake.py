from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.access import Actor
from app.errors import BusinessError, Conflict, Forbidden
from app.intake import OUTCOMES
from app.protocol import dispatch_get, dispatch_post
from tests.support import CatalogCase, EDITOR, PUBLISHER, VIEWER

WEEK_DAY = "2026-12-07"  # ISO 2026-W50
WEEK = "2026-W50"


class IntakeTests(CatalogCase):
    def entry(self, return_id, text, channel="web", sealed=None, day=WEEK_DAY):
        query = {"text": text, "channel": channel}
        if sealed is not None:
            query["sealed"] = sealed
        return {"return_id": return_id, "received_on": day, "query": query}

    def register(self, entries, actor=VIEWER):
        return self.catalog.register_intake(actor, entries)

    def setUp(self):
        super().setUp()
        self.seed()

    def test_three_outcomes_are_classified(self):
        result = self.register([
            self.entry("A1", "外箱裂角"),                              # coded
            self.entry("A2", "码不对", channel="phone"),               # packaging follow-up
            self.entry("A3", "完全没有登记过的奇怪说法XYZ"),           # unsupported
        ])
        outcomes = {row["return_id"]: row["outcome"] for row in result["accepted"]}
        self.assertEqual(outcomes, {"A1": "coded", "A2": "pending_packaging", "A3": "unsupported"})
        coded = next(row for row in result["accepted"] if row["return_id"] == "A1")
        self.assertEqual(coded["reason_code"], "RT-BREAK")
        pending = next(row for row in result["accepted"] if row["return_id"] == "A2")
        self.assertIsNone(pending["reason_code"])
        self.assertTrue(pending["question"])

    def test_retry_same_return_does_not_add_a_row(self):
        first = self.register([self.entry("R9", "外箱裂角")])
        self.assertEqual(first["registered"], 1)
        second = self.register([self.entry("R9", "外箱裂角", day="2026-12-08")])
        self.assertEqual(second["registered"], 0)
        self.assertEqual([row["return_id"] for row in second["duplicates"]], ["R9"])
        self.assertTrue(second["duplicates"][0]["duplicate"])
        report = self.catalog.weekly_report(PUBLISHER, WEEK)
        self.assertEqual(report["overall"]["total"], 1)

    def test_duplicate_return_keeps_first_dictionary_version(self):
        # 首次在 generation 1 / edition 1 接入为无依据。
        self.register([self.entry("R7", "爆边", channel="counter")])
        before = self.catalog.weekly_report(PUBLISHER, WEEK)
        self.assertEqual(before["by_channel"]["counter"]["counts"]["unsupported"], 1)
        # 词典换版发布（counter 渠道新增“爆边→箱角碎”）。
        gen = self.seed()
        payload = {"edition": 1, "channel": "counter", "from": "爆边", "to": "箱角碎"}
        new = self.catalog.edit(PUBLISHER, "operate",
                                {"command": "activate_term", "payload": payload,
                                 "expected_generation": gen}, "activate-baobian")
        self.assertGreater(new["generation"], gen)
        # 同一退货单重试：不新增，且仍归属首次接入的旧版本与旧分类。
        retry = self.register([self.entry("R7", "爆边", channel="counter")])
        self.assertEqual([row["return_id"] for row in retry["duplicates"]], ["R7"])
        stored = retry["duplicates"][0]
        self.assertEqual((stored["generation"], stored["dictionary_edition"], stored["outcome"]),
                         (gen, 1, "unsupported"))
        report = self.catalog.weekly_report(PUBLISHER, WEEK)
        self.assertEqual(report["overall"]["total"], 1)
        # 按新版本过滤时该退货单不计入，证明它确实只挂在旧版本上。
        scoped = self.catalog.weekly_report(PUBLISHER, WEEK, new["generation"])
        self.assertEqual(scoped["overall"]["total"], 0)

    def test_duplicate_ids_within_one_batch_are_rejected(self):
        with self.assertRaisesRegex(BusinessError, "重复"):
            self.register([self.entry("D1", "外箱裂角"), self.entry("D1", "寄错")])

    def test_invalid_date_and_return_id_are_structural_errors(self):
        with self.assertRaises(BusinessError):
            self.register([self.entry("OK1", "外箱裂角", day="2026-13-40")])
        with self.assertRaises(BusinessError):
            self.register([{"return_id": "bad id!", "received_on": WEEK_DAY,
                            "query": {"text": "外箱裂角", "channel": "web"}}])

    def test_viewer_cannot_read_weekly_report_but_publisher_can(self):
        self.register([self.entry("P1", "外箱裂角")])
        with self.assertRaises(Forbidden):
            self.catalog.weekly_report(VIEWER, WEEK)
        with self.assertRaises(Forbidden):
            self.catalog.weekly_report(EDITOR, WEEK)
        report = self.catalog.weekly_report(PUBLISHER, WEEK)
        self.assertEqual(report["overall"]["counts"]["coded"], 1)

    def test_concurrent_identical_returns_register_once(self):
        workers = 8
        gate = Barrier(workers)

        def submit(_):
            gate.wait(timeout=5)
            return self.register([self.entry("C1", "外箱裂角")])

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(submit, range(workers)))
        registered = sum(result["registered"] for result in results)
        self.assertEqual(registered, 1)
        self.assertEqual(self.catalog.weekly_report(PUBLISHER, WEEK)["overall"]["total"], 1)

    def test_twelve_thousand_intakes_never_reach_ninety_percent(self):
        # 复刻题面比例：12000 条 = 4800 已给代码 / 3600 包装追问 / 3600 无依据，三渠道均分。
        channels = ["web", "phone", "counter"]
        # 每个渠道选一条在该渠道必然命中正式代码的短语（不依赖包装状态）。
        coded_by_channel = {"web": "外箱裂角", "phone": "寄错", "counter": "错款"}

        def make(serial, outcome, index):
            channel = channels[index % 3]
            if outcome == "coded":
                text = coded_by_channel[channel]
                query = {"text": text, "channel": channel}
            elif outcome == "pending_packaging":
                # 不提供包装状态：phone 渠道“码不对”只命中需澄清的开封/未拆封代码。
                query = {"text": "码不对", "channel": "phone"}
            else:
                query = {"text": f"查无此说法的描述{index}", "channel": channel}
            return {"return_id": f"R{serial:05d}", "received_on": WEEK_DAY, "query": query}

        plan = [("coded", 4800), ("pending_packaging", 3600), ("unsupported", 3600)]
        entries, serial = [], 0
        for outcome, amount in plan:
            for index in range(amount):
                serial += 1
                entries.append(make(serial, outcome, index))
        # 分块登记（每块 500，低于单批上限）。
        for start in range(0, len(entries), 500):
            self.register(entries[start:start + 500])

        report = self.catalog.weekly_report(PUBLISHER, WEEK)
        overall = report["overall"]
        self.assertEqual(overall["total"], 12000)
        self.assertEqual(overall["counts"], {"coded": 4800, "pending_packaging": 3600, "unsupported": 3600})
        # 三分类计数之和必须等于全部接入。
        self.assertEqual(sum(overall["counts"].values()), overall["total"])
        # 主口径（只认已给代码）= 40%；宽口径（含包装追问）= 70%。两者都到不了九成。
        self.assertEqual(overall["primary_coverage"], 0.4)
        self.assertEqual(overall["lenient_coverage"], 0.7)
        self.assertLess(overall["primary_coverage"], 0.9)
        self.assertLess(overall["lenient_coverage"], 0.9)
        # 渠道分桶之和等于总量，且每个桶的两种口径都能用原始计数复核。
        channel_total = sum(bucket["total"] for bucket in report["by_channel"].values())
        self.assertEqual(channel_total, 12000)
        for bucket in report["by_channel"].values():
            strict = bucket["counts"]["coded"] / bucket["total"]
            wide = (bucket["counts"]["coded"] + bucket["counts"]["pending_packaging"]) / bucket["total"]
            self.assertAlmostEqual(bucket["primary_coverage"], round(strict, 6))
            self.assertAlmostEqual(bucket["lenient_coverage"], round(wide, 6))
            self.assertEqual(set(bucket["counts"]), set(OUTCOMES))


class IntakeProtocolTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.seed()

    def test_routes_enforce_roles_and_return_report(self):
        payload = {"intakes": [
            {"return_id": "W1", "received_on": WEEK_DAY, "query": {"text": "外箱裂角", "channel": "web"}}]}
        result = dispatch_post(self.catalog, VIEWER, "/v1/intake", payload, None)
        self.assertEqual(result["registered"], 1)
        with self.assertRaises(Forbidden):
            dispatch_get(self.catalog, VIEWER, "/v1/weekly-report", {"week": WEEK})
        report = dispatch_get(self.catalog, PUBLISHER, "/v1/weekly-report", {"week": WEEK})
        self.assertEqual(report["overall"]["counts"]["coded"], 1)
        self.assertEqual(report["overall"]["primary_coverage"], 1.0)

    def test_weekly_report_requires_week(self):
        with self.assertRaises(BusinessError):
            dispatch_get(self.catalog, PUBLISHER, "/v1/weekly-report", {})
