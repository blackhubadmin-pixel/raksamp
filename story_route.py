"""First 24/7 drive, sampled from the 74-byte position candidates in
PCAPdroid_13_дек._21_30_47.pcap, elapsed 85.978–140.9 seconds.
Only used by the existing authorized tutorial test mode; no network I/O here.
The recorded endpoint is the parking place outside the shop, not its interior.
"""
import math
import re
from tutorial import normalize

FIRST_SHOP_ROUTE = (
    (2750.61, -2419.57, 20.90),
    (2775.58, -2382.48, 21.03),
    (2785.22, -2353.32, 20.56),
    (2789.13, -2329.34, 19.20),
    (2790.83, -2260.66, 18.02),
    (2791.39, -2181.82, 18.01),
    (2784.76, -2162.64, 18.00),
    (2770.66, -2149.17, 18.48),
    (2759.98, -2144.90, 19.26),
    (2749.26, -2143.87, 20.23),
    (2719.00, -2148.43, 21.01),
    (2674.66, -2145.68, 21.07),
    (2604.15, -2150.76, 21.02),
    (2523.55, -2150.95, 21.02),
    (2442.08, -2151.11, 21.03),
    (2354.81, -2151.28, 21.03),
    (2267.76, -2151.43, 21.04),
    (2249.70, -2148.57, 21.04),
    (2237.06, -2139.44, 21.03),
    (2230.60, -2129.43, 21.04),
    (2228.96, -2121.99, 21.03),
    (2237.89, -2093.10, 21.04),
    (2239.42, -2078.17, 21.03),
    (2268.62, -2030.94, 21.07),
    (2299.14, -1947.53, 21.05),
    (2307.31, -1918.29, 21.04),
)


def first_shop_task(task):
    return normalize(task) in ("отправиться в магазин 24/7",
                               "отправиться в магазин '24/7'",
                               "отправьтесь в магазин 24/7",
                               "отправьтесь в магазин '24/7'")


# The call is visible at about 01:24 of 39074.mp4, near (2237,-2096,21).
# Point 22 is the closest sampled route point; live call events take precedence.
CALL_GATE_INDEX = 21
# Decoded and checksum-validated original capture: 135.751s, interface
# 114, {"c":1}, reliable (2), NOT reliable-ordered (3).
CALL_LINE_FINISHED = {"c": 1}


def finish_call_line(session):
    # Existing pinned sender profile supplies the observed reliability.
    return bool(session.send_json(114, dict(CALL_LINE_FINISHED),
                                  packet_name="interface_npc_dialog_response"))


def slava_call_type(data):
    if not isinstance(data, dict) or data.get("o") != 1:
        return None
    if normalize(data.get("h")) != "дядя слава" or normalize(data.get("b")) != "ответить":
        return None
    kind = data.get("t")
    return kind if type(kind) is int and 0 <= kind <= 255 else None


def valid_position(point):
    return isinstance(point, (tuple, list)) and len(point) == 3 and all(
        type(v) in (int, float) and math.isfinite(v) for v in point)


class FirstShopDrive:
    def __init__(self):
        self.reset()

    def reset(self):
        self.index = None
        self.pending = False
        self.failed = None
        self.call_type = None
        self.call_answered = False
        self.call_confirmed = False
        self.call_closed = False
        self.call_ack_reported = False
        self.call_line_end = None
        self.line_close_sent = False
        self.line_close_ack_reported = False
        self.call_quest_restored = False
        self.parking_target = None
        self.hud_hidden = False

    def observe_call(self, data):
        kind = slava_call_type(data)
        if kind is not None and not self.call_answered:
            self.call_type = kind
        elif isinstance(data, dict) and (data.get("c") == 1 or data.get("o") == 0):
            if self.call_answered:
                self.call_closed = True
            else:
                self.call_type = None

    def observe_quest(self, task):
        if first_shop_task(task):
            self.hud_hidden = False
            if self.call_answered:
                self.call_confirmed = True
                if self.line_close_sent and not self.call_quest_restored:
                    self.call_quest_restored = True
                    return True
        return False

    def observe_instruction(self, text, duration=None, now=None):
        """The recorded successful call permits driving while the NPC speaks."""
        if not self.call_answered or self.call_confirmed:
            return False
        text = normalize(text)
        if (text.startswith("дядя слава: алло!") and "аккуратней там за рулем" in text
                and "чтоб ни царапины" in text):
            self.call_confirmed = True
            if (type(duration) in (int, float) and math.isfinite(duration) and 0 < duration <= 60
                    and type(now) in (int, float) and math.isfinite(now)):
                self.call_line_end = now + duration
            return True
        if re.search(r'\b(?:не|нельзя|остановись|остановитесь|погоди|подожди)\b', text):
            return False
        if 'магазин' in text and re.search(r'\b(?:езжай|езжайте|поезжай|поезжайте|отправляйся|отправляйтесь|продолжай|продолжайте|ехать|отправиться)\b', text):
            self.call_confirmed = True
            return True
        return False

    def needs_line_close(self, now):
        return (self.call_line_end is not None and not self.line_close_sent
                and self.hud_hidden and now >= self.call_line_end)

    def observe_destination(self, point):
        """Require a newly issued live destination marker near the recorded shop."""
        if (self.call_answered and not self.call_confirmed and valid_position(point)
                and math.dist(point, FIRST_SHOP_ROUTE[-1]) <= 35):
            self.call_confirmed = True
            return True
        return False

    @property
    def waiting_call(self):
        return (not self.call_confirmed and
                (self.call_type is not None or self.call_answered or self.hud_hidden
                 or (self.index is not None and self.index > CALL_GATE_INDEX)))

    def next_point(self, position, moving):
        if self.failed or not valid_position(position):
            return None
        if self.index is None:
            if math.dist(position, FIRST_SHOP_ROUTE[0]) > 18:
                self.failed = "wrong_spawn"
                return None
            self.index = 0
        if moving:
            return None
        if self.pending:
            if math.dist(position, FIRST_SHOP_ROUTE[self.index]) > 3:
                self.failed = "waypoint_not_reached"
                return None
            self.pending = False
            self.index += 1
        while self.index < len(FIRST_SHOP_ROUTE) and math.dist(position, FIRST_SHOP_ROUTE[self.index]) <= 2:
            self.index += 1
            if self.waiting_call:
                break
        if self.waiting_call or self.done:
            return None
        self.pending = True
        return FIRST_SHOP_ROUTE[self.index]

    @property
    def done(self):
        return self.index == len(FIRST_SHOP_ROUTE)


