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
OFFSET_STEP_FACTOR = 1.3  # perpendicular spacing between shared tracks, as multiple of STROKE
STATION_R = 5.0
STATION_STROKE_W = 2.0
STATION_EDGE_PAD = 2.0  # extra gap between line end and station circle edge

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
            d = self._unit(a, b)
            key = tuple(sorted(((a.x, a.y), (b.x, b.y))))
            offset = self._compute_offset(key, line_index, shared_map)
            steps.append({
                "start": Point(a.x, a.y),
                "end": Point(b.x, b.y),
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

    def _station_track_direction(self, lines: list[Line], key: tuple) -> tuple[float, float]:
        """Average direction of incident tracks at this station, across all lines."""
        dirs: list[tuple[float, float]] = []
        for line in lines:
            for seg in line.segments:
                for v in seg.vertices:
                    if v.type.value == VertexType.STATION.value and (v.location.x, v.location.y) == key:
                        for e in seg.edges:
                            if e.start.x == key[0] and e.start.y == key[1]:
                                d = self._unit(e.start, e.end)
                                if d != (0.0, 0.0):
                                    dirs.append(d)
                            elif e.end.x == key[0] and e.end.y == key[1]:
                                d = self._unit(e.end, e.start)
                                if d != (0.0, 0.0):
                                    dirs.append(d)
        if not dirs:
            return (1.0, 0.0)
        avg = (sum(d[0] for d in dirs) / len(dirs), sum(d[1] for d in dirs) / len(dirs))
        mag = math.sqrt(avg[0] ** 2 + avg[1] ** 2)
        if mag == 0:
            return (1.0, 0.0)
        return (avg[0] / mag, avg[1] / mag)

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

        # control point: corner shifted by average offset along average perpendicular
        perp_avg = (perp_in[0] + perp_out[0], perp_in[1] + perp_out[1])
        mag = math.sqrt(perp_avg[0] ** 2 + perp_avg[1] ** 2)
        if mag == 0:
            perp_avg = perp_in
        else:
            perp_avg = (perp_avg[0] / mag, perp_avg[1] / mag)
        o_avg = (o_in + o_out) / 2.0
        control = (c_px[0] + perp_avg[0] * o_avg, c_px[1] + perp_avg[1] * o_avg)

        # quadratic bezier M p_in Q control p_out
        d_str = f"M {p_in[0]},{p_in[1]} Q {control[0]},{control[1]} {p_out[0]},{p_out[1]}"
        dwg.add(dwg.path(
            d=d_str,
            fill="none",
            stroke=color,
            stroke_width=STROKE,
        ))

    def _draw_line_path(self, dwg: svgwrite.Drawing, line: Line, line_index: int, shared_map: dict,
                        station_groups: dict, station_circle_positions: dict):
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
                # Trim to the circle edge along the track direction,
                # accounting for the spread position of this line's circle.
                circle_pos = station_circle_positions[start_key][line_index]
                # Direction from circle center to track start
                dx = start_px[0] - circle_pos[0]
                dy = start_px[1] - circle_pos[1]
                mag = math.sqrt(dx * dx + dy * dy)
                if mag == 0:
                    # Circle is at the same point as the track start (single-line station);
                    # trim by circle radius + pad along track direction
                    start_px = (start_px[0] + dir_[0] * (STATION_R + STATION_EDGE_PAD) + perp[0] * offset,
                                start_px[1] + dir_[1] * (STATION_R + STATION_EDGE_PAD) + perp[1] * offset)
                else:
                    # Trim along the track direction, but stop at the circle edge
                    # along the track direction (not the circle center direction).
                    # Circle edge along track direction: project circle onto track axis.
                    # Simplest robust approach: trim by circle radius + pad along track dir,
                    # then shift so the line ends at the circle edge.
                    trim = STATION_R + STATION_EDGE_PAD
                    start_px = (start_px[0] + dir_[0] * trim + perp[0] * offset,
                                start_px[1] + dir_[1] * trim + perp[1] * offset)
            else:
                start_px = (start_px[0] + perp[0] * offset, start_px[1] + perp[1] * offset)

            # End trim
            if run["has_end_corner"] and not end_is_station:
                end_px = (end_px[0] - dir_[0] * BEVEL_PX + perp[0] * offset,
                          end_px[1] - dir_[1] * BEVEL_PX + perp[1] * offset)
            elif end_is_station:
                circle_pos = station_circle_positions[end_key][line_index]
                trim = STATION_R + STATION_EDGE_PAD
                end_px = (end_px[0] - dir_[0] * trim + perp[0] * offset,
                          end_px[1] - dir_[1] * trim + perp[1] * offset)
            else:
                end_px = (end_px[0] + perp[0] * offset, end_px[1] + perp[1] * offset)

            self._draw_run_path(dwg, start_px, end_px, color, STROKE)

    def _draw_station(self, dwg: svgwrite.Drawing, pos: tuple[float, float]):
        dwg.add(
            dwg.circle(
                center=pos,
                r=STATION_R,
                fill="white",
                stroke="black",
                stroke_width=STATION_STROKE_W,
            )
        )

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

        # Compute circle positions per station group (spread along track direction)
        station_circle_positions: dict = {}
        for key, group in station_groups.items():
            x, y = key
            base_px = self._get_cell_pos(x, y)
            n = len(group)
            if n <= 1:
                li, v = group[0]
                station_circle_positions[key] = {li: base_px}
            else:
                track_dir = self._station_track_direction(lines, key)
                step = STATION_R * 2.4
                pos_map: dict = {}
                for idx, (li, v) in enumerate(group):
                    offset = (idx - (n - 1) / 2.0) * step
                    pos_map[li] = (base_px[0] + track_dir[0] * offset,
                                   base_px[1] + track_dir[1] * offset)
                station_circle_positions[key] = pos_map

        # Draw lines first (so stations sit on top)
        for i, line in enumerate(lines):
            self._draw_line_path(dwg, line, i, shared_map, station_groups, station_circle_positions)

        # Draw stations on top — one circle per line per shared station
        for key, group in station_groups.items():
            for li, v in group:
                pos = station_circle_positions[key][li]
                self._draw_station(dwg, pos)

        dwg.save()
