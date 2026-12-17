"""
Tests of reuse (reuse=P): the shapes that properties use as their values get populations, with IRIs made of a name for
the shape and an index like those of the entities of the top-level shapes, so that every batch knows them.
"""
import pytest
from rdflib import Graph

from support import PREFIXES, assert_conforms, load_shapes, named, nested, numbered

from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import generate_graph
from rdf_graph_gen.validation import validate_generated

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


def test_top_level_entities_and_a_population_have_named_iris():
    shapes = load_shapes(book())
    graph = generate_graph(shapes, 3, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Book_1", "Book_2", "Book_3", "Person_1", "Person_2", "Person_3"}
    assert nested(graph) == {"Book_1_Person_1", "Book_2_Person_1", "Book_3_Person_1"}
    assert not numbered(graph)


def test_the_populations_do_not_depend_on_the_batches(tmp_path):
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


# A conference with tickets and a venue, which has an address: all three get populations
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


def test_the_entities_of_populations_are_named_like_those_of_top_level_shapes():
    shapes = load_shapes(CONFERENCE)
    graph = generate_graph(shapes, 2, seed=1, reuse=0.5)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {f"{name}_{index}" for name in ("Conference", "Ticket", "Venue", "Address")
                            for index in (1, 2)}
    # the address of a venue of the population is named after the venue
    assert nested(graph) == {f"Conference_{c}_{name}" for c in (1, 2)
                             for name in ("Ticket_1", "Ticket_2", "Venue_1", "Address_1")} | \
        {"Venue_1_Address_1", "Venue_2_Address_1"}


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


def test_without_reuse_there_are_no_populations():
    shapes = load_shapes(book())
    graph = generate_graph(shapes, 3, seed=1)
    assert named(graph) == {"Book_1", "Book_2", "Book_3"}
    assert generate_graph(shapes, 3, seed=1, reuse=0).serialize(format="nt") == graph.serialize(format="nt")


def test_the_header_records_reuse(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    headers = [MultiprocessGenerator(str(shapes), str(tmp_path / "out.ttl"), 1, reuse=reuse).header()
               for reuse in (0, 0.5)]
    assert "--reuse" not in headers[0]
    assert "Reuse (--reuse): 0.5" in headers[1]
