"""
Tests of the IRIs of generated entities: they are made of a name for the shape and an index (e.g. Person_17). The
entities of a top-level shape have the indices 1 to the scale factor, so that every batch knows them, and the batches
interleave the indices of the other entities.
"""
import re
import warnings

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


def test_entity_names_keep_only_letters_digits_hyphens_and_underscores():
    shapes = {"My%20PersonShape": "MyPerson", "shapes?id=7": "shapesid7", "person-shape": "person",
              "Blood-Pressure-Shape": "Blood-Pressure",
              "person_shape": "person", "person.shape": "person", "Pers%C3%B6nShape": "Persön",
              "Perso%CC%88nShape": "Persön"}  # (the same, with a combining diaeresis)
    assert {shape: entity_names([URIRef(EX + shape)])[URIRef(EX + shape)] for shape in shapes} == shapes


def test_entity_names_must_start_with_a_letter():
    # no local name, a number, a UUID (also one that starts with a letter), and a blank node
    shapes = [URIRef(EX + "shapes/"), URIRef(EX + "123"), URIRef("urn:uuid:123e4567-e89b-12d3-a456-426614174000"),
              URIRef("urn:uuid:e23e4567-e89b-12d3-a456-426614174000"), BNode()]
    assert sorted(entity_names(shapes).values()) == ["Entity", "Entity2", "Entity3", "Entity4", "Entity5"]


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
            sh:property [ sh:path ex:category ; sh:nodeKind sh:IRI ; sh:class ex:Genre ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:link ; sh:nodeKind sh:IRI ; sh:minCount 2 ; sh:maxCount 2 ] .
    """)
    graph = generate_graph(shapes, 1, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Book_1", "Genre_1", "Entity_1", "Entity_2"}


NAME = "sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ]"


def test_shapes_without_a_usable_name_are_named_after_their_class_or_property():
    shapes = load_shapes(f"""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:node [ {NAME} ] ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:editor ; sh:node <http://example.org/123> ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:wrote ] ; sh:node [ {NAME} ] ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:reviewer ; sh:qualifiedValueShape <http://example.org/456> ; sh:qualifiedMinCount 1 ] .
        <http://example.org/123> {NAME} .
        <http://example.org/456> {NAME} .
        [ sh:targetClass ex:Person ; {NAME} ] .
        <urn:uuid:123e4567-e89b-12d3-a456-426614174000> sh:targetClass ex:Event ; {NAME} .
    """)
    graph = generate_graph(shapes, 1, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == {"Book_1", "Author_1", "Editor_1", "Entity_1", "Reviewer_1", "Person_1", "Event_1"}


AGE = "sh:property [ sh:path ex:age ; sh:datatype xsd:integer ; sh:minCount 1 ; sh:maxCount 1 ]"


def relabeled(graph, reverse):
    """The graph with new labels for its blank nodes: in the order of their labels, or in the reverse order."""
    nodes = sorted({node for triple in graph for node in triple if isinstance(node, BNode)}, key=str, reverse=reverse)
    labels = {node: BNode(f"b{index:04}") for index, node in enumerate(nodes)}
    result = Graph()
    for prefix, namespace in graph.namespaces():
        result.bind(prefix, namespace)
    for triple in graph:
        result.add(tuple(labels.get(node, node) for node in triple))
    return result


@pytest.mark.parametrize("reverse", [False, True])
def test_shapes_with_the_same_name_are_numbered_independently_of_the_labels_of_blank_nodes(reverse):
    # The names are the same, whichever way round the labels of the blank nodes are: first those of named shapes, then
    # those of blank-node shapes in the order of the shapes that use them (ex:ArticleShape before ex:BookShape), and
    # then by their constraints, also those of their own blank-node shapes (the pets of the persons)
    shapes = relabeled(load_shapes(f"""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:node [ {NAME} ; {AGE} ] ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:ArticleShape a sh:NodeShape ; sh:targetClass ex:Article ;
            sh:property [ sh:path ex:author ; sh:node [ {NAME} ] ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:AuthorShape a sh:NodeShape ; sh:targetClass ex:Writer ; {NAME} .
        [ a sh:NodeShape ; sh:class ex:Person ; sh:property [ sh:path ex:pet ; sh:node [ {NAME} ] ; sh:minCount 1 ; sh:maxCount 1 ] ] .
        [ a sh:NodeShape ; sh:class ex:Person ; sh:property [ sh:path ex:pet ; sh:node [ {AGE} ] ; sh:minCount 1 ; sh:maxCount 1 ] ] .
    """), reverse)
    graph = generate_graph(shapes, 1, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert objects(graph, "Article_1", ex.author) == {"Author2_1"}
    assert objects(graph, "Book_1", ex.author) == {"Author3_1"}
    pets = {person: objects(graph, person, ex.pet) for person in ("Person_1", "Person2_1")}
    assert {person: [bool(set(graph.objects(URIRef(NS + pet), ex.age))) for pet in pets[person]]
            for person in pets} == {"Person_1": [True], "Person2_1": [False]}


def test_shapes_used_through_paths_with_alternatives_are_numbered_independently_of_the_labels_of_blank_nodes():
    # two blank-node shapes that differ only in the paths with alternatives that they are used through
    text = f"""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path [ sh:alternativePath ( ex:author ex:writer ) ] ; sh:node [ {NAME} ] ;
                          sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:editor ex:reviewer ) ] ; sh:node [ {NAME} ] ;
                          sh:minCount 1 ; sh:maxCount 1 ] .
    """
    found = []
    for reverse in (False, True):
        graph = generate_graph(relabeled(load_shapes(text), reverse), 1, seed=1)
        found.append([objects(graph, "Book_1", ex[p]) | objects(graph, "Book_1", ex[q])
                      for p, q in (("author", "writer"), ("editor", "reviewer"))])
    assert found[0] == found[1] == [{"Entity_1"}, {"Entity2_1"}]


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


def test_entities_keep_their_names_if_these_satisfy_the_constraints_on_the_iris():
    shapes = load_shapes("""
        ex:ItemShape a sh:NodeShape ; sh:targetClass ex:Item ; sh:pattern "^http://example.org/" ; sh:maxLength 60 ;
            sh:property [ sh:path ex:part ; sh:node ex:PartShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PartShape a sh:NodeShape ; sh:pattern "^http" ; sh:minLength 5 ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        graph = generate_graph(shapes, 3, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    assert named(graph) == names("Item", (1, 2, 3)) | names("Part", (1, 2, 3))
    # the names are different in all batches
    dictionary = generate_dictionary_from_shapes_graph(shapes)
    batches = [named(generate_batch(shapes, dictionary, 2, batch, batches=3, total=6)) for batch in (1, 2, 3)]
    assert batches[1] == names("Item", (3, 4)) | names("Part", (2, 5))
    assert len(set.union(*batches)) == sum(map(len, batches)) == 12


def test_names_that_do_not_satisfy_the_constraints_on_the_iris_are_not_counted():
    # sh:xone chooses between IRIs from a pattern and names for the parts; the names are numbered from 1 on
    shapes = load_shapes("""
        ex:ItemShape a sh:NodeShape ; sh:targetClass ex:Item ;
            sh:property [ sh:path ex:part ; sh:node ex:PartShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:PartShape a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:xone ( [ sh:pattern "^urn:part:[0-9]{6}$" ] [ sh:pattern "^http" ] ) .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    assert_conforms(validate_generated(shapes, graph))
    parts = named(graph) - names("Item", range(1, 21))
    assert 0 < len(parts) < 20 and parts == names("Part", range(1, len(parts) + 1))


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
