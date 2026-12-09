"""题面场景回归：晚到过期批、份数/到期窗口、性能与凭原单换批。

这些用例全部走与既有测试相同的真实 SQLite 场景库和领域入口，覆盖：
- 补登四十批过期货后，合格南瓜羹仍应被召回（LIMIT 截断修复）；
- 八份当天到期批留给八人整桌、四份次日到期批给四人桌；
- 四千批库存连查百次，至少 95 次在 12 毫秒内；
- 预留后晚到停售，凭原单换批、回查新批份数、无货报缺；
- 重试换批不重复扣份，停售货不能装餐。
"""
import json
import os
import time
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

from domain import routes, recipes, guards, fusion, packing, seed
from runtime import dispatch, storage, web
from runtime.errors import BusinessError
from tests.setup_case import Scenario


FOUR_EXPIRED = [
    {"batch": f"EX-LATE-{i:03d}", "dish": "pumpkin", "ready": 0, "until": 55,
     "supplier": "晚到登记", "portions": 8}
    for i in range(40)
]
PK4_TOMORROW = {"batch": "PK-4", "dish": "pumpkin", "ready": 32, "until": 95,
                "supplier": "梓巷厨房", "portions": 4}


class LateExpiryRecallTests(Scenario):
    def test_forty_late_expired_batches_do_not_hide_qualified_soup(self):
        for item in FOUR_EXPIRED:
            recipes.add_batch(self.conn, item, "operator")
        result = fusion.rank(self.conn, self.data["request"], "viewer")
        self.assertEqual(result["state"], "available")
        self.assertEqual(len(result["suggestions"]), 1)
        candidate = result["suggestions"][0]
        self.assertEqual(candidate["batch"], "PK-10")
        self.assertEqual(candidate["dish"], "pumpkin")
        self.assertGreaterEqual(candidate["available"], 4)
        self.assertEqual(result["suppressed"]["expires_in_transit"], 40)

    def test_late_expiry_records_still_recommend_a_four_portion_batch(self):
        recipes.add_batch(self.conn, PK4_TOMORROW, "operator")
        for item in FOUR_EXPIRED:
            recipes.add_batch(self.conn, item, "operator")
        result = fusion.rank(self.conn, self.data["request"], "viewer")
        batches = [row["batch"] for row in result["suggestions"]]
        self.assertIn("PK-10", batches)
        self.assertIn("PK-4", batches)
        four = next(row for row in result["suggestions"] if row["batch"] == "PK-4")
        self.assertGreaterEqual(four["available"], 4)
        # 过期批全部计入拒绝，而不是把合格批挤出扫描窗口
        self.assertEqual(result["suppressed"]["expires_in_transit"], 40)

    def test_slot_allergen_is_not_shared_between_tables(self):
        # 第二张桌没有花生申报：花生羹对它应当重新可用（SQL 裁决必须按餐位过滤）
        routes.add_slot(self.conn, {"slot": "A124", "route": "YT8", "meal_at": 60,
                                    "cutoff": 50, "texture": "soft", "servings": 4}, "operator")
        own = fusion.rank(self.conn, self.data["request"], "viewer")
        self.assertEqual(own["suppressed"]["allergen_conflict"], 1)
        other = fusion.rank(self.conn, {"slot": "A124", "dish": "congee", "at": 40}, "viewer")
        self.assertNotIn("allergen_conflict", other["suppressed"])
        self.assertIn("PN-3", [row["batch"] for row in other["suggestions"]])


