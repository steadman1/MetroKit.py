import os
from pathlib import Path
import sys
import math
from itertools import permutations
import svgwrite

absolute_path = os.path.abspath(os.path.join(os.path.dirname(__file__)))
sys.path.append(absolute_path)

from Lines import Line
from Point import Point

SVG_OUTPUT_PATH = Path.cwd().joinpath("svgs")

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
TURN_RADIUS = 12.0        # radius of a 90deg turn on the centre lane (px); 0 = sharp corners
OFFSET_STEP_FACTOR = 1.0  # spacing between side-by-side lanes, as a multiple of STROKE (1.0 = touching)
STATION_R = 6.0           # every station (circle or capsule) is 2 * STATION_R wide
STATION_STROKE_W = 2.5
MAX_ORDER_SWEEPS = 8      # passes of the lane-order search

LANE_STEP = STROKE * OFFSET_STEP_FACTOR
EPS = 1e-6


class _Run:
    """A maximal straight stretch of one line. It keeps one lane (a fixed
    perpendicular offset) along its whole length, so a line never jogs
    sideways mid-stretch; it can only change lane by turning 90deg."""

    def __init__(self, line: int, start: tuple, end: tuple) -> None:
        self.line = line
        self.start = start
        self.end = end
        self.dir = (_sign(end[0] - start[0]), _sign(end[1] - start[1]))
        self.orient = "H" if self.dir[1] == 0 else "V"
        if self.orient == "H":
            self.coord = start[1]
            self.lo, self.hi = sorted((start[0], end[0]))
        else:
            self.coord = start[0]
            self.lo, self.hi = sorted((start[1], end[1]))
        self.lane = 0
        self.offset = 0.0
        self.comp = -1
        self.prev = None  # run before this one on the same line (meets at self.start)
        self.next = None  # run after this one (meets at self.end)

    def along(self, p: tuple) -> float:
        return p[0] if self.orient == "H" else p[1]

    def lateral(self) -> tuple:
        """Pixel shift of this run off its grid row/column."""
        return (0.0, self.offset) if self.orient == "H" else (self.offset, 0.0)


def _sign(v: float) -> int:
    return (v > 0) - (v < 0)


def _dot(a: tuple, b: tuple) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _sub(a: tuple, b: tuple) -> tuple:
    return (a[0] - b[0], a[1] - b[1])


