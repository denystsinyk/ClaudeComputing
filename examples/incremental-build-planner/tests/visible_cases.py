from build_graph import BuildGraph, BuildRecord
from build_planner import BuildPlanner


def test_existing_full_build_orders_dependencies_first() -> None:
    graph = BuildGraph()
    graph.register("web", revision="1", dependencies=["styles", "shared"])
    graph.register("styles", revision="1")
    graph.register("shared", revision="1")

    assert BuildPlanner(graph).plan("web") == ["shared", "styles", "web"]


def test_changes_rebuild_consumers_and_skip_reusable_artifacts() -> None:
    graph = BuildGraph()
    graph.register("web", revision="1", dependencies=["styles", "shared"])
    graph.register("styles", revision="2")
    graph.register("shared", revision="1")
    previous = {
        "web": BuildRecord("1", ("styles", "shared")),
        "styles": BuildRecord("1"),
        "shared": BuildRecord("1"),
    }

    assert BuildPlanner(graph).plan_incremental(
        ["web", "styles"], previous=previous
    ) == ["styles", "web"]
