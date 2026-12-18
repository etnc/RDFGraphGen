"""
Tests of reuse (reuse=P, --reuse P): with probability P, a value of a property is an existing entity from anywhere in
the graph instead of a new one. The shapes used this way get populations, with IRIs made of a name for the shape and
the indices 1 to the scale factor like those of the entities of the top-level shapes, so that every batch knows them;
the links go to these entities. Other entities of these shapes have the indices after them.
"""
import pytest
from rdflib import Graph, URIRef

from support import NS, PREFIXES, assert_conforms, load_shapes, named, names, numbered

from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import generate_graph
from rdf_graph_gen.script import EXIT_ERROR, EXIT_OK, main
from rdf_graph_gen.validation import validate_generated

EX = "http://example.org/"

# A book with an author, a person of its own shape
BOOK = """
    ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
        sh:property [ sh:path ex:title ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:author ; sh:node ex:PersonShape ; sh:minCount 1 ; sh:maxCount 1 {author} ] {book} .
    ex:PersonShape a sh:NodeShape {person} ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] {person_property} .
"""


def book(author="", book="", person="", person_property=""):
    return BOOK.format(author=author, book=book, person=person, person_property=person_property)


def objects(graph, predicate, subject=None):
    """The local names of the values of a predicate (of a subject), one for each triple."""
    subject = None if subject is None else URIRef(NS + subject)
    return [str(node)[len(NS):] for node in graph.objects(subject, URIRef(EX + predicate))]


def test_with_reuse_1_every_value_is_an_entity_of_the_population():
    shapes = load_shapes(book())
    graph = generate_graph(shapes, 3, seed=1, reuse=1)
    assert_conforms(validate_generated(shapes, graph))
    # the population has the indices 1 to the scale factor, and no other persons are generated
    assert named(graph) == names("Book", (1, 2, 3)) | names("Person", (1, 2, 3))
    assert set(objects(graph, "author")) <= names("Person", (1, 2, 3))
    assert not numbered(graph)


def test_with_reuse_p_a_value_is_an_existing_entity_with_probability_p():
    shapes = load_shapes(book())
    graph = generate_graph(shapes, 100, seed=1, reuse=0.3)
    assert_conforms(validate_generated(shapes, graph))
    # the other authors are new persons, generated for the books, with the indices after the population
    indices = [int(author.rsplit("_", 1)[1]) for author in objects(graph, "author")]
    assert len(indices) == 100 and 15 <= sum(index <= 100 for index in indices) <= 45
    # the links are spread over the population
    assert len({index for index in indices if index <= 100}) > 10


@pytest.mark.filterwarnings("ignore:Warning, A Recursive Shape")
def test_a_link_never_repeats_a_value_or_goes_to_the_entity_itself():
    shapes = load_shapes("""
        ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:node ex:PersonShape ; sh:minCount 2 ; sh:maxCount 2 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1, reuse=1)
    assert_conforms(validate_generated(shapes, graph))
    # of three persons, each knows the two others
    for index in (1, 2, 3):
        assert sorted(objects(graph, "knows", f"Person_{index}")) == sorted(names("Person", {1, 2, 3} - {index}))


@pytest.mark.filterwarnings("ignore:Warning, A Recursive Shape")
def test_a_link_never_goes_to_the_entity_that_the_entity_is_a_value_of():
    # a person who is not in the population (the author of a book, generated for it) is the author of that book and
    # of another one, which can be a link: never to the first book, which would leave the person one book short
    shapes = load_shapes("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:node ex:PersonShape ; sh:minCount 1 ] .
        ex:PersonShape a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:author ] ; sh:node ex:BookShape ; sh:minCount 2 ] .
    """)
    for seed in range(1, 6):
        graph = generate_graph(shapes, 3, seed=seed, reuse=0.5)
        assert_conforms(validate_generated(shapes, graph))


def test_a_link_to_an_entity_of_the_top_level_shape_of_a_class():
    shapes = load_shapes("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1, reuse=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Book", (1, 2, 3)) | names("Person", (1, 2, 3))


def test_a_link_through_an_inverse_path():
    shapes = load_shapes("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path [ sh:inversePath ex:wrote ] ; sh:node ex:PersonShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PersonShape a sh:NodeShape ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1, reuse=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Book", (1, 2, 3)) | names("Person", (1, 2, 3))
    assert {str(person)[len(NS):] for person in graph.subjects(URIRef(EX + "wrote"), None)} <= names("Person", (1, 2, 3))


