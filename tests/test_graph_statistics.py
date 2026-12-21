"""Tests of the statistics of a generated graph's structure: nodes, links, connected components, average degree."""
from rdflib import Graph, Literal, URIRef

from support import NS, REPO_ROOT, load_shapes, parse_turtle

from rdf_graph_gen.graph_statistics import GraphStatistics, StatisticsAccumulator, graph_statistics
from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import GeneratedGraph, LinkTarget, generate_batch, generate_graph
from rdf_graph_gen.shacl_mapping_generator import generate_dictionary_from_shapes_graph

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
        ex:Red a ex:Colour .
    """)
    statistics = graph_statistics(graph)
    assert (statistics.nodes, statistics.links, statistics.components) == (2, 0, 2)
    assert statistics.shared_triples == frozenset()  # (only for the batches of a generated graph)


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


def test_a_generated_iri_without_a_shape_is_a_node():
    # the homepages and the ORCID IRIs (sh:pattern) are generated entities without a shape; a file does not tell
    # them from constants, so the statistics of a file count only the entities linked to their shape (sh:description)
    graph = generate_graph(load_shapes(r"""
        ex:PersonShape a sh:NodeShape ;
            sh:property [ sh:path ex:homepage ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:orcid ; sh:nodeKind sh:IRI ; sh:pattern "^https://orcid\\.org/[0-9]{4}$" ;
                          sh:minCount 1 ; sh:maxCount 1 ] .
    """), 5, seed=1)
    assert graph_statistics(graph) == GraphStatistics(triples=15, nodes=15, links=10, components=5,
                                                      largest_component=3)
    from_file = graph_statistics(Graph().parse(data=graph.serialize(format="turtle"), format="turtle"))
    assert (from_file.nodes, from_file.links) == (5, 0)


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


def test_the_statistics_of_batches_that_link_to_each_other(tmp_path):
    # with reuse, the persons of a batch can have the addresses and dates of other batches (populations): a link
    # counts once, an entity is one node, and the components that the links join are merged across the batches
    output = tmp_path / "out.ttl"
    statistics = []
    for processes in (1, 2):
        generator = MultiprocessGenerator(THREE_COMPLEX, str(output), 40, 7, processes=processes, seed=11, reuse=1)
        generator.generate()
        statistics.append(generator.statistics)
    assert statistics[0] == statistics[1] == graph_statistics(Graph().parse(output))
    # a batch has 7 entities of each of the 3 shapes, and the largest component has more
    assert (statistics[0].nodes, statistics[0].largest_component) == (120, 22)


def test_an_entity_with_triples_only_in_other_batches_is_a_node():
    # Person_1 and Person_3 are entities of the first batch without triples there (e.g. of a shape without properties,
    # generated without links to their shape): they are nodes because the other batches have triples with them, and
    # Person_1 joins the components of the books
    ex = "http://example.org/"
    person_shape, book_shape = URIRef(ex + "PersonShape"), URIRef(ex + "BookShape")
    author, name = URIRef(ex + "author"), URIRef(ex + "name")
    person_1, person_2, person_3, book_2, book_3 = (URIRef(NS + local) for local in
                                                    ("Person_1", "Person_2", "Person_3", "Book_2", "Book_3"))
    persons = {person_1: LinkTarget(person_shape, 1, ()), person_2: LinkTarget(person_shape, 2, ()),
               person_3: LinkTarget(person_shape, 3, ())}
    batches = [GeneratedGraph() for _ in range(3)]
    batches[0].entity_shapes += [(person_1, person_shape), (person_3, person_shape)]
    batches[0].linkable_entities.update({person: persons[person] for person in (person_1, person_3)})
    batches[1].entity_shapes += [(book_2, book_shape), (person_2, person_shape)]
    batches[1].linkable_entities[person_2] = persons[person_2]
    batches[1].linked_entities[person_1] = persons[person_1]
    batches[1].add((book_2, author, person_1))
    batches[1].add((person_2, name, Literal("Ann")))
    batches[2].entity_shapes.append((book_3, book_shape))
    batches[2].linked_entities.update(persons)
    batches[2].add((book_3, author, person_1))
    batches[2].add((book_3, author, person_2))
    batches[2].add((URIRef(ex + "aConstant"), author, person_3))  # not a node: no link
    # on its own, the third batch has one node, linked to entities of other batches
    assert graph_statistics(batches[2]) == GraphStatistics(triples=3, nodes=1, links=2, components=1,
                                                           largest_component=1)
    whole = GeneratedGraph()
    for batch in batches:
        whole += batch
        whole.entity_shapes += batch.entity_shapes
    expected = GraphStatistics(triples=5, nodes=5, links=3, components=2, largest_component=4)
    assert graph_statistics(whole) == expected
    for order in (batches, batches[::-1]):
        accumulator = StatisticsAccumulator()
        for batch in order:
            accumulator.add(graph_statistics(batch))
        assert accumulator.summary() == expected
        assert accumulator.summary() == expected  # (summary does not change the accumulator)


def test_a_triple_that_several_batches_generate_counts_once():
    # every batch gives the values of sh:in their class (e.g. ex:alice a ex:Person); the things are entities that
    # each batch generates, without a shape
    shapes = load_shapes("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:in ( ex:alice ex:bob ) ; sh:class ex:Person ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:nodeKind sh:IRI ; sh:class ex:Thing ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    dictionary = generate_dictionary_from_shapes_graph(shapes)
    batches = [generate_batch(shapes, dictionary, 2, index, seed=1, batches=3, total=6) for index in (1, 2, 3)]
    whole = GeneratedGraph()
    for index, batch in enumerate(batches):
        whole += batch
        whole.entity_shapes += batch.entity_shapes
        # (the numbers of the entities start anew in each batch)
        whole.iris_from_constraints.update(((index, number), iri)
                                           for number, iri in batch.iris_from_constraints.items())
    assert sum(len(batch) for batch in batches) > len(whole)
    # only the triples between terms of the shapes are kept for this (not those of the things)
    shared = set().union(*(graph_statistics(batch).shared_triples for batch in batches))
    assert {str(subject) for subject, _, _ in shared} == {"http://example.org/alice", "http://example.org/bob"}
    accumulator = StatisticsAccumulator()
    for batch in batches:
        accumulator.add(graph_statistics(batch))
    assert accumulator.summary() == graph_statistics(whole)
    assert accumulator.summary().triples == len(whole)
    assert (accumulator.summary().nodes, accumulator.summary().links) == (12, 6)
