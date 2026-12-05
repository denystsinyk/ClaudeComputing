from collections import defaultdict
from heapq import heapify, heappop, heappush


def order_builds(dependencies: dict[str, tuple[str, ...]]) -> list[str]:
    """Order a complete dependency map, choosing the smallest ready target first."""
    waiting = {name: len(inputs) for name, inputs in dependencies.items()}
    dependents: dict[str, list[str]] = defaultdict(list)
    for name, inputs in dependencies.items():
        for dependency in inputs:
            dependents[dependency].append(name)

    ready = [name for name, count in waiting.items() if count == 0]
    heapify(ready)
    ordered: list[str] = []
    while ready:
        name = heappop(ready)
        ordered.append(name)
        for dependent in dependents[name]:
            waiting[dependent] -= 1
            if waiting[dependent] == 0:
                heappush(ready, dependent)

    if len(ordered) != len(dependencies):
        raise ValueError("build graph contains a dependency cycle")
    return ordered
