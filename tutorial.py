"""Conservative tutorial decisions based on observed quest and NPC text."""
import math
import re


def normalize(text):
    return " ".join(re.sub(r"\{[0-9a-fA-F]{6,8}\}", "", str(text or "")).casefold().replace('"', "'").replace("«", "'").replace("»", "'").split())


SLAVA_TASKS = {"подойти к дяде славе", "вернуться к дяде славе"}
KIOSK_HINT_INTERFACE = 87
KIOSK_FOOD_HINT_ID = 23
WALK_TASKS = SLAVA_TASKS | {
    "перекусить в уличном киоске",
    "подойти к парковке автомобилей",
    "войти в магазин '24/7'",
    "выйти из магазина '24/7'",
    "войти в шахту",
    "переодеться в рабочую форму",
    "уволиться с работы и сдать форму",
    "выйти из шахты",
}


def npc_answer(task, name, choices):
    if normalize(task) not in SLAVA_TASKS or normalize(name) != "дядя слава | обучение":
        return None
    if not isinstance(choices, (list, tuple)) or len(choices) != 1:
        return None
    button = choices[0]
    if isinstance(button, dict) and normalize(button.get("text")) == "хорошо" and type(button.get("key")) is int and button["key"] >= 0:
        return button["key"]
    return None


def walk_target(task, checkpoint, position, sync_state, frozen):
    if normalize(task) not in WALK_TASKS or sync_state != "onfoot" or frozen is True:
        return None
    if not isinstance(checkpoint, (tuple, list)) or len(checkpoint) < 3 or not isinstance(position, (tuple, list)) or len(position) != 3:
        return None
    point = tuple(checkpoint[:3])
    if not all(type(v) in (float, int) and math.isfinite(v) for v in (*position, *point)):
        return None
    distance = math.dist(position, point)
    max_distance = 100 if normalize(task) == "вернуться к дяде славе" else 40
    if not 1.0 < distance <= max_distance or abs(position[2] - point[2]) > 4:
        return None
    return point


def slava_marker(icons, labels):
    """Find a unique server marker corroborated by the named NPC's 3D label."""
    matches = [label["position"] for label in labels
               if normalize(label["text"]) == "дядя слава подойдите для взаимодействия"]
    if len(matches) != 1:
        return None
    candidates = []
    for marker in icons.values():
        if marker.get("type") != 85 or marker.get("style") != 0:
            continue
        point = marker.get("position")
        if not isinstance(point, (tuple, list)) or len(point) != 3:
            continue
        if not all(type(v) in (float, int) and math.isfinite(v) for v in point):
            continue
        if math.dist(point, matches[0]) <= 4:
            candidates.append(point)
    if len(candidates) != 1:
        return None
    return candidates[0], matches[0]


def slava_map_target(task, icons, labels, position, sync_state, frozen):
    if normalize(task) not in SLAVA_TASKS:
        return None
    match = slava_marker(icons, labels)
    if match is None:
        return None
    marker, label = match
    # Test the marker itself on the first approach; preserve the return route.
    target = marker if normalize(task) == "подойти к дяде славе" else (label[0], label[1], marker[2])
    return walk_target(task, target, position, sync_state, frozen)


def slava_return_target(task, icons, labels, position, sync_state, frozen, previous_point=None):
    """Prefer a live NPC marker; if its label is out of range, match the
    current marker to the NPC point confirmed earlier in this session."""
    if normalize(task) != "вернуться к дяде славе":
        return None
    match = slava_marker(icons, labels)
    if match is not None:
        return walk_target(task, match[0], position, sync_state, frozen)
    if not isinstance(previous_point, (tuple, list)) or len(previous_point) != 3:
        return None
    if not all(type(v) in (int, float) and math.isfinite(v) for v in previous_point):
        return None
    candidates = []
    for marker in icons.values():
        point = marker.get("position")
        if (marker.get("type") == 85 and marker.get("style") == 0
                and isinstance(point, (tuple, list)) and len(point) == 3
                and all(type(v) in (int, float) and math.isfinite(v) for v in point)
                and math.dist(previous_point, point) <= 4):
            candidates.append(point)
    return walk_target(task, candidates[0], position, sync_state, frozen) if len(candidates) == 1 else None


def slava_interaction_ready(task, icons, labels, position):
    """Require the named NPC and a corroborating marker for both visits."""
    if normalize(task) not in SLAVA_TASKS:
        return False
    match = slava_marker(icons, labels)
    if match is None:
        return False
    point = match[0]
    if not isinstance(position, (tuple, list)) or len(position) != 3:
        return False
    if not all(type(v) in (float, int) and math.isfinite(v) for v in position):
        return False
    return math.dist(position, point) <= 1.0


