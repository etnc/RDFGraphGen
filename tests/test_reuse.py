"""
Tests of reuse (reuse=P, --reuse P): with probability P, a value of a property is an existing entity from anywhere in
the graph instead of a new one. The shapes used this way get populations, with IRIs made of a name for the shape and
the indices 1 to the scale factor like those of the entities of the top-level shapes, so that every batch knows them;
the links go to these entities. Other entities of these shapes have the indices after them.
"""
from collections import Counter

import pytest
from rdflib import RDF, SH, Graph, Literal, URIRef

from support import NS, PREFIXES, assert_conforms, load_shapes, named, names, numbered

from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import GeneratedGraph, LinkTarget, generate_batch, generate_graph
from rdf_graph_gen.script import EXIT_ERROR, EXIT_OK, main
from rdf_graph_gen.shacl_mapping_generator import generate_dictionary_from_shapes_graph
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
    # a path with alternatives, one of which is ex:author
    "; sh:property [ sh:path [ sh:alternativePath ( ex:author ex:editor ) ] ; sh:maxCount 1 ]",
    # a path with alternatives, one of which goes through the authors
    "; sh:property [ sh:path [ sh:alternativePath ( ( ex:author ex:name ) ex:editor ) ] ; sh:minCount 1 ]",
], ids=["sequence-path", "property-pair", "path-with-alternatives", "path-with-alternatives-through-the-values"])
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
    # a path with alternatives through the reverse path, which is not checked for reuse either
    {"person_property": "; sh:property [ sh:path [ sh:alternativePath ( [ sh:inversePath ex:author ] "
                        "[ sh:inversePath ex:editor ] ) ] ; sh:maxCount 1 ]"},
], ids=["maximum-on-the-reverse-path", "sh-or", "another-class", "sh-in", "path-with-alternatives"])
def test_no_population_for_a_shape_whose_entities_cannot_be_reused(variant):
    # without a population, the authors (if any) have the indices from 1
    graph = generate_graph(load_shapes(book(**variant)), 3, seed=1, reuse=0.5)
    assert named(graph) - names("Person", (1, 2, 3)) == names("Book", (1, 2, 3))


@pytest.mark.parametrize("pattern", ["^https://people[.]example[.]com/[a-z]{6}$", "^http"])
def test_no_link_to_an_entity_whose_iri_has_a_pattern(pattern):
    # its IRI may not be its name and index, and another batch does not know which IRI it has: every book gets a new
    # author, as without reuse
    shapes = load_shapes(book(person=f'; sh:targetClass ex:Person ; sh:pattern "{pattern}"'))
    graph = generate_graph(shapes, 5, seed=1, reuse=1)
    assert_conforms(validate_generated(shapes, graph))
    authors = set(graph.objects(None, URIRef(EX + "author")))
    assert len(authors) == 5 and authors == set(graph.subjects(RDF.type, URIRef(EX + "Person")))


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


# Conferences at venues, which have a name and an address, with an organizer, a person of the top-level shape of the
# class: with reuse, the venues, the addresses and the organizers can be entities of other batches
EVENTS = """
    ex:ConferenceShape a sh:NodeShape ; sh:targetClass ex:Conference ;
        sh:property [ sh:path ex:location ; sh:node ex:VenueShape ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:organizer ; sh:class ex:Person ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:VenueShape a sh:NodeShape ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:address ; sh:node ex:AddressShape ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:AddressShape a sh:NodeShape ;
        sh:property [ sh:path ex:city ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
"""


def batches(shapes, size, count):
    """The batches of a graph with reuse 1 (seed 1): count batches of size entities per top-level shape."""
    dictionary = generate_dictionary_from_shapes_graph(shapes)
    return [generate_batch(shapes, dictionary, size, index, seed=1, reuse=1, batches=count, total=size * count)
            for index in range(1, count + 1)]


def own(batch):
    return {entity for entity, _ in batch.entity_shapes}


def chains(batch):
    """(conference, venue, address): a venue of the batch, the location of a conference, with an address of another."""
    entities = own(batch)
    return [(conference, venue, address)
            for conference, venue in batch.subject_objects(URIRef(EX + "location")) if venue in entities
            for address in batch.objects(venue, URIRef(EX + "address")) if address not in entities]


def whole(graphs):
    graph = Graph()
    for batch in graphs:
        graph += batch
    return graph


