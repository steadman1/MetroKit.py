import os
from pathlib import Path
import math
from itertools import permutations
import svgwrite

from .Lines import Line
from .Point import Point

SVG_OUTPUT_PATH = Path.cwd().joinpath("svgs")  # where draw_metro writes
SVG_HEADER = '<?xml version="1.0" encoding="utf-8" ?>\n'

COLORS = [
    "#fdce07", # yellow
    "#ef392f", # red
    "#0ab255", # green
    "#c3499b", # purple
    "#2752a4", # blue
    "#f47d20", # orange
    "#a9642a", # brown
    "#a7abae", # light grey
    "#858588", # dark grey
]

STROKE = 5.0
TURN_RADIUS = 12.0        # radius of a turn on the centre lane (px); 0 = sharp corners
OFFSET_STEP_FACTOR = 1.0  # spacing between side-by-side lanes, as a multiple of STROKE (1.0 = touching; never less, or lines would overlap)
STATION_R = 6.0           # every station (circle or capsule) is 2 * STATION_R wide
STATION_STROKE_W = 3.0
MAX_ORDER_SWEEPS = 8      # passes of the lane-order search
PILL_SNAP = 0.5           # lanes running along a capsule this far out of line (in lane widths) still get a 1 x n capsule
TURN_SLACK = max(0.0, STATION_R - STROKE / 2.0)  # how far a line turning or ending along a capsule may sit off its centre (px): still fully hidden

# Route dots: inside each station, a dot in the colour of every line that
# stops there, on that line's lane where there is room.
STATION_DOTS = False
STATION_DOT_R = 2.5       # never more than fits inside the station's outline
# A box-shaped station's dots are this many times bigger, and its outline
# grows with them, keeping the same space round a dot as in a circle or capsule.
STATION_BOX_DOT_SCALE = 1.5
STATION_DOT_GAP = 1.5     # px between neighbouring dots; a station grows to make room
# With OFFSET_STEP_FACTOR above 1, side-by-side lines leave gaps. Each line is
# then drawn over a casing of this colour (the paper's) that reaches one gap
# past each side of it, so the gaps carry on wherever lines cross or overlap.
GAP_COLOR = "white"
# Where a line runs through a station it doesn't stop at (straight past it or
# turning a corner there), it goes round the station's outline like a border,
# SKIRT_GAP px out from it. With no gap it runs straight into the outline and
# follows it, flush; with a gap it eases on and off with curves of
# SKIRT_TURN_RADIUS. Lines going round the same way wrap one lane outside
# each other, all curves concentric (so in a wide bundle the innermost line's
# curve grows to make room for the others' inside it).
# False: they run straight under it.
AVOID_OTHER_STATIONS = True
SKIRT_GAP = 0.0
SKIRT_TURN_RADIUS = 4.0

LANE_STEP = STROKE * max(1.0, OFFSET_STEP_FACTOR)
EPS = 1e-6
# Square corners keep their point; a sharper one (a line doubling back under
# its station) is cut off flat, or its point would stick out past the station.
LINE_MITER_LIMIT = 1.5


def _derive() -> None:
    """Work out the sizes that follow from the constants above. Called for
    every drawing, so changing a constant after import takes full effect."""
    global LANE_STEP, TURN_SLACK
    LANE_STEP = STROKE * max(1.0, OFFSET_STEP_FACTOR)
    TURN_SLACK = max(0.0, STATION_R - STROKE / 2.0)


SQRT_HALF = math.sqrt(0.5)

# The four track orientations: "H" horizontal, "V" vertical, "D" the
# down-right diagonal (x and y grow together) and "A" the up-right diagonal.
# NORMAL is the unit vector a lane offset is measured along.
NORMAL = {
    "H": (0.0, 1.0),
    "V": (1.0, 0.0),
    "D": (SQRT_HALF, -SQRT_HALF),
    "A": (SQRT_HALF, SQRT_HALF),
}


def _orient(d: tuple) -> str:
    if d[1] == 0:
        return "H"
    if d[0] == 0:
        return "V"
    return "D" if d[0] == d[1] else "A"


class _Run:
    """A maximal straight stretch of one line: horizontal, vertical or 45deg
    diagonal. It keeps one lane (a fixed perpendicular offset) along its whole
    length, so a line never jogs sideways mid-stretch; it can only change lane
    by turning."""

    def __init__(self, line: int, start: tuple, end: tuple) -> None:
        self.line = line
        self.start = start
        self.end = end
        self.dir = (_sign(end[0] - start[0]), _sign(end[1] - start[1]))
        self.orient = _orient(self.dir)
        # coord picks out the track (row, column or diagonal); along is the
        # position on it
        if self.orient == "H":
            self.coord = start[1]
        elif self.orient == "V":
            self.coord = start[0]
        elif self.orient == "D":
            self.coord = start[0] - start[1]
        else:
            self.coord = start[0] + start[1]
        self.lo, self.hi = sorted((self.along(start), self.along(end)))
        self.lane = 0
        self.offset = 0.0
        self.comp = -1
        self.prev = None  # run before this one on the same line (meets at self.start)
        self.next = None  # run after this one (meets at self.end)

    def along(self, p: tuple) -> float:
        return p[1] if self.orient == "V" else p[0]

    def point(self, a: float) -> tuple:
        """Grid point on this run's track at position a along it."""
        if self.orient == "H":
            return (a, self.coord)
        if self.orient == "V":
            return (self.coord, a)
        if self.orient == "D":
            return (a, a - self.coord)
        return (a, self.coord - a)

    def normal(self) -> tuple:
        return NORMAL[self.orient]

    def lateral(self) -> tuple:
        """Pixel shift of this run off its grid track."""
        n = self.normal()
        return (n[0] * self.offset, n[1] * self.offset)


def _sign(v: float) -> int:
    return (v > 0) - (v < 0)


def _hull(points: list[tuple]) -> list[tuple]:
    """Convex hull, corners in order (one or two points if they all coincide or line up)."""
    pts = sorted(set((round(p[0], 6), round(p[1], 6)) for p in points))
    if len(pts) <= 2:
        return pts
    def half(seq):
        out: list = []
        for q in seq:
            while len(out) >= 2 and _cross(_sub(out[-1], out[-2]), _sub(q, out[-2])) <= EPS:
                out.pop()
            out.append(q)
        return out
    lower, upper = half(pts), half(reversed(pts))
    hull = lower[:-1] + upper[:-1]
    return hull if len(hull) >= 2 else pts[:1]


def _nearest(poly: list[tuple], p: tuple) -> tuple:
    """The point of a convex polygon (or segment, or point) nearest p."""
    if len(poly) == 1:
        return poly[0]
    if len(poly) >= 3:
        signs = [_cross(_sub(b, a), _sub(p, a)) for a, b in zip(poly, poly[1:] + poly[:1])]
        if all(x >= -EPS for x in signs) or all(x <= EPS for x in signs):
            return p  # inside
    best, best_d = None, float("inf")
    edges = list(zip(poly, poly[1:] + poly[:1])) if len(poly) >= 3 else [(poly[0], poly[1])]
    for a, b in edges:
        ab = _sub(b, a)
        t = max(0.0, min(1.0, _dot(_sub(p, a), ab) / max(_dot(ab, ab), EPS)))
        q = (a[0] + ab[0] * t, a[1] + ab[1] * t)
        d = math.hypot(*_sub(p, q))
        if d < best_d:
            best, best_d = q, d
    return best


