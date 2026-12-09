"""载入现场样例并在独立数据库重放业务。"""
import json
from pathlib import Path

from domain import routes, recipes, guards, fusion, packing
from runtime import dispatch
from runtime.errors import BusinessError

DATA = Path(__file__).resolve().parents[1] / "fixtures" / "meal-fallback.json"

def samples():
    return json.loads(DATA.read_text(encoding="utf-8"))


def seed(conn):
    ready=conn.execute("SELECT 1 FROM meal_slot WHERE code=?",("A123",)).fetchone()
    if ready:
        return {"route":"YT8","seed_slot":"A123"}
    data=samples()
    routes.add_route(conn,data["route"],"admin")
    routes.add_slot(conn,data["slot"],"operator")
    for dish in data["dishes"]:
        recipes.register(conn,dish,"operator")
    for item in data["batches"]:
        recipes.add_batch(conn,item,"operator")
    for dish,marker,quality in (("pumpkin",[],"verified"),("peanut",["peanut"],"verified"),("taro",[],"inconclusive")):
        guards.advertise(conn,{"dish":dish,"allergens":marker,"expected":0,"quality":quality,
                              "proof":f"ingredient-note-{dish}","laboratory":"boring-street-lab"},"admin")
    guards.revise_diet(conn,data["diet"],"admin")
    fusion.recommend_link(conn,{"from":"congee","to":"pumpkin","priority":90,"chef":"yan"},"operator")
    return {"route":"YT8","seed_slot":"A123"}

def selection(result,request,reference):
    first=result["suggestions"][0]
    return {**request,"reference":reference,"slot_version":result["slot_version"],
            "batch":first["batch"],"batch_version":first["batch_version"],"declaration":first["declaration"]}

def demo(conn):
    data=samples()
    candidates=fusion.rank(conn,data["request"],"viewer")
    reserved=packing.reserve(conn,selection(candidates,data["request"],"MEAL-200"),"operator")
    guards.suspend(conn,{"batch":"PK-10","notice":"LINE-41","reason":"supplier recall"},"admin")
    status=packing.verify(conn,{"reference":"MEAL-200","at":41},"operator")
    reranked=fusion.rank(conn,data["request"],"viewer")
    return {"initial":candidates,"reserved":reserved,"after_stop":status,"fallback":reranked}