def test_a_batch_is_validated_with_the_entities_of_other_batches_that_it_links_to():
    shapes = load_shapes(EVENTS)
    graphs = batches(shapes, 2, 3)
    # the batches link to organizers (sh:class), venues and addresses (sh:node) of other batches, also through a
    # venue of the batch: an address of another batch makes it not conform, and so the conference, unless the address
    # is known to conform to its shape (it is checked in its own batch)
    others = {str(entity)[len(NS):].split("_")[0] for batch in graphs for entity in batch.linked_entities
              if entity not in own(batch)}
    assert others == {"Person", "Venue", "Address"}
    assert any(chains(batch) for batch in graphs)
    summaries = [validate_generated(shapes, batch) for batch in graphs]
    for summary in summaries:
        assert_conforms(summary)
        assert set(summary.report_graph.objects(None, SH.conforms)) == {Literal(True)}
        assert not set(summary.report_graph.objects(None, SH.result))
    summary = validate_generated(shapes, whole(graphs))
    assert_conforms(summary)
    # each batch checks its own entities: the entities of other batches are not focus nodes, although they have
    # their classes (ex:Person is a target class)
    assert sum(batch.focus_nodes for batch in summaries) == summary.focus_nodes == 24
    assert sum(batch.declared_focus_nodes for batch in summaries) == summary.declared_focus_nodes == 12


def test_a_batch_shows_the_results_of_its_entities_that_do_not_conform():
    shapes = load_shapes(EVENTS)
    graphs = batches(shapes, 2, 3)
    # a venue that has an address of another batch, and is the location of a conference of its batch, has no name
    (index, (conference, venue, _)), = [(index, chain) for index, batch in enumerate(graphs) for chain in chains(batch)]
    graphs[index].remove((venue, URIRef(EX + "name"), None))
    # an address of one batch, which venues of other batches have, has no city
    batch, address = next((batch, address) for batch in graphs for address in own(batch)
                          if (None, URIRef(EX + "address"), address) in whole(graphs) - batch)
    batch.remove((address, URIRef(EX + "city"), None))
    summaries = [validate_generated(shapes, batch) for batch in graphs]
    summary = validate_generated(shapes, whole(graphs))
    assert not summary.conforms and not all(batch.conforms for batch in summaries)
    # the results of the entities that do not conform are the same; those that only come from an entity of another
    # batch (the venues of other batches with the address, and their conferences) are shown in its batch only
    results = Counter()
    for batch in summaries:
        results.update(batch.results_by_constraint - batch.propagated_results)
    assert results == summary.results_by_constraint - summary.propagated_results == Counter(
        {("sh:minCount", "ex:name"): 1, ("sh:minCount", "ex:city"): 1})
    assert sum(batch.root_cause_focus_nodes for batch in summaries) == summary.root_cause_focus_nodes == 2
    # the result of the conference gives the name of its venue as the reason, not its address of another batch
    report = summaries[index].report_graph
    result, = [result for result in report.objects(None, SH.result) if report.value(result, SH.focusNode) == conference]
    assert [report.value(detail, SH.resultPath) for detail in report.objects(result, SH.detail)] == [URIRef(EX + "name")]


def test_a_batch_checks_the_classes_that_other_batches_take_its_entities_to_have():
    shapes = load_shapes(EVENTS)
    graphs = batches(shapes, 2, 3)
    # the entities that other batches can link to: those of the venues, addresses and persons (not the conferences)
    assert {str(entity)[len(NS):] for entity in graphs[1].linkable_entities} == \
        names("Venue", (3, 4)) | names("Address", (3, 4)) | names("Person", (3, 4))
    assert not generate_graph(shapes, 2, seed=1, reuse=1).linkable_entities  # one batch: no other batch links
    # a person that a conference of another batch has as its organizer is not a person in its own batch
    batch, person = next((batch, person) for batch in graphs for person in own(batch)
                         if (None, URIRef(EX + "organizer"), person) in whole(graphs) - batch)
    batch.remove((person, RDF.type, URIRef(EX + "Person")))
    assert not validate_generated(shapes, whole(graphs)).conforms
    # the other batches take it to be a person, and its own batch shows that it is not
    summaries = [validate_generated(shapes, graph) for graph in graphs]
    assert [summary.conforms for summary in summaries] == [graph is not batch for graph in graphs]
    report = summaries[graphs.index(batch)].report_graph
    assert {(report.value(result, SH.focusNode), report.value(result, SH.sourceConstraintComponent))
            for result in report.objects(None, SH.result) if report.value(result, SH.resultPath) is None} == \
        {(person, SH.ClassConstraintComponent)}


