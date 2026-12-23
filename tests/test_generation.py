"""Tests of the generation process: reproducibility, batching and parallelism, and per-batch validation."""
import random
import re
import warnings

import pytest
from rdflib import RDF, BNode, Graph, Literal, SH, URIRef

from support import PREFIXES, REPO_ROOT, load_shapes, parse_turtle

from rdf_graph_gen import rdf_graph_generator
from rdf_graph_gen.multiprocess_generate import PLACEHOLDER, MultiprocessGenerator, UniqueIris
from rdf_graph_gen.rdf_graph_generator import generate_graph
from rdf_graph_gen.shacl_mapping_generator import define_dependencies, generate_dictionary_from_shapes_graph
from rdf_graph_gen.validation import validate_generated

# Nested node shapes, several datatypes, cardinality ranges and a sh:lessThan pair
THREE_COMPLEX = str(REPO_ROOT / "experiment_suite" / "shape-three-complex.ttl")
# Shapes that no data can conform to (two distinct values, but sh:in allows only one), so the generated data has
# validation results, including results of nested entities (ex:A) that propagate to their parents (ex:S)
UNSATISFIABLE = """
    @prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <http://example.org/> .
    ex:S a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:in ("a") ; sh:minCount 2 ] ;
        sh:property [ sh:path ex:address ; sh:node ex:A ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:A a sh:NodeShape ; sh:property [ sh:path ex:code ; sh:in ("x") ; sh:minCount 2 ] .
"""


def test_same_seed_same_graph():
    shapes = load_shapes(path=THREE_COMPLEX)
    first = generate_graph(shapes, 20, seed=5).serialize(format="nt")
    second = generate_graph(shapes, 20, seed=5).serialize(format="nt")
    assert first == second


def test_different_seeds_different_graphs():
    shapes = load_shapes(path=THREE_COMPLEX)
    assert generate_graph(shapes, 20, seed=5).serialize(format="nt") != \
        generate_graph(shapes, 20, seed=6).serialize(format="nt")


def test_output_does_not_depend_on_the_number_of_processes(tmp_path):
    outputs = []
    for processes in (1, 3):
        output = tmp_path / f"out-{processes}.ttl"
        MultiprocessGenerator(THREE_COMPLEX, str(output), 40, 7, processes=processes, seed=11).generate()
        outputs.append(output.read_bytes())
    assert outputs[0] == outputs[1]


def test_entity_identifiers_are_unique_across_batches(tmp_path):
    output = tmp_path / "out.ttl"
    MultiprocessGenerator(THREE_COMPLEX, str(output), 40, 7, processes=1, seed=11).generate()
    graph = Graph().parse(output)
    # 40 top-level entities, each with one address and one date entity: 120 distinct generated entities
    assert len(set(graph.subjects(SH.description, None))) == 120


# Books whose authors have IRIs from a pattern that allows only ten IRIs, so that batches repeat each other's
AUTHORS_FROM_A_PATTERN = """
    @prefix sh: <http://www.w3.org/ns/shacl#> . @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
    @prefix ex: <http://example.org/> .
    ex:BookShape a sh:NodeShape ;
        sh:property [ sh:path ex:author ; sh:node ex:AuthorShape ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:AuthorShape a sh:NodeShape ; sh:nodeKind sh:IRI ; sh:pattern "^https://example[.]org/author/[0-9]$" ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
"""


@pytest.mark.parametrize("output_format", ["turtle", "ntriples"])
def test_iris_from_patterns_are_unique_across_batches(tmp_path, output_format):
    # a batch avoids only its own IRIs: an IRI that an earlier batch has is replaced, or two books would have one
    # author with two names
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(AUTHORS_FROM_A_PATTERN, encoding="utf-8")
    outputs = []
    for processes in (1, 2):
        output = tmp_path / f"out-{processes}"
        MultiprocessGenerator(str(shapes), str(output), 8, 4, processes=processes, seed=1,
                              output_format=output_format).generate()
        outputs.append(output.read_text(encoding="utf-8"))
    assert outputs[0] == outputs[1]
    assert "urn:x-rdfgraphgen" not in outputs[0]
    graph = Graph().parse(data=outputs[0], format=output_format)
    authors = set(graph.objects(None, URIRef("http://example.org/author")))
    assert len(authors) == 8 and all(re.fullmatch(r"https://example\.org/author/[0-9]", str(a)) for a in authors)
    assert validate_generated(load_shapes(path=shapes), graph).conforms


