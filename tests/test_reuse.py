"""
Tests of reuse (reuse=P): the entities of the top-level shapes, and populations of the shapes that properties use as
their values, have IRIs made of a name for the shape and an index, so that every batch knows them.
"""
import re

import pytest
from rdflib import BNode, Graph, URIRef

from support import PREFIXES, assert_conforms, load_shapes

from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import entity_names, generate_graph
from rdf_graph_gen.validation import validate_generated

EX = "http://example.org/"
NS = "http://example.org/ns#"

# A book with an author, a person of its own shape
BOOK = """
    ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
        sh:property [ sh:path ex:title ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:author ; sh:node ex:PersonShape ; sh:minCount 1 ; sh:maxCount 1 {author} ] .
    ex:PersonShape a sh:NodeShape {person} ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] {person_property} .
"""


def book(author="", person="", person_property=""):
    return BOOK.format(author=author, person=person, person_property=person_property)


def named(graph):
    """The local names of the entities with IRIs made of a name and an index."""
    return {str(node)[len(NS):] for node in set(graph.subjects()) | set(graph.objects())
            if isinstance(node, URIRef) and re.fullmatch(re.escape(NS) + r"(?!NodeB)\w+_[0-9]+", str(node))}


def test_entity_names():
    assert entity_names([URIRef(EX + "PersonShape"), URIRef(EX + "Address"), URIRef(EX + "Shape")]) == {
        URIRef(EX + "PersonShape"): "Person", URIRef(EX + "Address"): "Address", URIRef(EX + "Shape"): "Shape"}


def test_entity_names_without_shape_where_two_would_be_the_same():
    assert entity_names([URIRef(EX + "PersonShape"), URIRef(EX + "Person")]) == {
        URIRef(EX + "PersonShape"): "PersonShape", URIRef(EX + "Person"): "Person"}


def test_entity_names_are_numbered_where_they_are_still_the_same():
    names = entity_names([URIRef(EX + "Person"), URIRef("http://example.com/Person"), BNode("x")])
    assert sorted(names.values()) == ["Entity", "Person", "Person2"]


def test_entity_names_never_look_like_the_iris_of_nested_entities():
    assert entity_names([URIRef(EX + "NodeB1Shape")]) == {URIRef(EX + "NodeB1Shape"): "NodeB1Entity"}


def test_top_level_entities_and_a_population_have_named_iris():
    shapes = load_shapes(book())
    graph = generate_graph(shapes, 3, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Book_1", "Book_2", "Book_3", "Person_1", "Person_2", "Person_3"}


def test_the_named_iris_do_not_depend_on_the_batches(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    results = []
    for batch_size, processes in ((2, 1), (2, 2), (10, 1)):
        output = tmp_path / f"out-{batch_size}-{processes}.ttl"
        MultiprocessGenerator(str(shapes), str(output), 5, batch_size, processes=processes, seed=1,
                              reuse=0.5).generate()
        results.append(named(Graph().parse(output)))
    assert results[0] == {f"{name}_{index}" for name in ("Book", "Person") for index in range(1, 6)}
    assert results[1] == results[0] and results[2] == results[0]


@pytest.mark.parametrize("variant", [
    # the person could not take another value of its property with the reverse path (sh:maxCount)
    {"person_property": "; sh:property [ sh:path [ sh:inversePath ex:author ] ; sh:maxCount 1 ]"},
    # which branch of sh:or a person uses is not known in another batch
    {"person": "; sh:or ( [ sh:path ex:age ; sh:minCount 1 ] [ sh:path ex:born ; sh:minCount 1 ] )"},
    # the authors must be writers, which the persons of the shape are not
    {"author": "; sh:class ex:Writer"},
    # a constraint that is not checked for reuse
    {"author": "; sh:in ( ex:a ex:b )"},
], ids=["maximum-on-the-reverse-path", "sh-or", "another-class", "sh-in"])
def test_no_population_for_a_shape_whose_entities_cannot_be_reused(variant):
    graph = generate_graph(load_shapes(book(**variant)), 3, seed=1, reuse=0.5)
    assert named(graph) == {"Book_1", "Book_2", "Book_3"}


def test_entities_whose_iris_have_a_pattern_keep_it():
    shapes = load_shapes("""
        ex:ItemShape a sh:NodeShape ; sh:pattern "^http://example.org/item/[0-9]{4}$" ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert not named(graph)


def test_without_reuse_the_graph_does_not_change():
    shapes = load_shapes(book())
    assert generate_graph(shapes, 3, seed=1, reuse=0).serialize(format="nt") == \
        generate_graph(shapes, 3, seed=1).serialize(format="nt")


def test_the_header_records_reuse(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    headers = [MultiprocessGenerator(str(shapes), str(tmp_path / "out.ttl"), 1, reuse=reuse).header()
               for reuse in (0, 0.5)]
    assert "--reuse" not in headers[0]
    assert "Reuse (--reuse): 0.5" in headers[1]
