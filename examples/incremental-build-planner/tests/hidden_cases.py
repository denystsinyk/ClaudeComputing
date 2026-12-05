import pytest

from build_graph import BuildGraph, BuildRecord
from build_planner import BuildPlanner


def test_shared_rebuilds_propagate_to_all_requested_consumers_once() -> None:
    graph = BuildGraph()
    graph.register("package", revision="1", dependencies=["linux", "mac"])
    graph.register("linux", revision="1", dependencies=["resources"])
    graph.register("mac", revision="1", dependencies=["resources"])
    graph.register("resources", revision="1")
    graph.register("unrequested", revision="1", dependencies=["resources"])
    previous = {name: graph.get(name) for name in ("package", "linux", "mac")}

    assert BuildPlanner(graph).plan_incremental(
        iter(["package", "linux", "package"]), previous=previous
    ) == ["resources", "linux", "mac", "package"]


def test_changes_in_dependency_membership_trigger_a_rebuild() -> None:
    graph = BuildGraph()
    graph.register("bundle", revision="1", dependencies=["shared"])
    graph.register("shared", revision="1")
    planner = BuildPlanner(graph)
    previous = {
        "bundle": BuildRecord("1", ("shared", "retired")),
        "shared": BuildRecord("1"),
    }

    assert planner.plan_incremental(["bundle"], previous=previous) == ["bundle"]
    assert previous["bundle"] == BuildRecord("1", ("shared", "retired"))
    assert graph.get("bundle") == BuildRecord("1", ("shared",))
    assert planner.plan("bundle") == ["shared", "bundle"]

    graph.register("styles", revision="1")
    previous = {"bundle": graph.get("bundle"), "shared": graph.get("shared")}
    previous["styles"] = graph.get("styles")
    graph.register("bundle", revision="1", dependencies=["shared", "styles"])
    assert planner.plan_incremental(["bundle"], previous=previous) == ["bundle"]


def test_duplicate_and_reordered_dependencies_do_not_trigger_rebuilds() -> None:
    graph = BuildGraph()
    graph.register("web", revision="1", dependencies=["styles", "shared", "styles"])
    graph.register("styles", revision="1")
    graph.register("shared", revision="1")
    previous = {
        "web": BuildRecord("1", ("shared", "styles", "shared")),
        "styles": BuildRecord("1"),
        "shared": BuildRecord("1"),
    }

    assert BuildPlanner(graph).plan_incremental(["web"], previous=previous) == []


def test_reusable_dependencies_do_not_delay_ready_rebuilds() -> None:
    graph = BuildGraph()
    graph.register("app", revision="2", dependencies=["vendor"])
    graph.register("docs", revision="1")
    graph.register("vendor", revision="1")
    previous = {"app": BuildRecord("1", ("vendor",)), "vendor": BuildRecord("1")}

    assert BuildPlanner(graph).plan_incremental(
        ["docs", "app"], previous=previous
    ) == ["app", "docs"]


def test_newly_ready_rebuild_joins_the_other_ready_targets() -> None:
    graph = BuildGraph()
    graph.register("app", revision="1", dependencies=["components"])
    graph.register("components", revision="1")
    graph.register("docs", revision="1")

    assert BuildPlanner(graph).plan_incremental(
        ["docs", "app"], previous={}
    ) == ["components", "app", "docs"]


def test_disconnected_errors_and_previous_records_are_ignored() -> None:
    graph = BuildGraph()
    graph.register("docs", revision="1")
    graph.register("broken", revision="1", dependencies=["missing"])
    graph.register("cyclic", revision="1", dependencies=["cyclic"])
    previous = {"old-app": BuildRecord("1", ("another-retired-target",))}
    planner = BuildPlanner(graph)

    assert planner.plan_incremental([], previous=previous) == []
    assert planner.plan_incremental(["docs"], previous=previous) == ["docs"]


def test_unknown_requested_target_raises_key_error() -> None:
    graph = BuildGraph()
    graph.register("docs", revision="1")

    with pytest.raises(KeyError):
        BuildPlanner(graph).plan_incremental(["docs", "unknown"], previous={})


def test_missing_dependency_is_rejected_even_with_a_previous_record() -> None:
    graph = BuildGraph()
    graph.register("broken", revision="1", dependencies=["missing"])
    previous = {"broken": graph.get("broken"), "missing": BuildRecord("1")}

    with pytest.raises(KeyError):
        BuildPlanner(graph).plan_incremental(["broken"], previous=previous)


def test_cycle_is_rejected_even_if_every_record_matches() -> None:
    graph = BuildGraph()
    graph.register("app", revision="1", dependencies=["one"])
    graph.register("one", revision="1", dependencies=["two"])
    graph.register("two", revision="1", dependencies=["one"])
    previous = {name: graph.get(name) for name in ("app", "one", "two")}

    with pytest.raises(ValueError):
        BuildPlanner(graph).plan_incremental(["app"], previous=previous)


def test_plans_a_deep_chain_without_losing_any_rebuilds() -> None:
    graph = BuildGraph()
    names = [f"stage-{index:04d}" for index in range(2500)]
    graph.register(names[0], revision="1")
    for dependency, name in zip(names, names[1:]):
        graph.register(name, revision="1", dependencies=[dependency])
    previous = {name: graph.get(name) for name in names}
    graph.register(names[0], revision="2")

    assert BuildPlanner(graph).plan_incremental([names[-1]], previous=previous) == names