@pytest.mark.parametrize("person, others, linked", [
    # the persons are the shape of the authors themselves, which their own batch checks them against
    ("; sh:targetObjectsOf ex:author", "", True),
    # the authors must have an e-mail address: the batch of a person may not have the link that makes it an author,
    # so it does not check it against that shape, and the authors are new persons
    ("", """ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ;
                sh:property [ sh:path ex:email ; sh:minCount 1 ] .""", False),
    # unless the persons conform to that shape anyway, as a shape of their class or of sh:node
    ("; sh:targetClass ex:Person", """ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ;
                sh:targetClass ex:Person ; sh:property [ sh:path ex:email ; sh:minCount 1 ] .""", True),
    ("; sh:node ex:AuthorShape", """ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ;
                sh:property [ sh:path ex:email ; sh:minCount 1 ] .""", True),
], ids=["own-shape", "another-shape", "a-shape-of-the-class", "a-shape-of-sh-node"])
def test_links_go_only_to_entities_that_their_own_batch_checks_against_the_shapes_of_the_values(person, others, linked):
    shapes = load_shapes(book(person=person) + others)
    graphs = batches(shapes, 2, 2)
    assert bool([entity for batch in graphs for entity in batch.linked_entities]) == linked
    for batch in graphs:
        assert_conforms(validate_generated(shapes, batch))
    assert_conforms(validate_generated(shapes, whole(graphs)))


# Reviews of books by their authors, who must be writers
REVIEWS = """
    ex:ReviewShape a sh:NodeShape ; sh:targetClass ex:Review ;
        sh:property [ sh:path ex:subject ; sh:node ex:WriterShape ; sh:minCount 1 ] .
    ex:WriterShape a sh:NodeShape {writer} .
"""


@pytest.mark.parametrize("author, writer, expected", [
    # the person is checked against its shape in its batch, but not against that of the writers, which needs an award
    ("", "; sh:property [ sh:path ex:award ; sh:minCount 1 ]", ("sh:node", "ex:subject")),
    # the authors must be one given entity, which the person is not
    ("; sh:in ( ex:someone )", "", ("sh:in", "ex:author")),
], ids=["another-shape", "another-constraint"])
def test_a_result_for_an_entity_of_another_batch_that_is_not_about_its_missing_data_is_kept(author, writer, expected):
    shapes = load_shapes(book(author=author) + REVIEWS.format(writer=writer))
    # a batch with a book and a review of its author, a person of another batch
    graph = GeneratedGraph()
    book_1, review, person = (URIRef(NS + name) for name in ("Book_1", "Review_1", "Person_9"))
    graph.add((book_1, RDF.type, URIRef(EX + "Book")))
    graph.add((book_1, URIRef(EX + "title"), Literal("A book")))
    graph.add((book_1, URIRef(EX + "author"), person))
    graph.add((review, RDF.type, URIRef(EX + "Review")))
    graph.add((review, URIRef(EX + "subject"), person))
    graph.entity_shapes += [(book_1, URIRef(EX + "BookShape")), (review, URIRef(EX + "ReviewShape"))]
    graph.linked_entities[person] = LinkTarget(URIRef(EX + "PersonShape"), 9, ())
    summary = validate_generated(shapes, graph)
    assert not summary.conforms
    assert summary.results_by_constraint == Counter({expected: 1})


def test_the_validation_of_batches_that_link_to_each_other(tmp_path, capsys):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + EVENTS, encoding="utf-8")
    output, report = tmp_path / "out.ttl", tmp_path / "report.ttl"
    assert main([str(shapes), str(output), "6", "-b", "2", "-p", "2", "--reuse", "1", "-s", "1", "--validate",
                 "--report", str(report)]) == EXIT_OK
    assert "Conformance check: CONFORMS" in capsys.readouterr().out
    assert not set(Graph().parse(report).objects(None, SH.result))
    assert main(["validate", str(shapes), str(output)]) == EXIT_OK
    assert "Conformance check: CONFORMS" in capsys.readouterr().out
