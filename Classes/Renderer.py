import os
from pathlib import Path
import sys
import math
import svgwrite

absolute_path = os.path.abspath(os.path.join(os.path.dirname(__file__)))
sys.path.append(absolute_path)

from Edge import Edge
from Lines import Line
from Point import Point
from Vertex import Vertex, VertexType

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
BEVEL_PX = 12.0
OFFSET_STEP_FACTOR = 1.0  # perpendicular spacing between shared tracks, as multiple of STROKE (1.0 = touching)
STATION_R = 5.0
STATION_STROKE_W = 2.0
STATION_EDGE_PAD = 2.0  # extra gap between line end and station circle edge
CAPSULE_PAD = 4.0      # extra width around the side-by-side tracks
CAPSULE_LEN_EXTRA = 10.0  # extra capsule length along the axis (beyond width)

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

    def _get_cell_pos(self, x: int, y: int) -> tuple[float, float]:
        return (x * self.cell_px + self.PADDING, y * self.cell_px + self.PADDING)

    def _unit(self, a: Point, b: Point) -> tuple[float, float]:
        dx = b.x - a.x
        dy = b.y - a.y
        mag = math.sqrt(dx * dx + dy * dy)
        if mag == 0:
            return (0.0, 0.0)
        return (dx / mag, dy / mag)

    def _perp(self, d: tuple[float, float]) -> tuple[float, float]:
        # perpendicular in screen coords (x right, y down)
        return (-d[1], d[0])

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

    def _build_shared_map(self, lines: list[Line]):
        """unit-segment key -> set of line indices that share it."""
        line_segments: list[set] = []
        for line in lines:
            s: set = set()
            for seg in line.segments:
                for edge in seg.edges:
                    for key in edge.rasterize_unit_segments():
                        s.add(key)
            line_segments.append(s)

        shared_map: dict = {}
        for i, s in enumerate(line_segments):
            for key in s:
                shared_map.setdefault(key, set()).add(i)
        return shared_map

    def _compute_offset(self, key: tuple, line_index: int, shared_map: dict) -> float:
        group = shared_map.get(key, {line_index})
        if len(group) <= 1:
            return 0.0
        members = sorted(group)
        n = len(members)
        idx = members.index(line_index)
        step = STROKE * OFFSET_STEP_FACTOR
        return (idx - (n - 1) / 2.0) * step

    def _line_runs(self, pts: list[Point], line_index: int, shared_map: dict) -> list[dict]:
        """Group polyline into runs of constant direction and offset."""
        if len(pts) < 2:
            return []

        steps = []
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            # Split multi-cell steps into unit segments so each unit
            # segment gets its own offset from the shared map.
            dx = b.x - a.x
            dy = b.y - a.y
            dist = abs(dx) + abs(dy)  # Manhattan distance (axis-aligned)
            if dist == 0:
                continue
            ux = dx / dist
            uy = dy / dist
            for j in range(dist):
                p1 = Point(a.x + ux * j, a.y + uy * j)
                p2 = Point(a.x + ux * (j + 1), a.y + uy * (j + 1))
                d = self._unit(p1, p2)
                key = tuple(sorted(((p1.x, p1.y), (p2.x, p2.y))))
                offset = self._compute_offset(key, line_index, shared_map)
                steps.append({
                    "start": Point(p1.x, p1.y),
                    "end": Point(p2.x, p2.y),
                    "dir": d,
                    "offset": offset,
                })

        runs: list[dict] = []
        for step in steps:
            key = (round(step["dir"][0], 6), round(step["dir"][1], 6), round(step["offset"], 6))
            if runs and runs[-1]["key"] == key:
                runs[-1]["end"] = step["end"]
                runs[-1]["points"].append(step["end"])
            else:
                runs.append({
                    "key": key,
                    "start": step["start"],
                    "end": step["end"],
                    "points": [step["start"], step["end"]],
                    "dir": step["dir"],
                    "offset": step["offset"],
                })

        # Mark start/end corners
        for i, run in enumerate(runs):
            run["has_start_corner"] = (i > 0)
            run["has_end_corner"] = (i < len(runs) - 1)

        return runs

    def _corner_info(self, runs: list[dict], idx: int) -> dict:
        """Corner info for the junction between run idx-1 and run idx."""
        prev_run = runs[idx - 1]
        cur_run = runs[idx]
        return {
            "point": Point(prev_run["end"].x, prev_run["end"].y),
            "d_in": prev_run["dir"],
            "perp_in": self._perp(prev_run["dir"]),
            "o_in": prev_run["offset"],
            "d_out": cur_run["dir"],
            "perp_out": self._perp(cur_run["dir"]),
            "o_out": cur_run["offset"],
        }

    def _station_groups(self, lines: list[Line]) -> dict:
        """location key -> list of (line_index, station Vertex) for that location."""
        groups: dict = {}
        for i, line in enumerate(lines):
            for v in line.stations:
                key = (v.location.x, v.location.y)
                groups.setdefault(key, []).append((i, v))
        return groups

    def _station_touch_dirs(self, lines: list[Line], shared_map: dict) -> dict:
        """station key -> list of (line_index, outward unit dir in grid coords).
        Outward means away from the station along the track."""
        touch: dict = {}
        for li, line in enumerate(lines):
            pts = self._line_polyline(line)
            runs = self._line_runs(pts, li, shared_map)
            for run in runs:
                s = run["start"]
                e = run["end"]
                d = run["dir"]
                for v in line.stations:
                    key = (v.location.x, v.location.y)
                    sx, sy = v.location.x, v.location.y
                    horizontal = abs(d[0]) > abs(d[1])
                    on_axis = (abs(sy - s.y) < 1e-6) if horizontal else (abs(sx - s.x) < 1e-6)
                    if not on_axis:
                        continue
                    along = sx if horizontal else sy
                    lo = min(s.x if horizontal else s.y, e.x if horizontal else e.y)
                    hi = max(s.x if horizontal else s.y, e.x if horizontal else e.y)
                    if along < lo - 1e-6 or along > hi + 1e-6:
                        continue
                    is_start = (abs(sx - s.x) < 1e-6 and abs(sy - s.y) < 1e-6)
                    is_end = (abs(sx - e.x) < 1e-6 and abs(sy - e.y) < 1e-6)
                    if is_start and not is_end:
                        # run starts at station: track extends away in dir d
                        touch.setdefault(key, []).append((li, d))
                    elif is_end and not is_start:
                        # run ends at station: track extends away in -d
                        touch.setdefault(key, []).append((li, (-d[0], -d[1])))
                    else:
                        # mid-run (or zero-length) station: both directions
                        touch.setdefault(key, []).append((li, d))
                        touch.setdefault(key, []).append((li, (-d[0], -d[1])))
        # collapse duplicate (line, dir) entries
        collapsed: dict = {}
        for key, lst in touch.items():
            seen = set()
            out = []
            for li, d in lst:
                sig = (li, round(d[0], 6), round(d[1], 6))
                if sig in seen:
                    continue
                seen.add(sig)
                out.append((li, d))
            collapsed[key] = out
        return collapsed

    def _station_capsule(self, key: tuple, station_groups: dict, touch_dirs: dict,
                         lines: list[Line], shared_map: dict) -> dict:
        """Geometry for a station location. Returns either a circle dict
        {kind:'circle', r} or a capsule dict {kind:'capsule', axis, center,
        half_len, r}."""
        group = station_groups.get(key, [])
        distinct = len({li for li, _ in group})
        if distinct <= 1:
            return {"kind": "circle", "r": STATION_R}

        base_px = self._get_cell_pos(key[0], key[1])
        step = STROKE * OFFSET_STEP_FACTOR
        width = (distinct - 1) * step + STROKE + 2 * (CAPSULE_PAD / 2.0)
        length = width + CAPSULE_LEN_EXTRA
        half_len = (length - width) / 2.0  # straight half-length along axis

        # collect touch directions for this station
        dirs = touch_dirs.get(key, [])
        # straight-through line: a line whose two touch dirs are opposite
        axis = None
        for i in range(len(dirs)):
            for j in range(i + 1, len(dirs)):
                d1, d2 = dirs[i][1], dirs[j][1]
                if dirs[i][0] == dirs[j][0] and abs(d1[0] + d2[0]) < 1e-6 and abs(d1[1] + d2[1]) < 1e-6:
                    axis = d1  # straight-through line -> its axis
                    break
            if axis is not None:
                break
        if axis is None:
            # count horizontal vs vertical touches
            h = 0
            v = 0
            for _, d in dirs:
                if abs(d[0]) > abs(d[1]):
                    h += 1
                else:
                    v += 1
            axis = (0.0, 1.0) if v >= h else (1.0, 0.0)

        # normalize axis to unit length
        mag = math.hypot(axis[0], axis[1])
        axis = (axis[0] / mag, axis[1] / mag)

        # mean touch dir -> flip axis so it points toward the tracks
        mean = (0.0, 0.0)
        for _, d in dirs:
            mean = (mean[0] + d[0], mean[1] + d[1])
        if len(dirs) > 0:
            mean = (mean[0] / len(dirs), mean[1] / len(dirs))
            if mean[0] * axis[0] + mean[1] * axis[1] < 0:
                axis = (-axis[0], -axis[1])

        # center the capsule on the station point itself; extra length is
        # split symmetrically along the axis so the station stays centered
        center = base_px

        return {
            "kind": "capsule",
            "axis": axis,
            "center": center,
            "half_len": half_len,
            "r": width / 2.0,
            "width": width,
            "length": length,
        }

    def _capsule_boundary_distance(self, center: tuple, axis: tuple, half_len: float,
                                    r: float, d: tuple) -> float:
        """Distance from center along unit dir d to the capsule boundary."""
        h = half_len
        ax, ay = axis
        cx, cy = center
        # segment from A to B
        A = (cx - ax * h, cy - ay * h)
        def dist_at(t):
            px = cx + t * d[0]
            py = cy + t * d[1]
            vx = px - A[0]
            vy = py - A[1]
            s = vx * ax + vy * ay
            s = max(0.0, min(2.0 * h, s))
            qx = A[0] + ax * s
            qy = A[1] + ay * s
            return math.hypot(px - qx, py - qy)
        lo, hi = 0.0, 400.0
        for _ in range(40):
            mid = (lo + hi) / 2.0
            if dist_at(mid) - r < 0:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2.0

    # ---------- drawing ----------

    def _draw_run_path(self, dwg: svgwrite.Drawing, start_px: tuple, end_px: tuple, color: str, width: float):
        if start_px == end_px:
            return
        dwg.add(dwg.line(
            start=start_px,
            end=end_px,
            stroke=color,
            stroke_width=width,
        ))

    def _draw_bevel(self, dwg: svgwrite.Drawing, corner: dict, color: str):
        c = corner["point"]
        d_in = corner["d_in"]
        perp_in = corner["perp_in"]
        o_in = corner["o_in"]
        d_out = corner["d_out"]
        perp_out = corner["perp_out"]
        o_out = corner["o_out"]

        c_px = self._get_cell_pos(c.x, c.y)
        r = BEVEL_PX

        # incoming trim point
        p_in = (c_px[0] - d_in[0] * r + perp_in[0] * o_in, c_px[1] - d_in[1] * r + perp_in[1] * o_in)
        # outgoing trim point
        p_out = (c_px[0] + d_out[0] * r + perp_out[0] * o_out, c_px[1] + d_out[1] * r + perp_out[1] * o_out)

        # Control point for a quadratic bezier that is tangent to BOTH
        # segments at p_in and p_out: it must lie on the line through p_in
        # along d_in and on the line through p_out along d_out.
        # Solve: p_in + lam*d_in = p_out + mu*d_out
        #   lam = ((p_out - p_in) x d_out) / (d_in x d_out)
        vx = p_out[0] - p_in[0]
        vy = p_out[1] - p_in[1]
        cross = d_in[0] * d_out[1] - d_in[1] * d_out[0]
        if abs(cross) < 1e-9:
            # Parallel segments — shouldn't happen at a real corner; fall back
            # to the corner itself.
            control = (c_px[0], c_px[1])
        else:
            lam = (vx * d_out[1] - vy * d_out[0]) / cross
            control = (p_in[0] + lam * d_in[0], p_in[1] + lam * d_in[1])

        # quadratic bezier M p_in Q control p_out
        d_str = f"M {p_in[0]},{p_in[1]} Q {control[0]},{control[1]} {p_out[0]},{p_out[1]}"
        dwg.add(dwg.path(
            d=d_str,
            fill="none",
            stroke=color,
            stroke_width=STROKE,
        ))

    def _draw_line_path(self, dwg: svgwrite.Drawing, line: Line, line_index: int, shared_map: dict,
                        station_groups: dict, station_shapes: dict):
        color = self._get_color(line_index)
        pts = self._line_polyline(line)
        if len(pts) < 2:
            return

        runs = self._line_runs(pts, line_index, shared_map)
        if not runs:
            return

        # Build a set of station grid points for this line
        line_station_points = set()
        for v in line.stations:
            line_station_points.add((v.location.x, v.location.y))

        # Draw bevels first (so they sit under the run endpoints).
        # Skip bevels at station corners — the line must not curve under the station.
        for i in range(1, len(runs)):
            corner = self._corner_info(runs, i)
            corner_key = (corner["point"].x, corner["point"].y)
            if corner_key in line_station_points:
                continue
            self._draw_bevel(dwg, corner, color)

        # Draw runs
        for i, run in enumerate(runs):
            dir_ = run["dir"]
            perp = self._perp(dir_)
            offset = run["offset"]

            start_key = (run["start"].x, run["start"].y)
            end_key = (run["end"].x, run["end"].y)
            start_is_station = start_key in line_station_points
            end_is_station = end_key in line_station_points

            start_px = self._get_cell_pos(run["start"].x, run["start"].y)
            end_px = self._get_cell_pos(run["end"].x, run["end"].y)

            # Start trim
            if run["has_start_corner"] and not start_is_station:
                start_px = (start_px[0] + dir_[0] * BEVEL_PX + perp[0] * offset,
                            start_px[1] + dir_[1] * BEVEL_PX + perp[1] * offset)
            elif start_is_station:
                shape = station_shapes.get(start_key, {"kind": "circle", "r": STATION_R})
                trim = self._trim_distance(shape, dir_) + STATION_EDGE_PAD
                start_px = (start_px[0] + dir_[0] * trim + perp[0] * offset,
                            start_px[1] + dir_[1] * trim + perp[1] * offset)
            else:
                start_px = (start_px[0] + perp[0] * offset, start_px[1] + perp[1] * offset)

            # End trim
            if run["has_end_corner"] and not end_is_station:
                end_px = (end_px[0] - dir_[0] * BEVEL_PX + perp[0] * offset,
                          end_px[1] - dir_[1] * BEVEL_PX + perp[1] * offset)
            elif end_is_station:
                shape = station_shapes.get(end_key, {"kind": "circle", "r": STATION_R})
                trim = self._trim_distance(shape, (-dir_[0], -dir_[1])) + STATION_EDGE_PAD
                end_px = (end_px[0] - dir_[0] * trim + perp[0] * offset,
                          end_px[1] - dir_[1] * trim + perp[1] * offset)
            else:
                end_px = (end_px[0] + perp[0] * offset, end_px[1] + perp[1] * offset)

            self._draw_run_path(dwg, start_px, end_px, color, STROKE)

    def _trim_distance(self, shape: dict, outward_dir: tuple) -> float:
        """Distance from station center along outward_dir (grid coords) to the
        station shape boundary. outward_dir may be grid or pixel-space (unit)."""
        if shape["kind"] == "circle":
            return shape["r"]
        center = shape["center"]
        axis = shape["axis"]
        half_len = shape["half_len"]
        r = shape["r"]
        # convert grid-space direction to pixel-space (same unit scale, 1 cell = cell_px px)
        d = (outward_dir[0], outward_dir[1])
        return self._capsule_boundary_distance(center, axis, half_len, r, d)

    def _draw_station(self, dwg: svgwrite.Drawing, key: tuple, shape: dict):
        if shape["kind"] == "circle":
            pos = self._get_cell_pos(key[0], key[1])
            dwg.add(
                dwg.circle(
                    center=pos,
                    r=shape["r"],
                    fill="white",
                    stroke="black",
                    stroke_width=STATION_STROKE_W,
                )
            )
            return

        # capsule
        axis = shape["axis"]
        center = shape["center"]
        half_len = shape["half_len"]
        r = shape["r"]
        ax, ay = axis
        cx, cy = center
        A = (cx - ax * half_len, cy - ay * half_len)
        B = (cx + ax * half_len, cy + ay * half_len)

        # path: semicircle cap at A, line to B, semicircle cap at B
        # Build arc endpoints using perpendicular
        px, py = -ay, ax
        # A-cap: from B side going around A
        pA1 = (A[0] + px * r, A[1] + py * r)
        pA2 = (A[0] - px * r, A[1] - py * r)
        pB1 = (B[0] + px * r, B[1] + py * r)
        pB2 = (B[0] - px * r, B[1] - py * r)

        d_str = (
            f"M {pA1[0]},{pA1[1]}"
            f" L {pB1[0]},{pB1[1]}"
            f" A {r},{r} 0 0 0 {pB2[0]},{pB2[1]}"
            f" L {pA2[0]},{pA2[1]}"
            f" A {r},{r} 0 0 0 {pA1[0]},{pA1[1]}"
            f" Z"
        )
        dwg.add(dwg.path(
            d=d_str,
            fill="white",
            stroke="black",
            stroke_width=STATION_STROKE_W,
        ))

    def draw_metro(self, lines: list[Line], filename: str = "graph.svg"):
        width = self.GRID_SIZE[0] * self.cell_px + 2 * self.PADDING
        height = self.GRID_SIZE[1] * self.cell_px + 2 * self.PADDING

        dwg = svgwrite.Drawing(
            SVG_OUTPUT_PATH / filename,
            profile='tiny',
            size=(width, height),
            viewBox=f"0 0 {width} {height}",
        )

        # Build shared-track map once
        shared_map = self._build_shared_map(lines)

        # Build station groups
        station_groups = self._station_groups(lines)

        # Build touch dirs and capsule shapes
        touch_dirs = self._station_touch_dirs(lines, shared_map)
        station_shapes = {}
        for key, group in station_groups.items():
            station_shapes[key] = self._station_capsule(key, station_groups, touch_dirs, lines, shared_map)

        # Draw lines first (so stations sit on top)
        for i, line in enumerate(lines):
            self._draw_line_path(dwg, line, i, shared_map, station_groups, station_shapes)

        # Draw stations on top — one shape per location
        for key, group in station_groups.items():
            self._draw_station(dwg, key, station_shapes[key])

        dwg.save()