# Last outdoor on-foot candidate before the interior transition at 145s.
FIRST_SHOP_ENTRANCE = (2310.625, -1911.559448, 22.008751)
FIRST_SHOP_FOOT_ROUTE = (
    (2305.692871, -1917.777710, 21.852501),
    (2307.830811, -1913.868652, 21.852501),
    FIRST_SHOP_ENTRANCE,
)


def first_shop_entry_task(task):
    return normalize(task) in ("войти в магазин 24/7", "войти в магазин '24/7'",
                               "войдите в магазин 24/7", "войдите в магазин '24/7'")


def first_shop_parking_marker(icons, position):
    """Use a unique live marker close to the observed parking position,
    excluding the recorded pedestrian entrance."""
    if not valid_position(position) or not isinstance(icons, dict):
        return None
    if math.dist(position, FIRST_SHOP_ROUTE[-1]) > 15:
        return None
    candidates = set()
    for marker in icons.values():
        if not isinstance(marker, dict) or marker.get("type") != 85 or marker.get("style") != 0:
            continue
        point = marker.get("position")
        if (valid_position(point) and math.dist(point, FIRST_SHOP_ROUTE[-1]) <= 12
                and math.dist(point, FIRST_SHOP_ENTRANCE) > 4
                and math.dist(position, point) <= 15
                and abs(position[2] - point[2]) <= 4):
            candidates.add(tuple(point))
    return next(iter(candidates)) if len(candidates) == 1 else None


def first_shop_entry_marker(icons, position):
    """Select a unique live GPS marker near the observed door, not a pickup."""
    if not valid_position(position) or not isinstance(icons, dict):
        return None
    if math.dist(position, FIRST_SHOP_ENTRANCE) > 25:
        return None
    candidates = set()
    for marker in icons.values():
        if not isinstance(marker, dict) or marker.get("type") != 85 or marker.get("style") != 0:
            continue
        point = marker.get("position")
        if (valid_position(point) and math.dist(point, FIRST_SHOP_ENTRANCE) <= 4
                and math.dist(position, point) <= 25
                and abs(position[2] - point[2]) <= 4):
            candidates.add(tuple(point))
    return next(iter(candidates)) if len(candidates) == 1 else None


class FirstShopEntry:
    """One exit request and one walking request per live entrance target."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.started = False
        self.exit_sent = False
        self.parked_at = None
        self.exit_at = None
        self.door_reported = False
        self.progress_payload = None
        self.progress_due = None
        self.progress_sent = False
        self.walk_point = None
        self.foot_index = 0
        self.foot_pending = False
        self.initial_interior = None
        self.failed = None

    def begin(self, position, interior):
        if self.started:
            return True
        if not valid_position(position) or math.dist(position, FIRST_SHOP_ROUTE[-1]) > 15:
            return False
        self.started = True
        self.initial_interior = interior
        return True

    def observe_progress(self, data, now):
        """Acknowledge only the live 'progress saved' notification at this stage."""
        if (not self.started or self.progress_payload is not None
                or not isinstance(data, dict) or data.get("o") != 1
                or data.get("t") != 3 or data.get("s") != -1
                or normalize(data.get("i")).replace("ё", "е") != "прогресс сохранен"
                or type(data.get("b")) is not int or not 0 <= data["b"] <= 2147483647):
            return False
        self.progress_payload = {"b": data["b"], "s": -1, "t": 1}
        # Original capture: 142.807s notification, 144.710s response.
        self.progress_due = now + 1.9
        return True

    def progress_reply(self, now):
        if (self.progress_payload is not None and not self.progress_sent
                and self.progress_due is not None and now >= self.progress_due):
            return dict(self.progress_payload)
        return None

    def parking_ready(self, now, moving):
        """The reference player stops for about two seconds before exiting."""
        if moving:
            self.parked_at = None
            return False
        if self.parked_at is None:
            self.parked_at = now
        return now - self.parked_at >= 2.0

    def foot_ready(self, now):
        return self.exit_at is None or now - self.exit_at >= 1.0

    def fallback_point(self, position):
        """Short recorded outdoor path; no interaction or interior teleport."""
        if (not self.started or self.failed or not valid_position(position)
                or math.dist(position, FIRST_SHOP_ENTRANCE) > 15):
            return None
        if self.foot_pending:
            if math.dist(position, FIRST_SHOP_FOOT_ROUTE[self.foot_index]) > 1.5:
                self.failed = "foot_waypoint_not_reached"
                return None
            self.foot_index += 1
            self.foot_pending = False
        while self.foot_index < len(FIRST_SHOP_FOOT_ROUTE):
            point = FIRST_SHOP_FOOT_ROUTE[self.foot_index]
            if math.dist(position, point) > 0.6:
                self.foot_pending = True
                return point
            self.foot_index += 1
        return None

    def entered(self, interior):
        return (self.started and self.initial_interior is not None
                and interior is not None and interior != self.initial_interior)