def test_a_repeated_iri_that_cannot_be_replaced_produces_a_warning(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(AUTHORS_FROM_A_PATTERN, encoding="utf-8")
    with pytest.warns(UserWarning, match="which an earlier batch has as well"):
        # twelve authors, but the pattern allows only ten IRIs
        MultiprocessGenerator(str(shapes), str(tmp_path / "out.ttl"), 12, 4, processes=1, seed=1).generate()


def _two_batches_with_one_iri(pattern, second):
    """Resolve a batch with author/1, then one with second (IRIs from pattern); return the text of the second."""
    forms = [((pattern,), None, None)]
    unique = UniqueIris(seed=1, base_iri="http://example.org/ns#")
    iri = "https://example.org/author/1"
    text, _ = unique.resolve(1, f"<{PLACEHOLDER}{iri}> <http://example.org/name> \"A\" .\n", None, (forms, {iri: 0}))
    assert text == f"<{iri}> <http://example.org/name> \"A\" .\n"
    return unique.resolve(2, "".join(f"<{PLACEHOLDER}{iri}> <http://example.org/p> <{PLACEHOLDER}{iri}> .\n"
                                     for iri in second),
                          None, (forms, dict.fromkeys(second, 0)))[0]


def test_a_replaced_iri_is_replaced_in_the_validation_report_too():
    iri, other = "https://example.org/author/1", "https://example.org/author/2"
    forms = [(("^https://example[.]org/author/[0-9]$",), None, None)]
    unique = UniqueIris(seed=1, base_iri="http://example.org/ns#")
    unique.resolve(1, f"<{PLACEHOLDER}{iri}> <http://example.org/name> \"A\" .\n", None, (forms, {iri: 0}))
    focus = "<http://www.w3.org/ns/shacl#focusNode>"
    report = f"_:r {focus} <{iri}> .\n_:s {focus} <{other}> .\n"
    text, (_, report) = unique.resolve(2, f"<{PLACEHOLDER}{iri}> <{PLACEHOLDER}{other}> .\n", ("summary", report),
                                       (forms, {iri: 0, other: 0}))
    new = re.fullmatch(r"<(\S+)> <(\S+)> \.\n", text).group(1)
    assert new not in (iri, other) and re.fullmatch(r"https://example\.org/author/[0-9]", new)
    assert text == f"<{new}> <{other}> .\n"
    assert report == f"_:r {focus} <{new}> .\n_:s {focus} <{other}> .\n"


def test_a_new_iri_depends_only_on_the_seed_and_the_batch():
    # (in a worker process, or after other batches in this process, the random module is in another state)
    pattern, second = "^https://example[.]org/author/[0-9]{3}$", ["https://example.org/author/1"]
    texts = []
    for state in (1, 2):
        random.seed(state)
        before = random.getstate()
        texts.append(_two_batches_with_one_iri(pattern, second))
        assert random.getstate() == before  # (the generation of the batches in this process is not affected)
    assert texts[0] == texts[1] and "author/1>" not in texts[0]


def test_a_new_iri_is_never_one_that_its_batch_has():
    # only author/1 and author/2 fit the pattern, the first batch has author/1 and the second has both
    second = ["https://example.org/author/1", "https://example.org/author/2"]
    with pytest.warns(UserWarning, match="which an earlier batch has as well"):
        text = _two_batches_with_one_iri("^https://example[.]org/author/[12]$", second)
    assert text == "".join(f"<{iri}> <http://example.org/p> <{iri}> .\n" for iri in second)


def test_per_batch_validation_equals_whole_graph_validation(tmp_path):
    shapes, output = tmp_path / "shapes.ttl", tmp_path / "out.ttl"
    shapes.write_text(UNSATISFIABLE, encoding="utf-8")
    per_batch = MultiprocessGenerator(str(shapes), str(output), 40, 7, processes=2, seed=3, validate=True).generate()
    whole = validate_generated(load_shapes(path=shapes), Graph().parse(output))
    assert not whole.conforms and whole.propagated_results
    for name in ("conforms", "focus_nodes", "provenance_focus_nodes", "violating_focus_nodes",
                 "root_cause_focus_nodes", "results_by_constraint", "propagated_results"):
        assert getattr(per_batch, name) == getattr(whole, name), name


def test_per_batch_validation_checks_declared_target_nodes_once(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text("""
        @prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <http://example.org/> .
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ] .
        ex:Constant a sh:NodeShape ; sh:targetNode ex:alice ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """, encoding="utf-8")
    summary = MultiprocessGenerator(str(shapes), str(tmp_path / "out.ttl"), 10, 3, processes=1, seed=1,
                                    validate=True).generate()
    # ex:alice (no ex:name in the generated data) is reported once, not once per batch (4 batches)
    assert summary.results_by_constraint[("sh:minCount", "ex:name")] == 1


def test_complex_property_paths_never_produce_invalid_rdf():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:c ] ; sh:minCount 1 ] ;
            sh:xone ( [ sh:path [ ex:noOperator ex:d ] ; sh:minCount 1 ] [ sh:path ex:e ; sh:minCount 1 ] ) .
    """)
    with pytest.warns(UserWarning, match="is not a SHACL property path"):
        graph = generate_graph(shapes, 20, seed=1)
    # complex paths used to be written as (blank node) predicates, which is not valid RDF
    assert all(isinstance(predicate, URIRef) for predicate in graph.predicates())
    assert len(set(graph.subjects(URIRef("http://example.org/name"), None))) == 20  # other properties: generated


@pytest.mark.parametrize("shacl_path, sparql_path", [
    ("( ex:a ex:b )", "ex:a/ex:b"),
    ("[ sh:inversePath ex:p ]", "^ex:p"),
    ("( ex:a [ sh:inversePath ex:b ] )", "ex:a/^ex:b"),
    ("[ sh:inversePath ( ex:a ex:b ) ]", "^(ex:a/ex:b)"),
])
def test_values_are_reachable_through_the_path(shacl_path, sparql_path):
    # An independent check of the generated structure with SPARQL property paths (pySHACL evaluates the inverse of a
    # sequence path incorrectly, see test_conformance.py)
    shapes = parse_turtle(f"ex:S a sh:NodeShape ; sh:property [ sh:path {shacl_path} ; sh:minCount 2 ; sh:maxCount 2 ] .")
    graph = generate_graph(shapes, 10, seed=1)
    entities = set(graph.subjects(SH.description, None))
    assert len(entities) == 10
    query = f"PREFIX ex: <http://example.org/> SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE {{ ?entity {sparql_path} ?v }}"
    for entity in entities:
        (row,) = graph.query(query, initBindings={"entity": entity})
        assert row.n.toPython() == 2, f"{entity} has {row.n} values through {sparql_path}"


def test_property_shapes_with_the_same_path_written_differently_are_combined():
    # ^(ex:a/ex:b) and ^ex:b/^ex:a are the same path, so both property shapes constrain the same values: exactly one
    # value, an IRI (checked with SPARQL, since pySHACL evaluates the inverse of a sequence path incorrectly)
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ( ex:a ex:b ) ] ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ( [ sh:inversePath ex:b ] [ sh:inversePath ex:a ] ) ; sh:nodeKind sh:IRI ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    entities = set(graph.subjects(SH.description, None))
    assert len(entities) == 10
    query = "PREFIX ex: <http://example.org/> SELECT DISTINCT ?v WHERE { ?entity ^ex:b/^ex:a ?v }"
    for entity in entities:
        values = [row.v for row in graph.query(query, initBindings={"entity": entity})]
        assert len(values) == 1 and isinstance(values[0], URIRef), f"{entity} has the values {values}"


def test_the_intermediate_nodes_of_a_sequence_path_are_values_of_the_property_with_its_start():
    # an alarm on one of the servers that host an application: it is raised on one of the application's two servers,
    # which stay its only servers
    shapes = parse_turtle("""
        ex:AppShape a sh:NodeShape ; sh:targetClass ex:App ;
            sh:property [ sh:path [ sh:inversePath ex:hosts ] ; sh:class ex:Server ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ( [ sh:inversePath ex:hosts ] [ sh:inversePath ex:alarmOn ] ) ;
                          sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    ex = "http://example.org/"
    apps = set(graph.subjects(RDF.type, URIRef(ex + "App")))
    assert len(apps) == 20
    query = f"PREFIX ex: <{ex}> SELECT ?server ?alarm WHERE {{ ?server ex:hosts ?app . ?alarm ex:alarmOn ?server }}"
    for app in apps:
        servers = set(graph.subjects(URIRef(ex + "hosts"), app))
        assert len(servers) == 2 and all((server, RDF.type, URIRef(ex + "Server")) in graph for server in servers)
        rows = list(graph.query(query, initBindings={"app": app}))
        assert len(rows) == 1 and rows[0].server in servers, f"{app} has the alarms {rows}"


def test_a_rejected_value_leaves_no_link_between_existing_nodes():
    # The value ex:x of ex:a is rejected (sh:not) and generated again. The intermediate node of ex:a/ex:b is a value
    # of ex:a and the value is ex:z: both existed before, so the link between them is removed with the value.
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:in ( ex:x ex:y ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ( ex:a ex:b ) ; sh:in ( ex:z ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:not [ sh:property [ sh:path ex:a ; sh:hasValue ex:x ] ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    ex = "http://example.org/"
    assert set(graph.objects(None, URIRef(ex + "a"))) == {URIRef(ex + "y")}
    assert (URIRef(ex + "x"), URIRef(ex + "b"), URIRef(ex + "z")) not in graph


def test_a_literal_is_never_the_intermediate_node_of_a_sequence_path():
    # the values of ex:a are literals, which cannot be the subject of the ex:b triple of ex:a/ex:b
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:minCount 1 ] ;
            sh:property [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    assert not any(isinstance(subject, Literal) for subject in graph.subjects())
    query = "PREFIX ex: <http://example.org/> ASK { ?entity ex:a/ex:b ?value }"
    for entity in set(graph.subjects(SH.description, None)):
        assert graph.query(query, initBindings={"entity": entity}).askAnswer, f"{entity} has no value of ex:a/ex:b"


def _objects(graph, subject, predicate):
    return list(graph.objects(subject, URIRef("http://example.org/" + predicate)))


def test_the_values_of_a_path_with_alternatives_are_spread_over_them():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a [ sh:inversePath ex:b ] ) ] ; sh:class ex:D ;
                          sh:minCount 4 ; sh:maxCount 4 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    a, b = URIRef("http://example.org/a"), URIRef("http://example.org/b")
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        values = set(graph.objects(entity, a)) | set(graph.subjects(b, entity))
        assert len(values) == 4 and all((value, RDF.type, URIRef("http://example.org/D")) in graph for value in values)
    assert len(set(graph.subject_objects(a))) > 20 and len(set(graph.subject_objects(b))) > 20


def test_a_literal_value_of_a_path_with_alternatives_is_reached_through_a_forward_alternative():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( [ sh:inversePath ex:a ] ex:b ) ] ; sh:datatype xsd:string ;
                          sh:minCount 3 ; sh:maxCount 3 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    assert not set(graph.subject_objects(URIRef("http://example.org/a")))
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        assert len(_objects(graph, entity, "b")) == 3


def test_the_values_of_an_alternative_that_another_property_has_are_values_of_both():
    # ex:a has one value of its own, an integer of at most three digits (sh:maxLength of the path with alternatives),
    # and the other values of the path with alternatives through ex:a are integers too; ex:c has room for one value
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:integer ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxLength 3 ;
                          sh:minCount 4 ; sh:maxCount 4 ] ;
            sh:property [ sh:path ex:c ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:c ex:d ) ] ; sh:minCount 3 ; sh:maxCount 3 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    integer = URIRef("http://www.w3.org/2001/XMLSchema#integer")
    a_values = [value for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
                for value in _objects(graph, entity, "a")]
    assert len(a_values) > 20 and all(value.datatype == integer and len(value) <= 3 for value in a_values)
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        assert len(_objects(graph, entity, "a") + _objects(graph, entity, "b")) == 4
        assert len(_objects(graph, entity, "c")) == 1 and len(_objects(graph, entity, "d")) == 2


def test_the_minimum_of_a_path_with_alternatives_is_not_a_minimum_of_another_property_with_one_of_them():
    # sh:minCount is about all the values of the path with alternatives, so ex:b gets some of them too
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:a ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 3 ; sh:maxCount 3 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        assert len(_objects(graph, entity, "a") + _objects(graph, entity, "b")) == 3
    assert set(graph.subject_objects(URIRef("http://example.org/b")))


def _one_or_more_values(graph, entity):
    """The values of ex:p+ for an entity."""
    return set(graph.transitive_objects(entity, URIRef("http://example.org/p"))) - {entity}


def test_the_entities_that_are_values_of_a_one_or_more_path_get_values_of_it_that_satisfy_its_constraints():
    # ex:T allows values of ex:p, which are values of ex:p+ too, so they are entities of ex:T as well
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:node ex:T ; sh:minCount 1 ] .
        ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:minCount 0 ; sh:maxCount 2 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    values = [value for entity in entities for value in _one_or_more_values(graph, entity)]
    assert len(values) > len(entities)
    assert all(_objects(graph, value, "name") for value in values)