@pytest.mark.parametrize("book_property", [
    # a sequence path through the authors: they would need its values
    "; sh:property [ sh:path ( ex:author ex:name ) ; sh:minCount 1 ]",
    # a comparison with the authors
    "; sh:property [ sh:path ex:editor ; sh:disjoint ex:author ]",
], ids=["sequence-path", "property-pair"])
def test_no_links_where_another_property_depends_on_the_values(book_property):
    shapes = load_shapes(book(book=book_property))
    graph = generate_graph(shapes, 3, seed=1, reuse=1)
    assert_conforms(validate_generated(shapes, graph))
    assert sorted(objects(graph, "author")) == sorted(names("Person", (4, 5, 6)))


def test_no_link_where_the_property_of_the_entity_with_the_reverse_path_does_not_accept_it():
    # the persons are the authors of publications only: a link from a magazine would break that in the batch of the
    # person, which does not see the link, so the authors of magazines are new persons (and break it in the batch of
    # the magazine, which shows it)
    shapes = load_shapes(book(book="; sh:class ex:Publication",
                              person_property="; sh:property [ sh:path [ sh:inversePath ex:author ] ; sh:class ex:Publication ]")
                         + """ex:MagazineShape a sh:NodeShape ; sh:targetClass ex:Magazine ;
                                  sh:property [ sh:path ex:author ; sh:node ex:PersonShape ; sh:minCount 1 ; sh:maxCount 1 ] .""")
    graph = generate_graph(shapes, 3, seed=1, reuse=1)
    assert set(objects(graph, "author", "Book_1") + objects(graph, "author", "Book_2")) <= names("Person", (1, 2, 3))
    assert int(objects(graph, "author", "Magazine_1")[0].rsplit("_", 1)[1]) > 3


def test_the_populations_and_the_links_do_not_depend_on_the_processes(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    files = {}
    for batch_size, processes in ((2, 1), (2, 2), (10, 1)):
        output = tmp_path / f"out-{batch_size}-{processes}.ttl"
        MultiprocessGenerator(str(shapes), str(output), 5, batch_size, processes=processes, seed=1, reuse=1).generate()
        files[batch_size, processes] = output.read_bytes()
        # the population is Person_1 to Person_5 for every batch size, and the authors are among them, also those of
        # the books of other batches
        graph = Graph().parse(output)
        assert named(graph) == names("Book", range(1, 6)) | names("Person", range(1, 6))
    assert files[2, 1] == files[2, 2]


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
    graph = generate_graph(shapes, 2, seed=1, reuse=1)
    assert_conforms(validate_generated(shapes, graph))
    # the populations have the indices 1 and 2, and the tickets and venues of the conferences and the addresses of the
    # venues are links to them
    assert named(graph) == names("Conference", (1, 2)) | names("Ticket", (1, 2)) | names("Venue", (1, 2)) | \
        names("Address", (1, 2))
    assert sorted(objects(graph, "offers", "Conference_1")) == ["Ticket_1", "Ticket_2"]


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
    # without a population, the authors (if any) have the indices from 1
    graph = generate_graph(load_shapes(book(**variant)), 3, seed=1, reuse=0.5)
    assert named(graph) - names("Person", (1, 2, 3)) == names("Book", (1, 2, 3))


def test_without_reuse_there_are_no_populations():
    shapes = load_shapes(book())
    graph = generate_graph(shapes, 3, seed=1)
    assert named(graph) == names("Book", (1, 2, 3)) | names("Person", (1, 2, 3))
    assert generate_graph(shapes, 3, seed=1, reuse=0).serialize(format="nt") == graph.serialize(format="nt")


def test_the_probability_of_reuse_is_from_0_to_1(tmp_path):
    with pytest.raises(ValueError, match="from 0 to 1"):
        generate_graph(load_shapes(book()), 1, reuse=1.5)
    for reuse in ("1.5", "-0.1", "often", "nan"):
        with pytest.raises(SystemExit) as exit_info:
            main([str(tmp_path / "shapes.ttl"), str(tmp_path / "out.ttl"), "1", "--reuse", reuse])
        assert exit_info.value.code == EXIT_ERROR


def test_the_reuse_option(tmp_path, capsys):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    output = tmp_path / "out.ttl"
    assert main([str(shapes), str(output), "4", "--reuse", "1", "-s", "1", "--validate"]) == EXIT_OK
    assert "Conformance check: CONFORMS" in capsys.readouterr().out
    assert "Reuse (--reuse): 1.0" in output.read_text(encoding="utf-8")
    assert named(Graph().parse(output)) == names("Book", range(1, 5)) | names("Person", range(1, 5))


def test_the_header_records_reuse(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + book(), encoding="utf-8")
    headers = [MultiprocessGenerator(str(shapes), str(tmp_path / "out.ttl"), 1, reuse=reuse).header()
               for reuse in (0, 0.5)]
    assert "--reuse" not in headers[0]
    assert "Reuse (--reuse): 0.5" in headers[1]
