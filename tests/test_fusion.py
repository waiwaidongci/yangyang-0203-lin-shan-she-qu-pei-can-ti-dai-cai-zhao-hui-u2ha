"""多路代餐召回验证。"""
from domain import routes, recipes, guards, fusion, packing
from tests.setup_case import Scenario


class FusionTests(Scenario):
    def test_multi_source_retrieval_produces_provenance(self):
        result=fusion.rank(self.conn,self.data["request"],"viewer")
        self.assertEqual(result["slot_version"],2)
        self.assertEqual(len(result["suggestions"]),1)
        candidate=result["suggestions"][0]
        self.assertEqual(candidate["dish"],"pumpkin")
        self.assertEqual(candidate["from_channels"],["chef","family","labels","ready"])
        self.assertEqual(candidate["declaration"],1)

    def test_allergen_and_lab_rejections_are_separate(self):
        result=fusion.rank(self.conn,self.data["request"],"viewer")
        self.assertEqual(result["suppressed"],{"allergen_conflict":1,"missing_verified_declaration":1})
        self.assertNotIn("PN-3",[entry["batch"] for entry in result["suggestions"]])
        self.assertNotIn("TR-2",[entry["batch"] for entry in result["suggestions"]])

    def test_withdrawing_chef_approval_does_not_hide_other_channels(self):
        result=fusion.remove_link(self.conn,{"from":"congee","to":"pumpkin"},"operator")
        self.assertEqual(result["state"],"withdrawn")
        report=fusion.rank(self.conn,self.data["request"],"viewer")
        self.assertNotIn("chef",report["suggestions"][0]["from_channels"])
        self.assertIn("family",report["suggestions"][0]["from_channels"])

    def test_stock_shortage_asks_kitchen_for_manual_resolution(self):
        request={"batch":"PK-10","version":1,"available":2,"reason":"skipped servings"}
        recipes.adjust(self.conn,request,"operator")
        result=fusion.rank(self.conn,self.data["request"],"viewer")
        self.assertEqual(result["state"],"contact_kitchen")
        self.assertEqual(result["suggestions"],[])
        self.assertEqual(result["suppressed"]["short_inventory"],1)

    def test_candidate_not_counted_twice_in_one_channel(self):
        keys,weights,sources=fusion.aggregate({"family":["a","a","b"],"chef":["b"]})
        self.assertEqual(keys,["b","a"])
        self.assertEqual(sources["a"],{"family"})
        self.assertAlmostEqual(weights["a"],1/21)
        self.assertGreater(weights["b"],weights["a"])

    def test_replacement_cannot_be_itself(self):
        report=fusion.link_history(self.conn,{"dish":"congee"},"viewer")
        self.assertEqual(report["links"][0]["chef"],"yan")
        pair={"from":"congee","to":"congee","chef":"err","priority":50}
        self.assertEqual(self.rejects(fusion.recommend_link,pair,422),"self_replacement")
        self.assertEqual(fusion.link_history(self.conn,{"dish":"congee"},"viewer"),report)

    def test_batch_soonest_expiring_appears_first_at_same_rank(self):
        body={**self.data["batches"][0],"batch":"PK-S","until":65}
        recipes.add_batch(self.conn,body,"operator")
        result=fusion.rank(self.conn,self.data["request"],"viewer")
        self.assertEqual([item["batch"] for item in result["suggestions"]],["PK-S","PK-10"])
        self.assertEqual(result["suggestions"][0]["score"],result["suggestions"][1]["score"])

    def test_explanation_preserves_rejected_channel_evidence(self):
        request={**self.data["request"],"replacement":"peanut"}
        trace=fusion.explain(self.conn,request,"operator")
        self.assertEqual(trace["original"],"congee")
        self.assertIn("labels",trace["sources"])
        self.assertEqual(trace["lots"][0]["blocked_by"],"allergen_conflict")
        self.assertNotEqual(trace["score"],0)
