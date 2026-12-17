"""
Tests of reuse (reuse=P): the entities of the top-level shapes, and populations of the shapes that properties use as
their values, have IRIs made of a name for the shape and an index, so that every batch knows them; the other entities
with IRIs are named after them.
"""
import re

import pytest
from rdflib import BNode, Graph, Namespace, URIRef

from support import PREFIXES, assert_conforms, load_shapes

from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import (dictionary_to_rdf_graph, entity_names, generate_dictionary_from_shapes_graph,
                                               generate_graph)
from rdf_graph_gen.validation import validate_generated

EX = "http://example.org/"
NS = "http://example.org/ns#"
ex = Namespace(EX)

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


# A name in an IRI: no "_" before a digit
NAME = r"(?:(?!_[0-9])\w)+"


def local_names(graph, pattern):
    return {str(node)[len(NS):] for node in set(graph.subjects()) | set(graph.objects())
            if isinstance(node, URIRef) and str(node).startswith(NS) and re.fullmatch(pattern, str(node)[len(NS):])}


def named(graph):
    """The local names of the entities with IRIs made of a name and an index (e.g. Person_17)."""
    return local_names(graph, rf"(?!NodeB[0-9]+_){NAME}_[0-9]+")


def nested(graph):
    """The local names of the entities named after another one (e.g. Conference_1_Ticket_2)."""
    return local_names(graph, rf"{NAME}_[0-9]+_{NAME}_[0-9]+")


def numbered(graph):
    """The local names of the entities with numbered IRIs (e.g. NodeB1_100)."""
    return local_names(graph, r"NodeB[0-9]+_[0-9]+")


def test_entity_names():
    assert entity_names([URIRef(EX + "PersonShape"), URIRef(EX + "Address"), URIRef(EX + "Shape")]) == {
        URIRef(EX + "PersonShape"): "Person", URIRef(EX + "Address"): "Address", URIRef(EX + "Shape"): "Shape"}


def test_entity_names_without_shape_where_two_would_be_the_same():
    assert entity_names([URIRef(EX + "PersonShape"), URIRef(EX + "Person")]) == {
        URIRef(EX + "PersonShape"): "PersonShape", URIRef(EX + "Person"): "Person"}


def test_entity_names_are_numbered_where_they_are_still_the_same():
    names = entity_names([URIRef(EX + "Person"), URIRef("http://example.com/Person"), BNode("x")])
    assert sorted(names.values()) == ["Entity", "Person", "Person2"]


def test_entity_names_never_look_like_numbered_iris():
    assert entity_names([URIRef(EX + "NodeB1Shape")]) == {URIRef(EX + "NodeB1Shape"): "NodeB1Entity"}


def test_entity_names_have_no_underscore_before_a_digit_or_at_the_end():
    # (else Step_1_2 could be the second entity of Step_1, or entity 2 of the first Step)
    names = entity_names([URIRef(EX + "Step_1Shape"), URIRef(EX + "Part_Shape"), URIRef(EX + "Part")])
    assert names == {URIRef(EX + "Step_1Shape"): "Step1", URIRef(EX + "Part_Shape"): "Part2",
                     URIRef(EX + "Part"): "Part"}