def test_the_values_of_a_one_or_more_path_get_no_values_of_it_that_their_shapes_do_not_ask_for():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:node ex:T ; sh:minCount 2 ; sh:maxCount 5 ] .
        ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        values = _one_or_more_values(graph, entity)
        assert 2 <= len(values) <= 5 and all(not _objects(graph, value, "p") for value in values)


def test_the_nodes_that_a_one_or_more_path_reaches_from_a_value_count_for_its_number_of_values():
    # an entity needs two values of ex:p+: one value with a value of its own is enough
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:class ex:D ; sh:minCount 2 ] .
        ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:p ; sh:minCount 0 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    assert all(len(_one_or_more_values(graph, entity)) >= 2 for entity in entities)
    assert any(len(_objects(graph, entity, "p")) == 1 for entity in entities)


@pytest.mark.parametrize("operator", ["sh:zeroOrOnePath", "sh:zeroOrMorePath"])
@pytest.mark.parametrize("counts, others", [
    ("", 1),  # the node itself is a value, and like other properties, the property gets one
    ("sh:minCount 1", 1),
    ("sh:minCount 3", 2),
    ("sh:minCount 2 ; sh:maxCount 2", 1),
    ("sh:maxCount 1", 0),
    ("sh:minCount 0", 0),
])
def test_the_node_counts_as_a_value_of_a_zero_or_one_or_zero_or_more_path(operator, counts, others):
    shapes = parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path [ {operator} ex:p ] ; sh:class ex:D ; {counts} ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    assert len(entities) == 20
    for entity in entities:
        values = _objects(graph, entity, "p")
        assert len(values) == others and not any(_objects(graph, value, "p") for value in values)
        assert all((value, RDF.type, URIRef("http://example.org/D")) in graph for value in values + [entity])


@pytest.mark.parametrize("counts, fewest", [
    ("sh:minCount 0 ; sh:maxCount 3", 0),
    ("sh:hasValue ex:v ; sh:maxCount 3", 1),  # it has a value besides the node
])
def test_a_zero_or_one_path_gets_no_other_value_where_none_is_needed(counts, fewest):
    shapes = parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; {counts} ] .
    """)
    graph = generate_graph(shapes, 50, seed=1)
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    assert {len(_objects(graph, entity, "p")) for entity in entities} == set(range(fewest, 3))


def test_a_zero_or_one_path_gets_no_other_value_where_the_entity_is_a_value_of_one():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:D ; sh:minCount 1 ] .
        ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path [ sh:zeroOrOnePath [ sh:inversePath ex:p ] ] ; sh:nodeKind sh:IRI ; sh:maxCount 4 ] .
    """)
    graph = generate_graph(shapes, 50, seed=1)
    values = {value for entity in graph.subjects(RDF.type, URIRef("http://example.org/C"))
              for value in _objects(graph, entity, "p")}
    assert {len(set(graph.subjects(URIRef("http://example.org/p"), value))) for value in values} == {1, 2, 3}


def test_the_maximum_of_a_zero_or_one_path_does_not_limit_another_one():
    # only the node itself is a value of both
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:q ] ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        assert len(_objects(graph, entity, "p")) == 1 and not _objects(graph, entity, "q")


@pytest.mark.parametrize("properties", [
    "sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:C ]",
    # the class of the values comes from another property
    "sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:nodeKind sh:IRI ] ; "
    "sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 0 ; sh:maxCount 1 ]",
])
def test_at_the_recursion_limit_a_zero_or_one_path_gets_no_other_value(properties):
    # the node itself is enough, so the last entity has none, and no earlier entity is its value
    graph = generate_graph(parse_turtle(f"ex:S a sh:NodeShape ; sh:targetClass ex:C ; {properties} ."), 10, seed=1)
    p = URIRef("http://example.org/p")
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    assert len(entities) > 10
    assert len(entities - set(graph.subjects(p))) == 10 == len(entities - set(graph.objects(None, p)))


def test_a_given_value_of_a_path_with_alternatives_is_used_as_it_is():
    # it gets no class, whether the path or a property with one of the alternatives requires one
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:hasValue ex:v ; sh:class ex:D ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        assert URIRef("http://example.org/v") in _objects(graph, entity, "a") + _objects(graph, entity, "b")
    assert not set(graph.objects(URIRef("http://example.org/v")))


def test_other_values_of_a_zero_or_one_path_count_too():
    # the values of ex:p are values of ex:p? too: the property needs no other value, and leaves ex:p room for two
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 9 ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:nodeKind sh:IRI ; sh:maxCount 3 ] .
    """)
    graph = generate_graph(shapes, 50, seed=1)
    counts = {len(_objects(graph, entity, "p")) for entity in graph.subjects(RDF.type, URIRef("http://example.org/C"))}
    assert counts == {1, 2}


@pytest.mark.parametrize("maximum", ["", "sh:maxCount 3"])
def test_the_values_that_a_value_needs_count_for_a_path_that_reaches_them(maximum):
    # every D needs a value of ex:b, which is a value of ex:a/ex:b? too, so an entity needs, and has room for, one D
    shapes = parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] ) ; sh:class ex:D ; sh:minCount 2 ; {maximum} ] .
        ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    for entity in set(graph.subjects(RDF.type, URIRef("http://example.org/C"))):
        (value,) = _objects(graph, entity, "a")
        assert len(_objects(graph, value, "b")) == 1


def test_properties_share_the_maximum_of_a_path_with_alternatives():
    # ex:b needs one value of its own; ex:a has all of the remaining room at times, and so has ex:b
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 0 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 3 ] .
    """)
    graph = generate_graph(shapes, 100, seed=1)
    counts = {(len(_objects(graph, entity, "a")), len(_objects(graph, entity, "b")))
              for entity in graph.subjects(RDF.type, URIRef("http://example.org/C"))}
    assert counts == {(0, 1), (0, 2), (0, 3), (1, 1), (1, 2), (2, 1)}


def test_the_values_of_an_alternative_need_no_room_for_the_rest_of_another_one():
    # the values of ex:b that a D needs are not values of the path for a D reached through ex:a (ex:a/ex:b is not one
    # of its alternatives), so there is room for it
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ( ex:c ex:b ) ) ] ; sh:class ex:D ; sh:maxCount 1 ] .
        ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 30, seed=1)
    assert set(graph.subject_objects(URIRef("http://example.org/a")))
    assert set(graph.subject_objects(URIRef("http://example.org/c")))


@pytest.mark.filterwarnings("ignore:Recursive")
def test_generation_ends_for_values_that_need_values_of_the_path_without_end():
    # every C needs another one, and sh:maxCount allows three: only cycles satisfy this (see the README)
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:maxCount 3 ] .
    """)
    assert set(generate_graph(shapes, 5, seed=1).subject_objects(URIRef("http://example.org/p")))


def test_a_value_of_a_path_with_alternatives_is_generated_for_the_predicate_of_its_alternative():
    # e.g. an e-mail address for ex:email
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:email ex:note ) ] ; sh:minCount 4 ; sh:maxCount 4 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    emails = set(graph.objects(None, URIRef("http://example.org/email")))
    assert emails and all("@" in email for email in emails)


@pytest.mark.filterwarnings("ignore:At the recursion limit")  # see the next test
def test_at_the_recursion_limit_the_entity_that_a_value_belongs_to_counts_once():
    # Each R has exactly two links, and each link two ends (R entities), so the shapes use each other until the
    # recursion limit. The R that a link is generated for is already one of its ends, and the link one of the R's
    # links, so it is not used again as an earlier entity: that would add no value, and leave an R with one link.
    shapes = parse_turtle("""
        ex:R a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:node ex:L ; sh:minCount 2 ; sh:maxCount 2 ] .
        ex:L a sh:NodeShape ; sh:property [ sh:path ex:end ; sh:node ex:R ; sh:minCount 2 ; sh:maxCount 2 ] .
    """)
    end = URIRef("http://example.org/end")
    graph = generate_graph(shapes, 5, seed=1)
    resources = set(graph.subjects(SH.description, URIRef("http://example.org/R")))
    assert len(resources) > 5  # nested entities up to the recursion limit
    assert {len(set(graph.subjects(end, r))) for r in resources} == {2}
    links = set(graph.subjects(SH.description, URIRef("http://example.org/L")))
    assert all(len(set(graph.objects(link, end))) >= 2 for link in links)


def test_at_the_recursion_limit_an_entity_without_room_is_used_only_after_a_warning():
    # Each R has exactly two links and each link exactly two ends, and the earlier entities on the path already have
    # all of them, so none has room for another value. New entities are generated instead, until a shape occurs
    # REUSE_LIMIT times on the path; then an earlier entity is used anyway, with a warning, so that generation ends.
    shapes = parse_turtle("""
        ex:R a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:node ex:L ; sh:minCount 2 ; sh:maxCount 2 ] .
        ex:L a sh:NodeShape ; sh:property [ sh:path ex:end ; sh:node ex:R ; sh:minCount 2 ; sh:maxCount 2 ] .
    """)
    with pytest.warns(UserWarning, match=r"no earlier entity of <http://example.org/L> has room for another value of "
                                         r"<http://example.org/end> \(sh:maxCount\)"):
        graph = generate_graph(shapes, 2, seed=1)
    end = URIRef("http://example.org/end")
    links = set(graph.subjects(SH.description, URIRef("http://example.org/L")))
    assert any(len(set(graph.objects(link, end))) > 2 for link in links)  # the ones that got a value anyway


@pytest.mark.parametrize("constraint, broken", [("sh:maxCount 0", "sh:maxCount"),
                                                ("sh:nodeKind sh:BlankNode", "sh:nodeKind")])
def test_a_value_that_cannot_have_its_entity_as_a_value_produces_a_warning(constraint, broken):
    # the link from an S entity (an IRI) to its value makes the S entity a value of the value's ^ex:p
    shapes = parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:T a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:p ] ; {constraint} ] .
    """)
    with pytest.warns(UserWarning, match=f"which breaks its {broken}: the generated data cannot conform"):
        generate_graph(shapes, 3, seed=1)


