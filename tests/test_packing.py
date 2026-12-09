"""代餐预留及确认验证。"""
from domain import routes, recipes, guards, fusion, packing
from tests.setup_case import Scenario


class PackingTests(Scenario):
    def test_confirmed_servings_debit_available_stock(self):
        from domain.seed import selection
        result=fusion.rank(self.conn,self.data["request"],"viewer")
        request=selection(result,self.data["request"],"RUN-2")
        receipt=packing.reserve(self.conn,request,"operator")
        self.assertEqual(receipt["portions"],4)
        self.assertEqual(receipt["declaration"],1)
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],4)
        signed=packing.fulfill(self.conn,{"reference":"RUN-2","at":41,"chef":"x"},"operator")
        self.assertEqual(signed["state"],"packed")
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],4)

    def test_recall_blocks_pack_and_release_returns_inventory(self):
        from domain.seed import selection
        r=fusion.rank(self.conn,self.data["request"],"viewer")
        packing.reserve(self.conn,selection(r,self.data["request"],"RUN-2"),"operator")
        guards.suspend(self.conn,{"batch":"PK-10","notice":"S1","reason":"manufacturer recall"},"admin")
        payload={"reference":"RUN-2","at":41,"chef":"l"}
        self.assertEqual(self.rejects(packing.fulfill,payload,409),"sales_stopped")
        row=packing.release(self.conn,payload,"operator")
        self.assertEqual(row["state"],"released")
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],8)
        self.assertEqual(fusion.rank(self.conn,self.data["request"],"viewer")["state"],"contact_kitchen")

    def test_recipe_revision_invalidates_existing_reservation(self):
        from domain.seed import selection
        r=fusion.rank(self.conn,self.data["request"],"viewer")
        packing.reserve(self.conn,selection(r,self.data["request"],"RUN-2"),"operator")
        payload={"dish":"pumpkin","allergens":[],"expected":1,"quality":"verified","proof":"second","laboratory":"lab"}
        guards.advertise(self.conn,payload,"admin")
        refreshed=packing.verify(self.conn,{"reference":"RUN-2","at":41},"operator")
        self.assertEqual(refreshed["condition"],"declaration_changed")
        self.assertEqual(refreshed["receipt"]["declaration"],1)
        self.assertEqual(packing.open_receipts(self.conn,{"slot":"A123","at":41},"operator")["pending"],[refreshed])

    def test_rejects_stale_warehouse_version_without_debit(self):
        from domain.seed import selection
        r=fusion.rank(self.conn,self.data["request"],"viewer")
        request=selection(r,self.data["request"],"RUN-2")
        recipes.adjust(self.conn,{"batch":"PK-10","version":1,"available":5,"reason":"collision"},"operator")
        self.assertEqual(self.rejects(packing.reserve,request,409),"batch_changed")
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],5)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM reservation").fetchone()[0],0)

    def test_stale_meal_version_overrides_a_valid_candidate(self):
        from domain.seed import selection
        result=fusion.rank(self.conn,self.data["request"],"viewer")
        request=selection(result,self.data["request"],"RUN-2")
        routes.move_cutoff(self.conn,{"slot":"A123","at":31,"cutoff":45,"version":2},"operator")
        self.assertEqual(self.rejects(packing.reserve,request,409),"slot_changed")
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],8)

    def test_reservation_refuses_unrelated_batch_even_if_safe(self):
        from domain.seed import selection
        unrelated={**self.data["dishes"][0],"dish":"bread","family":"bread","labels":["pastry"]}
        recipes.register(self.conn,unrelated,"operator")
        recipes.add_batch(self.conn,{**self.data["batches"][0],"dish":"bread","batch":"BR-2"},"operator")
        guards.advertise(self.conn,{"dish":"bread","allergens":[],"expected":0,"proof":"B1","quality":"verified",
                                   "laboratory":"sample lab"},"admin")
        ranked=fusion.rank(self.conn,self.data["request"],"viewer")
        outgoing={**selection(ranked,self.data["request"],"RUN-3"),"batch":"BR-2"}
        self.assertEqual(self.rejects(packing.reserve,outgoing,409),"not_recalled")
        self.assertEqual(recipes.batch(self.conn,"BR-2")["available"],8)

    def test_packed_receipt_is_terminal(self):
        from domain.seed import selection
        ranked=fusion.rank(self.conn,self.data["request"],"viewer")
        packing.reserve(self.conn,selection(ranked,self.data["request"],"RUN-2"),"operator")
        packed=packing.fulfill(self.conn,{"reference":"RUN-2","at":41,"chef":"x"},"operator")
        self.assertEqual(packed["packed_by"],"x")
        self.assertEqual(self.rejects(packing.release,{"reference":"RUN-2"},409),"reservation_closed")
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],4)

    def test_audit_of_dispatched_batch_counts_only_signed_pack(self):
        from domain.seed import selection
        candidate=fusion.rank(self.conn,self.data["request"],"viewer")
        sent=selection(candidate,self.data["request"],"TRACE-10")
        packing.reserve(self.conn,sent,"operator")
        packing.fulfill(self.conn,{"reference":"TRACE-10","at":43,"chef":"ming"},"operator")
        result=packing.batch_dispatch_report(self.conn,{"batch":"PK-10"},"operator")
        self.assertEqual(result["portions"],{"held":0,"packed":4,"released":0})
        self.assertEqual(result["receipts"][0]["reference"],"TRACE-10")
        self.assertIsNone(result["sale_stop"])