class BatchWindowAndTableSizeTests(Scenario):
    def test_eight_table_takes_whole_today_batch_four_table_takes_tomorrow_batch(self):
        recipes.add_batch(self.conn, PK4_TOMORROW, "operator")
        routes.add_slot(self.conn, {"slot": "A124", "route": "YT8", "meal_at": 70,
                                    "cutoff": 55, "texture": "soft", "servings": 8}, "operator")
        request8 = {"slot": "A124", "dish": "congee", "at": 40}

        ranked8 = fusion.rank(self.conn, request8, "viewer")
        # 八份且当天更早到期的 PK-10 是八人桌的首选（四份的 PK-4 份数不足）
        self.assertEqual(ranked8["suggestions"][0]["batch"], "PK-10")
        held8 = packing.reserve(self.conn, seed.selection(ranked8, request8, "TABLE-8"), "operator")
        self.assertEqual(held8["portions"], 8)
        self.assertEqual(recipes.batch(self.conn, "PK-10")["available"], 0)

        ranked4 = fusion.rank(self.conn, self.data["request"], "viewer")
        self.assertEqual([row["batch"] for row in ranked4["suggestions"]], ["PK-4"])
        held4 = packing.reserve(self.conn, seed.selection(ranked4, self.data["request"], "TABLE-4"),
                                 "operator")
        self.assertEqual(held4["reference"], "TABLE-4")
        self.assertEqual(held4["batch"], "PK-4")
        self.assertEqual(held4["portions"], 4)
        self.assertEqual(recipes.batch(self.conn, "PK-4")["available"], 0)
        # 两张桌各自一张有效预留，互不阻塞
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM reservation WHERE state='held'").fetchone()[0], 2)


class RecallPerformanceTests(Scenario):
    def test_4000_batches_hundred_queries_at_least_95_under_12ms(self):
        for index in range(4000):
            recipes.add_batch(self.conn, {
                "batch": f"PB-{index:05d}", "dish": "pumpkin", "ready": 32, "until": 80,
                "supplier": "性能仓", "portions": 8}, "operator")
        self.conn.commit()
        request = self.data["request"]
        fusion.rank(self.conn, request, "viewer")  # 预热语句与缓存
        elapsed = []
        for _ in range(100):
            started = time.perf_counter()
            fusion.rank(self.conn, request, "viewer")
            elapsed.append((time.perf_counter() - started) * 1000)
        fast = sum(1 for milliseconds in elapsed if milliseconds < 12.0)
        ordered = sorted(elapsed)
        self.assertGreaterEqual(
            fast, 95,
            msg=f"only {fast}/100 recalls under 12ms; p50={ordered[50]:.3f} "
                f"p95={ordered[94]:.3f} max={ordered[-1]:.3f}")