@pytest.mark.parametrize("min_count", [0, 1])
def test_recursion_is_limited_and_reuses_earlier_entities(min_count):
    shapes = parse_turtle(f"""
        ex:Root a sh:NodeShape ; sh:property [ sh:path ex:person ; sh:node ex:P ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:P a sh:NodeShape ;
            sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount {min_count} ; sh:maxCount 2 ] .
    """)
    knows = URIRef("http://example.org/knows")
    for seed in range(1, 6):
        graph = generate_graph(shapes, 20, seed=seed)
        people = set(graph.subjects(SH.description, URIRef("http://example.org/P")))
        # per root entity: its Person, at most 2 new acquaintances, and at most 2 new acquaintances of each of
        # them; at that point, the shape occurs RECURSION_LIMIT (3) times on the path, so no new Persons follow
        assert 20 <= len(people) <= 20 * (1 + 2 + 4)
        if min_count == 1:
            # the Persons at the limit know an earlier Person on their path (here: the one that knows them)
            assert any((b, knows, a) in graph for a, b in graph.subject_objects(knows))


@pytest.mark.parametrize("operator", ["or", "xone"])
def test_each_value_is_an_instance_of_one_of_the_classes_in_a_list(operator):
    shapes = parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 1 ;
            sh:{operator} ( [ sh:class ex:D ] [ sh:{operator} ( [ sh:class ex:E ] [ sh:class ex:F ] ) ] ) ] .
        ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
        ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] .
        ex:FS a sh:NodeShape ; sh:targetClass ex:F ; sh:property [ sh:path ex:f ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 40, seed=1)
    values = [{str(term)[-1] for term in (*graph.objects(value, RDF.type), *graph.predicates(value))
               if term != RDF.type} for value in graph.objects(None, URIRef("http://example.org/p"))]
    # each with the property of the shape that targets its class, and only that one
    assert len(values) == 40
    assert {frozenset(value) for value in values} == {frozenset("Dd"), frozenset("Ee"), frozenset("Ff")}


@pytest.mark.filterwarnings("ignore:Warning, A Recursive Shape")
@pytest.mark.parametrize("values", ["sh:class ex:C", "sh:node ex:S", "sh:or ( [ sh:class ex:C ] )",
                                    "sh:and ( [ sh:node ex:S ] )", "sh:xone ( [ sh:or ( [ sh:class ex:C ] ) ] )"])
@pytest.mark.parametrize("others", [
    "sh:or ( [ sh:path ex:a ; sh:minCount 1 ] )",
    "sh:property [ sh:path ex:a ; sh:maxCount 3 ] ; sh:not [ sh:path ex:a ; sh:minCount 2 ]"])
def test_the_recursion_limit_counts_each_entity_once(values, others):
    shapes = parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; {others} ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 1 ; {values} ] .
    """)
    for seed in range(5):
        graph = generate_graph(shapes, 1, seed=seed)
        entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
        assert len(entities) == rdf_graph_generator.RECURSION_LIMIT
        assert set(graph.objects(None, URIRef("http://example.org/p"))) <= entities


@pytest.mark.filterwarnings("ignore:The property path")
@pytest.mark.parametrize("operator", ["or", "xone"])
def test_choices_whose_path_is_not_a_property_path_are_not_used(operator):
    unsupported = "[ sh:path [ ex:notAPath ex:a ] ; sh:minCount 1 ]"
    for choices, used in ((unsupported, set()), (unsupported + " [ sh:path ex:a ; sh:minCount 1 ]", {"a"})):
        shapes = parse_turtle(f"""
            ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ; sh:{operator} ( {choices} ) .
        """)
        graph = generate_graph(shapes, 5, seed=1)
        for entity in set(graph.subjects(URIRef("http://example.org/p"))):
            assert {str(p)[-1] for p in graph.predicates(entity) if p != SH.description} == {"p"} | used


@pytest.mark.filterwarnings("error")
def test_values_of_sh_in_are_used_as_they_are():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:class ex:D ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ;
                                            sh:nodeKind sh:IRI ; sh:pattern "^http://example[.]org/[ab]$" ] .
        ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
    """)
    values = set(generate_graph(shapes, 20, seed=1).objects(None, URIRef("http://example.org/p")))
    assert values == {URIRef("http://example.org/a"), URIRef("http://example.org/b")}


def test_an_entity_whose_node_kind_is_chosen_from_a_list_is_named_unless_it_is_blank():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ;
            sh:or ( [ sh:nodeKind sh:BlankNode ] [ sh:nodeKind sh:IRI ] [ sh:pattern "^urn:s:[0-9]{8}$" ] ) .
    """)
    entities = set(generate_graph(shapes, 40, seed=1).subjects(URIRef("http://example.org/p")))
    assert len(entities) == 40
    blank = {entity for entity in entities if isinstance(entity, BNode)}
    from_pattern = {entity for entity in entities - blank if entity.startswith("urn:s:")}
    assert blank and from_pattern
    named = entities - blank - from_pattern
    assert named and named <= {URIRef(f"http://example.org/ns#S_{index}") for index in range(1, 41)}


KINDS = """
    ex:S a sh:NodeShape ; sh:targetClass ex:C ;
        sh:property [ sh:path ex:kind ; sh:in ( {kinds} ) ; sh:minCount 1 ; sh:maxCount 1 ] {values} .
