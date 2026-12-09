"""An editable metro map: named stations on a grid and the lines through them.

    import metrokit

    m = metrokit.MetroMap(grid_size=(12, 10))
    m.add_station("Central", (4, 5))
    m.add_station("North", (4, 1))
    m.add_station("East", (9, 5))
    m.add_line("Red", ["North", "Central", "East"], color="#ef392f")
    m.save_svg("map.svg")

Edit the map with the methods below and render again: every render routes the
lines afresh from their stops, so edits never leave stale tracks behind.
"""
import json
import random
from pathlib import Path
from typing import Iterable, Optional, Union

from .Lines import Line
from .MetroCoordinator import MetroCoordinator
from .Point import Point
from .Renderer import Renderer
from .Vertex import Vertex, VertexType

Position = tuple[int, int]

FORMAT_VERSION = 1


class MetroMap:
    """Stations (name -> grid position) and lines (name -> ordered stops).

    Lines are routed and drawn in the order they were added: earlier lines
    take their colours from the palette first, and later lines see (and with
    magnetism > 0, ride alongside) the tracks of earlier ones.

    grid_size  -- (width, height) in grid cells; positions run 0..width-1, 0..height-1
    cell_size  -- size of a grid step in the SVG; one step is cell_size / 2 px
    magnetism  -- 0..1, how strongly lines are drawn to share existing track
    min_segment_length -- the shortest straight stretch of track between two
                  bends (or a station and a bend), in grid steps; 1 allows any.
                  Stations too close to keep to it are joined as if it were 1.
    avoid_other_stations -- where a line runs past a station it doesn't stop
                  at, draw it bending around the station's outline and back
                  (True), or straight underneath it (False). Drawing only: the
                  route is the same. A line never stops at a station just
                  because it passes it.
    station_dots -- draw a dot inside each station in the colour of every
                  line that stops there (drawing only)
    """

    def __init__(self, grid_size: Position = (16, 16), cell_size: int = 60,
                 magnetism: float = 1.0, min_segment_length: int = 1,
                 avoid_other_stations: bool = True, station_dots: bool = False) -> None:
        self._grid_size: Position = (int(grid_size[0]), int(grid_size[1]))
        self._cell_size = cell_size
        self._magnetism = float(magnetism)
        self._min_segment_length = self._check_min_segment(min_segment_length)
        self._avoid_other_stations = bool(avoid_other_stations)
        self._station_dots = bool(station_dots)
        self._stations: dict[str, Position] = {}
        self._lines: dict[str, dict] = {}  # name -> {"stations": [...], "color": str | None}
        # lines exactly as generate() built them, drawn until the first edit
        self._frozen: Optional[list[Line]] = None

    # ---------- settings ----------

    @property
    def grid_size(self) -> Position:
        return self._grid_size

    @grid_size.setter
    def grid_size(self, value: Position) -> None:
        value = (int(value[0]), int(value[1]))
        for name, pos in self._stations.items():
            self._check_in_grid(name, pos, value)
        self._grid_size = value
        self._edited()

    @property
    def cell_size(self) -> int:
        return self._cell_size

    @cell_size.setter
    def cell_size(self, value: int) -> None:
        self._cell_size = value  # drawing only: routing is unchanged

    @property
    def station_dots(self) -> bool:
        return self._station_dots

    @station_dots.setter
    def station_dots(self, value: bool) -> None:
        self._station_dots = bool(value)  # drawing only: routing is unchanged

    @property
    def magnetism(self) -> float:
        return self._magnetism

    @magnetism.setter
    def magnetism(self, value: float) -> None:
        self._magnetism = float(value)
        self._edited()

    @property
    def min_segment_length(self) -> int:
        return self._min_segment_length

    @min_segment_length.setter
    def min_segment_length(self, value: int) -> None:
        self._min_segment_length = self._check_min_segment(value)
        self._edited()

    @property
    def avoid_other_stations(self) -> bool:
        return self._avoid_other_stations

    @avoid_other_stations.setter
    def avoid_other_stations(self, value: bool) -> None:
        self._avoid_other_stations = bool(value)  # drawing only: routing is unchanged

    # ---------- stations ----------

    @property
    def stations(self) -> dict[str, Position]:
        """A copy of name -> (x, y)."""
        return dict(self._stations)

    def add_station(self, name: str, position: Position) -> None:
        if name in self._stations:
            raise ValueError(f"there is already a station called {name!r}")
        position = self._position(name, position)
        self._stations[name] = position
        self._edited()

    def move_station(self, name: str, position: Position) -> None:
        self._require_station(name)
        self._stations[name] = self._position(name, position, ignore=name)
        self._edited()

    def rename_station(self, old: str, new: str) -> None:
        self._require_station(old)
        if new == old:
            return
        if new in self._stations:
            raise ValueError(f"there is already a station called {new!r}")
        self._stations = {(new if k == old else k): v for k, v in self._stations.items()}
        for spec in self._lines.values():
            spec["stations"] = [new if s == old else s for s in spec["stations"]]
        self._edited()

    def remove_station(self, name: str) -> None:
        """Remove a station and take it out of every line that stops there."""
        self._require_station(name)
        del self._stations[name]
        for spec in self._lines.values():
            spec["stations"] = [s for s in spec["stations"] if s != name]
        self._edited()

    def station_at(self, position: Position) -> Optional[str]:
        """Name of the station at (x, y), or None."""
        position = (int(position[0]), int(position[1]))
        for name, pos in self._stations.items():
            if pos == position:
                return name
        return None

    # ---------- lines ----------

    @property
    def lines(self) -> dict[str, dict]:
        """A copy of name -> {"stations": [stop names in order], "color": colour or None}."""
        return {name: {"stations": list(spec["stations"]), "color": spec["color"]}
                for name, spec in self._lines.items()}

    def add_line(self, name: str, stations: Iterable[str], color: Optional[str] = None) -> None:
        """Add a line that stops at the named stations in order.

        color is any SVG colour ("#ef392f", "red"); leave it out to take the
        next colour from the palette."""
        if name in self._lines:
            raise ValueError(f"there is already a line called {name!r}")
        self._lines[name] = {"stations": self._stops(stations), "color": color}
        self._edited()

    def set_line_stations(self, name: str, stations: Iterable[str]) -> None:
        self._require_line(name)
        self._lines[name]["stations"] = self._stops(stations)
        self._edited()

    def add_stop(self, line: str, station: str, index: Optional[int] = None) -> None:
        """Make a line stop at a station: at the end, or before position index."""
        self._require_line(line)
        self._require_station(station)
        stops = self._lines[line]["stations"]
        if index is None:
            stops.append(station)
        else:
            stops.insert(index, station)
        self._lines[line]["stations"] = self._stops(stops)
        self._edited()

    def remove_stop(self, line: str, station: str) -> None:
        self._require_line(line)
        stops = self._lines[line]["stations"]
        if station not in stops:
            raise KeyError(f"line {line!r} doesn't stop at {station!r}")
        self._lines[line]["stations"] = [s for s in stops if s != station]
        self._edited()

    def set_line_color(self, name: str, color: Optional[str]) -> None:
        self._require_line(name)
        self._lines[name]["color"] = color
        if self._frozen is not None:  # colour only: keep the generated routes
            names = list(self._lines)
            self._frozen[names.index(name)].color = color

    def rename_line(self, old: str, new: str) -> None:
        self._require_line(old)
        if new == old:
            return
        if new in self._lines:
            raise ValueError(f"there is already a line called {new!r}")
        if self._frozen is not None:
            self._frozen[list(self._lines).index(old)].name = new
        self._lines = {(new if k == old else k): v for k, v in self._lines.items()}

    def remove_line(self, name: str) -> None:
        self._require_line(name)
        del self._lines[name]
        self._edited()

    # ---------- routing and drawing ----------

    def route(self) -> list[Line]:
        """Route every line; returns MetroKit Line objects, in line order."""
        if self._frozen is not None:
            return self._frozen
        vertices = {name: Vertex(VertexType.STATION, Point(x, y))
                    for name, (x, y) in self._stations.items()}
        coordinator = MetroCoordinator(list(vertices.values()), GRID_SIZE=self._grid_size,
                                       LINE_COUNT=len(self._lines),
                                       MIN_SEGMENT_LENGTH=self._min_segment_length)
        return coordinator.route_lines(
            [[vertices[s] for s in spec["stations"]] for spec in self._lines.values()],
            self._magnetism,
            colors=[spec["color"] for spec in self._lines.values()],
            names=list(self._lines),
        )

    def renderer(self) -> Renderer:
        return Renderer(GRID_SIZE=self._grid_size, CELL_SIZE=self._cell_size,
                        station_dots=self._station_dots,
                        avoid_other_stations=self._avoid_other_stations)

    def to_svg(self) -> str:
        """The map as an SVG document."""
        return self.renderer().to_svg(self.route())

    def save_svg(self, path: Union[str, Path]) -> Path:
        """Write the map as an SVG file."""
        return self.renderer().save_svg(self.route(), path)

    def _repr_svg_(self) -> str:  # shows the map inline in Jupyter
        return self.to_svg()

    # ---------- saving and loading ----------

    def to_dict(self) -> dict:
        return {
            "metrokit": FORMAT_VERSION,
            "grid_size": list(self._grid_size),
            "cell_size": self._cell_size,
            "magnetism": self._magnetism,
            "min_segment_length": self._min_segment_length,
            "avoid_other_stations": self._avoid_other_stations,
            "station_dots": self._station_dots,
            "stations": {name: list(pos) for name, pos in self._stations.items()},
            "lines": [{"name": name, "stations": list(spec["stations"]), "color": spec["color"]}
                      for name, spec in self._lines.items()],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MetroMap":
        m = cls(grid_size=tuple(data["grid_size"]), cell_size=data.get("cell_size", 60),
                magnetism=data.get("magnetism", 1.0),
                min_segment_length=data.get("min_segment_length", 1),
                avoid_other_stations=data.get("avoid_other_stations", True),
                station_dots=data.get("station_dots", False))
        for name, pos in data["stations"].items():
            m.add_station(name, tuple(pos))
        for line in data["lines"]:
            m.add_line(line["name"], line["stations"], color=line.get("color"))
        return m

    def save(self, path: Union[str, Path]) -> Path:
        """Save the map (not the drawing) as JSON, to edit or render later."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Union[str, Path]) -> "MetroMap":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    # ---------- generated maps ----------

    @classmethod
    def generate(cls, stations: Union[dict[str, Position], Iterable[Position]], line_count: int,
                 grid_size: Position = (16, 16), cell_size: int = 60, magnetism: float = 1.0,
                 seed: Optional[int] = None, min_segment_length: int = 1,
                 avoid_other_stations: bool = True, station_dots: bool = False) -> "MetroMap":
        """Let MetroKit design the lines: group the stations into line_count
        lines (k-means), chain each group, connect the lines into one network
        and route everything.

        stations is {name: (x, y)} or a list of (x, y) (named "S1", "S2", ...).
        seed seeds Python's random module first, for a repeatable map.

        The result draws exactly as generated until it is edited; any edit
        re-routes the lines from their stops."""
        if not isinstance(stations, dict):
            stations = {f"S{i + 1}": tuple(pos) for i, pos in enumerate(stations)}
        m = cls(grid_size=grid_size, cell_size=cell_size, magnetism=magnetism,
                min_segment_length=min_segment_length,
                avoid_other_stations=avoid_other_stations, station_dots=station_dots)
        for name, pos in stations.items():
            m.add_station(name, pos)

        vertices = {name: Vertex(VertexType.STATION, Point(x, y))
                    for name, (x, y) in m._stations.items()}
        names = {id(v): name for name, v in vertices.items()}
        if seed is not None:
            random.seed(seed)
        coordinator = MetroCoordinator(list(vertices.values()), GRID_SIZE=m._grid_size,
                                       LINE_COUNT=line_count,
                                       MIN_SEGMENT_LENGTH=m._min_segment_length)
        coordinator.populate_lines(m._magnetism)

        for i, line in enumerate(coordinator.lines):
            line.name = f"Line {i + 1}"
            stops = [names[id(v)] for v in _line_stops(line)]
            m._lines[line.name] = {"stations": stops, "color": None}
        m._frozen = coordinator.lines
        return m

    # ---------- helpers ----------

    def _edited(self) -> None:
        self._frozen = None

    @staticmethod
    def _check_min_segment(value: int) -> int:
        if int(value) != value or value < 1:
            raise ValueError(f"min_segment_length must be a whole number of grid steps, 1 or more (got {value!r})")
        return int(value)

    def _position(self, name: str, position: Position, ignore: Optional[str] = None) -> Position:
        position = (int(position[0]), int(position[1]))
        self._check_in_grid(name, position, self._grid_size)
        for other, pos in self._stations.items():
            if other != ignore and other != name and pos == position:
                raise ValueError(f"{name!r} would share {position} with station {other!r}")
        return position

    @staticmethod
    def _check_in_grid(name: str, position: Position, grid: Position) -> None:
        x, y = position
        if not (0 <= x < grid[0] and 0 <= y < grid[1]):
            raise ValueError(f"station {name!r} at {position} is outside the "
                             f"{grid[0]} x {grid[1]} grid")

    def _stops(self, stations: Iterable[str]) -> list[str]:
        stops = list(stations)
        for s in stops:
            self._require_station(s)
        for a, b in zip(stops, stops[1:]):
            if a == b:
                raise ValueError(f"a line can't stop at {a!r} twice in a row")
        return stops

    def _require_station(self, name: str) -> None:
        if name not in self._stations:
            raise KeyError(f"no station called {name!r}")

    def _require_line(self, name: str) -> None:
        if name not in self._lines:
            raise KeyError(f"no line called {name!r}")

    def __repr__(self) -> str:
        return (f"MetroMap({len(self._stations)} stations, {len(self._lines)} lines, "
                f"grid {self._grid_size[0]} x {self._grid_size[1]})")


def _line_stops(line: Line) -> list[Vertex]:
    """A generated line's stops in order, following its segments' end stations."""
    stops: list[Vertex] = []
    for seg in line.segments:
        a, b = seg.get_station_endpoints()
        if a is None or b is None:
            continue
        if not stops:
            stops = [a, b]
        elif stops[-1] is a:
            stops.append(b)
        elif stops[0] is b:
            stops.insert(0, a)
        else:
            stops.extend(s for s in (a, b) if s is not stops[-1])
    return stops or list(line.get_ordered_stations())
