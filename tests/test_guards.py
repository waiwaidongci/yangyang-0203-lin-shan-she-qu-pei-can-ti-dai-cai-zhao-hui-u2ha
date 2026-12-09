"""过敏和禁售清单验证。"""
from domain import routes, recipes, guards, fusion, packing
from tests.setup_case import Scenario


class GuardsTests(Scenario):
    def test_lab_decision_changes_allergen_gate(self):
        meal=routes.slot(self.conn,"A123")
        lot=recipes.batch(self.conn,"PK-10")
        initial=guards.check(self.conn,meal,lot,40)
        self.assertEqual(initial,(None,1))
        payload={"dish":"pumpkin","allergens":["peanut"],"expected":1,"quality":"verified",
                 "proof":"retested","laboratory":"local"}
        approved=guards.advertise(self.conn,payload,"admin")
        self.assertEqual(approved["epoch"],2)
        self.assertEqual(guards.check(self.conn,meal,lot,40),("allergen_conflict",2))

    def test_inconclusive_label_blocks_candidate(self):
        meal=routes.slot(self.conn,"A123")
        lot=recipes.batch(self.conn,"TR-2")
        self.assertEqual(guards.check(self.conn,meal,lot,40),("missing_verified_declaration",None))
        status=guards.status(self.conn,{"dish":"taro"},"operator")
        self.assertEqual(status["quality"],"inconclusive")
        self.assertEqual(status["allergens"],[])

    def test_recall_precedes_any_model_or_label(self):
        guards.suspend(self.conn,{"batch":"PN-3","notice":"QA-90","reason":"manual recall"},"admin")
        meal=routes.slot(self.conn,"A123")
        lot=recipes.batch(self.conn,"PN-3")
        self.assertEqual(guards.check(self.conn,meal,lot,40),("sales_stopped",None))
        self.assertEqual(guards.status(self.conn,{"dish":"peanut"},"operator")["epoch"],1)

    def test_dietary_revision_carries_new_attestation(self):
        result=guards.revise_diet(self.conn,{"slot":"A123","version":2,"allergens":["milk"],"dietitian":"nic"},"admin")
        self.assertEqual(result["version"],3)
        data=guards.attached_diet(self.conn,{"slot":"A123"},"admin")
        self.assertEqual(data["allergens"],["milk"])
        self.assertEqual(data["attestation"],{"version":3,"dietitian":"nic"})

    def test_expiration_uses_serving_time_not_query_time(self):
        body={**self.data["batches"][0],"batch":"PK-E","until":60}
        recipes.add_batch(self.conn,body,"operator")
        condition=guards.check(self.conn,routes.slot(self.conn,"A123"),recipes.batch(self.conn,"PK-E"),40)
        self.assertEqual(condition,("expires_in_transit",None))
        self.assertEqual(recipes.batch(self.conn,"PK-E")["available"],8)

    def test_version_conflict_leaves_declaration_intact(self):
        bad={"dish":"pumpkin","expected":0,"allergens":["egg"],"quality":"verified","proof":"conflict","laboratory":"other"}
        self.assertEqual(self.rejects(guards.advertise,bad,409),"declaration_changed")
        current=guards.status(self.conn,{"dish":"pumpkin"},"operator")
        self.assertEqual(current["epoch"],1)
        self.assertEqual(current["allergens"],[])

    def test_transit_mode_is_checked_after_clearance(self):
        self.conn.execute("UPDATE delivery_route SET transport='cold' WHERE code='YT8'")
        meal=routes.slot(self.conn,"A123")
        checked=guards.check(self.conn,meal,recipes.batch(self.conn,"PK-10"),40)
        self.assertEqual(checked,("wrong_temperature",1))
        self.assertEqual(guards.restrictions(self.conn,"A123"),{"peanut"})

    def test_risk_query_sees_diet_restriction_at_requested_epoch(self):
        request={"slot":"A123","batch":"PN-3","at":40}
        result=guards.check_batch_for_slot(self.conn,request,"operator")
        self.assertFalse(result["eligible"])
        self.assertEqual(result["blocked_by"],"allergen_conflict")
        self.assertEqual(result["slot_version"],2)
        self.assertIsNone(guards.stop_order(self.conn,{"batch":"PN-3"},"operator")["stop"])