"""


def kinds_shape(path, kinds, reverse=""):
    """A shape whose entities need a value of path of each kind, which are entities of the shape themselves."""
    values = "".join(f"""
        ; sh:property [ sh:path {path} ; sh:qualifiedMinCount 1 ;
            sh:qualifiedValueShape [ sh:class ex:C ; sh:property [ sh:path ex:kind ; sh:hasValue ex:{kind} ] ] ]"""
                     for kind in kinds)
    return parse_turtle(KINDS.format(kinds=" ".join(f"ex:{kind}" for kind in kinds), values=values + reverse))


def test_recursion_through_many_qualified_shapes_uses_the_entities_that_count_for_them():
    # Each entity needs values of five kinds. Once an entity of a kind exists in the subgraph of a top-level entity,
    # it is used at the recursion limit; generating new ones each time would give thousands of entities.
    graph = generate_graph(kinds_shape("ex:p", "abcde"), 1, seed=1)
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    assert 10 < len(entities) < 100
    kind = URIRef("http://example.org/kind")
    for entity in entities:
        values = set(graph.objects(entity, URIRef("http://example.org/p")))
        assert {str(graph.value(value, kind))[-1] for value in values} == set("abcde")
        assert entity not in values


def test_recursion_through_many_properties_uses_the_entities_that_satisfy_their_constraints():
    # as above, for values that all must be instances of a second class, a different one for each property
    classes = "DEFGH"
    values = " ".join(f"sh:property [ sh:path ex:p{c} ; sh:class ex:C , ex:{c} ; sh:minCount 1 ; sh:maxCount 1 ] ;"
                      for c in classes)
    graph = generate_graph(parse_turtle(f"ex:S a sh:NodeShape ; sh:targetClass ex:C ; {values} sh:nodeKind sh:IRI ."),
                           1, seed=1)
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    assert 10 < len(entities) < 100
    for entity in entities:
        for c in classes:
            value, = graph.objects(entity, URIRef(f"http://example.org/p{c}"))
            assert value != entity and (value, RDF.type, URIRef(f"http://example.org/{c}")) in graph


@pytest.mark.filterwarnings("ignore:Warning, A Recursive Shape")
@pytest.mark.parametrize("constraints", [
    "sh:class ex:C", "sh:node ex:S", "sh:class ex:C ; sh:nodeKind sh:BlankNodeOrIRI",
    "sh:class ex:C ; sh:disjoint ex:other", "sh:class ex:C ; sh:not [ sh:class ex:E ]",
    "sh:class ex:C ; sh:property [ sh:path ex:kind ; sh:minCount 1 ]",
    "sh:or ( [ sh:class ex:C ] [ sh:class ex:C , ex:E ] )", "sh:and ( [ sh:class ex:C ] [ sh:node ex:S ] )",
    "sh:xone ( [ sh:class ex:C ] [ sh:class ex:C , ex:E ] )",
])
def test_at_the_recursion_limit_an_earlier_entity_that_satisfies_the_constraints_is_used(constraints):
    shapes = parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:kind ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:p ; {constraints} ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    for seed in range(3):
        graph = generate_graph(shapes, 1, seed=seed)
        # three levels of entities with two values each, and no more
        assert len(set(graph.subjects(URIRef("http://example.org/q")))) == 1 + 2 + 4


@pytest.mark.filterwarnings("ignore:Warning, A Recursive Shape")
def test_at_the_recursion_limit_a_property_that_waits_for_another_one_gets_no_more_values_than_it_needs():
    # ex:p is generated after ex:knows, since its values must not be those of ex:knows
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C , ex:E ; sh:minCount 1 ; sh:maxCount 3 ; sh:disjoint ex:knows ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    p, limit = URIRef("http://example.org/p"), rdf_graph_generator.RECURSION_LIMIT
    for seed in range(10):
        graph = generate_graph(shapes, 1, seed=seed)
        level = set(graph.subjects(SH.description, URIRef("http://example.org/S")))
        for _ in range(limit - 1):
            level = {value for entity in level for value in graph.objects(entity, URIRef("http://example.org/knows"))}
        # no earlier entity on this path is an ex:E, so the last one gets a new value of ex:p, and only the one it needs
        assert level and all(len(set(graph.objects(entity, p))) == 1 for entity in level)


@pytest.mark.filterwarnings("error:At the recursion limit", "ignore:Warning, A Recursive Shape")
def test_with_closure_an_entity_of_the_subgraph_is_linked_again_at_the_last_limit_without_a_warning():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C , ex:E ; sh:minCount 3 ;
                          sh:qualifiedValueShape [ sh:class ex:D ] ; sh:qualifiedMinCount 1 ] .
    """)
    for seed in range(4):
        assert len(generate_graph(shapes, 1, seed=seed, close=True)) > 100


@pytest.mark.filterwarnings("ignore:The property path")
@pytest.mark.parametrize("constraints, expected", [
    ("sh:class ex:C", True), ("sh:class ex:C , ex:D", False), ("sh:node ex:S", True), ("sh:node ex:Kind", True),
    ("sh:node ex:OtherKind", False), ("sh:node ex:Itself", None), ("sh:nodeKind sh:IRI", True),
    ("sh:nodeKind sh:BlankNode", False), ("sh:in ( ex:entity ex:a )", True), ('sh:pattern "^urn:"', False),
    # properties: with all values, with a part of their values, without values yet, and not of the entity
    ('sh:property [ sh:path ex:kind ; sh:hasValue "a" ]', True),
    ("sh:property [ sh:path ex:kind ; sh:minCount 2 ]", False),
    ("sh:property [ sh:path ex:q ; sh:maxCount 1 ]", None), ("sh:property [ sh:path ex:later ; sh:maxCount 1 ]", None),
    ("sh:property [ sh:path ex:none ; sh:minCount 1 ]", False),
    ("sh:property [ sh:path ex:none ; sh:maxCount 1 ]", None),
    ("sh:not [ sh:class ex:D ]", True), ("sh:not [ sh:class ex:C ]", False),
    ("sh:not [ sh:path ex:q ; sh:maxCount 1 ]", None),
    ("sh:and ( [ sh:class ex:C ] [ sh:class ex:D ] )", False),
    ("sh:and ( [ sh:class ex:C ] [ sh:nodeKind sh:IRI ] )", True),
    ("sh:or ( [ sh:class ex:C ] [ sh:class ex:D ] )", True), ("sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] )", False),
    ("sh:or ( [ sh:class ex:D ] [ sh:path ex:q ; sh:maxCount 1 ] )", None),
    ("sh:xone ( [ sh:class ex:C ] [ sh:class ex:D ] )", True),
    ("sh:xone ( [ sh:class ex:C ] [ sh:nodeKind sh:IRI ] )", False),
    # not checked
    ("sh:class ex:C ; sh:closed true", None),
    ("sh:class ex:C ; sh:property [ sh:path [ ex:notAPath ex:a ] ; sh:minCount 1 ]", None),
])
def test_what_is_known_about_an_entity_before_it_is_finished(constraints, expected, monkeypatch):
    dictionary = generate_dictionary_from_shapes_graph(parse_turtle(f"""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:kind ] ; sh:property [ sh:path ex:q ] ;
            sh:property [ sh:path ex:later ] .
        ex:Kind a sh:NodeShape ; sh:property [ sh:path ex:kind ; sh:minCount 1 ] .
        ex:OtherKind a sh:NodeShape ; sh:property [ sh:path ex:kind ; sh:in ( "b" ) ] .
        ex:Itself a sh:NodeShape ; sh:or ( [ sh:node ex:Itself ] [ sh:class ex:D ] ) .
        ex:Value a sh:NodeShape ; {constraints} .
    """))
    ex = "http://example.org/"
    entity, kind, q = URIRef(ex + "entity"), URIRef(ex + "kind"), URIRef(ex + "q")
    graph = Graph().add((entity, kind, Literal("a"))).add((entity, q, Literal(1)))
    record = {"properties": dictionary[URIRef(ex + "S")]["properties"], "classes": [URIRef(ex + "C")],
              "names": [URIRef(ex + "S")], "values": {kind: 1, q: 2}, "planned": {kind, q}}
    monkeypatch.setitem(rdf_graph_generator._UNFINISHED, entity, record)
    assert rdf_graph_generator._will_conform(graph, entity, dictionary[URIRef(ex + "Value")], dictionary) is expected


@pytest.mark.filterwarnings("ignore:At the recursion limit")  # there can be other ones than the expected one
@pytest.mark.parametrize("path, reverse, message", [
    # entities of the subgraph that are finished are used only for paths of one step
    ("( ex:p ex:q )", "", "an earlier entity of <http://example.org/S> is used as another value of .* that counts"),
    # each entity has two values, so on average, it is the value of two entities
    ("ex:p", "; sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:maxCount 1 ]",
     "no earlier entity of <http://example.org/S> has room for another value"),
])
def test_recursion_through_qualified_shapes_ends_with_a_warning_if_no_entity_can_be_used(path, reverse, message):
    with pytest.warns(UserWarning, match=message):
        graph = generate_graph(kinds_shape(path, "abc", reverse), 1, seed=1)
    assert len(set(graph.subjects(RDF.type, URIRef("http://example.org/C")))) < 1000


def test_an_entity_that_counts_for_a_qualified_shape_is_used_only_if_it_has_room():
    # at the recursion limit, any entity of the kind in the subgraph can be used, but only for up to eight others
    shapes = kinds_shape("ex:p", "ab", "; sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:maxCount 8 ]")
    p = URIRef("http://example.org/p")
    for seed in range(1, 7):
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # no entity gets more than its maximum anyway, with a warning
            graph = generate_graph(shapes, 2, seed=seed)
        assert all(len(set(graph.subjects(p, value))) <= 8 for value in graph.objects(None, p))


