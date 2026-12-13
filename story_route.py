"""First 24/7 drive, sampled from the 74-byte position candidates in
PCAPdroid_13_дек._21_30_47.pcap, elapsed 85.978–140.9 seconds.
Only used by the existing authorized tutorial test mode; no network I/O here.
The recorded endpoint is the parking place outside the shop, not its interior.
"""
import math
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
        if self.done:
            return None
        self.pending = True
        return FIRST_SHOP_ROUTE[self.index]

    @property
    def done(self):
        return self.index == len(FIRST_SHOP_ROUTE)
