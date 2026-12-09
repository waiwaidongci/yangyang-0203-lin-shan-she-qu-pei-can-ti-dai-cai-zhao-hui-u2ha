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

VERDICT_CTE = """
WITH latest_decl AS (
    SELECT d.dish AS dish, d.epoch AS epoch, d.quality AS quality
    FROM declaration d
    JOIN (SELECT dish, MAX(epoch) AS epoch FROM declaration GROUP BY dish) m
      ON m.dish = d.dish AND m.epoch = d.epoch
),
diet_hit AS (
    SELECT i.dish AS dish, i.epoch AS epoch, COUNT(*) AS hits
    FROM ingredient i
    JOIN slot_allergen s ON s.allergen = i.allergen AND s.slot = :slot
    JOIN latest_decl ld ON ld.dish = i.dish AND ld.epoch = i.epoch
    GROUP BY i.dish, i.epoch
)
"""

VERDICT_CASE = """
CASE
  WHEN ss.batch IS NOT NULL THEN 'sales_stopped'
  WHEN b.ready >= :cutoff THEN 'not_ready_at_pack'
  WHEN b.expires <= :meal_at THEN 'expires_in_transit'
  WHEN ld.epoch IS NULL OR ld.quality <> 'verified' THEN 'missing_verified_declaration'
  WHEN COALESCE(dh.hits, 0) > 0 THEN 'allergen_conflict'
  WHEN d.texture <> :texture THEN 'wrong_texture'
  WHEN d.transport <> :transport THEN 'wrong_temperature'
  WHEN b.available < :servings THEN 'short_inventory'
  ELSE NULL
END
"""

VERDICT_FROM = """
FROM batch b
JOIN dish d ON d.code = b.dish
LEFT JOIN sales_stop ss ON ss.batch = b.id
LEFT JOIN latest_decl ld ON ld.dish = b.dish
LEFT JOIN diet_hit dh ON dh.dish = b.dish AND dh.epoch = ld.epoch
WHERE b.dish IN ({marks})
"""

COUNT_VERDICTS_SQL = (
    VERDICT_CTE
    + "SELECT blocked_by, COUNT(*) AS n FROM ("
    + "SELECT " + VERDICT_CASE + " AS blocked_by "
    + VERDICT_FROM
    + ") GROUP BY blocked_by"
)

TOP_VERDICTS_SQL = (
    VERDICT_CTE
    + """
SELECT batch,dish,expires,version,declaration,available FROM (
  SELECT b.id AS batch,b.dish AS dish,b.expires AS expires,b.version AS version,
         ld.epoch AS declaration,b.available AS available,
         CASE b.dish {score_cases} END AS score8,
         """ + VERDICT_CASE + """ AS blocked_by
  """ + VERDICT_FROM
    + """
) WHERE blocked_by IS NULL
ORDER BY score8 DESC, expires ASC, batch ASC
LIMIT 12
"""
)

def build_report(conn,meal,original,when):
    """Fuse channels and verdict every batch of every candidate dish.

    Late-registered expired lots are counted as rejections instead of crowding a
    qualified lot out of a ``LIMIT`` scan. The ordered CASE reproduces the gate
    precedence of :func:`domain.guards.check`. Rejection counts and the top twelve
    ranked lots are computed inside SQLite, so a 4000-batch inventory only returns
    aggregate rows and twelve suggestions to Python.
    """
    channels=channel_ids(conn,original,meal)
    ids,scores,origins=aggregate(channels)
    rejects=Counter()
    suggestions=[]
    eligible_count=0
    if ids:
        marks=",".join(f":d{index}" for index in range(len(ids)))
        params={"slot":meal["code"],"cutoff":meal["cutoff"],"meal_at":meal["meal_at"],
                "texture":meal["texture"],"transport":routes.transport_for(conn,meal),
                "servings":meal["seniors"]}
        params.update({f"d{index}":code for index,code in enumerate(ids)})
        for row in conn.execute(COUNT_VERDICTS_SQL.format(marks=marks),params):
            if row["blocked_by"] is None:
                eligible_count=row["n"]
            else:
                rejects[row["blocked_by"]]=row["n"]
        score_params=dict(params)
        score_cases=" ".join(f"WHEN :s{index} THEN :v{index}" for index in range(len(ids)))
        score_params.update({f"s{index}":code for index,code in enumerate(ids)})
        score_params.update({f"v{index}":round(scores[code],8) for index,code in enumerate(ids)})
        channels_by_dish={dish:sorted(origins[dish]) for dish in ids}
        for lot in conn.execute(
                TOP_VERDICTS_SQL.format(marks=marks,score_cases=score_cases),score_params):
            dish=lot["dish"]
            suggestions.append({
                "dish":dish,"batch":lot["batch"],"score":round(scores[dish],8),
                "from_channels":channels_by_dish[dish],"declaration":lot["declaration"],
                "batch_version":lot["version"],"expires":lot["expires"],
                "available":lot["available"],"portions":meal["seniors"]})
    return {"slot":meal["code"],"slot_version":meal["version"],"servings":meal["seniors"],
            "suggestions":suggestions,"suppressed":dict(rejects),
            "candidate_dishes":len(ids),
            "eligible_batches":eligible_count,
            "matched_channels":[name for name,keys in channels.items() if keys],
            "state":"available" if suggestions else "contact_kitchen",
            "channels":channels,"scores":scores,"origins":origins}

def rank(conn,body,role):
    meal=routes.slot(conn,routes.string(body,"slot"))
    when=routes.integer(body,"at")
    routes.check_clock(meal,when)
    original=recipes.require(conn,routes.string(body,"dish"))
    report=build_report(conn,meal,original,when)
    return {"slot":report["slot"],"slot_version":report["slot_version"],"servings":report["servings"],
            "suggestions":report["suggestions"][:12],"suppressed":report["suppressed"],
            "candidate_dishes":report["candidate_dishes"],
            "eligible_batches":report["eligible_batches"],
            "matched_channels":report["matched_channels"],
            "state":report["state"]}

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
    lots=conn.execute("SELECT * FROM batch WHERE dish=? ORDER BY expires,id",(pick["code"],)).fetchall()
    gate=guards.GateContext(conn,meal,[pick["code"]])
    candidates=[guard_lot(meal,lot,guards.evaluate(meal,lot,gate)) for lot in lots]
    return {"original":original["code"],"replacement":pick["code"],"position":order.index(pick["code"])+1
            if pick["code"] in order else None,"sources":rank_at,"score":round(weight.get(pick["code"],0),8),
            "provenance":sorted(provenance.get(pick["code"],())),"lots":candidates}


def guard_lot(meal,lot,verdict):
    reason,epoch=verdict
    if not reason and lot["available"]<meal["seniors"]:
        reason="short_inventory"
    return {"batch":lot["id"],"blocked_by":reason,"declaration":epoch,"available":lot["available"]}