@pytest.mark.parametrize("shapes", [
    # the node itself is the value that counts for both shapes
    """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
        sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:qualifiedValueShape [ sh:class ex:C ] ;
                      sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ;
        sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ;
                      sh:qualifiedValueShape [ sh:class ex:C ; sh:nodeKind sh:BlankNodeOrIRI ] ] .""",
    # the entity that a value belongs to is the one that counts, whatever the other constraints of the property are
    """ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:D ; sh:minCount 1 ] .
       ex:T a sh:NodeShape ; sh:targetClass ex:D ;
        sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:qualifiedValueShape [ sh:class ex:C ] ;
                      sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ;
                      sh:or ( [ sh:nodeKind sh:IRI ] [ sh:nodeKind sh:BlankNode ] ) ] .""",
    # the entities of the shape do not have ex:age, so they do not count for the shape that requires it
    """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
        sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 2 ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ;
                      sh:qualifiedValueShape [ sh:property [ sh:path ex:age ; sh:minCount 1 ] ] ] .""",
    """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
        sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 2 ; sh:qualifiedValueShape ex:Old ;
                      sh:qualifiedMaxCount 0 ] .
       ex:Old a sh:NodeShape ; sh:property [ sh:path ex:age ; sh:hasValue 99 ] .""",
    # an entity that counts for one of two disjoint shapes does not count for the other one
    """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
        sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:class ex:C ] ; sh:qualifiedMinCount 2 ;
                      sh:qualifiedMaxCount 2 ; sh:qualifiedValueShapesDisjoint true ] ;
        sh:property [ sh:path ex:p ; sh:qualifiedValueShape ex:A ; sh:qualifiedMinCount 1 ;
                      sh:qualifiedMaxCount 1 ; sh:qualifiedValueShapesDisjoint true ] .
       ex:A a sh:NodeShape ; sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] .""",
])
def test_what_is_known_about_entities_that_are_not_finished_yet_avoids_warnings(shapes):
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # e.g. that no value that counts was found, or that a maximum can be exceeded
        assert len(generate_graph(parse_turtle(shapes), 5, seed=1)) > 5


def test_above_the_recursion_limit_the_values_that_count_are_new_entities():
    # both properties ask for the same kind of values, but the value of one is not used for the other
    shapes = parse_turtle(KINDS.format(kinds="ex:a", values="".join(f"""
        ; sh:property [ sh:path ex:{name} ; sh:qualifiedMinCount 1 ; sh:qualifiedValueShape [ sh:class ex:C ] ]"""
                                                                    for name in "pq")))
    graph = generate_graph(shapes, 5, seed=1)
    for entity in graph.subjects(SH.description, URIRef("http://example.org/S")):
        values = [set(graph.objects(entity, URIRef(f"http://example.org/{name}"))) for name in "pq"]
        assert values[0] and values[1] and not values[0] & values[1]


@pytest.mark.filterwarnings("ignore:At the recursion limit")
@pytest.mark.parametrize("properties, message", [
    # every value that counts for the first shape counts for the second one
    ("""sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:class ex:C ] ; sh:qualifiedMinCount 1 ] ;
        sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:class ex:C ; sh:nodeKind sh:BlankNodeOrIRI ] ;
                      sh:qualifiedMaxCount 0 ]""", "No value of http://example.org/p that counts"),
    ("""sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 1 ;
                      sh:qualifiedValueShape [ sh:nodeKind sh:BlankNodeOrIRI ] ; sh:qualifiedMaxCount 0 ]""",
     "an earlier entity of <http://example.org/S> is used as another value of http://example.org/p, although"),
])
def test_qualified_shapes_that_no_value_can_satisfy_do_not_multiply_the_attempts(properties, message, monkeypatch):
    # the shape uses itself, so that each attempt for a value includes the attempts for its own values
    removed = []
    remove = rdf_graph_generator._remove_nodes_since
    monkeypatch.setattr(rdf_graph_generator, "_remove_nodes_since", lambda *args: (removed.append(1), remove(*args)))
    with pytest.warns(UserWarning, match=message):
        generate_graph(parse_turtle(f"ex:S a sh:NodeShape ; sh:targetClass ex:C ; {properties} ."), 1, seed=1)
    assert len(removed) < 300


@pytest.mark.filterwarnings("ignore:At the recursion limit", "ignore:No value of")
def test_attempts_that_failed_for_one_value_do_not_end_those_for_another_value():
    # no value of ex:q can satisfy its shapes, but those of ex:p can, after some attempts: half of them are IRIs
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:q ; sh:qualifiedValueShape [ sh:class ex:D ] ; sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:qualifiedValueShape [ sh:class ex:D ; sh:nodeKind sh:BlankNodeOrIRI ] ;
                          sh:qualifiedMaxCount 0 ] ;
            sh:property [ sh:path ex:p ; sh:or ( [ sh:nodeKind sh:IRI ] [ sh:nodeKind sh:BlankNode ] ) ;
                          sh:qualifiedValueShape [ sh:class ex:C ] ; sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:nodeKind sh:IRI ] ; sh:qualifiedMaxCount 0 ] .
    """)
    graph = generate_graph(shapes, 20, seed=1)
    entities = set(graph.subjects(RDF.type, URIRef("http://example.org/C")))
    assert len(entities) > 20
    for entity in entities:
        values = set(graph.objects(entity, URIRef("http://example.org/p")))
        assert values & entities and all(isinstance(value, BNode) for value in values)


def test_inverse_paths_never_make_a_literal_the_subject_of_a_triple():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:datatype xsd:string ; sh:minCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:q ] ; sh:hasValue "a literal" ] .
    """)
    with pytest.warns(UserWarning, match="cannot be literals"):
        graph = generate_graph(shapes, 10, seed=1)
    assert not any(isinstance(subject, Literal) for subject in graph.subjects())
    assert len(set(graph.subjects(URIRef("http://example.org/name"), None))) == 10  # other properties: generated


def test_entities_of_closed_shapes_are_not_linked_to_their_shape_but_validated(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text("""
        @prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <http://example.org/> .
        @prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:address ; sh:node ex:A ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:A a sh:NodeShape ; sh:closed true ; sh:property [ sh:path ex:street ; sh:minCount 1 ] .
    """, encoding="utf-8")
    output = tmp_path / "out.ttl"
    summary = MultiprocessGenerator(str(shapes), str(output), 10, 4, processes=1, seed=1, validate=True).generate()
    # every entity is validated against its shape, also the ones of the closed shape (the addresses)
    assert summary.conforms and summary.provenance_focus_nodes == 20
    data = Graph().parse(output)
    assert set(data.objects(None, SH.description)) == {URIRef("http://example.org/S")}
    # the written data conforms (the addresses are validated through the sh:node constraint of ex:S)
    assert validate_generated(load_shapes(path=shapes), data).conforms


def test_entities_of_blank_node_shapes_are_not_linked_to_them_but_validated(tmp_path):
    # a link to a blank node cannot denote the shape, and its label would change whenever the shapes are parsed
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + """
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:publisher ; sh:minCount 1 ; sh:maxCount 1 ; sh:node [ a sh:NodeShape ;
                sh:property [ sh:path ex:city ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] ] ] ;
            sh:property [ sh:path ex:author ; sh:minCount 1 ; sh:maxCount 1 ; sh:node ex:PersonShape ; sh:node [
                a sh:NodeShape ; sh:property [ sh:path ex:born ; sh:datatype xsd:date ; sh:minCount 1 ; sh:maxCount 1 ] ] ] .
        ex:PersonShape a sh:NodeShape ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    """, encoding="utf-8")
    outputs = []
    for run in (1, 2):
        output = tmp_path / f"out-{run}.ttl"
        summary = MultiprocessGenerator(str(shapes), str(output), 5, 2, processes=1, seed=1, validate=True).generate()
        # the books, publishers and authors are validated against the shapes they were generated from
        assert summary.conforms and summary.provenance_focus_nodes == 15
        outputs.append(output.read_bytes())
    assert outputs[0] == outputs[1]
    data = Graph().parse(output)
    person_shape = URIRef("http://example.org/PersonShape")
    assert set(data.objects(None, SH.description)) == {URIRef("http://example.org/BookShape"), person_shape}
    assert len(set(data.subjects(SH.description, person_shape))) == 5  # the authors, also of the blank-node shape


def test_failed_attempts_for_xone_leave_no_data():
    # entities that are generated again for sh:xone: the nodes of the failed attempts are removed
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:member ; sh:minCount 1 ; sh:maxCount 1 ;
                          sh:property [ sh:path ex:name ; sh:minCount 1 ] ] ;
            sh:xone ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:maxCount 1 ] ] ) .
    """)
    graph = generate_graph(shapes, 30, seed=1)
    entities = set(graph.subjects(SH.description, URIRef("http://example.org/S")))
    assert len(entities) == 30
    # every node is an entity or a value of a property of another node (no leftovers of failed attempts)
    assert all(subject in entities or subject in set(graph.objects()) for subject in graph.subjects())
    assert len(set(graph.subjects(URIRef("http://example.org/name"), None))) == 30
    # the record of the shapes of the entities has no entities of failed attempts either
    assert {entity for entity, _ in graph.entity_shapes} == entities


def test_failed_attempts_for_xone_leave_no_iris_from_patterns():
    # values whose IRIs are generated from a pattern, in entities that are generated again for sh:xone
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:member ; sh:minCount 1 ; sh:maxCount 1 ; sh:pattern "^https://m[.]example[.]com/[a-z]{8}$" ;
                          sh:property [ sh:path ex:name ; sh:minCount 1 ] ] ;
            sh:xone ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:maxCount 1 ] ] ) .
    """)
    graph = generate_graph(shapes, 30, seed=1)
    members = set(graph.objects(None, URIRef("http://example.org/member")))
    assert len(members) == 30 and all(str(m).startswith("https://m.example.com/") for m in members)
    # the members of failed attempts are removed: every node with a name is the member of an entity
    assert set(graph.subjects(URIRef("http://example.org/name"), None)) == members