def test_top_level_entities_and_a_population_have_named_iris():
    shapes = load_shapes(book())
    graph = generate_graph(shapes, 3, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Book_1", "Book_2", "Book_3", "Person_1", "Person_2", "Person_3"}
    assert nested(graph) == {"Book_1_Person_1", "Book_2_Person_1", "Book_3_Person_1"}
    assert not numbered(graph)


def test_the_named_iris_do_not_depend_on_the_batches(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    results = []
    for batch_size, processes in ((2, 1), (2, 2), (10, 1)):
        output = tmp_path / f"out-{batch_size}-{processes}.ttl"
        MultiprocessGenerator(str(shapes), str(output), 5, batch_size, processes=processes, seed=1,
                              reuse=0.5).generate()
        graph = Graph().parse(output)
        results.append((named(graph), nested(graph), numbered(graph)))
    assert results[0][0] == {f"{name}_{index}" for name in ("Book", "Person") for index in range(1, 6)}
    assert results[0][1] == {f"Book_{index}_Person_1" for index in range(1, 6)}
    assert not results[0][2]
    assert results[1] == results[0] and results[2] == results[0]


# A conference with tickets and a venue, which has an address: all three are populations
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


def test_nested_entities_are_named_after_the_entity_they_are_generated_for():
    shapes = load_shapes(CONFERENCE)
    graph = generate_graph(shapes, 2, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {f"{name}_{index}" for name in ("Conference", "Ticket", "Venue", "Address")
                            for index in (1, 2)}
    # numbered per name within each of them; the address of a conference's venue is named after the conference
    assert nested(graph) == {"Conference_1_Ticket_1", "Conference_1_Ticket_2", "Conference_1_Venue_1",
                             "Conference_1_Address_1", "Conference_2_Ticket_1", "Conference_2_Ticket_2",
                             "Conference_2_Venue_1", "Conference_2_Address_1", "Venue_1_Address_1",
                             "Venue_2_Address_1"}
    assert (URIRef(NS + "Conference_1_Venue_1"), ex.address, URIRef(NS + "Conference_1_Address_1")) in graph


def test_a_name_belongs_to_one_shape_also_for_nested_entities():
    # the members of a team are nested only (a person is a member of at most one team), and ex:Person is top-level
    shapes = load_shapes("""
        ex:TeamShape a sh:NodeShape ; sh:targetClass ex:Team ;
            sh:property [ sh:path ex:member ; sh:node ex:PersonShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PersonShape a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:member ] ; sh:maxCount 1 ] .
        ex:Person a sh:NodeShape ; sh:targetClass ex:Human ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 1, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Team_1", "Person_1"}
    assert nested(graph) == {"Team_1_PersonShape_1"}


def test_entities_without_a_shape_are_named_after_their_class_or_entity():
    shapes = load_shapes("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:genre ; sh:nodeKind sh:IRI ; sh:class ex:Genre ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:link ; sh:nodeKind sh:IRI ; sh:minCount 2 ; sh:maxCount 2 ] .
    """)
    graph = generate_graph(shapes, 1, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert nested(graph) == {"Book_1_Genre_1", "Book_1_Entity_1", "Book_1_Entity_2"}


def test_the_numbers_of_nested_entities_go_back_with_a_failed_attempt():
    # a ticket with the price 2 satisfies both shapes of sh:xone and is generated again (7 times with seed 1)
    shapes = load_shapes("""
        ex:ConferenceShape a sh:NodeShape ; sh:targetClass ex:Conference ;
            sh:property [ sh:path ex:offers ; sh:node ex:TicketShape ; sh:minCount 3 ; sh:maxCount 3 ] .
        ex:TicketShape a sh:NodeShape ;
            sh:property [ sh:path ex:price ; sh:in ( 1 2 3 ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:xone ( [ sh:property [ sh:path ex:price ; sh:in ( 1 2 ) ] ]
                      [ sh:property [ sh:path ex:price ; sh:in ( 2 3 ) ] ] ) .
    """)
    graph = generate_graph(shapes, 3, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert nested(graph) == {f"Conference_{c}_Ticket_{t}" for c in (1, 2, 3) for t in (1, 2, 3)}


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
    # an item's part is named after the item anyway, and its maker keeps the pattern too
    shapes = load_shapes("""
        ex:ItemShape a sh:NodeShape ; sh:targetClass ex:Item ; sh:pattern "^http://example.org/item/[0-9]{4}$" ;
            sh:property [ sh:path ex:part ; sh:node ex:PartShape ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:maker ; sh:node ex:MakerShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PartShape a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
        ex:MakerShape a sh:NodeShape ; sh:pattern "^http://example.org/maker/[0-9]{4}$" ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Part_1", "Part_2", "Part_3"}
    assert nested(graph) == {"Item_1_Part_1", "Item_2_Part_1", "Item_3_Part_1"}
    assert len(set(graph.subjects(ex.part, None))) == 3 and len(set(graph.objects(None, ex.maker))) == 3
    assert all(re.fullmatch("http://example.org/(item|maker)/[0-9]{4}", str(node))
               for node in set(graph.subjects(ex.part, None)) | set(graph.objects(None, ex.maker)))


def test_without_reuse_the_graph_does_not_change():
    shapes = load_shapes(book())
    assert generate_graph(shapes, 3, seed=1, reuse=0).serialize(format="nt") == \
        generate_graph(shapes, 3, seed=1).serialize(format="nt")


def test_entities_are_numbered_again_after_generating_with_reuse():
    shapes = load_shapes(book())
    generate_graph(shapes, 1, seed=1, reuse=0.5)
    dictionary = generate_dictionary_from_shapes_graph(shapes)
    graph = Graph()
    dictionary_to_rdf_graph(dictionary[ex.BookShape], ex.BookShape, graph, None, dictionary, [], None, "B1")
    assert numbered(graph) and not nested(graph)


def test_the_header_records_reuse(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    headers = [MultiprocessGenerator(str(shapes), str(tmp_path / "out.ttl"), 1, reuse=reuse).header()
               for reuse in (0, 0.5)]
    assert "--reuse" not in headers[0]
    assert "Reuse (--reuse): 0.5" in headers[1]