class Renderer:
    def __init__(self, GRID_SIZE: tuple[int, int], CELL_SIZE: int) -> None:
        os.makedirs(SVG_OUTPUT_PATH, exist_ok=True)

        self.GRID_SIZE: tuple[int, int] = GRID_SIZE
        self.CELL_SIZE: int = CELL_SIZE
        self.PADDING: int = 10
        self.cell_px: float = CELL_SIZE / 2.0

    # ---------- helpers ----------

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
        """Grid points of a line that matter for drawing: its ends, every 90deg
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
            n = int(round(abs(b[0] - a[0]) + abs(b[1] - a[1])))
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
        runs on the same row/column that share track, or that meet at a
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
                        p = (lo, a.coord) if a.orient == "H" else (a.coord, lo)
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
        they turn off it (both directions are counted, consistently)."""
        cost = 0
        for a in comp:
            for p, e, s, n in self._end_events(a):
                pa = a.along(p)
                for c in comp:
                    if c.line == a.line:
                        continue
                    rel = _dot(_sub(c.lateral(), a.lateral()), s)
                    # c carries straight on past the point where a turns off
                    covers = c.lo - EPS <= pa <= c.hi + EPS
                    beyond = (c.hi > pa + EPS) if (e[0] + e[1]) > 0 else (c.lo < pa - EPS)
                    if covers and beyond:
                        if rel > EPS:
                            cost += 1
                        continue
                    for pc, ec, sc, nc in self._end_events(c):
                        if pc != p or ec != e:
                            continue
                        if sc == (-s[0], -s[1]):
                            # they split in opposite directions
                            if rel > EPS:
                                cost += 1
                        elif sc == s:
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
        x, y = self._get_cell_pos(p[0], p[1])
        dx = dy = 0.0
        for r in runs_here:
            lx, ly = r.lateral()
            if r.orient == "H":
                dy = ly
            else:
                dx = lx
        return (x + dx, y + dy)

    def _station_shape(self, key: tuple, members: list[int], at: dict) -> dict:
        """A rounded rectangle with corner radius r around the lanes of the
        station's lines: its width spans the lanes running vertically through
        the station, its height the lanes running horizontally. One line (or
        one each way) gives a circle; n parallel lines give a 1 x n pill.
        `at[line]` = (pixel point of that line at the station, runs touching it).
        Returns {"x0", "x1", "y0", "y1", "r"}: the rectangle before rounding."""
        here = [at[li] for li in members if li in at]
        if not here:
            cx, cy = self._get_cell_pos(key[0], key[1])
            return {"x0": cx, "x1": cx, "y0": cy, "y1": cy, "r": STATION_R}

        # a vertical track sets an x the station must cover; a horizontal one a y
        xs = [p[0] for p, runs in here if any(r.orient == "V" for r in runs)]
        ys = [p[1] for p, runs in here if any(r.orient == "H" for r in runs)]
        if not xs:
            xs = [sum(p[0] for p, _ in here) / len(here)]
        if not ys:
            ys = [sum(p[1] for p, _ in here) / len(here)]
        return {"x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys), "r": STATION_R}

    # ---------- drawing ----------

    def _line_path(self, verts_px: list[tuple], dirs: list[tuple], turns: list[float]) -> str:
        """SVG path for a whole line: straight legs joined by circular 90deg
        turns. dirs[k] is the direction of leg k; turns[k] is the nominal
        radius at interior vertex k+1 (0 = square corner)."""
        n = len(verts_px)
        legs = [math.hypot(*_sub(verts_px[k + 1], verts_px[k])) for k in range(n - 1)]

        def avail(leg: int, other_vertex: int) -> float:
            # a leg is shared with the turn at its other end, unless that end
            # is the line's terminus or a square corner
            if other_vertex in (0, n - 1) or turns[other_vertex - 1] <= EPS:
                return legs[leg]
            return legs[leg] / 2.0

        radii = []
        for k, r in enumerate(turns):
            if r <= EPS:
                radii.append(0.0)
                continue
            radii.append(max(0.0, min(r, avail(k, k), avail(k + 1, k + 2))))

        parts = [f"M {verts_px[0][0]:.3f},{verts_px[0][1]:.3f}"]
        for k, r in enumerate(radii):
            p = verts_px[k + 1]
            d_in, d_out = dirs[k], dirs[k + 1]
            if d_in == d_out:
                continue  # a station part-way along a straight stretch
            if r <= EPS:
                parts.append(f"L {p[0]:.3f},{p[1]:.3f}")
                continue
            t_in = (p[0] - d_in[0] * r, p[1] - d_in[1] * r)
            t_out = (p[0] + d_out[0] * r, p[1] + d_out[1] * r)
            sweep = 1 if (d_in[0] * d_out[1] - d_in[1] * d_out[0]) > 0 else 0
            parts.append(f"L {t_in[0]:.3f},{t_in[1]:.3f}")
            parts.append(f"A {r:.3f},{r:.3f} 0 0 {sweep} {t_out[0]:.3f},{t_out[1]:.3f}")
        parts.append(f"L {verts_px[-1][0]:.3f},{verts_px[-1][1]:.3f}")
        return " ".join(parts)

    def _turn_radius(self, r_in: _Run, r_out: _Run) -> float:
        """Radius for a turn so lines turning together stay concentric: the
        outer lane gets a wider arc, the inner one a tighter arc."""
        d_in, d_out = r_in.dir, r_out.dir
        outward_in = _dot(r_in.lateral(), (-d_out[0], -d_out[1]))
        outward_out = _dot(r_out.lateral(), d_in)
        return max(0.0, TURN_RADIUS + (outward_in + outward_out) / 2.0)

    def _draw_station(self, dwg: svgwrite.Drawing, shape: dict):
        r = shape["r"]
        x0, x1, y0, y1 = shape["x0"], shape["x1"], shape["y0"], shape["y1"]
        if x1 - x0 <= EPS and y1 - y0 <= EPS:
            dwg.add(dwg.circle(center=(x0, y0), r=r, fill="white", stroke="black",
                               stroke_width=STATION_STROKE_W))
            return
        dwg.add(dwg.rect(insert=(x0 - r, y0 - r), size=(x1 - x0 + 2 * r, y1 - y0 + 2 * r),
                         rx=r, ry=r, fill="white", stroke="black",
                         stroke_width=STATION_STROKE_W))

    def draw_metro(self, lines: list[Line], filename: str = "graph.svg"):
        width = self.GRID_SIZE[0] * self.cell_px + 2 * self.PADDING
        height = self.GRID_SIZE[1] * self.cell_px + 2 * self.PADDING

        dwg = svgwrite.Drawing(
            SVG_OUTPUT_PATH / filename,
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
        shapes = {
            key: self._station_shape(key, members, at_station.get(key, {}))
            for key, members in station_groups.items()
        }

        # lines: one continuous path each, running underneath the stations.
        # A turn at one of the line's own stations is a square corner, which
        # the station hides; elsewhere turns are arcs.
        for i, verts in enumerate(line_verts):
            if len(verts) < 2:
                continue
            runs, leg_run, pxs = line_runs[i], line_leg_run[i], line_px[i]
            own = {(v.location.x, v.location.y) for v in lines[i].stations}
            dirs = [runs[leg_run[k]].dir for k in range(len(verts) - 1)]
            turns = [0.0 if verts[k] in own
                     else self._turn_radius(runs[leg_run[k - 1]], runs[leg_run[k]])
                     for k in range(1, len(verts) - 1)]
            d_str = self._line_path(pxs, dirs, turns)
            dwg.add(dwg.path(d=d_str, fill="none", stroke=self._get_color(i),
                             stroke_width=STROKE))

        # stations on top, one shape per location
        for key in station_groups:
            self._draw_station(dwg, shapes[key])

        dwg.save()