class _Outline:
    """A station's outline grown by rho: an arc of radius rho round each
    corner centre of `core` (a convex polygon, segment or point), joined by
    straight sides. A position on it is the distance along it from a fixed
    point, going clockwise on screen."""

    def __init__(self, core: list[tuple], rho: float) -> None:
        if len(core) >= 3 and sum(_cross(a, b) for a, b in zip(core, core[1:] + core[:1])) < 0:
            core = core[::-1]
        self.core, self.rho = core, rho
        self.pieces: list = []  # (start, length, "A", centre, first angle) or (start, length, "L", from, to)
        self.length = 0.0
        n = len(core)
        if n == 1:
            self._arc(core[0], 0.0, 2 * math.pi)
            return
        for j, c in enumerate(core):
            nxt = core[(j + 1) % n]
            d_in, d_out = _unit(_sub(c, core[j - 1])), _unit(_sub(nxt, c))
            n_in, n_out = (d_in[1], -d_in[0]), (d_out[1], -d_out[0])  # facing outward
            a0 = math.atan2(n_in[1], n_in[0])
            self._arc(c, a0, (math.atan2(n_out[1], n_out[0]) - a0) % (2 * math.pi))
            p = (c[0] + rho * n_out[0], c[1] + rho * n_out[1])
            q = (nxt[0] + rho * n_out[0], nxt[1] + rho * n_out[1])
            side = math.hypot(*_sub(q, p))
            self.pieces.append((self.length, side, "L", p, q))
            self.length += side

    def _arc(self, c: tuple, a0: float, da: float) -> None:
        parts = max(1, math.ceil(da / (math.pi / 2) - 1e-9))  # quarter turns at most
        for j in range(parts):
            self.pieces.append((self.length, self.rho * da / parts, "A", c, a0 + da * j / parts))
            self.length += self.rho * da / parts

    def _on(self, piece: tuple, d: float) -> tuple:
        _, length, kind, a, b = piece
        if kind == "A":
            ang = b + d / self.rho
            return (a[0] + self.rho * math.cos(ang), a[1] + self.rho * math.sin(ang))
        t = d / length if length > EPS else 0.0
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    def point(self, s: float) -> tuple:
        s %= self.length
        for piece in self.pieces:
            if s <= piece[0] + piece[1] + 1e-9:
                return self._on(piece, min(max(s - piece[0], 0.0), piece[1]))
        return self._on(self.pieces[-1], self.pieces[-1][1])

    def where(self, q: tuple) -> float:
        """The position of the point of the outline nearest q."""
        best_d, best_s = float("inf"), 0.0
        for piece in self.pieces:
            start, length, kind, a, b = piece
            if kind == "A":
                da = length / self.rho
                d = (math.atan2(q[1] - a[1], q[0] - a[0]) - b) % (2 * math.pi)
                if d > da:
                    d = da if d - da < 2 * math.pi - d else 0.0
                d *= self.rho
            else:
                ab = _sub(b, a)
                d = max(0.0, min(1.0, _dot(_sub(q, a), ab) / max(_dot(ab, ab), EPS))) * length
            dist = math.hypot(*_sub(q, self._on(piece, d)))
            if dist < best_d - 1e-9:
                best_d, best_s = dist, start + d
        return best_s

    def walk(self, s0: float, s1: float) -> list:
        """Path pieces from position s0 clockwise on to s1: ("A", radius,
        sweep, end) or ("L", end)."""
        s0 %= self.length
        s1 %= self.length
        if s1 < s0 - 1e-6:
            s1 += self.length
        segs: list = []
        for lap in (0.0, self.length):
            for piece in self.pieces:
                lo, hi = piece[0] + lap, piece[0] + piece[1] + lap
                if hi <= s0 + 1e-6 or lo >= s1 - 1e-6:
                    continue
                to = self._on(piece, min(hi, s1) - lo)
                segs.append(("A", self.rho, 1, to) if piece[2] == "A" else ("L", to))
        return segs


def _touch(core: list[tuple], rho: float, f: float, lane: tuple, u: tuple, ns: tuple,
           lo: float, hi: float, first: bool):
    """Where a lane joins the outline of `core` grown by rho.

    The lane is the points lane + x * u; only x in [lo, hi] counts. It eases
    onto the outline with a curve of radius f bulging toward ns (f = 0: it
    runs straight into it). first: the join met first going along u, else
    the last. Returns (x where it leaves the lane, that point, the point
    where it meets the outline), or None if the lane doesn't get inside the
    outline there (or is already inside it at that end)."""
    base = (lane[0] + f * ns[0], lane[1] + f * ns[1])  # where the curve's centre can sit
    def centre(x: float) -> tuple:
        return (base[0] + x * u[0], base[1] + x * u[1])
    def gap(x: float) -> float:
        c = centre(x)
        return math.hypot(*_sub(c, _nearest(core, c))) - (rho + f)
    a, b = lo, hi
    for _ in range(48):  # gap dips once along the lane: close in on its lowest point
        m1, m2 = a + (b - a) / 3.0, b - (b - a) / 3.0
        if gap(m1) <= gap(m2):
            b = m2
        else:
            a = m1
    inside = (a + b) / 2.0
    outside = lo if first else hi
    if gap(inside) >= -EPS or gap(outside) <= 0:
        return None
    for _ in range(50):
        m = (inside + outside) / 2.0
        if gap(m) > 0:
            outside = m
        else:
            inside = m
    x = (inside + outside) / 2.0
    c = centre(x)
    k = _nearest(core, c)
    m = _unit(_sub(c, k))
    return x, (c[0] - f * ns[0], c[1] - f * ns[1]), (k[0] + rho * m[0], k[1] + rho * m[1])


def _joins(ring: _Outline, f: float, turn: int, p: tuple, u1: tuple, u2: tuple, reach: float):
    """Where a line going round a station leaves its lane and where it
    returns to it.

    The line comes in along u1 and goes out along u2, both through p (the
    same direction if it runs straight past). turn: +1 to go round clockwise
    on screen, -1 the other way. Returns (leg, start, on), (leg, end, off):
    the lane points and the outline points of the two joins, and which
    stretch each is on (0 = before p, 1 = after it); or None if the line
    clears the outline."""
    core, rho = ring.core, ring.rho
    def side(u: tuple) -> tuple:  # the side of a lane the line swings to
        return (turn * u[1], -turn * u[0])
    straight = u1 == u2
    entry = _touch(core, rho, f, p, u1, side(u1), -reach, reach if straight else 0.0, True)
    leave = _touch(core, rho, f, p, u2, side(u2), -reach if straight else 0.0, reach, False)
    leg_in, leg_out = 0, (0 if straight else 1)
    if not straight and entry is None and leave is not None:
        # the corner itself is clear of the station: only the way out runs into it
        entry, leg_in = _touch(core, rho, f, p, u2, side(u2), 0.0, reach, True), 1
    elif not straight and leave is None and entry is not None:
        leave, leg_out = _touch(core, rho, f, p, u1, side(u1), -reach, 0.0, False), 0
    if entry is None or leave is None:
        return None
    if leg_in == leg_out and leave[0] <= entry[0] + EPS:
        return None
    return (leg_in, entry[1], entry[2]), (leg_out, leave[1], leave[2])


def _go_round(ring: _Outline, f: float, turn: int, joins: tuple):
    """The path between the two joins of _joins: (start, end, pieces)."""
    (_, start, on), (_, end, off) = joins
    if turn > 0:
        round_ = ring.walk(ring.where(on), ring.where(off))
    else:
        round_ = _reverse_wrap((off, on, ring.walk(ring.where(off), ring.where(on))))[2]
    ease = 0 if turn > 0 else 1  # the easing curves bend the other way from the outline
    segs: list = []
    if f > EPS:
        segs.append(("A", f, ease, on))
    segs.extend(round_)
    if f > EPS:
        segs.append(("A", f, ease, end))
    return start, end, segs


def _bend_curve(p: tuple, d_in: tuple, d_out: tuple, r: float, samples: int = 16) -> list[tuple]:
    """Points along the curve of radius r that rounds the corner at p, for a
    line arriving along d_in and leaving along d_out (just p if r is 0)."""
    way = _cross(d_in, d_out)
    if r <= EPS or abs(way) <= EPS:
        return [p]
    t = r * math.tan(math.atan2(abs(way), _dot(d_in, d_out)) / 2.0)
    side = 1.0 if way > 0 else -1.0
    start = (p[0] - d_in[0] * t, p[1] - d_in[1] * t)
    c = (start[0] - side * d_in[1] * r, start[1] + side * d_in[0] * r)
    a, b = _sub(start, c), _sub((p[0] + d_out[0] * t, p[1] + d_out[1] * t), c)
    out = []
    for j in range(samples + 1):
        m = _unit((a[0] + (b[0] - a[0]) * j / samples, a[1] + (b[1] - a[1]) * j / samples))
        out.append((c[0] + r * m[0], c[1] + r * m[1]))
    return out


def _wrap_svg(segs: list) -> str:
    out = []
    for sg in segs:
        if sg[0] == "A":
            _, r, sweep, to = sg
            out.append(f"A {r:.3f},{r:.3f} 0 0 {sweep} {to[0]:.3f},{to[1]:.3f}")
        else:
            out.append(f"L {sg[1][0]:.3f},{sg[1][1]:.3f}")
    return " ".join(out)


def _reverse_wrap(wrap):
    """The same wrap, travelled the other way."""
    start, end, segs = wrap
    points = [start] + [sg[-1] for sg in segs]
    back: list = []
    for idx in range(len(segs) - 1, -1, -1):
        sg, to = segs[idx], points[idx]
        back.append(("A", sg[1], 1 - sg[2], to) if sg[0] == "A" else ("L", to))
    return end, start, back


def _dot(a: tuple, b: tuple) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _sub(a: tuple, b: tuple) -> tuple:
    return (a[0] - b[0], a[1] - b[1])


def _cross(a: tuple, b: tuple) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _unit(v: tuple) -> tuple:
    length = math.hypot(v[0], v[1])
    if length <= EPS:
        return (0.0, 0.0)
    return (v[0] / length, v[1] / length)


def _heading(forward: tuple, d: tuple) -> float:
    """Signed angle from forward to d (radians, positive toward +y on screen)."""
    return math.atan2(_cross(forward, d), _dot(forward, d))