def kiosk_marker(task, icons, pickups):
    """Match the observed kiosk marker with a unique live pickup."""
    if normalize(task) != "перекусить в уличном киоске":
        return None
    matches = []
    for marker in icons.values():
        if marker.get("type") != 85 or marker.get("style") != 0:
            continue
        point = marker.get("position")
        if not isinstance(point, (tuple, list)) or len(point) != 3:
            continue
        if not all(type(v) in (float, int) and math.isfinite(v) for v in point):
            continue
        for pickup_id, pickup in pickups.items():
            if type(pickup_id) is not int or pickup_id < 0:
                continue
            if pickup.get("model_id") != 19132 or pickup.get("spawn_type") != 23:
                continue
            location = tuple(pickup.get(axis) for axis in ("x", "y", "z"))
            if not all(type(v) in (float, int) and math.isfinite(v) for v in location):
                continue
            if math.dist(point, location) <= 0.05:
                matches.append((pickup_id, tuple(point), location))
    return matches[0] if len(matches) == 1 else None


def kiosk_reopen_marker(task, confirmed, pickups, *, native_interaction=False):
    """Reuse a confirmed kiosk location for a retry of the native action."""
    if normalize(task) != "перекусить в уличном киоске":
        return None
    if not isinstance(confirmed, (list, tuple)) or len(confirmed) != 3:
        return None
    pickup_id, marker, old_location = confirmed
    if type(pickup_id) is not int or pickup_id < 0:
        return None
    if not isinstance(pickups, dict):
        return None
    if pickup_id not in pickups and native_interaction:
        # The server can remove the kiosk pickup when it opens the food hint.
        # The native interaction sends a fixed action ID, independent of the pickup ID.
        location = old_location
    else:
        pickup = pickups.get(pickup_id)
        if not isinstance(pickup, dict):
            return None
        if pickup.get("model_id") != 19132 or pickup.get("spawn_type") != 23:
            return None
        location = tuple(pickup.get(axis) for axis in ("x", "y", "z"))
    for point in (marker, old_location, location):
        if not isinstance(point, (list, tuple)) or len(point) != 3:
            return None
        if not all(type(v) in (float, int) and math.isfinite(v) for v in point):
            return None
    if math.dist(marker, location) > 0.05 or math.dist(old_location, location) > 0.05:
        return None
    return pickup_id, tuple(marker), tuple(location)


def kiosk_hint_update(data):
    """Recognize the Food modal in client-jsons.zip's modals.json."""
    hint_id = data.get("id")
    is_food_hint = type(hint_id) is int and hint_id == KIOSK_FOOD_HINT_ID
    if data.get("o") == 1:
        return "open" if is_food_hint else None
    if data.get("c") == 1 and ("id" not in data or is_food_hint):
        return "close"
    return None


def parking_marker(task, icons, previous_slava=None):
    """Find a unique live parking quest marker, excluding the previous NPC."""
    if normalize(task) != "подойти к парковке автомобилей":
        return None
    if not isinstance(icons, dict):
        return None
    candidates = []
    for marker in icons.values():
        if not isinstance(marker, dict) or marker.get("type") != 85 or marker.get("style") != 0:
            continue
        point = marker.get("position")
        if not isinstance(point, (tuple, list)) or len(point) != 3:
            continue
        if not all(type(v) in (float, int) and math.isfinite(v) for v in point):
            continue
        candidates.append(tuple(point))
    if len(candidates) != 1:
        return None
    point = candidates[0]
    if (isinstance(previous_slava, (tuple, list)) and len(previous_slava) == 3
            and all(type(v) in (float, int) and math.isfinite(v) for v in previous_slava)
            and math.dist(previous_slava, point) <= 4):
        return None  # The old NPC marker may still be visible.
    return point


def parking_map_target(task, icons, position, sync_state, frozen, previous_slava=None):
    """Use a unique nearby live parking quest marker, never recorded coordinates."""
    return walk_target(task, parking_marker(task, icons, previous_slava), position, sync_state, frozen)


def parking_interaction_ready(task, icons, position, previous_slava=None):
    """Require the current quest and arrival at its unique live marker."""
    point = parking_marker(task, icons, previous_slava)
    return (point is not None and isinstance(position, (list, tuple))
            and len(position) == 3
            and all(type(v) in (float, int) and math.isfinite(v) for v in position)
            and math.dist(position, point) <= 1.0)
