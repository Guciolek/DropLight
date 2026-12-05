"""LED layout -> coordinate arrays shared by all effects.

For N LEDs (all outputs concatenated in config order) every array has length N (float32 unless noted):

- ``P``    position along the strip / around the frame, 0..1, continuous logical order
- ``U``    symmetric distance from the "bottom centre": 0 = bottom centre (strip: its centre),
           1 = farthest point (top centre of a frame, ends of a strip)
- ``H``    height 0 (bottom) .. 1 (top); a horizontal strip has a constant H = 0.5
- ``V``    "vertical" coordinate actually used by vertical effects: H when the layout has height,
           otherwise U (so "up" becomes "outwards" on a flat strip)
- ``SIDE`` -1 left / +1 right / 0 centre
- ``CORNERS`` list of characteristic LED indices (frame corners, strip ends, group centres)
- ``SEG``  int array, 12 equal segments along P (0..11)
- ``XY``   [N, 2] preview coordinates (0..1, y pointing down)
- ``MASK`` 1 for LEDs that belong to the layout, 0 for unused ones (groups layout)
- ``closed`` True when P wraps around (frame)
"""
from __future__ import annotations

import numpy as np

ROLE_ORDER = ("left", "top", "right", "bottom", "center", "any")


class Geometry:
    def __init__(self, n, P, U, H, SIDE, CORNERS, XY, MASK=None, closed=False, kind="strip"):
        self.n = int(n)
        self.kind = kind
        self.P = np.asarray(P, np.float32)
        self.U = np.clip(np.asarray(U, np.float32), 0, 1)
        self.H = np.clip(np.asarray(H, np.float32), 0, 1)
        self.SIDE = np.asarray(SIDE, np.float32)
        self.CORNERS = [int(c) for c in CORNERS]
        self.XY = np.asarray(XY, np.float32).reshape(self.n, 2)
        self.MASK = np.ones(self.n, np.float32) if MASK is None else np.asarray(MASK, np.float32)
        self.closed = bool(closed)
        self.SEG = np.minimum(11, np.floor(self.P * 12)).astype(np.int64)
        active = self.MASK > 0
        hr = float(np.ptp(self.H[active])) if active.any() else 0.0
        self.V = self.H.copy() if hr >= 0.2 else self.U.copy()
        self.idx = np.arange(self.n)
        self.active_idx = np.nonzero(active)[0]

    # distances along P (circular for closed layouts), in P units (0..0.5 or 0..1)
    def pdist(self, p0) -> np.ndarray:
        d = np.abs(self.P - np.float32(p0))
        if self.closed:
            d = np.minimum(d, 1 - d)
        return d

    def pdist_led(self, i: int) -> np.ndarray:
        return self.pdist(self.P[int(i)])

    def to_dict(self) -> dict:
        return {"n": self.n, "xy": np.round(self.XY, 4).tolist(), "corners": self.CORNERS,
                "type": self.kind}


# ------------------------------------------------------------------ strip
def strip(n: int, center: float = 0.5) -> Geometry:
    i = np.arange(n, dtype=np.float32)
    P = i / max(1, n - 1)
    c = float(center)
    U = np.abs(P - c) / max(c, 1 - c, 1e-6)
    H = np.full(n, 0.5, np.float32)
    SIDE = np.sign(P - c)
    XY = np.stack([P, np.full(n, 0.5, np.float32)], 1)
    corners = [0, n - 1] if n > 1 else [0]
    return Geometry(n, P, U, H, SIDE, corners, XY, closed=False, kind="strip")


# ------------------------------------------------------------------ frame
def frame(n: int, corners, bottom_center: int) -> Geometry:
    """Frame around a screen. corners = LED indices of (left-bottom, left-top, right-top, right-bottom),
    bottom_center = LED index in the middle of the bottom edge. Works for either wiring direction."""
    c0, c1, c2, c3 = (int(x) for x in corners)
    idx = np.arange(n)
    P = idx / n
    bc = int(bottom_center)
    d = np.minimum((idx - bc) % n, (bc - idx) % n)
    U = d / (n / 2)
    # walk the frame starting at the left-bottom corner towards the left-top one
    dirn = 1 if (c1 - c0) % n < (c3 - c0) % n else -1
    s = (dirn * (idx - c0)) % n
    s1, s2, s3 = ((dirn * (c - c0)) % n for c in (c1, c2, c3))
    H = np.zeros(n, np.float32)
    left = (s > 0) & (s < s1)
    H[left] = (s[left] - 1) / max(1, s1 - 2)
    H[(s >= s1) & (s <= s2)] = 1.0
    right = (s > s2) & (s < s3)
    H[right] = 1 - (s[right] - s2 - 1) / max(1, s3 - s2 - 2)
    # side: the half (split at the bottom centre) that contains the left corners is -1
    fwd = ((idx - bc) % n) < n / 2
    left_is_fwd = ((c1 - bc) % n) < n / 2
    SIDE = np.where(fwd == left_is_fwd, -1, 1).astype(np.float32)
    # preview coordinates on a unit rectangle (y down)
    x = np.zeros(n, np.float32)
    y = np.zeros(n, np.float32)
    seg = s <= s1
    x[seg], y[seg] = 0.0, 1 - s[seg] / max(1, s1)
    seg = (s > s1) & (s <= s2)
    x[seg], y[seg] = (s[seg] - s1) / max(1, s2 - s1), 0.0
    seg = (s > s2) & (s <= s3)
    x[seg], y[seg] = 1.0, (s[seg] - s2) / max(1, s3 - s2)
    seg = s > s3
    x[seg], y[seg] = 1 - (s[seg] - s3) / max(1, n - s3), 1.0
    return Geometry(n, P, U, H, SIDE, [c0, c1, c2, c3], np.stack([x, y], 1), closed=True, kind="frame")


