"""MetroKit: draw graphs as metro maps.

Build a map by hand and render it:

    import metrokit

    m = metrokit.MetroMap(grid_size=(12, 10))
    m.add_station("Central", (4, 5))
    m.add_station("North", (4, 1))
    m.add_station("East", (9, 5))
    m.add_line("Red", ["North", "Central", "East"], color="#ef392f")
    m.save_svg("map.svg")

or let MetroKit design the lines from station positions alone:

    m = metrokit.MetroMap.generate([(0, 0), (2, 3), (10, 4), (12, 1)], line_count=2)

The lower-level pieces (MetroCoordinator, Renderer, MagnetismPathfinder, ...)
are exported too, and their style constants live in metrokit.Renderer and on
MagnetismPathfinder.
"""
from .Direction import Direction
from .Edge import Edge
from .Lines import Line, Segment
from .MagnetismPathfinder import MagnetismPathfinder
from .MetroCoordinator import MetroCoordinator
from .MetroMap import MetroMap
from .Point import Point
from .Renderer import COLORS, Renderer
from .Vertex import Vertex, VertexType

__version__ = "0.1.0"

__all__ = [
    "MetroMap",
    "MetroCoordinator",
    "Renderer",
    "MagnetismPathfinder",
    "Line",
    "Segment",
    "Edge",
    "Vertex",
    "VertexType",
    "Point",
    "Direction",
    "COLORS",
]
