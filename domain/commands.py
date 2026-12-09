"邻膳 · 社区配餐替代菜召回操作入口。"
from domain import routes, recipes, guards, fusion, packing

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    "route-packing-load": (routes.packing_load, ALL),
    "current-slot": (routes.current_slot, ALL),
    "inventory-window": (recipes.window_report, TEAM),
    "check-packing-risk": (guards.check_batch_for_slot, TEAM),
    "stop-order": (guards.stop_order, TEAM),
    "explain-substitute": (fusion.explain, TEAM),
    "batch-dispatch-audit": (packing.batch_dispatch_report, TEAM),
    'register-route': (routes.add_route, ADMIN),
    'register-meal-slot': (routes.add_slot, TEAM),
    'revise-cutoff': (routes.move_cutoff, TEAM),
    'route-slots': (routes.list_route, ALL),
    'register-dish': (recipes.register, TEAM),
    'receive-portion-batch': (recipes.add_batch, TEAM),
    'record-waste': (recipes.adjust, TEAM),
    'dish-inventory': (recipes.inventory, ALL),
    'batch-waste': (recipes.disposal_report, TEAM),
    'approve-declaration': (guards.advertise, ADMIN),
    'revise-diet': (guards.revise_diet, ADMIN),
    'stop-sales': (guards.suspend, ADMIN),
    'declaration-status': (guards.status, TEAM),
    'meal-allergens': (guards.attached_diet, TEAM),
    'approve-substitute': (fusion.recommend_link, TEAM),
    'remove-substitute': (fusion.remove_link, TEAM),
    'recall-substitutions': (fusion.rank, ALL),
    'approved-substitutes': (fusion.link_history, ALL),
    'reserve-substitution': (packing.reserve, TEAM),
    'release-substitution': (packing.release, TEAM),
    'pack-substitution': (packing.fulfill, TEAM),
    'verify-substitution': (packing.verify, TEAM),
    'open-receipts': (packing.open_receipts, TEAM),
}

NO_REPLAY = frozenset({
    "route-packing-load", "current-slot", "inventory-window", "check-packing-risk",
    "stop-order", "explain-substitute", "batch-dispatch-audit",
    'route-slots',
    'dish-inventory',
    'batch-waste',
    'declaration-status',
    'meal-allergens',
    'recall-substitutions',
    'approved-substitutes',
    'reserve-substitution',
    'pack-substitution',
    'verify-substitution',
    'open-receipts',
})