# ------------------------------------------------------------------ groups
def groups(n: int, group_list, output_offsets: dict) -> Geometry:
    """Several segments / lamps. Each group: output, from, to (inclusive, output-local), role, vertical, reverse."""
    P = np.zeros(n, np.float32)
    U = np.zeros(n, np.float32)
    H = np.full(n, 0.5, np.float32)
    SIDE = np.zeros(n, np.float32)
    XY = np.full((n, 2), 0.5, np.float32)
    MASK = np.zeros(n, np.float32)
    corners = []
    role_count: dict[str, int] = {}
    loop_parts, extra_parts = [], []          # (global indices in logical order, role)
    for g in group_list:
        off = output_offsets[g["output"]]
        ids = np.arange(off + int(g["from"]), off + int(g["to"]) + 1)
        ids = ids[(ids >= 0) & (ids < n)]
        if not len(ids):
            continue
        role = g.get("role", "any")
        vert = bool(g.get("vertical", False))
        if g.get("reverse", False):
            ids = ids[::-1]
        m = len(ids)
        t = np.arange(m, dtype=np.float32) / max(1, m - 1)          # 0..1 along the group (bottom->top if vertical)
        k = role_count.get(role, 0)
        role_count[role] = k + 1
        MASK[ids] = 1
        corners.append(int(ids[m // 2]))
        if vert:
            H[ids] = t
        else:
            H[ids] = {"top": 1.0, "bottom": 0.0}.get(role, 0.5)
        # preview coordinates and side
        if role in ("left", "right"):
            xc = 0.05 + 0.07 * k if role == "left" else 0.95 - 0.07 * k
            XY[ids, 0] = xc if vert else (xc + (t - 0.5) * 0.1)
            XY[ids, 1] = 0.95 - 0.9 * t if vert else 0.5
            SIDE[ids] = -1 if role == "left" else 1
        elif role in ("top", "bottom"):
            yc = 0.05 + 0.07 * k if role == "top" else 0.95 - 0.07 * k
            XY[ids, 0] = 0.1 + 0.8 * t if not vert else 0.5
            XY[ids, 1] = yc if not vert else yc + (0.5 - t) * 0.1
            SIDE[ids] = np.sign(XY[ids, 0] - 0.5)
        else:
            XY[ids, 0] = (0.5 + 0.06 * k) if vert else 0.3 + 0.4 * t
            XY[ids, 1] = 0.8 - 0.6 * t if vert else 0.5 + 0.06 * k
            SIDE[ids] = 0 if vert else np.sign(t - 0.5)
        # logical order: loop left(bottom->top) -> top(left->right) -> right(top->bottom) -> bottom(right->left)
        if role == "left":
            loop_parts.append((0, k, ids, t, vert))
        elif role == "top":
            loop_parts.append((1, k, ids, t, vert))
        elif role == "right":
            loop_parts.append((2, k, ids[::-1], t[::-1], vert))
        elif role == "bottom":
            loop_parts.append((3, k, ids[::-1], t[::-1], vert))
        else:
            extra_parts.append((role, ids, t, vert))
    loop_parts.sort(key=lambda x: (x[0], x[1]))
    roles = {p[0] for p in loop_parts}
    loop = np.concatenate([p[2] for p in loop_parts]).astype(int) if loop_parts else np.zeros(0, int)
    extra = np.concatenate([p[1] for p in extra_parts]).astype(int) if extra_parts else np.zeros(0, int)
    closed = len(extra) == 0 and {0, 2} <= roles and bool(roles & {1, 3})
    order = np.concatenate([loop, extra]).astype(int)
    n_act = len(order)
    if n_act:
        P[order] = np.arange(n_act, dtype=np.float32) / (n_act if closed else max(1, n_act - 1))
    if len(roles) > 1:
        # U = circular distance along the loop from the bottom centre
        lp = np.arange(len(loop), dtype=np.float32) / len(loop)
        bottoms = [p[2] for p in loop_parts if p[0] == 3]
        if bottoms:                       # bottom centre = middle of the bottom group(s)
            bot = np.concatenate(bottoms)
            p0 = float(lp[int(np.nonzero(loop == bot[len(bot) // 2])[0][0])])
        else:                             # no bottom group: the gap between right and left is the bottom
            p0 = 0.0
        d = np.abs(lp - p0)
        U[loop] = np.minimum(d, 1 - d) * 2
    else:
        for p in loop_parts:              # a single side: treat each group on its own
            extra_parts.append((p[0], p[2] if p[0] in (0, 1) else p[2][::-1],
                                p[3] if p[0] in (0, 1) else p[3][::-1], p[4]))
    for role, ids, t, vert in extra_parts:
        U[ids] = t if vert else np.abs(t - 0.5) * 2
    if not corners:
        corners = [0]
    return Geometry(n, P, U, H, SIDE, corners, XY, MASK=MASK, closed=closed, kind="groups")


# ------------------------------------------------------------------ from config
def output_offsets(cfg: dict) -> dict:
    offs, o = {}, 0
    for out in cfg.get("outputs", []):
        offs[out["name"]] = o
        o += int(out["leds"])
    return offs


def from_config(cfg: dict) -> Geometry:
    n = sum(int(o["leds"]) for o in cfg["outputs"])
    lay = cfg.get("layout", {})
    t = lay.get("type", "strip")
    if t == "frame":
        fr = lay.get("frame", {})
        return frame(n, fr["corners"], fr["bottom_center"])
    if t == "groups":
        return groups(n, lay.get("groups", []), output_offsets(cfg))
    return strip(n, (lay.get("strip") or {}).get("center", 0.5))
