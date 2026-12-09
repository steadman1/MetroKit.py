<img src="assets/icon.png" alt="MetroKit icon" width="128" height="128">

# MetroKit Python MVP

A personal project to build aesthetically pleasing graph structures with a Metro graphic design theme.

This version (the Python MVP) uses `svgwrite` to render the graph; however, I'm planning to port this to Swift using either AppKit or a SwiftUI canvas. I might also port this to React.js, but we'll see.

## Install

```bash
pip install /path/to/MetroKit.py        # or: pip install -e . from this folder, to keep editing it
```

Needs Python 3.10+; installs `svgwrite`.

## Usage

Build a map by hand: stations are named points on a grid, lines are ordered lists of stops. MetroKit routes the lines (horizontal, vertical and 45° track, sharing track where lines overlap) and draws them in the metro style.

```python
import metrokit

m = metrokit.MetroMap(grid_size=(12, 10))    # cells 0..11 across, 0..9 down
m.add_station("Central", (4, 5))
m.add_station("North", (4, 1))
m.add_station("East", (9, 5))
m.add_station("West", (0, 5))
m.add_line("Red", ["North", "Central", "East"], color="#ef392f")
m.add_line("Blue", ["West", "Central", "East"])   # no colour: next one from the palette
m.save_svg("map.svg")                         # or m.to_svg() for the text
```

Everything stays editable; each render re-routes from the current stops:

```python
m.move_station("East", (10, 6))
m.add_stop("Red", "West", index=0)            # before the first stop; leave out index to append
m.remove_stop("Blue", "West")
m.rename_station("Central", "Centraal")
m.set_line_color("Blue", "#2752a4")
m.remove_line("Blue")
m.magnetism = 0.0                             # 0..1: how strongly lines share track
m.min_segment_length = 3                      # no straight stretch shorter than 3 grid steps before a bend
m.avoid_other_stations = False                # draw lines straight under stations they skip (default: bend around them)
m.station_dots = True                         # a dot inside each station for every line that stops there

m.save("map.json")                            # the map itself, to edit later
m = metrokit.MetroMap.load("map.json")
```

Or let MetroKit design the lines from station positions alone (k-means groups, one line each, joined into one network), as `main.py` does:

```python
m = metrokit.MetroMap.generate([(0, 0), (2, 3), (10, 4), (12, 1), (15, 10), (4, 12)],
                               line_count=2, seed=0)
m.save_svg("generated.svg")
```

A generated map draws exactly as generated until you edit it; after an edit its lines are re-routed from their stops.

In Jupyter a `MetroMap` displays itself as the map. The lower-level classes (`MetroCoordinator`, `Renderer`, `MagnetismPathfinder`, …) are exported too; the style constants live at the top of `metrokit/Renderer.py` and on `MagnetismPathfinder`.

`examples/` has two maps built this way (`python3 examples/groningen.py`). The playground (`playground/index.html`) runs the package in the browser; rebuild it with `python3 playground/build.py` after changing `metrokit/`.

## Notes

- [x] Revise line population to ensure lines don't branch
- [x] Add cost to edges that intersect other edges on the same line
- [x] Connect subgraphs to each other (direct and indirectly)
  - Connect graph with closest average position of each vertex (?)
  - Ignore connected subgraphs
- [x] Add line beveling

## Most Recent Graph Rendering

Only part of the graph may displayed on GitHub. Download the svg from the svgs dir if you want to view the whole thing!

<img src="svgs/cluster_mst_magnetic.svg" alt="most recently rendered SVG of metro themed graph" width="2048" height="2048">
