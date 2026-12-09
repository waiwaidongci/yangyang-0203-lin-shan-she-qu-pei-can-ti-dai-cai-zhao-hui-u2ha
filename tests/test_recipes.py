"""菜品凭证和出餐批验证。"""
from domain import routes, recipes, guards, fusion, packing
from tests.setup_case import Scenario


class RecipesTests(Scenario):
    def test_labels_and_inventory_are_versioned_separately(self):
        status=recipes.inventory(self.conn,{"dish":"pumpkin"},"viewer")
        self.assertEqual(status["labels"],["porridge"])
        self.assertEqual(status["batches"][0]["id"],"PK-10")
        self.assertEqual(status["batches"][0]["available"],8)
        self.assertEqual(status["batches"][0]["version"],1)

    def test_inventory_adjustment_tracks_disposal(self):
        updated=recipes.adjust(self.conn,{"batch":"PK-10","version":1,"available":6,"reason":"spilled"},"operator")
        self.assertEqual(updated["version"],2)
        self.assertEqual(updated["available"],6)
        self.assertEqual(recipes.disposal_report(self.conn,{"batch":"PK-10"},"operator")["disposals"],
                         [{"version":2,"removed":2,"reason":"spilled"}])

    def test_adjustment_does_not_restore_count(self):
        recipes.adjust(self.conn,{"batch":"PK-10","version":1,"available":6,"reason":"spilled"},"operator")
        request={"batch":"PK-10","version":2,"available":7,"reason":"found one"}
        self.assertEqual(self.rejects(recipes.adjust,request,422),"invalid_adjustment")
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],6)
        self.assertEqual(len(recipes.disposal_report(self.conn,{"batch":"PK-10"},"operator")["disposals"]),1)

    def test_reject_batch_ending_before_ready(self):
        broken={**self.data["batches"][0],"batch":"new","until":31}
        self.assertEqual(self.rejects(recipes.add_batch,broken,422),"bad_batch_window")
        inv=recipes.inventory(self.conn,{"dish":"pumpkin"},"viewer")
        self.assertEqual([row["id"] for row in inv["batches"]],["PK-10"])

    def test_unknown_recipe_cannot_enter_shipping(self):
        broken={**self.data["batches"][0],"batch":"new","dish":"oats"}
        self.assertEqual(self.rejects(recipes.add_batch,broken,404),"unknown_dish")
        self.assertEqual(self.rejects(recipes.inventory,{"dish":"oats"},404),"unknown_dish")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM batch").fetchone()[0],3)

    def test_recipe_records_do_not_accept_free_text_as_label_list(self):
        broken={**self.data["dishes"][0],"dish":"new","labels":"porridge"}
        self.assertEqual(self.rejects(recipes.register,broken,400),"invalid_list")
        b={**broken,"labels":[" breakfast-space"]}
        self.assertEqual(self.rejects(recipes.register,b,400),"invalid_tag")
        self.assertEqual(self.rejects(recipes.inventory,{"dish":"new"},404),"unknown_dish")

    def test_stale_disposal_request_cannot_reduce_stock_twice(self):
        request={"batch":"PK-10","version":1,"available":4,"reason":"discard"}
        recipes.adjust(self.conn,request,"operator")
        self.assertEqual(self.rejects(recipes.adjust,request,409),"batch_changed")
        self.assertEqual(recipes.batch(self.conn,"PK-10")["available"],4)
        self.assertEqual(recipes.disposal_report(self.conn,{"batch":"PK-10"},"operator")["disposals"][0]["removed"],4)

    def test_available_inventory_window_excludes_expired_batches(self):
        request={"dish":"pumpkin","ready_by":50,"service_at":80}
        expired=recipes.window_report(self.conn,request,"operator")
        self.assertEqual(expired["physical_portions"],0)
        active=recipes.window_report(self.conn,{**request,"service_at":79},"operator")
        self.assertEqual(active["physical_portions"],8)
        self.assertEqual(active["batches"][0]["expires"],80)
