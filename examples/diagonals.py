"""Lines sharing diagonal track, so junctions turn 45 degrees.

    python3 examples/diagonals.py          # writes examples/out/diagonals.svg
"""
from pathlib import Path

import metrokit

ROUTES = [
    # three lines on the "\\" diagonal (4,4)-(8,8), stopping at (6,6)
    [(1, 1), (4, 4), (6, 6), (8, 8), (8, 13)],
    [(0, 4), (4, 4), (6, 6), (8, 8), (13, 8)],
    [(4, 0), (4, 4), (6, 6), (8, 8), (11, 11), (11, 14)],
    # two lines on the "/" diagonal (10,6)-(14,2), stopping at (12,4)
    [(10, 9), (10, 6), (12, 4), (14, 2), (15, 0)],
    [(13, 6), (10, 6), (12, 4), (14, 2), (14, 0)],
]


def build() -> metrokit.MetroMap:
    m = metrokit.MetroMap(grid_size=(16, 16))
    for route in ROUTES:
        for pos in route:
            if m.station_at(pos) is None:
                m.add_station(f"{pos[0]},{pos[1]}", pos)
    for i, route in enumerate(ROUTES):
        m.add_line(f"Line {i + 1}", [m.station_at(pos) for pos in route])
    return m


if __name__ == "__main__":
    out = Path(__file__).parent / "out" / "diagonals.svg"
    build().save_svg(out)
    print(f"wrote {out}")