class Renderer:
    def __init__(self, GRID_SIZE: tuple[int, int], CELL_SIZE: int,
                 station_dots: bool | None = None, avoid_other_stations: bool | None = None) -> None:
        self.GRID_SIZE: tuple[int, int] = GRID_SIZE
        self.CELL_SIZE: int = CELL_SIZE
        # None: the module's STATION_DOTS
        self.station_dots = station_dots
        self.avoid_other_stations = avoid_other_stations
        self.PADDING: int = 10
        self.cell_px: float = CELL_SIZE / 2.0

    # ---------- helpers ----------

    def _line_color(self, line: Line, index: int) -> str:
        return line.color if line.color else self._get_color(index)

    def _get_color(self, index: int) -> str:
        if index < len(COLORS):
            return COLORS[index]
        return "#000000"

    def _get_cell_pos(self, x: float, y: float) -> tuple[float, float]:
        return (x * self.cell_px + self.PADDING, y * self.cell_px + self.PADDING)

    def _line_polyline(self, line: Line) -> list[Point]:
        """Ordered polyline points for a line (grid coords)."""
        pts: list[Point] = []
        for seg in line.segments:
            if not seg.edges:
                continue
            seg_pts = [Point(seg.edges[0].start.x, seg.edges[0].start.y)]
            for e in seg.edges:
                seg_pts.append(Point(e.end.x, e.end.y))
            if pts:
                if pts[-1] == seg_pts[0]:
                    pts.extend(seg_pts[1:])
                else:
                    pts.extend(seg_pts)
            else:
                pts = list(seg_pts)
        return pts

    def _station_groups(self, lines: list[Line]) -> dict:
        """location key -> sorted list of distinct line indices with a station there."""
        groups: dict = {}
        for i, line in enumerate(lines):
            for v in line.stations:
                key = (v.location.x, v.location.y)
                if i not in groups.setdefault(key, []):
                    groups[key].append(i)
        for key in groups:
            groups[key].sort()
        return groups

    # ---------- line structure ----------

    def _line_vertices(self, line: Line, station_keys: set) -> list[tuple]:
        """Grid points of a line that matter for drawing: its ends, every
        corner, and every station of the line (even mid-stretch)."""
        pts = [(p.x, p.y) for p in self._line_polyline(line)]
        dedup: list[tuple] = []
        for p in pts:
            if not dedup or dedup[-1] != p:
                dedup.append(p)
        if len(dedup) < 2:
            return dedup
        out = [dedup[0]]
        for i in range(1, len(dedup) - 1):
            a, b, c = dedup[i - 1], dedup[i], dedup[i + 1]
            d1 = (_sign(b[0] - a[0]), _sign(b[1] - a[1]))
            d2 = (_sign(c[0] - b[0]), _sign(c[1] - b[1]))
            if d1 != d2 or b in station_keys:
                out.append(b)
        out.append(dedup[-1])
        # stations strictly inside a polyline step (no polyline point there)
        full: list[tuple] = [out[0]]
        for a, b in zip(out, out[1:]):
            d = (_sign(b[0] - a[0]), _sign(b[1] - a[1]))
            n = int(round(max(abs(b[0] - a[0]), abs(b[1] - a[1]))))
            for k in range(1, n):
                q = (a[0] + d[0] * k, a[1] + d[1] * k)
                if q in station_keys:
                    full.append(q)
            full.append(b)
        return full

    def _build_runs(self, verts: list[tuple], line_index: int) -> tuple[list[_Run], list[int]]:
        """Straight runs of a line, plus for each leg (verts[k] -> verts[k+1])
        the index of the run it belongs to."""
        runs: list[_Run] = []
        leg_run: list[int] = []
        for a, b in zip(verts, verts[1:]):
            d = (_sign(b[0] - a[0]), _sign(b[1] - a[1]))
            if runs and runs[-1].dir == d:
                run = runs[-1]
                run.end = b
                run.lo, run.hi = sorted((run.lo, run.hi, run.along(b)))[0::2]
            else:
                run = _Run(line_index, a, b)
                if runs:
                    run.prev = runs[-1]
                    runs[-1].next = run
                runs.append(run)
            leg_run.append(len(runs) - 1)
        return runs, leg_run

    # ---------- lane assignment ----------

    def _conflicts(self, runs: list[_Run], station_groups: dict) -> dict:
        """run id -> set of run ids that need a different lane: other lines'
        runs on the same row/column/diagonal that share track, or that meet at a
        station both lines serve (so they pass the capsule side by side)."""
        conflicts: dict = {id(r): set() for r in runs}
        by_track: dict = {}
        for r in runs:
            by_track.setdefault((r.orient, r.coord), []).append(r)
        for group in by_track.values():
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    a, b = group[i], group[j]
                    if a.line == b.line:
                        continue
                    lo = max(a.lo, b.lo)
                    hi = min(a.hi, b.hi)
                    if hi - lo > EPS:
                        hit = True
                    elif abs(hi - lo) <= EPS:
                        p = a.point(lo)
                        served = station_groups.get(p, [])
                        hit = a.line in served and b.line in served
                    else:
                        hit = False
                    if hit:
                        conflicts[id(a)].add(id(b))
                        conflicts[id(b)].add(id(a))
        return conflicts

    def _components(self, runs: list[_Run], conflicts: dict) -> list[list[_Run]]:
        by_id = {id(r): r for r in runs}
        comps: list[list[_Run]] = []
        seen: set = set()
        for r in runs:
            if id(r) in seen:
                continue
            stack = [id(r)]
            seen.add(id(r))
            comp = []
            while stack:
                rid = stack.pop()
                comp.append(by_id[rid])
                for nid in conflicts[rid]:
                    if nid not in seen:
                        seen.add(nid)
                        stack.append(nid)
            for c in comp:
                c.comp = len(comps)
            comps.append(comp)
        return comps

    def _assign_lanes(self, comp: list[_Run], order: tuple, conflicts: dict) -> None:
        """Greedy lowest-free-lane in the given line order, then centre the
        lanes on the grid row/column."""
        rank = {li: k for k, li in enumerate(order)}
        placed: dict = {}
        for r in sorted(comp, key=lambda r: (rank[r.line], r.lo)):
            used = {placed[n] for n in conflicts[id(r)] if n in placed}
            lane = 0
            while lane in used:
                lane += 1
            placed[id(r)] = lane
            r.lane = lane
        n_lanes = max(placed.values()) + 1
        for r in comp:
            r.offset = (r.lane - (n_lanes - 1) / 2.0) * LANE_STEP

    def _end_events(self, run: _Run) -> list[tuple]:
        """(grid point, outward dir along the run, dir the line turns to, neighbour run)
        for each end of the run where the line carries on round a corner."""
        events = []
        if run.next is not None:
            events.append((run.end, run.dir, run.next.dir, run.next))
        if run.prev is not None:
            back = (-run.dir[0], -run.dir[1])
            events.append((run.start, back, (-run.prev.dir[0], -run.prev.dir[1]), run.prev))
        return events

    def _crossings(self, comp: list[_Run]) -> int:
        """How many times lines sharing this component cross each other where
        they turn off it (both directions are counted, consistently).

        Where two lines part at a point, the one that swings further toward
        a side must be in the lane on that side, or they cross."""
        cost = 0
        for a in comp:
            for p, e, s, n in self._end_events(a):
                pa = a.along(p)
                # side is the lateral direction that headings > 0 swing toward
                side = (-e[1], e[0])
                head_a = _heading(e, s)
                for c in comp:
                    if c.line == a.line:
                        continue
                    rel = _dot(_sub(c.lateral(), a.lateral()), side)
                    # c carries straight on past the point where a turns off
                    covers = c.lo - EPS <= pa <= c.hi + EPS
                    beyond = (c.hi > pa + EPS) if a.along(e) > 0 else (c.lo < pa - EPS)
                    if covers and beyond:
                        if head_a * rel > EPS:
                            cost += 1
                        continue
                    for pc, ec, sc, nc in self._end_events(c):
                        if pc != p or ec != e:
                            continue
                        if sc != s:
                            # they part, swinging by different amounts
                            if (_heading(e, sc) - head_a) * rel < -EPS:
                                cost += 1
                        else:
                            # they turn together: the outer one must stay outer
                            out_here = _dot(_sub(a.lateral(), c.lateral()), (-s[0], -s[1]))
                            out_there = _dot(_sub(n.lateral(), nc.lateral()), e)
                            if out_here * out_there < -EPS:
                                cost += 1
        return cost

    def _order_lanes(self, runs: list[_Run], comps: list[list[_Run]], conflicts: dict) -> None:
        """Pick, per component, the line order whose lanes cross least. Each
        component's cost depends on its neighbours' lanes, so sweep until stable."""
        orders = []
        for comp in comps:
            order = tuple(sorted({r.line for r in comp}))
            orders.append(order)
            self._assign_lanes(comp, order, conflicts)

        def touched(ci: int) -> list[int]:
            ids = {ci}
            for r in comps[ci]:
                for nb in (r.prev, r.next):
                    if nb is not None:
                        ids.add(nb.comp)
            return sorted(ids)

        neighbours = [touched(ci) for ci in range(len(comps))]

        def local_cost(ci: int) -> tuple:
            lanes = sum(max(r.lane for r in comps[k]) for k in neighbours[ci])
            return (sum(self._crossings(comps[k]) for k in neighbours[ci]), lanes)

        for _ in range(MAX_ORDER_SWEEPS):
            changed = False
            for ci, comp in enumerate(comps):
                if len(orders[ci]) < 2:
                    continue
                best_order = orders[ci]
                best_cost = local_cost(ci)
                for order in permutations(orders[ci]):
                    if order == best_order:
                        continue
                    self._assign_lanes(comp, order, conflicts)
                    cost = local_cost(ci)
                    if cost < best_cost:
                        best_order, best_cost = order, cost
                if best_order != orders[ci]:
                    orders[ci] = best_order
                    changed = True
                self._assign_lanes(comp, best_order, conflicts)
            if not changed:
                break

    # ---------- geometry ----------

    def _vertex_px(self, p: tuple, runs_here: list[_Run]) -> tuple:
        """Pixel point of a line at grid point p: where the lanes of the runs
        meeting there intersect."""
        x, y = self._get_cell_pos(p[0], p[1])
        if not runs_here:
            return (x, y)
        r1, r2 = runs_here[0], runs_here[-1]
        n1, n2 = r1.normal(), r2.normal()
        det = _cross(n1, n2)
        if abs(det) <= EPS:
            # one run (or two parallel ones): just shift into the lane
            lx, ly = r1.lateral()
            return (x + lx, y + ly)
        # solve dot(q, n1) = offset1, dot(q, n2) = offset2
        o1, o2 = r1.offset, r2.offset
        dx = (o1 * n2[1] - o2 * n1[1]) / det
        dy = (n1[0] * o2 - n2[0] * o1) / det
        return (x + dx, y + dy)

    # A station outline is a rectangle with fully rounded corners (radius r)
    # around the lanes of the lines it serves. It is laid out in a frame:
    # "square" (axes along x and y) or "diagonal" (axes along the two 45deg
    # diagonals), so a capsule can turn to sit across diagonal tracks. In each
    # frame, the first axis is the one vertical / "D" lanes are spread along,
    # the second the one horizontal / "A" lanes are spread along.
    FRAMES = {
        "square": (NORMAL["V"], NORMAL["H"], "V", "H"),
        "diagonal": (NORMAL["D"], NORMAL["A"], "D", "A"),
    }

    def _station_shape(self, key: tuple, members: list[int], at: dict) -> dict:
        """The outline drawn for a station, covering the lanes of its lines.

        A track running through the station sets a position across it that the
        outline must cover. One line (or one each way) gives a circle; n
        parallel lines give a 1 x n capsule turned across them, whether they
        run straight or diagonally; a junction of crossing bundles gives a
        rounded box. Diagonal tracks turn the outline 45deg; if both kinds
        meet, it takes whichever frame fits the lanes more tightly.
        `at[line]` = (pixel point of that line at the station, runs touching it).
        Returns {"e1", "e2", "a0", "a1", "b0", "b1", "r"}: the rectangle
        [a0, a1] x [b0, b1] before rounding, in coordinates along e1 and e2.
        A 1 x n capsule may also carry "moves": {line: [pixel points]}, the
        points that line should pass through under the capsule instead of
        its own lane point (see _snap_to_pill)."""
        here = [at[li] for li in members if li in at]
        if not here:
            cx, cy = self._get_cell_pos(key[0], key[1])
            e1, e2 = self.FRAMES["square"][:2]
            a, b = _dot((cx, cy), e1), _dot((cx, cy), e2)
            return {"e1": e1, "e2": e2, "a0": a, "a1": a, "b0": b, "b1": b, "r": STATION_R}

        orients = {r.orient for _, runs in here for r in runs}
        square = bool(orients & {"H", "V"})
        diagonal = bool(orients & {"D", "A"})
        if square and diagonal:
            candidates = ["square", "diagonal"]
        else:
            candidates = ["diagonal"] if diagonal else ["square"]

        best = None
        for name in candidates:
            e1, e2, o1, o2 = self.FRAMES[name]
            if len(candidates) == 1:
                # a track pins down the coordinate along its own normal; the
                # other coordinate only follows from lines that cross it
                as_ = [_dot(p, e1) for p, runs in here if any(r.orient == o1 for r in runs)]
                bs = [_dot(p, e2) for p, runs in here if any(r.orient == o2 for r in runs)]
                if not as_:
                    as_ = [sum(_dot(p, e1) for p, _ in here) / len(here)]
                if not bs:
                    bs = [sum(_dot(p, e2) for p, _ in here) / len(here)]
            else:
                as_ = [_dot(p, e1) for p, _ in here]
                bs = [_dot(p, e2) for p, _ in here]
            shape = {"e1": e1, "e2": e2, "a0": min(as_), "a1": max(as_),
                     "b0": min(bs), "b1": max(bs), "r": STATION_R}
            area = (shape["a1"] - shape["a0"] + 2 * STATION_R) * (shape["b1"] - shape["b0"] + 2 * STATION_R)
            if best is None or area < best[0] - EPS:
                best = (area, shape)
        box = best[1]
        if len(here) < 2:
            return box  # a single line: a circle
        lines_here = [(li, at[li][0], at[li][1]) for li in members if li in at]
        if self._is_corner(key, lines_here):
            return box  # an n x m junction covering both bundles
        return self._snap_to_pill(key, lines_here) or box

    def _is_corner(self, key: tuple, lines_here: list) -> bool:
        """True where bundles turn a corner together: every line leaves
        through one of two neighbouring sides (90deg apart), with at least
        two lines on each. Such a junction gets a box n lanes by m lanes
        rather than a 1 x n capsule."""
        count: dict = {}
        for _, _, runs in lines_here:
            for d in self._exits(key, runs):
                count[d] = count.get(d, 0) + 1
        if len(count) != 2:
            return False
        d1, d2 = count
        return _dot(d1, d2) == 0 and min(count.values()) >= 2

    @staticmethod
    def _exits(key: tuple, runs: list[_Run]) -> set:
        """Grid directions in which a line leaves the station at `key`."""
        out = set()
        for r in runs:
            back = (-r.dir[0], -r.dir[1])
            if r.start == key:
                out.add(r.dir)
            elif r.end == key:
                out.add(back)
            else:  # carries straight through
                out.update((r.dir, back))
        return out

    def _pill_axes(self, key: tuple, lines_here: list) -> list[tuple]:
        """Capsule axes to try, best first, each as (axis, cross axis).

        A capsule faces its long sides toward the direction most of the
        station's lines leave in, so they all leave through a long side; the
        axis is then that direction's lane normal. Ties go to the track (both
        directions) more lines leave along, then to facing left/right, then
        up/down, so junctions look alike across the map."""
        count: dict = {}
        for _, _, runs in lines_here:
            for d in self._exits(key, runs):
                count[d] = count.get(d, 0) + 1
        per_orient: dict = {}
        for d, c in count.items():
            per_orient[_orient(d)] = per_orient.get(_orient(d), 0) + c
        preference = {"H": 3, "V": 2, "D": 1, "A": 0}
        ranked = sorted(count, key=lambda d: (count[d], per_orient[_orient(d)],
                                              preference[_orient(d)]), reverse=True)
        orients = []
        for d in ranked:
            if _orient(d) not in orients:
                orients.append(_orient(d))
        orients += [o for o in ("H", "V", "D", "A") if o not in orients]

        cross_of = {"H": NORMAL["V"], "V": NORMAL["H"], "D": NORMAL["A"], "A": NORMAL["D"]}
        return [(NORMAL[o], cross_of[o]) for o in orients]

    def _snap_to_pill(self, key: tuple, lines_here: list) -> dict:
        """A 1 x n capsule for a junction, turned as _pill_axes says.

        A line whose tracks here all cross the capsule needs no room beside
        it: it is rerouted to meet the capsule's centre line, so it runs in on
        its own lane, turns (or ends, or carries straight on) under the
        capsule along that centre line, and leaves on its own lane. A line
        with a track running along the capsule can't be moved that way; its
        lane must already sit near the centre line: within PILL_SNAP lanes if
        it carries straight on, or hidden under the capsule (TURN_SLACK) if
        it turns or ends here. Otherwise the next way round is tried, and if
        none fits the junction keeps its box, as where two bundles genuinely
        cross. `lines_here` = [(line, pixel point, runs touching it)].
        Returns None if no capsule fits."""
        strict = PILL_SNAP * LANE_STEP / 2.0
        centre = self._get_cell_pos(key[0], key[1])

        for axis, cross_axis in self._pill_axes(key, lines_here):
            pinned = []  # lines with a track along the capsule: (point, tolerance)
            free = []    # lines whose tracks all cross it: (line, point, runs)
            for li, p, runs in lines_here:
                if any(abs(_dot(r.dir, cross_axis)) <= EPS for r in runs):
                    passes_through = len(runs) == 2 and runs[0] is runs[1]
                    pinned.append((p, strict if passes_through else TURN_SLACK))
                else:
                    free.append((li, p, runs))
            if pinned:
                across = [_dot(p, cross_axis) for p, _ in pinned]
                mid = (max(across) + min(across)) / 2.0
                if any(abs(c - mid) > tol + EPS for c, (_, tol) in zip(across, pinned)):
                    continue
            else:
                mid = _dot(centre, cross_axis)

            moves = {}
            points = [p for p, _ in pinned]
            for li, p, runs in free:
                pts = []
                for k, r in enumerate(runs):
                    if k > 0 and r is runs[k - 1]:
                        continue  # carries straight on: one crossing point
                    # slide along this lane to the centre line
                    t = (mid - _dot(p, cross_axis)) / _dot(r.dir, cross_axis)
                    pts.append((p[0] + r.dir[0] * t, p[1] + r.dir[1] * t))
                moves[li] = pts
                points.extend(pts)
            along = [_dot(q, axis) for q in points]
            return {"e1": axis, "e2": cross_axis, "a0": min(along), "a1": max(along),
                    "b0": mid, "b1": mid, "r": STATION_R, "moves": moves}
        return None

    # ---------- drawing ----------

    def _line_path(self, verts_px: list[tuple], dirs: list[tuple], turns: list[float],
                   raw: dict | None = None) -> str:
        """SVG path for a whole line: straight legs joined by circular arcs
        (45deg, 90deg or 135deg). dirs[k] is the direction of leg k; turns[k]
        is the nominal radius at interior vertex k+1 (0 = square corner)."""
        n = len(verts_px)
        legs = [math.hypot(*_sub(verts_px[k + 1], verts_px[k])) for k in range(n - 1)]
        units = [_unit(d) for d in dirs]

        def tan_half(k: int) -> float:
            # an arc of radius r turning by angle t leaves each leg r*tan(t/2) early
            u_in, u_out = units[k], units[k + 1]
            angle = math.atan2(abs(_cross(u_in, u_out)), _dot(u_in, u_out))
            return math.tan(angle / 2.0)

        def avail(leg: int, other_vertex: int) -> float:
            # a leg is shared with the turn at its other end, unless that end
            # is the line's terminus or a square corner
            if other_vertex in (0, n - 1) or turns[other_vertex - 1] <= EPS:
                return legs[leg]
            return legs[leg] / 2.0

        radii = []
        for k, r in enumerate(turns):
            th = tan_half(k)
            if r <= EPS or th <= EPS:
                radii.append(0.0)
                continue
            setback = min(r * th, avail(k, k), avail(k + 1, k + 2))
            radii.append(max(0.0, setback / th))

        raw = raw or {}
        parts = [f"M {verts_px[0][0]:.3f},{verts_px[0][1]:.3f}"]
        for k, r in enumerate(radii):
            p = verts_px[k + 1]
            if k + 1 in raw:
                # a ready-made stretch (the way round a station) starts here
                # and ends at the next point
                parts.append(f"L {p[0]:.3f},{p[1]:.3f}")
                parts.append(raw[k + 1])
                continue
            if dirs[k] == dirs[k + 1]:
                continue  # a station part-way along a straight stretch
            if r <= EPS:
                parts.append(f"L {p[0]:.3f},{p[1]:.3f}")
                continue
            u_in, u_out = units[k], units[k + 1]
            t = r * tan_half(k)
            t_in = (p[0] - u_in[0] * t, p[1] - u_in[1] * t)
            t_out = (p[0] + u_out[0] * t, p[1] + u_out[1] * t)
            sweep = 1 if _cross(u_in, u_out) > 0 else 0
            parts.append(f"L {t_in[0]:.3f},{t_in[1]:.3f}")
            parts.append(f"A {r:.3f},{r:.3f} 0 0 {sweep} {t_out[0]:.3f},{t_out[1]:.3f}")
        parts.append(f"L {verts_px[-1][0]:.3f},{verts_px[-1][1]:.3f}")
        return " ".join(parts)

    def _turn_radius(self, r_in: _Run, r_out: _Run) -> float:
        """Radius for a turn so lines turning together stay concentric: the
        outer lane gets a wider arc, the inner one a tighter arc."""
        u_in, u_out = _unit(r_in.dir), _unit(r_out.dir)
        # the side each run turns toward (the centre of the arc is that way)
        inner_in = _unit(_sub(u_out, (u_in[0] * _dot(u_out, u_in), u_in[1] * _dot(u_out, u_in))))
        back = (-u_in[0], -u_in[1])
        inner_out = _unit(_sub(back, (u_out[0] * _dot(back, u_out), u_out[1] * _dot(back, u_out))))
        outward_in = -_dot(r_in.lateral(), inner_in)
        outward_out = -_dot(r_out.lateral(), inner_out)
        return max(0.0, TURN_RADIUS + (outward_in + outward_out) / 2.0)

    def _draw_station(self, dwg: svgwrite.Drawing, shape: dict):
        r = shape["r"]
        e1, e2 = shape["e1"], shape["e2"]
        a0, a1, b0, b1 = shape["a0"], shape["a1"], shape["b0"], shape["b1"]

        def pt(a: float, b: float) -> tuple:
            return (a * e1[0] + b * e2[0], a * e1[1] + b * e2[1])

        style = {"fill": "white", "stroke": "black", "stroke_width": STATION_STROKE_W}
        if a1 - a0 <= EPS and b1 - b0 <= EPS:
            dwg.add(dwg.circle(center=pt(a0, b0), r=r, **style))
            return
        if e1 in ((1.0, 0.0), (0.0, 1.0)):
            x0, x1, y0, y1 = (a0, a1, b0, b1) if e1 == (1.0, 0.0) else (b0, b1, a0, a1)
            dwg.add(dwg.rect(insert=(x0 - r, y0 - r), size=(x1 - x0 + 2 * r, y1 - y0 + 2 * r),
                             rx=r, ry=r, **style))
            return
        # turned outline: four straight sides joined by quarter circles
        sweep = 1 if _cross(e1, e2) > 0 else 0
        corners = [
            (pt(a0, b0 - r), pt(a1, b0 - r), pt(a1 + r, b0)),
            (pt(a1 + r, b0), pt(a1 + r, b1), pt(a1, b1 + r)),
            (pt(a1, b1 + r), pt(a0, b1 + r), pt(a0 - r, b1)),
            (pt(a0 - r, b1), pt(a0 - r, b0), pt(a0, b0 - r)),
        ]
        start = corners[0][0]
        parts = [f"M {start[0]:.3f},{start[1]:.3f}"]
        for _, side_end, arc_end in corners:
            parts.append(f"L {side_end[0]:.3f},{side_end[1]:.3f}")
            parts.append(f"A {r:.3f},{r:.3f} 0 0 {sweep} {arc_end[0]:.3f},{arc_end[1]:.3f}")
        parts.append("Z")
        dwg.add(dwg.path(d=" ".join(parts), **style))

    def _station_dots(self, shape: dict, points: list[tuple]) -> list[tuple]:
        """Where to draw the route dots inside a station (not a round one
        several lines share: that gets one split dot).

        points = [(colour, pixel point of that line at the station)]. Each dot
        sits on its line's lane, pulled inside the outline. If two would come
        closer than STATION_DOT_GAP, the dots are instead lined up along the
        station's longer side, STATION_DOT_GAP apart and centred where they
        were, and the outline is stretched along that side to hold them
        (`shape` is changed in place). Returns [(colour, centre, radius)]."""
        e1, e2 = shape["e1"], shape["e2"]
        a0, a1, b0, b1 = shape["a0"], shape["a1"], shape["b0"], shape["b1"]
        inner = max(0.0, shape["r"] - STATION_STROKE_W / 2.0)
        dot_r = min(STATION_DOT_R, inner)
        if dot_r <= EPS or not points:
            return []
        ab = [(min(max(_dot(p, e1), a0), a1), min(max(_dot(p, e2), b0), b1)) for _, p in points]
        pitch = 2 * dot_r + STATION_DOT_GAP
        crowded = any(math.hypot(ab[j][0] - ab[k][0], ab[j][1] - ab[k][1]) < pitch - EPS
                      for j in range(len(ab)) for k in range(j))
        if crowded:
            n = len(ab)
            along_a = a1 - a0 >= b1 - b0
            ax = 0 if along_a else 1
            coords = [c[ax] for c in ab]
            middle = (min(coords) + max(coords)) / 2.0
            mid = (b0 + b1) / 2.0 if along_a else (a0 + a1) / 2.0
            order = sorted(range(n), key=lambda k: (ab[k][ax], ab[k][1 - ax]))
            spaced = [None] * n
            for slot, k in enumerate(order):
                c = middle + pitch * (slot - (n - 1) / 2.0)
                spaced[k] = (c, mid) if along_a else (mid, c)
            ab = spaced
            lo, hi = middle - pitch * (n - 1) / 2.0, middle + pitch * (n - 1) / 2.0
            keys = ("a0", "a1") if along_a else ("b0", "b1")
            shape[keys[0]] = min(shape[keys[0]], lo)
            shape[keys[1]] = max(shape[keys[1]], hi)
        return [(colour, (a * e1[0] + b * e2[0], a * e1[1] + b * e2[1]), dot_r)
                for (colour, _), (a, b) in zip(points, ab)]

    def _box_dots(self, key: tuple, shape: dict, entries: list[tuple]):
        """Where to draw the route dots inside a box-shaped station.

        entries = [(colour, pixel point of that line at the station, its runs
        there)]. The box's lanes cross in a grid, corners included, and every
        dot takes one crossing, so the dots form a square or rectangle like
        the box itself. A line that turns here has one crossing: where its
        two lanes meet. A line with one lane (it ends here, or runs straight
        through) can sit anywhere along it, and takes the free crossing
        nearest the side it leaves by. Lanes closer than a dot and
        STATION_DOT_GAP are spread apart, and the outline stretched to hold
        them. The dots are STATION_BOX_DOT_SCALE times the usual size, and
        the outline's radius grows by as much as theirs, so a dot in a corner
        has the same space round it as the dot of a circle or capsule
        (`shape` is changed in place). Returns [(colour, centre, radius)],
        or None if the dots can't each have a crossing."""
        e1, e2 = shape["e1"], shape["e2"]
        frame = next((f for f in self.FRAMES.values() if f[0] == e1), None)
        usual = min(STATION_DOT_R, max(0.0, shape["r"] - STATION_STROKE_W / 2.0))
        dot_r = usual * max(1.0, STATION_BOX_DOT_SCALE)
        if frame is None or dot_r <= EPS or not entries:
            return None
        lows = (shape["a0"], shape["b0"])
        highs = (shape["a1"], shape["b1"])
        lines = []  # per line: its coordinates, and which of them its lanes fix
        for _, pt, runs in entries:
            at = [min(max(_dot(pt, e), lo), hi) for e, lo, hi in zip((e1, e2), lows, highs)]
            fixed = [any(r.orient == o for r in runs) for o in frame[2:4]]
            leaving = [sum(_dot(d, e) for d in self._exits(key, runs)) for e in (e1, e2)]
            lines.append((at, fixed, leaving))
        grid = []  # the lane positions along each axis
        for ax in (0, 1):
            values = sorted([lows[ax], highs[ax]] + [at[ax] for at, fixed, _ in lines if fixed[ax]])
            grid.append([v for j, v in enumerate(values) if j == 0 or v - values[j - 1] > 1e-6])

        def slot(ax: int, value: float) -> int:
            return min(range(len(grid[ax])), key=lambda j: abs(grid[ax][j] - value))

        def choices(ax: int, at: list, fixed: list, leaving: list) -> list[tuple]:
            # (how far from where the line would rather sit, lane index)
            if fixed[ax]:
                return [(0.0, slot(ax, at[ax]))]
            n = len(grid[ax])
            span = max(grid[ax][-1] - grid[ax][0], EPS)
            if leaving[ax] > EPS:
                return [(float(n - 1 - j), j) for j in range(n)]
            if leaving[ax] < -EPS:
                return [(float(j), j) for j in range(n)]
            return [(abs(grid[ax][j] - at[ax]) / span, j) for j in range(n)]

        options = []
        for at, fixed, leaving in lines:
            options.append(sorted((ca + cb, ja, jb) for ca, ja in choices(0, at, fixed, leaving)
                                  for cb, jb in choices(1, at, fixed, leaving)))
        order = sorted(range(len(lines)), key=lambda k: len(options[k]))
        best = [float("inf"), None]
        budget = [20000]

        def place(depth: int, cost: float, taken: dict) -> None:
            if cost >= best[0] or budget[0] <= 0:
                return
            if depth == len(order):
                best[0], best[1] = cost, dict(taken)
                return
            k = order[depth]
            for extra, ja, jb in options[k]:
                if (ja, jb) in taken.values():
                    continue
                budget[0] -= 1
                taken[k] = (ja, jb)
                place(depth + 1, cost + extra, taken)
                del taken[k]

        place(0, 0.0, {})
        if best[1] is None:
            return None

        pitch = 2 * dot_r + STATION_DOT_GAP
        for ax, (lo_key, hi_key) in enumerate((("a0", "a1"), ("b0", "b1"))):
            values = grid[ax]
            if any(b - a < pitch - EPS for a, b in zip(values, values[1:])):
                middle = (values[0] + values[-1]) / 2.0
                grid[ax] = [middle + pitch * (j - (len(values) - 1) / 2.0) for j in range(len(values))]
                shape[lo_key] = min(shape[lo_key], grid[ax][0])
                shape[hi_key] = max(shape[hi_key], grid[ax][-1])
        shape["r"] += dot_r - usual
        out = []
        for k, (colour, _, _) in enumerate(entries):
            a, b = grid[0][best[1][k][0]], grid[1][best[1][k][1]]
            out.append((colour, (a * e1[0] + b * e2[0], a * e1[1] + b * e2[1]), dot_r))
        return out

    @staticmethod
    def _corners(shape: dict) -> list[tuple]:
        """The four corner centres of a station outline (before rounding)."""
        e1, e2 = shape["e1"], shape["e2"]
        return [(a * e1[0] + b * e2[0], a * e1[1] + b * e2[1])
                for a in (shape["a0"], shape["a1"]) for b in (shape["b0"], shape["b1"])]

    def _skirts(self, lines: list[Line], line_verts: list, line_runs: list, line_leg_run: list,
                line_px: list, shapes: dict, at_station: dict) -> dict:
        """The ways round stations that lines run through without stopping.

        Such a line (running straight past, or turning a corner there) leaves
        its lane where it reaches the station, follows the station's outline
        at a fixed distance (round its corners, straight along its sides) and
        rejoins its lane, as if it were a border drawn round the station.
        Lines going round the same way wrap one inside the other at their lane
        spacing; every curve of the bundle shares its centre, so they stay
        parallel all the way round. A line running straight past goes round
        the side its lane is on (a lane right over the station's centre: the
        side fewer of the station's own lines leave by); lines turning a
        corner go round whichever way crosses fewer of the station's own
        lines, then the shorter way. One that doesn't fit in its stretch of
        track, or would run into the one before it, is left out.
        A line whose corner is clear of the station can still cut under it if
        the station sits inside a wide bend; such bends get a tighter radius.
        Returns ({line: [(stretch it starts on, stretch it ends on, start
        point, end point, SVG path from start)]}, in order along the line,
        {(line, point index): turn radius at most this})."""
        reach = STATION_STROKE_W / 2.0 + SKIRT_GAP + STROKE / 2.0
        flush = SKIRT_GAP <= EPS  # hard against the station: no easing curves
        passes: dict = {}  # (station, way in, way out) -> [(line, stretch in, stretch out, backward, lane point)]
        for i, verts in enumerate(line_verts):
            own = {(v.location.x, v.location.y) for v in lines[i].stations}
            runs, leg_run = line_runs[i], line_leg_run[i]
            for k, (a, b) in enumerate(zip(verts, verts[1:])):
                run = runs[leg_run[k]]
                n = NORMAL[run.orient]
                u = (n[1], -n[0])
                back = _dot(run.dir, u) < 0
                steps = int(round(max(abs(b[0] - a[0]), abs(b[1] - a[1]))))
                for t in range(1, steps):
                    key = (a[0] + run.dir[0] * t, a[1] + run.dir[1] * t)
                    if key in shapes and key not in own:
                        passes.setdefault((key, u, u), []).append((i, k, k, back, line_px[i][k]))
                if k + 2 < len(verts) and b in shapes and b not in own:
                    # turns a corner at a station it doesn't stop at
                    d1, d2 = _unit(run.dir), _unit(runs[leg_run[k + 1]].dir)
                    r1, r2 = (-d2[0], -d2[1]), (-d1[0], -d1[1])
                    if (r1, r2) < (d1, d2):
                        passes.setdefault((b, r1, r2), []).append((i, k + 1, k, True, line_px[i][k + 1]))
                    else:
                        passes.setdefault((b, d1, d2), []).append((i, k, k + 1, False, line_px[i][k + 1]))

        found: dict = {}  # line -> [((stretch, distance along it) at start, the same at end, start, end, path)]
        caps: dict = {}
        tuck = STATION_STROKE_W / 2.0  # a bend may graze the station's outline this deep unnoticed
        for (key, u1, u2), members in passes.items():
            shape = shapes[key]
            core = _hull(self._corners(shape))
            rho0 = shape["r"] + reach
            ring0 = _Outline(core, rho0)
            far = 4.0 * self.cell_px + max(math.hypot(*_sub(c, core[0])) for c in core)
            own_here = at_station.get(key, {}).values()
            bend = u1 != u2
            if not bend:
                # measure along each lane from beside the station, not from the end of the stretch
                members = [(li, a, b, back, (pt[0] + _dot(_sub(core[0], pt), u1) * u1[0],
                                             pt[1] + _dot(_sub(core[0], pt), u1) * u1[1]))
                           for li, a, b, back, pt in members]
                # how near each line comes to the station, drawn the ordinary way
                nearest = [math.hypot(*_sub(pt, _nearest(core, pt))) for _, _, _, _, pt in members]
                n = (-u1[1], u1[0])
                across = [_dot(c, n) for c in core]
                centre = (min(across) + max(across)) / 2.0
                leave = [_dot(d, n) for _, runs in own_here for d in self._exits(key, runs)]
                default = 1 if sum(x > EPS for x in leave) < sum(x < -EPS for x in leave) else -1
                turns = []
                for _, _, _, _, pt in members:
                    off = _dot(pt, n) - centre
                    turns.append(-(default if abs(off) <= EPS else (1 if off > 0 else -1)))
            else:
                nearest = [self._bend_distance(m, core, line_runs, line_leg_run, line_px) + tuck
                           for m in members]
                exits = []  # where the station's own lines cross the grown outline
                for p, runs in own_here:
                    for d in self._exits(key, runs):
                        hit = _touch(core, rho0, 0.0, p, _unit(d), (0.0, 0.0), 0.0, far, False)
                        if hit:
                            exits.append(ring0.where(hit[2]))
                cost = {}
                for turn in (1, -1):
                    crossed, walked = 0, 0.0
                    for (_, _, _, _, pt), gap in zip(members, nearest):
                        joins = _joins(ring0, 0.0, turn, pt, u1, u2, far) if gap < rho0 - EPS else None
                        if joins is None:
                            continue
                        s_on, s_off = ring0.where(joins[0][2]), ring0.where(joins[1][2])
                        length = (turn * (s_off - s_on)) % ring0.length
                        crossed += sum((turn * (e - s_on)) % ring0.length < length - 1e-6 for e in exits)
                        walked += length
                    cost[turn] = (crossed, walked)
                turns = [min((1, -1), key=lambda t: cost[t])] * len(members)

            for turn in (1, -1):
                mine = [(m, gap) for m, gap, t in zip(members, nearest, turns) if t == turn]
                ns1, ns2 = (turn * u1[1], -turn * u1[0]), (turn * u2[1], -turn * u2[0])
                outs = [(_dot(m[4], ns1) + _dot(m[4], ns2)) / 2.0 for m, _ in mine]
                reaches = [out for (_, gap), out in zip(mine, outs) if gap < rho0 - EPS]
                if not reaches:
                    continue
                # the innermost lane that runs into the station hugs it; the
                # lanes outside it go round with it, those inside pass clear
                inner = min(reaches)
                f0 = 0.0 if flush else max(SKIRT_TURN_RADIUS, max(outs) - inner)
                tighten = []
                for ((li, leg_a, leg_b, back, pt), gap), out in zip(mine, outs):
                    if out < inner - EPS:
                        continue
                    ring = _Outline(core, rho0 + out - inner)
                    if bend and gap >= ring.rho - EPS:
                        continue  # its ordinary bend already clears its place in the bundle
                    f = max(0.0, f0 - (out - inner))
                    joins = _joins(ring, f, turn, pt, u1, u2, far)
                    if joins is None:
                        if bend:
                            # only the curve of its bend runs in: a wide bend
                            # with the station inside it
                            tighten.append(((li, leg_a, leg_b, back, pt), ring.rho - tuck))
                        continue
                    start, end, path = _go_round(ring, f, turn, joins)
                    if not path:
                        continue
                    legs = [(leg_a, leg_b)[joins[0][0]], (leg_a, leg_b)[joins[1][0]]]
                    if back:
                        start, end, path = _reverse_wrap((start, end, path))
                        legs.reverse()
                    spots = []
                    for leg, q in zip(legs, (start, end)):
                        p0, p1 = line_px[li][leg], line_px[li][leg + 1]
                        spots.append((leg, _dot(_sub(q, p0), _unit(_sub(p1, p0)))))
                    found.setdefault(li, []).append((spots[0], spots[1], start, end, _wrap_svg(path)))
                caps.update(self._tighter_bends(tighten, core, line_runs, line_leg_run))

        skirts: dict = {}
        for li, wraps in found.items():
            kept, last = [], (0, 0.0)
            for (leg0, t0), (leg1, t1), start, end, path in sorted(wraps, key=lambda w: w[0]):
                room = math.hypot(*_sub(line_px[li][leg1 + 1], line_px[li][leg1]))
                if ((leg0, t0 + EPS) < last or t0 < -EPS or t1 > room + EPS
                        or (leg1, t1) <= (leg0, t0) or leg1 - leg0 not in (0, 1)):
                    continue  # runs into the one before, or off its stretch of track
                kept.append((leg0, leg1, start, end, path))
                last = (leg1, t1)
            if kept:
                skirts[li] = kept
        return skirts, caps

    def _bend(self, member: tuple, line_runs: list, line_leg_run: list) -> tuple:
        """(point index, way in, way out, ordinary turn radius) of a line's
        bend, for a member as in _skirts."""
        li, leg_a, leg_b = member[:3]
        k = max(leg_a, leg_b)
        r_in, r_out = line_runs[li][line_leg_run[li][k - 1]], line_runs[li][line_leg_run[li][k]]
        return k, _unit(r_in.dir), _unit(r_out.dir), self._turn_radius(r_in, r_out)

    def _bend_distance(self, member: tuple, core: list[tuple], line_runs: list, line_leg_run: list,
                       line_px: list) -> float:
        """How near a line turning a corner comes to a station's `core`,
        drawn the ordinary way: straight in, round the bend, straight out."""
        li, p = member[0], member[4]
        k, d_in, d_out, radius = self._bend(member, line_runs, line_leg_run)
        legs = [math.hypot(*_sub(line_px[li][j + 1], line_px[li][j])) for j in (k - 1, k)]
        way = _cross(d_in, d_out)
        tan_half = math.tan(math.atan2(abs(way), _dot(d_in, d_out)) / 2.0) if abs(way) > EPS else 0.0
        # short stretches can force a tighter curve than asked for: try both
        radii = {radius, min(radius, min(legs) / 2.0 / tan_half)} if tan_half > EPS else {0.0}
        def away(q: tuple) -> float:
            return math.hypot(*_sub(q, _nearest(core, q)))
        best = float("inf")
        for r in radii:
            t = r * tan_half
            best = min([best] + [away(q) for q in _bend_curve(p, d_in, d_out, r)])
            for d, length, sign in ((d_in, legs[0], -1.0), (d_out, legs[1], 1.0)):
                lo, hi = min(t, length), length
                for _ in range(40):  # the distance dips once along a straight stretch
                    m1, m2 = lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0
                    if (away((p[0] + sign * m1 * d[0], p[1] + sign * m1 * d[1]))
                            <= away((p[0] + sign * m2 * d[0], p[1] + sign * m2 * d[1]))):
                        hi = m2
                    else:
                        lo = m1
                s_ = (lo + hi) / 2.0
                best = min(best, away((p[0] + sign * s_ * d[0], p[1] + sign * s_ * d[1])))
        return best

    def _tighter_bends(self, members: list, core: list[tuple], line_runs: list, line_leg_run: list) -> dict:
        """Turn radii for lines bending round a station that sits inside the
        bend, small enough that the curves keep their distance from its
        `core`. members = [(member as in _skirts, distance to keep)]. Every
        line gives up the same amount of radius, so curves that were
        concentric stay so. Returns {(line, point index): radius}."""
        bends = [(m[0], m[4], keep) + self._bend(m, line_runs, line_leg_run) for m, keep in members]

        def clears(less: float) -> bool:
            return all(math.hypot(*_sub(q, _nearest(core, q))) >= keep - EPS
                       for _, p, keep, _, d_in, d_out, radius in bends
                       for q in _bend_curve(p, d_in, d_out, max(0.0, radius - less)))

        if not bends or clears(0.0):
            return {}
        lo, hi = 0.0, max(b[6] for b in bends)
        for _ in range(30):
            mid = (lo + hi) / 2.0
            if clears(mid):
                hi = mid
            else:
                lo = mid
        return {(li, k): max(0.0, radius - hi) for li, _, _, k, _, _, radius in bends}

    def _draw_split_dot(self, dwg: svgwrite.Drawing, shape: dict, colours: list[str]):
        """The route dot of a round station several lines stop at: one dot
        cut into equal-width stripes along the "/" diagonal, one per line,
        from top left to bottom right."""
        r = min(STATION_DOT_R, max(0.0, shape["r"] - STATION_STROKE_W / 2.0))
        if r <= EPS:
            return
        e1, e2 = shape["e1"], shape["e2"]
        a, b = shape["a0"], shape["b0"]
        c = (a * e1[0] + b * e2[0], a * e1[1] + b * e2[1])
        u = (SQRT_HALF, SQRT_HALF)    # across the stripes, top left to bottom right
        v = (SQRT_HALF, -SQRT_HALF)   # along them
        n = len(colours)

        def at(t: float, side: float) -> tuple:
            s = side * math.sqrt(max(0.0, r * r - t * t))
            return (c[0] + t * u[0] + s * v[0], c[1] + t * u[1] + s * v[1])

        for k, colour in enumerate(colours):
            t0, t1 = -r + 2 * r * k / n, -r + 2 * r * (k + 1) / n
            p0, p1, q1, q0 = at(t0, 1), at(t1, 1), at(t1, -1), at(t0, -1)
            d = (f"M {p0[0]:.3f},{p0[1]:.3f} A {r:.3f},{r:.3f} 0 0 1 {p1[0]:.3f},{p1[1]:.3f} "
                 f"L {q1[0]:.3f},{q1[1]:.3f} A {r:.3f},{r:.3f} 0 0 1 {q0[0]:.3f},{q0[1]:.3f} Z")
            dwg.add(dwg.path(d=d, fill=colour))

    def draw_metro(self, lines: list[Line], filename: str = "graph.svg"):
        """Write the map to svgs/<filename> under the working directory."""
        os.makedirs(SVG_OUTPUT_PATH, exist_ok=True)
        self.build_drawing(lines, SVG_OUTPUT_PATH / filename).save()

    def to_svg(self, lines: list[Line]) -> str:
        """The map as an SVG document (the same text draw_metro writes)."""
        return SVG_HEADER + self.build_drawing(lines).tostring()

    def save_svg(self, lines: list[Line], path) -> Path:
        """Write the map as an SVG file at path (folders are created)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_svg(lines), encoding="utf-8")
        return path

    def build_drawing(self, lines: list[Line], filename="graph.svg") -> svgwrite.Drawing:
        """Lay out and draw the map; returns the svgwrite drawing, unsaved."""
        _derive()
        width = self.GRID_SIZE[0] * self.cell_px + 2 * self.PADDING
        height = self.GRID_SIZE[1] * self.cell_px + 2 * self.PADDING

        dwg = svgwrite.Drawing(
            filename,
            profile='tiny',
            size=(width, height),
            viewBox=f"0 0 {width} {height}",
        )

        station_groups = self._station_groups(lines)

        # structure: vertices, legs and straight runs per line
        line_verts: list[list[tuple]] = []
        line_runs: list[list[_Run]] = []
        line_leg_run: list[list[int]] = []
        all_runs: list[_Run] = []
        for i, line in enumerate(lines):
            own = {(v.location.x, v.location.y) for v in line.stations}
            verts = self._line_vertices(line, own)
            runs, leg_run = self._build_runs(verts, i) if len(verts) >= 2 else ([], [])
            line_verts.append(verts)
            line_runs.append(runs)
            line_leg_run.append(leg_run)
            all_runs.extend(runs)

        # one lane per straight run, ordered to avoid crossings
        conflicts = self._conflicts(all_runs, station_groups)
        comps = self._components(all_runs, conflicts)
        self._order_lanes(all_runs, comps, conflicts)

        # pixel position of every vertex of every line
        line_px: list[list[tuple]] = []
        for i, verts in enumerate(line_verts):
            runs, leg_run = line_runs[i], line_leg_run[i]
            pxs = []
            for k, p in enumerate(verts):
                here = []
                if k > 0:
                    here.append(runs[leg_run[k - 1]])
                if k < len(leg_run):
                    here.append(runs[leg_run[k]])
                pxs.append(self._vertex_px(p, here))
            line_px.append(pxs)

        # station shapes, centred on the lanes that serve them
        at_station: dict = {}
        station_vertex: dict = {}  # (station, line) -> index of the line's vertex there
        for i, verts in enumerate(line_verts):
            runs, leg_run = line_runs[i], line_leg_run[i]
            members = {(v.location.x, v.location.y) for v in lines[i].stations}
            for k, p in enumerate(verts):
                if p in members and i not in at_station.setdefault(p, {}):
                    here = []
                    if k > 0:
                        here.append(runs[leg_run[k - 1]])
                    if k < len(leg_run):
                        here.append(runs[leg_run[k]])
                    at_station[p][i] = (line_px[i][k], here)
                    station_vertex[(p, i)] = k
        shapes = {
            key: self._station_shape(key, members, at_station.get(key, {}))
            for key, members in station_groups.items()
        }

        # where a capsule reroutes a line underneath it, the line passes
        # through those points instead of its lane point
        moved: dict = {}  # (line, vertex index) -> points
        for key, shape in shapes.items():
            for li, pts in shape.get("moves", {}).items():
                moved[(li, station_vertex[(key, li)])] = pts

        # route dots, laid out now: making room for them can stretch a station,
        # and lines going round it must go round the stretched outline
        show_dots = STATION_DOTS if self.station_dots is None else self.station_dots
        station_dots: dict = {}  # key -> [(colour, centre, radius)], or ("split", colours)
        for key, members in (station_groups.items() if show_dots else ()):
            here, shape = at_station.get(key, {}), shapes[key]
            points = []
            for li in members:
                if li not in here:
                    continue
                moves = shape.get("moves", {}).get(li)
                if moves:  # rerouted under a capsule: where it meets the centre line
                    p = (sum(q[0] for q in moves) / len(moves), sum(q[1] for q in moves) / len(moves))
                else:
                    p = here[li][0]
                points.append((self._line_color(lines[li], li), p, here[li][1]))
            wide, tall = shape["a1"] - shape["a0"] > EPS, shape["b1"] - shape["b0"] > EPS
            placed = None
            if len(points) > 1 and not wide and not tall:
                # lines sharing a round station: one dot, split diagonally
                placed = ("split", [colour for colour, _, _ in points])
            elif wide and tall:
                # a box: dots on the grid its lanes make, corners first
                placed = self._box_dots(key, shape, points)
            if placed is None:
                placed = self._station_dots(shape, [(colour, p) for colour, p, _ in points])
            station_dots[key] = placed

        avoid = AVOID_OTHER_STATIONS if self.avoid_other_stations is None else self.avoid_other_stations
        skirts, tighter = (self._skirts(lines, line_verts, line_runs, line_leg_run, line_px, shapes, at_station)
                           if avoid else ({}, {}))

        # lines: one continuous path each, running underneath the stations.
        # A turn at one of the line's own stations is a square corner, which
        # the station hides; elsewhere turns are arcs.
        for i, verts in enumerate(line_verts):
            if len(verts) < 2:
                continue
            runs, leg_run = line_runs[i], line_leg_run[i]
            own = {(v.location.x, v.location.y) for v in lines[i].stations}
            n = len(verts)
            pxs: list = []
            dirs: list = []
            corner: list = []  # turn radius at each point (ends ignored)
            raw: dict = {}     # point index -> ready-made path from it to the next point
            wraps, w = skirts.get(i, []), 0
            for k in range(n):
                pts = moved.get((i, k), [line_px[i][k]])
                if k > 0:
                    leg_dir = runs[leg_run[k - 1]].dir
                    round_corner = False
                    while w < len(wraps) and wraps[w][0] == k - 1:
                        _, leg_out, start, end, path = wraps[w]
                        w += 1
                        raw[len(pxs)] = path
                        # one that ends on the next stretch has gone round
                        # the corner here, and stands in for this point
                        round_corner = leg_out == k
                        for q, d in ((start, leg_dir), (end, runs[leg_run[k]].dir if round_corner else leg_dir)):
                            dirs.append(d)
                            pxs.append(q)
                            corner.append(0.0)
                    if round_corner:
                        continue
                    dirs.append(leg_dir)
                for j, q in enumerate(pts):
                    if j > 0:
                        dirs.append((0, 0))  # hop along a capsule's centre line
                    pxs.append(q)
                    if len(pts) > 1 or k in (0, n - 1) or verts[k] in own:
                        corner.append(0.0)
                    else:
                        corner.append(min(self._turn_radius(runs[leg_run[k - 1]], runs[leg_run[k]]),
                                          tighter.get((i, k), float("inf"))))
            turns = corner[1:-1]
            d_str = self._line_path(pxs, dirs, turns, raw)
            if LANE_STEP > STROKE + EPS:
                # a paper-coloured casing reaching one gap past each side: it
                # just meets the lines beside this one, and keeps this line's
                # gap where it crosses others
                dwg.add(dwg.path(d=d_str, fill="none", stroke=GAP_COLOR,
                                 stroke_width=2 * LANE_STEP - STROKE, stroke_miterlimit=LINE_MITER_LIMIT))
            dwg.add(dwg.path(d=d_str, fill="none", stroke=self._line_color(lines[i], i),
                             stroke_width=STROKE, stroke_miterlimit=LINE_MITER_LIMIT))

        # stations on top, one shape per location
        for key in station_groups:
            self._draw_station(dwg, shapes[key])
            found = station_dots.get(key, ())
            if found and found[0] == "split":
                self._draw_split_dot(dwg, shapes[key], found[1])
                continue
            for colour, centre, r in found:
                dwg.add(dwg.circle(center=centre, r=r, fill=colour))

        return dwg
