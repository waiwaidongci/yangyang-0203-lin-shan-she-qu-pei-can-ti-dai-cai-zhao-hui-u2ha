"""Fuse menu and supply retrieval, then enforce meal safety gates."""
from collections import Counter,defaultdict

from domain import guards,recipes,routes
from runtime.errors import BusinessError

def recommend_link(conn,body,role):
    pivot=recipes.require(conn,routes.string(body,"from"))
    pick=recipes.require(conn,routes.string(body,"to"))
    if pivot["code"]==pick["code"]:
        raise BusinessError("Substitution needs a distinct recipe",422,code="self_replacement")
    if pivot["texture"]!=pick["texture"]:
        raise BusinessError("Texture mismatch cannot be a planned fallback",422,code="texture_link")
    conn.execute("INSERT INTO substitute VALUES (?,?,?,?,1)",
                 (pivot["code"],pick["code"],routes.integer(body,"priority",1,100),routes.string(body,"chef")))
    return {"original":pivot["code"],"replacement":pick["code"],"state":"approved"}

def remove_link(conn,body,role):
    pivot=recipes.require(conn,routes.string(body,"from"))
    pick=recipes.require(conn,routes.string(body,"to"))
    changed=conn.execute("UPDATE substitute SET active=0 WHERE from_dish=? AND to_dish=? AND active=1",
                         (pivot["code"],pick["code"])).rowcount
    if not changed:
        raise BusinessError("Substitution link unavailable",404,code="unknown_link")
    return {"from":pivot["code"],"to":pick["code"],"state":"withdrawn"}

def channel_ids(conn,original,meal):
    a=original["code"]
    queries={
        "family":("SELECT code FROM dish WHERE family=? AND code<>? ORDER BY code",(original["family"],a)),
        "chef":("SELECT to_dish FROM substitute WHERE from_dish=? AND active=1 ORDER BY priority DESC,to_dish",(a,)),
        "labels":("""
            SELECT other.dish FROM dish_label other JOIN dish_label origin ON origin.label=other.label
            WHERE origin.dish=? AND other.dish<>?
            GROUP BY other.dish ORDER BY count(*) DESC,other.dish
        """,(a,a)),
        "ready":("""
            SELECT b.dish FROM batch b JOIN dish d ON b.dish=d.code
            WHERE b.ready<=? AND b.expires>? AND d.code<>? AND d.texture=? AND b.available>0
              AND d.family=?
            GROUP BY b.dish ORDER BY min(b.expires),b.dish
        """,(meal["cutoff"],meal["meal_at"],a,meal["texture"],original["family"])),
    }
    return {key:[r[0] for r in conn.execute(sql,binds).fetchmany(50)] for key,(sql,binds) in queries.items()}

def aggregate(channels):
    fused=defaultdict(float)
    origins=defaultdict(set)
    for channel, candidates in channels.items():
        for rank,dish in enumerate(dict.fromkeys(candidates),1):
            fused[dish]+=1 / (20+rank)
            origins[dish].add(channel)
    return sorted(fused,key=lambda key:(-fused[key],key)), fused, origins

def rank(conn,body,role):
    meal=routes.slot(conn,routes.string(body,"slot"))
    when=routes.integer(body,"at")
    routes.check_clock(meal,when)
    original=recipes.require(conn,routes.string(body,"dish"))
    channels=channel_ids(conn,original,meal)
    ids,scores,origins=aggregate(channels)
    rejects=Counter()
    suggestions=[]
    for dish in ids:
        lots=conn.execute("SELECT * FROM batch WHERE dish=? ORDER BY expires,id LIMIT 40",(dish,))
        for lot in lots:
            denial,proof=guards.check(conn,meal,lot,when)
            if denial:
                rejects[denial]+=1
            elif lot["available"]<meal["seniors"]:
                rejects["short_inventory"]+=1
            else:
                suggestions.append({"dish":dish,"batch":lot["id"],"score":round(scores[dish],8),
                                    "from_channels":sorted(origins[dish]),"declaration":proof,
                                    "batch_version":lot["version"],"expires":lot["expires"]})
    suggestions.sort(key=lambda row:(-row["score"],row["expires"],row["batch"]))
    return {"slot":meal["code"],"slot_version":meal["version"],"servings":meal["seniors"],
            "suggestions":suggestions[:12],"suppressed":dict(rejects),
                "candidate_dishes":len(ids),
                "eligible_batches":len(suggestions),
                "matched_channels":[name for name, keys in channels.items() if keys],
            "state":"available" if suggestions else "contact_kitchen"}

def link_history(conn,body,role):
    item=recipes.require(conn,routes.string(body,"dish"))
    rows=conn.execute(
        "SELECT to_dish,chef,active,priority FROM substitute WHERE from_dish=? ORDER BY priority DESC,to_dish",
        (item["code"],),
    )
    return {"dish":item["code"],"links":[dict(row) for row in rows]}


def explain(conn,body,role):
    meal=routes.slot(conn,routes.string(body,"slot"))
    routes.check_clock(meal,routes.integer(body,"at"))
    original=recipes.require(conn,routes.string(body,"dish"))
    pick=recipes.require(conn,routes.string(body,"replacement"))
    channels=channel_ids(conn,original,meal)
    rank_at={}
    for name,keys in channels.items():
        if pick["code"] in keys:
            rank_at[name]=keys.index(pick["code"])+1
    order,weight,provenance=aggregate(channels)
    candidates=[
        guard_lot(conn,meal,lot,body["at"])
        for lot in conn.execute("SELECT * FROM batch WHERE dish=? ORDER BY expires,id",(pick["code"],))
    ]
    return {"original":original["code"],"replacement":pick["code"],"position":order.index(pick["code"])+1
            if pick["code"] in order else None,"sources":rank_at,"score":round(weight.get(pick["code"],0),8),
            "provenance":sorted(provenance.get(pick["code"],())),"lots":candidates}


def guard_lot(conn,meal,lot,when):
    reason,epoch=guards.check(conn,meal,lot,when)
    if not reason and lot["available"]<meal["seniors"]:
        reason="short_inventory"
    return {"batch":lot["id"],"blocked_by":reason,"declaration":epoch,"available":lot["available"]}
