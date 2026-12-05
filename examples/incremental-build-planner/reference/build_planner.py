from collections.abc import Iterable, Mapping

from build_graph import BuildGraph, BuildRecord
from build_order import order_builds


class BuildPlanner:
    def __init__(self, graph: BuildGraph) -> None:
        self._graph = graph

    def plan(self, target: str) -> list[str]:
        records = self._graph.reachable([target])
        return order_builds({name: record.dependencies for name, record in records.items()})

    def plan_incremental(
        self, targets: Iterable[str], *, previous: Mapping[str, BuildRecord]
    ) -> list[str]:
        records = self._graph.reachable(targets)
        dependencies = {name: record.dependencies for name, record in records.items()}
        rebuilds: dict[str, tuple[str, ...]] = {}
        for name in order_builds(dependencies):
            current = records[name]
            prior = previous.get(name)
            rebuilding_inputs = tuple(
                dependency for dependency in current.dependencies if dependency in rebuilds
            )
            if (
                rebuilding_inputs
                or prior is None
                or current.revision != prior.revision
                or set(current.dependencies) != set(prior.dependencies)
            ):
                rebuilds[name] = rebuilding_inputs

        return order_builds(rebuilds)