def test_every_instance_of_a_class_is_used():
    # the classes of a property are added to its values, not to nodes that are then not used
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:class ex:A ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:b ; sh:node ex:T ; sh:class ex:B ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:in ( ex:c1 ex:c2 ) ; sh:class ex:C ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:d ; sh:class ex:D ; sh:lessThan ex:e ] ;
            sh:property [ sh:path ex:e ; sh:datatype xsd:integer ] .
        ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    top_level = set(graph.subjects(SH.description, URIRef("http://example.org/S")))
    used = set(graph.objects())
    for instance in graph.subjects(RDF.type, None):
        assert instance in top_level or instance in used, f"{instance} is typed but not the value of any property"
    for cls in "ABC":
        assert len(set(graph.subjects(RDF.type, URIRef("http://example.org/" + cls)))) >= 1


def test_the_entities_of_a_shape_that_is_a_class_are_its_instances():
    # a shape typed with rdfs:Class or a subclass of it targets its instances (an implicit class target), so its
    # entities are typed with it, or no target would select them; an owl:Class is not an rdfs:Class unless the shapes
    # say so, and a blank node is no class that the data can name
    shapes = parse_turtle("""
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        ex:Person a rdfs:Class, sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
        ex:Kind rdfs:subClassOf ex:Category . ex:Category rdfs:subClassOf rdfs:Class .
        ex:Event a ex:Kind ; sh:property [ sh:path ex:date ; sh:minCount 1 ] .
        ex:Place a owl:Class, sh:NodeShape ; sh:property [ sh:path ex:city ; sh:minCount 1 ] .
        [ a rdfs:Class, sh:NodeShape ; sh:property [ sh:path ex:code ; sh:minCount 1 ] ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    for predicate, cls in (("name", "Person"), ("date", "Event")):
        entities = set(graph.subjects(URIRef("http://example.org/" + predicate), None))
        assert len(entities) == 10
        assert all((entity, RDF.type, URIRef("http://example.org/" + cls)) in graph for entity in entities)
    for predicate in ("city", "code"):
        entities = set(graph.subjects(URIRef("http://example.org/" + predicate), None))
        assert len(entities) == 10 and not any((entity, RDF.type, None) in graph for entity in entities)


def test_the_values_of_a_property_conform_to_the_shapes_that_target_them():
    # a shape that targets the objects of a predicate has its literal values as focus nodes too
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:age ; sh:datatype xsd:integer ; sh:minCount 1 ; sh:maxCount 3 ] .
        ex:AgeShape a sh:NodeShape ; sh:targetObjectsOf ex:age ; sh:minInclusive 18 ; sh:maxInclusive 99 .
    """)
    graph = generate_graph(shapes, 30, seed=1)
    ages = [age.toPython() for age in graph.objects(None, URIRef("http://example.org/age"))]
    assert len(ages) >= 30 and all(18 <= age <= 99 for age in ages)


def _entities(graph, shape):
    return {entity for entity, name in graph.entity_shapes if name == URIRef("http://example.org/" + shape)}