class ExchangeAfterStopTests(Scenario):
    def _reserve_then_late_stop(self, reference="EX-1", new_batch=PK4_TOMORROW):
        recipes.add_batch(self.conn, new_batch, "operator")
        initial = fusion.rank(self.conn, self.data["request"], "viewer")
        packing.reserve(self.conn, seed.selection(initial, self.data["request"], reference), "operator")
        guards.suspend(self.conn, {"batch": "PK-10", "notice": f"LATE-{reference}",
                                   "reason": "晚到停售记录"}, "admin")
        fresh = fusion.rank(self.conn, self.data["request"], "viewer")
        return seed.selection(fresh, self.data["request"], reference)

    def test_options_recheck_new_batch_and_portions_against_original_order(self):
        self._reserve_then_late_stop()
        options = packing.exchange_options(
            self.conn, {"reference": "EX-1", "at": 40}, "operator")
        self.assertEqual(options["reference"], "EX-1")
        self.assertEqual(options["receipt_batch"], "PK-10")
        self.assertEqual(options["current_blocked_by"], "sales_stopped")
        self.assertEqual(options["state"], "available")
        self.assertEqual(options["candidates"][0]["batch"], "PK-4")
        self.assertEqual(options["candidates"][0]["available"], 4)
        self.assertEqual(options["candidates"][0]["needed"], 4)

    def test_exchange_swaps_batch_and_moves_portions_exactly_once(self):
        body = self._reserve_then_late_stop()
        self.assertEqual(body["batch"], "PK-4")
        outcome = packing.exchange(self.conn, body, "operator")
        # 原单引用不变，绑定到能装餐的新批
        self.assertEqual(outcome["reference"], "EX-1")
        self.assertEqual(outcome["batch"], "PK-4")
        self.assertEqual(outcome["receipt"]["batch"], "PK-4")
        self.assertEqual(outcome["state"], "held")
        self.assertTrue(outcome["exchanged"])
        self.assertEqual(outcome["condition"], "exchanged")
        self.assertEqual(outcome["swap"]["from_batch"], "PK-10")
        self.assertEqual(outcome["swap"]["to_batch"], "PK-4")
        self.assertEqual(outcome["swap"]["portions"], 4)
        # 旧批预留份额退回，新批按原用餐数扣减
        self.assertEqual(recipes.batch(self.conn, "PK-10")["available"], 8)
        self.assertEqual(recipes.batch(self.conn, "PK-4")["available"], 0)
        receipt = self.conn.execute(
            "SELECT batch,state,portions,declaration FROM reservation WHERE reference='EX-1'").fetchone()
        self.assertEqual(tuple(receipt), ("PK-4", "held", 4, 1))
        swap_rows = self.conn.execute(
            "SELECT seq,from_batch,to_batch,idempotent FROM reservation_swap WHERE reference='EX-1'").fetchall()
        self.assertEqual([tuple(row) for row in swap_rows], [(1, "PK-10", "PK-4", 0)])
        # 响应同时带回换批前的可装餐份数快照
        snapshot = {item["batch"]: item for item in outcome["candidates"]}
        self.assertEqual(snapshot["PK-4"]["available"], 4)
        self.assertEqual(snapshot["PK-4"]["needed"], 4)

    def test_retry_exchange_never_deducts_portions_twice(self):
        body = self._reserve_then_late_stop()
        first = packing.exchange(self.conn, body, "operator")
        stocks = (recipes.batch(self.conn, "PK-10")["available"],
                  recipes.batch(self.conn, "PK-4")["available"])
        # 完全相同的重试报文（携带旧版本号也不应触发版本冲突或再次扣份）
        retry = packing.exchange(self.conn, dict(body), "operator")
        self.assertEqual(retry["batch"], "PK-4")
        self.assertFalse(retry["exchanged"])
        self.assertEqual(retry["condition"], "already_on_batch")
        self.assertEqual(
            (recipes.batch(self.conn, "PK-10")["available"],
             recipes.batch(self.conn, "PK-4")["available"]), stocks)
        # 最小报文重试同样幂等
        minimal = packing.exchange(self.conn, {"reference": "EX-1", "at": 40}, "operator")
        self.assertEqual(minimal["batch"], "PK-4")
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM reservation_swap WHERE reference='EX-1'").fetchone()[0], 1)
        self.assertEqual(recipes.batch(self.conn, "PK-4")["available"], 0)
        self.assertIsNotNone(first)

    def test_stopped_sale_batch_cannot_be_used_for_exchange(self):
        body = self._reserve_then_late_stop()
        # 显式要求换回已停售的 PK-10：必须被门禁拦截且不产生任何换批记录
        code = self.rejects(
            packing.exchange, {"reference": "EX-1", "batch": "PK-10", "at": 40}, 409)
        self.assertEqual(code, "sales_stopped")
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM reservation_swap WHERE reference='EX-1'").fetchone()[0], 0)
        self.assertEqual(recipes.batch(self.conn, "PK-10")["available"], 4)
        # 改为合法新批后换批成功
        outcome = packing.exchange(self.conn, body, "operator")
        self.assertEqual(outcome["batch"], "PK-4")
        self.assertEqual(recipes.batch(self.conn, "PK-10")["available"], 8)

    def test_exchange_reports_shortage_when_no_new_batch_available(self):
        initial = fusion.rank(self.conn, self.data["request"], "viewer")
        packing.reserve(self.conn, seed.selection(initial, self.data["request"], "EX-0"), "operator")
        guards.suspend(self.conn, {"batch": "PK-10", "notice": "LATE-EX-0",
                                   "reason": "recall"}, "admin")
        options = packing.exchange_options(
            self.conn, {"reference": "EX-0", "at": 40}, "operator")
        self.assertEqual(options["state"], "contact_kitchen")
        self.assertEqual(options["candidates"], [])
        code = self.rejects(
            packing.exchange, {"reference": "EX-0", "at": 40}, 409)
        self.assertEqual(code, "short_inventory")
        # 失败的换批不得改动库存：预留仍占用 PK-10 的 4 份
        self.assertEqual(recipes.batch(self.conn, "PK-10")["available"], 4)
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM reservation_swap").fetchone()[0], 0)
        # 重试仍是同样的缺报，且不重复扣份
        self.assertEqual(self.rejects(
            packing.exchange, {"reference": "EX-0", "at": 40}, 409), "short_inventory")
        self.assertEqual(recipes.batch(self.conn, "PK-10")["available"], 4)

    def test_exchange_requires_held_receipt_and_operator_role(self):
        body = self._reserve_then_late_stop()
        packing.exchange(self.conn, body, "operator")
        packed = packing.fulfill(self.conn, {"reference": "EX-1", "at": 41, "chef": "lin"}, "operator")
        self.assertEqual(packed["state"], "packed")
        self.assertEqual(self.rejects(
            packing.exchange, {"reference": "EX-1", "at": 41}, 409), "reservation_closed")
        with self.assertRaises(BusinessError) as denied:
            dispatch.invoke("exchange-substitution",
                             {"reference": "EX-1", "at": 41}, "viewer", self.path)
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(denied.exception.code, "forbidden")

    def test_dispatch_idempotency_key_replays_one_swap(self):
        body = self._reserve_then_late_stop()
        self.conn.commit()
        first = dispatch.invoke("exchange-substitution", body, "operator", self.path,
                                request_key="swap-key-1")
        second = dispatch.invoke("exchange-substitution", dict(body), "operator", self.path,
                                 request_key="swap-key-1")
        self.assertEqual(first["batch"], "PK-4")
        self.assertEqual(second, first)
        with closing(storage.connect(self.path)) as other:
            self.assertEqual(recipes.batch(other, "PK-10")["available"], 8)
            self.assertEqual(recipes.batch(other, "PK-4")["available"], 0)
            self.assertEqual(
                other.execute("SELECT count(*) FROM reservation_swap WHERE reference='EX-1'").fetchone()[0], 1)
        # 同一幂等键搭配不同报文必须冲突
        with self.assertRaises(BusinessError) as conflict:
            dispatch.invoke("exchange-substitution", {**body, "at": 42}, "operator", self.path,
                            request_key="swap-key-1")
        self.assertEqual(conflict.exception.status, 409)


