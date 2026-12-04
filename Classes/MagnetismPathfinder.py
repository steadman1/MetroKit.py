import heapq
from typing import Set, Tuple, List, Dict
import os
import sys

absolute_path = os.path.abspath(os.path.join(os.path.dirname(__file__)))
sys.path.append(absolute_path)

from Point import Point
from Edge import Edge
from Vertex import Vertex, VertexType

class MagnetismPathfinder:
    """A* pathfinder that understands shared tracks.

    Cost model per unit step:
      - Same-line edge  -> HIGH cost (avoid branching/self-intersection)
      - Other-line edge -> LOW cost  ("less weight per unit of distance")
                          to incentivize overlapping existing tracks
      - Empty edge      -> base cost

    Perpendicular self-crossings (a new edge crossing an existing own-line edge)
    are penalized via a per-node direction check.
    """

    def __init__(self, other_edges: List[Edge], own_edges: List[Edge], grid_size: Tuple[int, int]):
        self.width, self.height = grid_size

        # Unit-segment keys (sorted tuple of two points)
        self.other_segments: Set[Tuple[Tuple[int, int], Tuple[int, int]]] = set()
        self.own_segments: Set[Tuple[Tuple[int, int], Tuple[int, int]]] = set()
        # Perpendicular self-crossing detection: node -> set of (dx, dy) directions
        # of own-line edges passing through that node.
        self.own_node_dirs: Dict[Tuple[int, int], Set[Tuple[int, int]]] = {}

        self._rasterize(other_edges, self.other_segments, None)
        self._rasterize(own_edges, self.own_segments, self.own_node_dirs)

    def _rasterize(self, edges: List[Edge], target: Set, node_dirs: Dict = None):
        for edge in edges:
            for key in edge.rasterize_unit_segments():
                target.add(key)
                if node_dirs is not None:
                    dx = 1 if key[1][0] > key[0][0] else (-1 if key[1][0] < key[0][0] else 0)
                    dy = 1 if key[1][1] > key[0][1] else (-1 if key[1][1] < key[0][1] else 0)
                    for node in (key[0], key[1]):
                        node_dirs.setdefault(node, set()).add((dx, dy))

    def _heuristic(self, a: Tuple[int, int], b: Tuple[int, int]) -> float:
        return abs(a[0] - b[0]) + abs(a[1] - b[1])

    def find_path(self, start: Point, end: Point, magnetism_factor: float) -> List[Point]:
        """A* search.

        magnetism_factor in [0, 1]: higher => stronger discount for overlapping
        other lines' tracks (the path prefers riding shared tracks).
        """
        start_node = (int(start.x), int(start.y))
        target_node = (int(end.x), int(end.y))

        open_set = [(0.0, 0.0, start_node, [Point(start_node[0], start_node[1])])]
        visited: Set[Tuple[int, int]] = set()

        base_cost = 1.0
        # Overlap discount: M=1 => cost 0.06 (heavily preferred); M=0 => 1.0
        overlap_cost = base_cost * (1.0 - (magnetism_factor * 0.94))
        own_cost = base_cost * 9.0          # avoid own-line edges (no branching/looping)
        cross_penalty = 5.0                  # perpendicular self-crossing penalty

        while open_set:
            f, g, current, path = heapq.heappop(open_set)

            if current == target_node:
                return path

            if current in visited:
                continue
            visited.add(current)

            neighbors = [
                (current[0], current[1] - 1),
                (current[0], current[1] + 1),
                (current[0] - 1, current[1]),
                (current[0] + 1, current[1]),
            ]

            for next_node in neighbors:
                nx, ny = next_node
                if nx < 0 or ny < 0 or nx >= self.width or ny >= self.height:
                    continue
                if next_node in visited:
                    continue

                segment_key = tuple(sorted((current, next_node)))

                if segment_key in self.own_segments:
                    step_cost = own_cost
                elif segment_key in self.other_segments:
                    step_cost = overlap_cost
                else:
                    step_cost = base_cost

                # Penalize perpendicular self-crossing: moving through a node
                # where an existing own-line edge passes in a different direction.
                dx_step = nx - current[0]
                dy_step = ny - current[1]
                if next_node in self.own_node_dirs:
                    own_dirs = self.own_node_dirs[next_node]
                    step_dir = (dx_step, dy_step)
                    if step_dir not in own_dirs:
                        step_cost += cross_penalty

                new_g = g + step_cost
                new_f = new_g + self._heuristic(next_node, target_node)
                new_path = path + [Point(nx, ny)]
                heapq.heappush(open_set, (new_f, new_g, next_node, new_path))

        return [start, end]

    @staticmethod
    def points_to_edges(path: List[Point]) -> List[Edge]:
        if len(path) < 2:
            return []
        edges = []
        segment_start = path[0]
        if len(path) == 2:
            return [Edge(path[0], path[1])]

        last_dx = path[1].x - path[0].x
        last_dy = path[1].y - path[0].y

        for i in range(2, len(path)):
            curr = path[i]
            prev = path[i - 1]
            dx = curr.x - prev.x
            dy = curr.y - prev.y
            if dx != last_dx or dy != last_dy:
                edges.append(Edge(segment_start, prev))
                segment_start = prev
                last_dx = dx
                last_dy = dy

        edges.append(Edge(segment_start, path[-1]))
        return edges

    @staticmethod
    def process_path_into_segment_data(path: List[Point]) -> Tuple[List[Edge], List[Vertex]]:
        if len(path) < 2:
            return [], []

        edges: List[Edge] = []
        corners: List[Vertex] = []

        segment_start = path[0]
        last_dx, last_dy = 0, 0
        for i in range(1, len(path)):
            dx = path[i].x - path[i - 1].x
            dy = path[i].y - path[i - 1].y
            if dx != 0 or dy != 0:
                last_dx, last_dy = dx, dy
                break

        for i in range(2, len(path)):
            curr = path[i]
            prev = path[i - 1]
            dx = curr.x - prev.x
            dy = curr.y - prev.y
            if dx != last_dx or dy != last_dy:
                incoming_edge = Edge(segment_start, prev)
                edges.append(incoming_edge)
                corner = Vertex(VertexType.CORNER, prev, edges=[incoming_edge])
                corners.append(corner)
                segment_start = prev
                last_dx = dx
                last_dy = dy

        final_edge = Edge(segment_start, path[-1])
        edges.append(final_edge)

        if corners:
            corners[-1].add_edge(final_edge)

        for i, corner in enumerate(corners):
            if i + 1 < len(edges):
                if edges[i + 1] not in corner.edges:
                    corner.add_edge(edges[i + 1])

        return edges, corners
