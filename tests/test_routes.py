"""配送餐位与班次验证。"""
from domain import routes, recipes, guards, fusion, packing
from tests.setup_case import Scenario


class RoutesTests(Scenario):
    def test_delivery_route_reports_its_epoch_and_texture(self):
        result=routes.list_route(self.conn,{"route":"YT8","from":0,"until":61},"viewer")
        self.assertEqual(result["route"]["transport"],"hot")
        self.assertEqual(result["slots"][0]["cutoff"],50)
        self.assertEqual(result["slots"][0]["texture"],"soft")
        self.assertEqual(result["slots"][0]["version"],2)

    def test_ready_time_cannot_equal_handoff(self):
        body={**self.data["slot"],"slot":"INVALID","cutoff":60}
        code=self.rejects(routes.add_slot,body,422)
        self.assertEqual(code,"cutoff_after_service")
        self.assertIsNone(self.conn.execute("SELECT code FROM meal_slot WHERE code='INVALID'").fetchone())

    def test_cutoff_change_applies_to_recall(self):
        changed=routes.move_cutoff(self.conn,{"slot":"A123","at":31,"cutoff":42,"version":2},"operator")
        self.assertEqual(changed["version"],3)
        self.assertEqual(changed["meal_at"],60)
        self.assertEqual(self.rejects(fusion.rank,{**self.data["request"],"at":42},409),"packing_closed")

    def test_revision_guard_prevents_clobbering_diet_change(self):
        request={"slot":"A123","at":31,"cutoff":42,"version":1}
        self.assertEqual(self.rejects(routes.move_cutoff,request,409),"slot_changed")
        self.assertEqual(routes.slot(self.conn,"A123")["cutoff"],50)
        self.assertEqual(guards.restrictions(self.conn,"A123"),{"peanut"})

    def test_rejects_past_change_and_keeps_current_version(self):
        result=self.rejects(routes.move_cutoff,{"slot":"A123","at":45,"cutoff":45,"version":2},422)
        self.assertEqual(result,"past_cutoff")
        self.assertEqual(routes.slot(self.conn,"A123")["version"],2)
        self.assertEqual(routes.slot(self.conn,"A123")["cutoff"],50)

    def test_route_window_excludes_boundary(self):
        no=routes.list_route(self.conn,{"route":"YT8","from":0,"until":60},"viewer")
        yes=routes.list_route(self.conn,{"route":"YT8","from":60,"until":61},"viewer")
        self.assertEqual(no["slots"],[])
        self.assertEqual(yes["slots"][0]["code"],"A123")
        self.assertEqual(yes["slots"][0]["seniors"],4)

    def test_unrecognized_texture_keeps_existing_slot_list(self):
        payload={**self.data["slot"],"slot":"XA","texture":"chewy"}
        self.assertEqual(self.rejects(routes.add_slot,payload,422),"unknown_texture")
        schedule=routes.list_route(self.conn,{"route":"YT8","from":0,"until":100},"viewer")
        self.assertEqual([x["code"] for x in schedule["slots"]],["A123"])

    def test_packing_load_distinguishes_open_cutoff_from_closed(self):
        request={"route":"YT8","at":31,"through":50}
        result=routes.packing_load(self.conn,request,"viewer")
        self.assertEqual(result["expected"],4)
        self.assertEqual(result["unclaimed"],4)
        at_close=routes.current_slot(self.conn,{"slot":"A123","at":50},"viewer")
        self.assertTrue(at_close["closed"])
        self.assertEqual(at_close["minutes_left"],0)
        self.assertEqual(at_close["temperature_class"],"hot")
