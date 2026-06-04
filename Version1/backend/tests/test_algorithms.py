from app.algorithms.connectivity import check_connectivity
from app.algorithms.dijkstra import shortest_path
from app.algorithms.mst import kruskal_mst
from app.graph import Edge, Graph, Station


def make_graph() -> Graph:
    stations = {
        1: Station(id=1, name="A", line="1", is_terminus=False, branch=0),
        2: Station(id=2, name="B", line="1", is_terminus=False, branch=0),
        3: Station(id=3, name="C", line="1", is_terminus=False, branch=0),
    }
    adjacency = {
        1: [Edge(1, 2, 5), Edge(1, 3, 9)],
        2: [Edge(2, 1, 5), Edge(2, 3, 2)],
        3: [Edge(3, 1, 9), Edge(3, 2, 2)],
    }
    edges = [Edge(1, 2, 5), Edge(2, 3, 2), Edge(1, 3, 9)]
    name_index = {"A": [1], "B": [2], "C": [3]}
    return Graph(stations=stations, adjacency=adjacency, edges=edges, name_index=name_index)


def test_shortest_path() -> None:
    graph = make_graph()
    result = shortest_path(graph, 1, 3)
    assert result is not None
    total, path, _ = result
    assert total == 7
    assert path == [1, 2, 3]


def test_connectivity() -> None:
    graph = make_graph()
    is_connected, visited_count, node_count = check_connectivity(graph)
    assert is_connected
    assert visited_count == node_count == 3


def test_mst_weight() -> None:
    graph = make_graph()
    mst_edges, total_weight = kruskal_mst(graph)
    assert total_weight == 7
    assert len(mst_edges) == 2

