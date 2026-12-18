"""
Tests of the IRIs of generated entities: they are made of a name for the shape and an index (e.g. Person_17). The
entities of a top-level shape have the indices 1 to the scale factor, so that every batch knows them, and the batches
interleave the indices of the other entities.
"""
import re

import pytest
from rdflib import BNode, Graph, Namespace, URIRef

from support import NS, PREFIXES, assert_conforms, load_shapes, named, names, numbered

from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import (dictionary_to_rdf_graph, entity_names, generate_batch,
                                               generate_dictionary_from_shapes_graph, generate_graph)
from rdf_graph_gen.validation import validate_generated

EX = "http://example.org/"
ex = Namespace(EX)

# A book with an author, a person of its own shape
BOOK = """
    ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
        sh:property [ sh:path ex:title ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:author ; sh:node ex:PersonShape ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:PersonShape a sh:NodeShape ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
"""

# A conference with two tickets and a venue, which has an address
CONFERENCE = """
    ex:ConferenceShape a sh:NodeShape ; sh:targetClass ex:Conference ;
        sh:property [ sh:path ex:offers ; sh:node ex:TicketShape ; sh:minCount 2 ; sh:maxCount 2 ] ;
        sh:property [ sh:path ex:location ; sh:node ex:VenueShape ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:TicketShape a sh:NodeShape ;
        sh:property [ sh:path ex:price ; sh:datatype xsd:integer ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:VenueShape a sh:NodeShape ;
        sh:property [ sh:path ex:address ; sh:node ex:AddressShape ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:AddressShape a sh:NodeShape ;
        sh:property [ sh:path ex:city ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
"""


def objects(graph, subject, predicate):
    return {str(node)[len(NS):] for node in graph.objects(URIRef(NS + subject), predicate)}


def test_entity_names():
    assert entity_names([URIRef(EX + "PersonShape"), URIRef(EX + "Address"), URIRef(EX + "Shape")]) == {
        URIRef(EX + "PersonShape"): "Person", URIRef(EX + "Address"): "Address", URIRef(EX + "Shape"): "Shape"}


def test_entity_names_without_shape_where_two_would_be_the_same():
    assert entity_names([URIRef(EX + "PersonShape"), URIRef(EX + "Person")]) == {
        URIRef(EX + "PersonShape"): "PersonShape", URIRef(EX + "Person"): "Person"}


def test_entity_names_are_numbered_where_they_are_still_the_same():
    names_ = entity_names([URIRef(EX + "Person"), URIRef("http://example.com/Person"), BNode("x")])
    assert sorted(names_.values()) == ["Entity", "Person", "Person2"]


def test_entity_names_never_look_like_numbered_iris():
    assert entity_names([URIRef(EX + "NodeB1Shape")]) == {URIRef(EX + "NodeB1Shape"): "NodeB1Entity"}


def test_the_iris_of_two_names_are_never_the_same():
    # the index is the part after the last "_": Step_1_2 is entity 2 of Step_1, and Step_12 entity 12 of Step
    shapes = load_shapes("""
        ex:StepShape a sh:NodeShape ; sh:targetClass ex:Step ; sh:property [ sh:path ex:n ; sh:minCount 1 ] .
        ex:Step_1Shape a sh:NodeShape ; sh:targetClass ex:Step1 ; sh:property [ sh:path ex:n ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 12, seed=1)
    assert named(graph) == names("Step", range(1, 13)) | names("Step_1", range(1, 13))


def test_entities_have_named_iris():
    shapes = load_shapes(BOOK)
    graph = generate_graph(shapes, 3, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Book", (1, 2, 3)) | names("Person", (1, 2, 3))
    assert not numbered(graph)


def test_the_entities_of_one_batch_have_the_next_indices_of_their_names():
    shapes = load_shapes(CONFERENCE)
    graph = generate_graph(shapes, 2, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Conference", (1, 2)) | names("Ticket", (1, 2, 3, 4)) | names("Venue", (1, 2)) | \
        names("Address", (1, 2))
    assert objects(graph, "Conference_1", ex.offers) == {"Ticket_1", "Ticket_2"}
    assert objects(graph, "Conference_2", ex.offers) == {"Ticket_3", "Ticket_4"}
    assert objects(graph, "Conference_1", ex.location) == {"Venue_1"}
    assert objects(graph, "Venue_1", ex.address) == {"Address_1"}


def test_the_batches_interleave_the_indices(tmp_path):
    # two batches of two conferences: batch 1 gives the indices 1, 3, 5, ..., and batch 2 the indices 2, 4, 6, ...
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + CONFERENCE, encoding="utf-8")
    outputs = []
    for processes in (1, 2):
        output = tmp_path / f"out-{processes}.ttl"
        summary = MultiprocessGenerator(str(shapes), str(output), 4, 2, processes=processes, seed=1,
                                        validate=True).generate()
        assert summary.conforms
        outputs.append(output.read_bytes())
    assert outputs[1] == outputs[0]
    graph = Graph().parse(output)
    assert named(graph) == names("Conference", range(1, 5)) | names("Ticket", range(1, 9)) | \
        names("Venue", range(1, 5)) | names("Address", range(1, 5))
    assert objects(graph, "Conference_1", ex.offers) == {"Ticket_1", "Ticket_3"}
    assert objects(graph, "Conference_2", ex.offers) == {"Ticket_5", "Ticket_7"}
    assert objects(graph, "Conference_3", ex.offers) == {"Ticket_2", "Ticket_4"}
    assert objects(graph, "Conference_3", ex.location) == {"Venue_2"}


def test_entities_of_a_name_of_top_level_entities_have_the_indices_after_them():
    # the authors are persons, which conform to the shape of the top-level persons: Person_1 to Person_3
    shapes = load_shapes("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Book", (1, 2, 3)) | names("Person", range(1, 7))
    assert {str(node)[len(NS):] for node in graph.objects(None, ex.author)} == names("Person", (4, 5, 6))


def test_a_name_belongs_to_one_shape_also_for_nested_entities():
    # the members of a team are nested only, and ex:Person is top-level
    shapes = load_shapes("""
        ex:TeamShape a sh:NodeShape ; sh:targetClass ex:Team ;
            sh:property [ sh:path ex:member ; sh:node ex:PersonShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PersonShape a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:member ] ; sh:maxCount 1 ] .
        ex:Person a sh:NodeShape ; sh:targetClass ex:Human ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 1, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Team_1", "Person_1", "PersonShape_1"}


