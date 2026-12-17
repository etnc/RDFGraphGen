"""Tests of the statistics of a generated graph's structure: nodes, links, connected components, average degree."""
from rdflib import Graph

from support import REPO_ROOT, load_shapes, parse_turtle

from rdf_graph_gen.graph_statistics import GraphStatistics, graph_statistics
from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import generate_graph

THREE_COMPLEX = str(REPO_ROOT / "experiment_suite" / "shape-three-complex.ttl")

# A person with exactly one address, an entity of its own
PERSON_WITH_ADDRESS = """
    ex:PersonShape a sh:NodeShape ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:address ; sh:node ex:AddressShape ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:AddressShape a sh:NodeShape {closed} ;
        sh:property [ sh:path ex:street ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
"""


def test_links_are_triples_between_entities():
    graph = parse_turtle("""
        ex:a sh:description ex:S ; a ex:C ; ex:name "A" ; ex:knows ex:b .
        ex:b sh:description ex:S ; a ex:C ; ex:name "B" .
        ex:c sh:description ex:S ; a ex:C .
    """)
    assert graph_statistics(graph) == GraphStatistics(triples=9, nodes=3, links=1, components=2, largest_component=2)


def test_a_constant_shared_by_entities_is_not_a_node():
    graph = parse_turtle("""
        ex:a sh:description ex:S ; ex:colour ex:Red .
        ex:b sh:description ex:S ; ex:colour ex:Red .
    """)
    statistics = graph_statistics(graph)
    assert (statistics.nodes, statistics.links, statistics.components) == (2, 0, 2)


def test_a_blank_node_is_a_node():
    # e.g. the intermediate node of the sequence path ( ex:p [ sh:inversePath ex:q ] ) of ex:a
    graph = parse_turtle("""
        ex:a sh:description ex:S ; ex:p _:middle .
        ex:b sh:description ex:S ; ex:q _:middle .
    """)
    assert graph_statistics(graph) == GraphStatistics(triples=4, nodes=3, links=2, components=1, largest_component=3)


def test_the_statistics_of_an_empty_graph():
    statistics = graph_statistics(Graph())
    assert statistics == GraphStatistics()
    assert statistics.average_degree == 0.0


def test_the_statistics_of_batches_add_up():
    total = GraphStatistics(triples=10, nodes=4, links=3, components=1, largest_component=4)
    total.add(GraphStatistics(triples=5, nodes=2, links=1, components=1, largest_component=2))
    assert total == GraphStatistics(triples=15, nodes=6, links=4, components=2, largest_component=4)
    assert total.average_degree == 8 / 6
    assert "Connected components: 2 (the largest has 4 nodes)" in total.format()
    assert "Average degree: 1.33" in total.format()


def test_the_statistics_of_a_generated_graph():
    graph = generate_graph(load_shapes(PERSON_WITH_ADDRESS.format(closed="")), 5, seed=1)
    assert graph_statistics(graph) == GraphStatistics(triples=len(graph), nodes=10, links=5, components=5,
                                                      largest_component=2)


def test_the_entities_of_a_closed_shape_are_nodes():
    # They are not linked to their shape (sh:description), but the generated graph records them
    graph = generate_graph(load_shapes(PERSON_WITH_ADDRESS.format(closed="; sh:closed true")), 5, seed=1)
    statistics = graph_statistics(graph)
    assert (statistics.nodes, statistics.links, statistics.components) == (10, 5, 5)


def test_the_statistics_of_the_output_file(tmp_path):
    output = tmp_path / "out.ttl"
    statistics = []
    for processes in (1, 2):
        generator = MultiprocessGenerator(THREE_COMPLEX, str(output), 40, 7, processes=processes, seed=11)
        generator.generate()
        statistics.append(generator.statistics)
    assert statistics[0] == statistics[1]
    assert statistics[0] == graph_statistics(Graph().parse(output))
    assert statistics[0].components == 40
