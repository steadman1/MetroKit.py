"""The station layout of Groningen's bus network diagram, routed by MetroKit.

Each step on the original diagram is 2 grid cells here, leaving room for
bends between stations.

    python3 examples/groningen.py          # writes examples/out/groningen.svg
"""
from pathlib import Path

import metrokit

SCALE, PAD = 2, 1
DIAGRAM = {  # (column, row) on the original diagram
    "Beijum": (6, 0),
    "Zuidhorn": (0, 1), "Zernike": (2, 1), "Kardinge": (6, 1), "Lewenborg": (7, 1),
    "Station Noord": (3, 2),
    "UMCG Noord": (6, 3),
    "Grote Markt": (5, 4), "UMCG Hoofdingang": (7, 4),
    "Hoogkerk": (2, 5), "Hoofdstation": (4, 5), "Euroborg": (7, 5),
    "Leek": (0, 6), "Peize": (2, 6), "Haren": (4, 6), "Europapark": (7, 6),
    "Roden": (1, 7), "Zuidlaren": (4, 7),
    "Annen": (4, 8),
}
LINES = [  # (name, colour, stops in order)
    ("3", "#2557e0", ["Leek", "Hoogkerk", "Hoofdstation", "Grote Markt", "UMCG Noord",
                      "Kardinge", "Lewenborg"]),
    ("4", "#5bc3f0", ["Roden", "Peize", "Hoogkerk", "Hoofdstation", "Grote Markt",
                      "UMCG Noord", "Kardinge", "Beijum"]),
    ("5", "#a22cb3", ["Annen", "Zuidlaren", "Haren", "Hoofdstation", "Grote Markt",
                      "UMCG Noord", "UMCG Hoofdingang", "Euroborg", "Europapark"]),
    ("11", "#4db45b", ["Zuidhorn", "Zernike", "Station Noord", "Grote Markt", "Hoofdstation"]),
    ("15", "#ee7130", ["Zernike", "Hoofdstation"]),
]


def build(magnetism: float = 1.0) -> metrokit.MetroMap:
    # Line 15 runs through Hoogkerk without stopping; drawn straight under it,
    # Hoogkerk becomes a corner junction of the two bundles.
    m = metrokit.MetroMap(grid_size=(7 * SCALE + 2 * PAD + 1, 8 * SCALE + 2 * PAD + 1),
                          magnetism=magnetism, avoid_other_stations=False)
    for name, (col, row) in DIAGRAM.items():
        m.add_station(name, (col * SCALE + PAD, row * SCALE + PAD))
    for name, color, stops in LINES:
        m.add_line(name, stops, color=color)
    return m


if __name__ == "__main__":
    out = Path(__file__).parent / "out"
    build(1.0).save_svg(out / "groningen_magnetic.svg")
    build(0.0).save_svg(out / "groningen.svg")
    build(1.0).save(out / "groningen.json")
    print(f"wrote {out}/groningen.svg, groningen_magnetic.svg and groningen.json")