def test_entities_without_a_shape_are_named_after_their_class_or_entity():
    shapes = load_shapes("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:genre ; sh:nodeKind sh:IRI ; sh:class ex:Genre ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:link ; sh:nodeKind sh:IRI ; sh:minCount 2 ; sh:maxCount 2 ] .
    """)
    graph = generate_graph(shapes, 1, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Book_1", "Genre_1", "Entity_1", "Entity_2"}


def test_the_indices_go_back_with_a_failed_attempt():
    # a ticket with the price 2 satisfies both shapes of sh:xone and is generated again (7 times with seed 1)
    shapes = load_shapes("""
        ex:ConferenceShape a sh:NodeShape ; sh:targetClass ex:Conference ;
            sh:property [ sh:path ex:offers ; sh:node ex:TicketShape ; sh:minCount 3 ; sh:maxCount 3 ] .
        ex:TicketShape a sh:NodeShape ;
            sh:property [ sh:path ex:price ; sh:in ( 1 2 3 ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:xone ( [ sh:property [ sh:path ex:price ; sh:in ( 1 2 ) ] ]
                      [ sh:property [ sh:path ex:price ; sh:in ( 2 3 ) ] ] ) .
    """)
    graph = generate_graph(shapes, 3, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Conference", (1, 2, 3)) | names("Ticket", range(1, 10))


def test_entities_whose_iris_have_a_pattern_keep_it():
    # the items' parts are named, and their makers keep the pattern too
    shapes = load_shapes("""
        ex:ItemShape a sh:NodeShape ; sh:targetClass ex:Item ; sh:pattern "^http://example.org/item/[0-9]{4}$" ;
            sh:property [ sh:path ex:part ; sh:node ex:PartShape ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:maker ; sh:node ex:MakerShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PartShape a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
        ex:MakerShape a sh:NodeShape ; sh:pattern "^http://example.org/maker/[0-9]{4}$" ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Part", (1, 2, 3))
    assert len(set(graph.subjects(ex.part, None))) == 3 and len(set(graph.objects(None, ex.maker))) == 3
    assert all(re.fullmatch("http://example.org/(item|maker)/[0-9]{4}", str(node))
               for node in set(graph.subjects(ex.part, None)) | set(graph.objects(None, ex.maker)))


def test_entities_are_numbered_outside_a_generation_run():
    shapes = load_shapes(BOOK)
    generate_graph(shapes, 1, seed=1)
    dictionary = generate_dictionary_from_shapes_graph(shapes)
    graph = Graph()
    dictionary_to_rdf_graph(dictionary[ex.BookShape], ex.BookShape, graph, None, dictionary, [], None, "B1")
    assert numbered(graph) and not named(graph)


def test_a_batch_of_several_needs_their_number_and_total():
    # without them, the indices of the batches could be the same
    shapes = load_shapes(BOOK)
    dictionary = generate_dictionary_from_shapes_graph(shapes)
    with pytest.raises(ValueError, match="from 1 to the number of batches"):
        generate_batch(shapes, dictionary, 2, 2)
    with pytest.raises(ValueError, match="total number"):
        generate_batch(shapes, dictionary, 2, 2, batches=2)
    graph = generate_batch(shapes, dictionary, 2, 2, batches=2, total=4)
    assert named(graph) == names("Book", (3, 4)) | names("Person", (2, 4))
