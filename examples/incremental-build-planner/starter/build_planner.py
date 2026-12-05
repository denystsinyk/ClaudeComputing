from build_graph import BuildGraph
from build_order import order_builds


class BuildPlanner:
    def __init__(self, graph: BuildGraph) -> None:
        self._graph = graph

    def plan(self, target: str) -> list[str]:
        records = self._graph.reachable([target])
        return order_builds({name: record.dependencies for name, record in records.items()})