class ExchangeHttpTests(Scenario):
    def setUp(self):
        super().setUp()
        environment = patch.dict(os.environ, {
            "SERVICE_DATABASE": str(self.path),
            "SERVICE_PASSWORD_VIEWER": "test-session",
            "SERVICE_SECRET": "transport-test-signing-key",
        })
        environment.start()
        self.addCleanup(environment.stop)
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        self.server = server
        self.addCleanup(server.server_close)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)

    def request(self, method, path, value=None, token=None, headers=None):
        send = dict(headers or {})
        if token is not None:
            send["Authorization"] = token
        if value is not None and not isinstance(value, bytes):
            value = json.dumps(value).encode()
            send["Content-Type"] = "application/json"
        with closing(HTTPConnection(*self.server.server_address, timeout=5)) as client:
            client.request(method, path, body=value, headers=send)
            reply = client.getresponse()
            return reply.status, json.loads(reply.read()), reply.headers

    def test_http_exchange_with_idempotency_key(self):
        recipes.add_batch(self.conn, PK4_TOMORROW, "operator")
        initial = fusion.rank(self.conn, self.data["request"], "viewer")
        packing.reserve(self.conn, seed.selection(initial, self.data["request"], "HTTP-1"), "operator")
        guards.suspend(self.conn, {"batch": "PK-10", "notice": "HTTP-STOP",
                                   "reason": "late"}, "admin")
        self.conn.commit()
        fresh = fusion.rank(self.conn, self.data["request"], "viewer")
        body = seed.selection(fresh, self.data["request"], "HTTP-1")

        status, login, _ = self.request("POST", "/session",
                                        {"role": "operator", "password": "operator-demo"})
        self.assertEqual(status, 200, login)
        token = "Bearer " + login["token"]
        headers = {"Idempotency-Key": "http-swap-1"}
        status, first, _ = self.request("POST", "/commands/exchange-substitution", body,
                                        token=token, headers=headers)
        self.assertEqual(status, 200, first)
        self.assertEqual(first["batch"], "PK-4")
        status, replay, _ = self.request("POST", "/commands/exchange-substitution", body,
                                         token=token, headers=headers)
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, first)
        with closing(storage.connect(self.path)) as other:
            self.assertEqual(
                other.execute("SELECT count(*) FROM reservation_swap WHERE reference='HTTP-1'").fetchone()[0], 1)
            self.assertEqual(recipes.batch(other, "PK-4")["available"], 0)
