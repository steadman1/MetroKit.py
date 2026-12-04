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

BACKGROUND = "#f7f5f0"
GRID_DOT = "#d8d5ce"
STROKE = 5.0
STROKE_HALO = 9.0
BEVEL_PX = 12.0
OFFSET_STEP_FACTOR = 1.45  # perpendicular spacing between shared tracks, as multiple of STROKE

class Renderer:
    def __init__(self, GRID_SIZE: tuple[int, int], CELL_SIZE: int) -> None:
        os.makedirs(SVG_OUTPUT_PATH, exist_ok=True)

        self.GRID_SIZE: tuple[int, int] = GRID_SIZE
        self.CELL_SIZE: int = CELL_SIZE
        self.PADDING: int = 40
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
        """Group polyline into runs of constant direction and offset.

        Each run: {start, end, dir, offset, perp, has_start_corner, has_end_corner}
        Points are in grid coords; conversion to px happens at draw time.
        """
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

    # ---------- drawing ----------

    def _draw_background(self, dwg: svgwrite.Drawing, width: float, height: float):
        dwg.add(dwg.rect(insert=(0, 0), size=(width, height), fill=BACKGROUND))
        # subtle dot grid
        spacing = self.cell_px
        r = 1.1
        x = self.PADDING
        while x < width:
            y = self.PADDING
            while y < height:
                dwg.add(dwg.circle(center=(x, y), r=r, fill=GRID_DOT))
                y += spacing
            x += spacing

    def _draw_run_path(self, dwg: svgwrite.Drawing, start_px: tuple, end_px: tuple, color: str, width: float, opacity: float = 1.0):
        if start_px == end_px:
            return
        dwg.add(dwg.line(
            start=start_px,
            end=end_px,
            stroke=color,
            stroke_width=width,
            stroke_linecap="round",
            stroke_linejoin="round",
            opacity=opacity,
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
            stroke_linecap="round",
            stroke_linejoin="round",
        ))

    def _draw_line_path(self, dwg: svgwrite.Drawing, line: Line, line_index: int, shared_map: dict):
        color = self._get_color(line_index)
        pts = self._line_polyline(line)
        if len(pts) < 2:
            return

        runs = self._line_runs(pts, line_index, shared_map)
        if not runs:
            return

        # Draw halo (soft shadow) then main stroke, for depth
        for pass_ in ("halo", "main"):
            if pass_ == "halo":
                stroke_w = STROKE_HALO
                opacity = 0.16
                stroke_color = "#1a1a1a"
            else:
                stroke_w = STROKE
                opacity = 1.0
                stroke_color = color

            # Draw bevels first (so they sit under the run endpoints)
            for i in range(1, len(runs)):
                corner = self._corner_info(runs, i)
                # halo pass: skip bevel for simplicity (runs cover corners); main pass draws bevel
                if pass_ == "main":
                    self._draw_bevel(dwg, corner, stroke_color)

            # Draw runs
            for i, run in enumerate(runs):
                dir_ = run["dir"]
                perp = self._perp(dir_)
                offset = run["offset"]

                start_px = self._get_cell_pos(run["start"].x, run["start"].y)
                end_px = self._get_cell_pos(run["end"].x, run["end"].y)

                # Trim at start corner
                if run["has_start_corner"]:
                    start_px = (start_px[0] + dir_[0] * BEVEL_PX + perp[0] * offset,
                                start_px[1] + dir_[1] * BEVEL_PX + perp[1] * offset)
                else:
                    start_px = (start_px[0] + perp[0] * offset, start_px[1] + perp[1] * offset)

                # Trim at end corner
                if run["has_end_corner"]:
                    end_px = (end_px[0] - dir_[0] * BEVEL_PX + perp[0] * offset,
                              end_px[1] - dir_[1] * BEVEL_PX + perp[1] * offset)
                else:
                    end_px = (end_px[0] + perp[0] * offset, end_px[1] + perp[1] * offset)

                self._draw_run_path(dwg, start_px, end_px, stroke_color, stroke_w, opacity)

    def _draw_station(self, dwg: svgwrite.Drawing, pos: tuple[float, float], line_indices: list[int], color_override: str = None):
        """Draw a station. If it belongs to multiple lines, draw an interchange ring."""
        if len(line_indices) <= 1:
            color = color_override or self._get_color(line_indices[0] if line_indices else 0)
            # outer white ring
            dwg.add(dwg.circle(center=pos, r=6.5, fill="white", stroke="#2b2b2b", stroke_width=2.2))
            # colored inner dot
            dwg.add(dwg.circle(center=pos, r=2.6, fill=color))
            return

        # interchange station: white ring with colored segments
        n = len(line_indices)
        dwg.add(dwg.circle(center=pos, r=11, fill="white", stroke="#2b2b2b", stroke_width=2.4))
        # colored arcs around the rim
        for i, li in enumerate(line_indices):
            angle_start = (2 * math.pi * i) / n
            angle_end = (2 * math.pi * (i + 1)) / n
            # leave a small gap between arcs
            gap = 0.10
            a0 = angle_start + gap
            a1 = angle_end - gap
            r_in = 7.2
            x0 = pos[0] + r_in * math.cos(a0)
            y0 = pos[1] + r_in * math.sin(a0)
            x1 = pos[0] + r_in * math.cos(a1)
            y1 = pos[1] + r_in * math.sin(a1)
            large_arc = 1 if (a1 - a0) > math.pi else 0
            d_str = f"M {x0},{y0} A {r_in},{r_in} 0 {large_arc},1 {x1},{y1}"
            dwg.add(dwg.path(d=d_str, fill="none", stroke=self._get_color(li), stroke_width=3.6, stroke_linecap="butt"))

    def draw_metro(self, lines: list[Line], filename: str = "graph.svg"):
        width = self.GRID_SIZE[0] * self.cell_px + 2 * self.PADDING
        height = self.GRID_SIZE[1] * self.cell_px + 2 * self.PADDING

        dwg = svgwrite.Drawing(
            SVG_OUTPUT_PATH / filename,
            profile='tiny',
            size=(width, height),
            viewBox=f"0 0 {width} {height}",
        )

        # Background + grid
        self._draw_background(dwg, width, height)

        # Build shared-track map once
        shared_map = self._build_shared_map(lines)

        # Draw lines (edges + bevels)
        for i, line in enumerate(lines):
            self._draw_line_path(dwg, line, i, shared_map)

        # Collect stations: location key -> set of line indices
        station_lines: dict = {}
        station_vertex: dict = {}
        for i, line in enumerate(lines):
            for v in line.stations:
                key = (v.location.x, v.location.y)
                station_lines.setdefault(key, set()).add(i)
                station_vertex[key] = v

        # Draw stations on top
        for key, line_indices in station_lines.items():
            v = station_vertex[key]
            pos = self._get_cell_pos(v.location.x, v.location.y)
            self._draw_station(dwg, pos, sorted(line_indices))

        dwg.save()