@pytest.mark.parametrize("books", [
    "sh:property [ sh:path ex:author ; sh:minCount 1 ]",
    "sh:property [ sh:path [ sh:inversePath ex:author ] ; sh:minCount 1 ]",
    "sh:property [ sh:path ( ex:publisher ex:author ) ; sh:minCount 1 ]",
    # through a shape that the books use
    "sh:property [ sh:path ex:publisher ; sh:node ex:PublisherShape ] .\n"
    "ex:PublisherShape sh:property [ sh:path ex:author ; sh:minCount 1 ]",
    "sh:property [ sh:path ex:publisher ; sh:qualifiedValueShape ex:PublisherShape ; sh:qualifiedMinCount 1 ] .\n"
    "ex:PublisherShape sh:property [ sh:path ex:author ; sh:minCount 1 ]",
    "sh:property [ sh:path [ sh:alternativePath ( ex:editor ex:author ) ] ; sh:minCount 4 ; sh:maxCount 4 ]",
], ids=["property", "inverse-path", "sequence-path", "sh-node", "qualified-value-shape", "path-with-alternatives"])
def test_a_shape_that_targets_the_objects_of_a_predicate_of_other_shapes_has_no_entities_of_its_own(books):
    # its focus nodes are the objects of the predicate, which conform to it
    shapes = parse_turtle(f"""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ; {books} .
        ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    assert len(_entities(graph, "BookShape")) == 10 and not _entities(graph, "AuthorShape")
    authors = set(graph.objects(None, URIRef("http://example.org/author")))
    assert len(authors) >= 10 and all((author, URIRef("http://example.org/name"), None) in graph for author in authors)


def test_a_shape_that_targets_the_subjects_of_a_predicate_of_the_shape_of_a_class_has_no_entities_of_its_own():
    # the authors are persons, whose shape gives them ex:wrote (a magazine uses that shape only to be no person)
    shapes = parse_turtle("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:minCount 1 ] .
        ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:wrote ; sh:minCount 1 ] .
        ex:MagazineShape a sh:NodeShape ; sh:targetClass ex:Magazine ; sh:not [ sh:node ex:PersonShape ] .
        ex:WriterShape a sh:NodeShape ; sh:targetSubjectsOf ex:wrote ; sh:property [ sh:path ex:pen ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    assert not _entities(graph, "WriterShape")
    writers = set(graph.subjects(URIRef("http://example.org/wrote"), None))
    assert len(writers) >= 10 and all((writer, URIRef("http://example.org/pen"), None) in graph for writer in writers)


def test_a_shape_with_a_target_class_has_entities_of_its_own_whatever_its_other_targets():
    shapes = parse_turtle("""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ; sh:property [ sh:path ex:author ; sh:minCount 1 ] .
        ex:AuthorShape a sh:NodeShape ; sh:targetClass ex:Author ; sh:targetObjectsOf ex:author ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    authors = _entities(graph, "AuthorShape")
    assert len(authors) == 10 and all((author, RDF.type, URIRef("http://example.org/Author")) in graph
                                      for author in authors)


def test_a_shape_that_targets_the_subjects_of_rdf_type_has_no_entities_of_its_own_if_entities_are_typed():
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:minCount 1 ] .
        ex:TypedShape a sh:NodeShape ; sh:targetSubjectsOf rdf:type ; sh:property [ sh:path ex:label ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    assert not _entities(graph, "TypedShape")
    assert len(set(graph.subjects(URIRef("http://example.org/label"), None))) == 10


@pytest.mark.parametrize("books", [
    "",
    # the books never have authors
    "; sh:property [ sh:path ex:author ; sh:maxCount 0 ]",
    "; sh:not [ sh:property [ sh:path ex:author ; sh:minCount 1 ] ]",
], ids=["no-property", "maximum-0", "sh-not"])
def test_the_entities_of_a_shape_that_targets_a_predicate_that_no_other_shape_has_get_a_triple_with_it(books):
    # each target gets the subjects or objects of the predicate that the entities of another shape need: a value of
    # ex:reviewer for the reviewers, and a node with ex:author to the authors
    shapes = parse_turtle(f"""
        ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book {books} .
        ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
        ex:ReviewerShape a sh:NodeShape ; sh:targetSubjectsOf ex:reviewer ;
            sh:property [ sh:path ex:email ; sh:minCount 1 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    authors, reviewers = _entities(graph, "AuthorShape"), _entities(graph, "ReviewerShape")
    assert len(authors) == len(reviewers) == 10
    assert set(graph.objects(None, URIRef("http://example.org/author"))) == authors
    assert set(graph.subjects(URIRef("http://example.org/reviewer"), None)) == reviewers
    assert generate_graph(shapes, 10, seed=1).serialize(format="nt") == graph.serialize(format="nt")


def test_the_triple_of_an_entity_with_the_predicate_of_a_target_is_one_that_its_shape_allows():
    # the shape gives its entities a value of ^ex:b, which makes them focus nodes of the second target (no ex:a); a
    # shape that does not allow any target's triple gets no such triple
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetSubjectsOf ex:a ; sh:targetObjectsOf ex:b ;
            sh:property [ sh:path [ sh:inversePath ex:b ] ; sh:maxCount 1 ] .
        ex:T a sh:NodeShape ; sh:targetSubjectsOf ex:c ; sh:targetObjectsOf ex:d ;
            sh:property [ sh:path ex:c ; sh:maxCount 0 ] .
        ex:U a sh:NodeShape ; sh:targetSubjectsOf ex:e, ex:f ; sh:property [ sh:path ex:e ; sh:maxCount 0 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    ex = "http://example.org/"
    assert not set(graph.subjects(URIRef(ex + "a"), None))
    assert set(graph.objects(None, URIRef(ex + "b"))) == _entities(graph, "S")
    assert set(graph.objects(None, URIRef(ex + "d"))) == _entities(graph, "T")
    assert set(graph.subjects(URIRef(ex + "f"), None)) == _entities(graph, "U")
    assert not set(graph.subjects(URIRef(ex + "c"), None)) and not set(graph.subjects(URIRef(ex + "e"), None))


def test_the_triples_that_the_entities_of_one_shape_get_make_the_focus_nodes_of_another():
    # the values of ex:p, which the entities of ex:S get, are the focus nodes of ex:T, which has no entities of its own
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetSubjectsOf ex:p .
        ex:T a sh:NodeShape ; sh:targetObjectsOf ex:p ; sh:datatype xsd:integer .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    assert len(_entities(graph, "S")) == 10 and not _entities(graph, "T")
    values = list(graph.objects(None, URIRef("http://example.org/p")))
    integer = URIRef("http://www.w3.org/2001/XMLSchema#integer")
    assert len(values) == 10 and all(value.datatype == integer for value in values)


@pytest.mark.parametrize("schema", ["http://schema.org/", "https://schema.org/"])
def test_person_heuristics_also_apply_to_shapes_with_sh_class(schema):
    # Shapes used via sh:node typically declare their class with sh:class instead of sh:targetClass; schema.org terms
    # can be written with http:// or https://
    shapes = parse_turtle(f"""
        @prefix s: <{schema}> .
        ex:AuthorShape a sh:NodeShape ; sh:class s:Person ;
            sh:property [ sh:path s:givenName ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path s:familyName ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path s:email ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    graph = generate_graph(shapes, 10, seed=1)
    people = set(graph.subjects(URIRef(schema + "email"), None))
    assert len(people) == 10
    for person in people:
        given = str(graph.value(person, URIRef(schema + "givenName")))
        family = str(graph.value(person, URIRef(schema + "familyName")))
        # the e-mail address is built from the generated name
        assert str(graph.value(person, URIRef(schema + "email"))) == f"{given.lower()}_{family.lower()}@example.com"


@pytest.mark.parametrize("schema", ["http://schema.org/", "https://schema.org/"])
def test_realistic_iris_are_in_the_schema_org_namespace_of_the_shape(schema):
    shapes = parse_turtle(f"""
        @prefix s: <{schema}> .
        ex:BookShape a sh:NodeShape ; sh:targetClass s:Book ; sh:property [ sh:path s:bookEdition ; sh:minCount 1 ] .
    """)
    formats = set(generate_graph(shapes, 20, seed=1).objects(None, URIRef(schema + "bookEdition")))
    assert formats and all(str(f).startswith(schema) for f in formats)
    assert {str(f)[len(schema):] for f in formats} <= {"AudiobookFormat", "EBook", "GraphicNovel", "Hardcover",
                                                       "Paperback"}


def test_realistic_values_that_fit_the_constraints_are_still_used():
    # names from the name lists that satisfy the constraints of the property are used (not random strings)
    from rdf_graph_gen.value_generators import dataset_dictionary
    known = set(dataset_dictionary["givenNameMale"]) | set(dataset_dictionary["givenNameFemale"])
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:maxLength 5 ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    names = [str(o) for o in generate_graph(shapes, 100, seed=1).objects(None, URIRef("http://schema.org/givenName"))]
    assert len(names) == 100 and all(len(name) <= 5 for name in names)
    assert sum(name in known for name in names) >= 90


def test_person_dependencies_are_added_once():
    shapes = parse_turtle("""
        ex:PersonShape a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:gender ] ; sh:property [ sh:path schema:givenName ] ;
            sh:property [ sh:path schema:familyName ] ; sh:property [ sh:path schema:email ] .
    """)
    person = generate_dictionary_from_shapes_graph(shapes)[URIRef("http://example.org/PersonShape")]
    for _ in range(3):  # called once per generated entity
        define_dependencies(person)
    properties = person["properties"]
    assert properties[URIRef("http://schema.org/givenName")]["depends_on"] == [URIRef("http://schema.org/gender")]
    assert properties[URIRef("http://schema.org/email")]["depends_on"] == [
        URIRef("http://schema.org/givenName"), URIRef("http://schema.org/familyName")]


def test_the_base_iri_changes_only_the_iris_of_the_entities():
    shapes = load_shapes(path=THREE_COMPLEX)
    default = generate_graph(shapes, 10, seed=3).serialize(format="nt")
    based = generate_graph(shapes, 10, seed=3, base_iri="https://data.example.com/").serialize(format="nt")
    assert "<https://data.example.com/Example_1>" in based and "http://example.org/ns#" not in based
    assert sorted(based.replace("https://data.example.com/", "http://example.org/ns#").splitlines()) == \
        sorted(default.splitlines())


def test_the_output_file_records_how_it_was_generated(tmp_path):
    output = tmp_path / "out.ttl"
    MultiprocessGenerator(THREE_COMPLEX, str(output), 40, 7, processes=1, seed=11,
                          base_iri="https://data.example.com/", provenance=False).generate()
    text = output.read_text(encoding="utf-8")
    header = text[:text.index("\n\n")].splitlines()
    import hashlib
    from rdf_graph_gen import __version__
    digest = hashlib.sha256(open(THREE_COMPLEX, "rb").read()).hexdigest()
    assert header[0].startswith(f"# Generated by RDFGraphGen {__version__} (rdflib ")
    assert header[1:] == [
        f"# Shapes: shape-three-complex.ttl (SHA-256: {digest})",
        "# Scale factor: 40, batch size: 7, seed: 11",
        "# Base IRI: https://data.example.com/, links of entities to their shapes (sh:description): no",
    ]
    assert len(Graph().parse(output)) > 0  # the comment is not part of the graph


def test_ntriples_output_does_not_depend_on_the_number_of_processes(tmp_path):
    outputs = []
    for processes in (1, 3):
        output = tmp_path / f"out-{processes}.txt"
        MultiprocessGenerator(THREE_COMPLEX, str(output), 40, 7, processes=processes, seed=11,
                              output_format="ntriples").generate()
        outputs.append(output.read_bytes())
    assert outputs[0] == outputs[1]
    graph = Graph().parse(data=outputs[0].decode("utf-8"), format="nt")  # with the comment at the top
    assert len(set(graph.subjects(SH.description, None))) == 120


PREFIXED_SHAPES = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix schema: <http://schema.org/> .
@prefix voc: <http://example.com/vocabulary#> .

voc:PersonShape a sh:NodeShape ;
    sh:targetClass schema:Person ;
    sh:property [ sh:path voc:nickname ; sh:minCount 1 ; sh:maxCount 1 ] .
"""


def test_the_output_uses_the_prefixes_of_the_shapes(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXED_SHAPES, encoding="utf-8")
    expected = {"@prefix schema: <http://schema.org/> .", "@prefix voc: <http://example.com/vocabulary#> .",
                "@prefix sh: <http://www.w3.org/ns/shacl#> ."}
    for processes in (1, 2):  # two batches: with two processes, the prefixes must also reach the worker processes
        output = tmp_path / f"out-{processes}.ttl"
        MultiprocessGenerator(str(shapes), str(output), 4, 2, processes=processes, seed=1).generate()
        # rdflib's own prefixes would be ns1: (voc:) and schemaorg: or schema1: (schema:, which rdflib binds to
        # https://schema.org/)
        assert {line for line in output.read_text(encoding="utf-8").splitlines() if line.startswith("@prefix")} == \
            expected
    # also in a graph generated in memory from the shapes file
    namespaces = dict(generate_graph(str(shapes), 2, seed=1).namespaces())
    assert namespaces["schema"] == URIRef("http://schema.org/")
    assert namespaces["voc"] == URIRef("http://example.com/vocabulary#")


def test_the_output_format_follows_the_file_name(tmp_path):
    from rdf_graph_gen.multiprocess_generate import output_format_of
    assert output_format_of(tmp_path / "out.nt") == "ntriples"
    assert output_format_of(tmp_path / "out.ttl") == "turtle"
    assert output_format_of(tmp_path / "out.nt", "turtle") == "turtle"
    with pytest.raises(ValueError, match="unknown output format"):
        output_format_of(tmp_path / "out.xml", "xml")
    output = tmp_path / "out.nt"
    MultiprocessGenerator(THREE_COMPLEX, str(output), 5, 5, processes=1, seed=1).generate()
    lines = [line for line in output.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    assert lines and all(line.endswith(" .") and not line.startswith("@prefix") for line in lines)
