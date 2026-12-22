"""
Tests of the built-in conformance check (rdf_graph_gen.checker): it must agree with pySHACL wherever it gives an
answer, and give no answer (None) for what it does not check.
"""
import warnings

import pyshacl
import pytest
from rdflib import RDF, Graph, URIRef

from support import PREFIXES, parse_turtle

from rdf_graph_gen.checker import conforms
from rdf_graph_gen.shacl_mapping_generator import generate_dictionary_from_shapes_graph

EX = "http://example.org/"

# (name, the constraints of the shape ex:S, data in which ex:x conforms, data in which it does not)
COMPONENTS = [
    ("minCount", "sh:property [ sh:path ex:p ; sh:minCount 2 ]", "ex:x ex:p 1, 2 .", "ex:x ex:p 1 ."),
    ("maxCount", "sh:property [ sh:path ex:p ; sh:maxCount 1 ]", "ex:x ex:p 1 .", "ex:x ex:p 1, 2 ."),
    ("datatype", "sh:property [ sh:path ex:p ; sh:datatype xsd:integer ]", "ex:x ex:p 5 .", 'ex:x ex:p "5" .'),
    ("datatype-string", "sh:property [ sh:path ex:p ; sh:datatype xsd:string ]", 'ex:x ex:p "a" .',
     'ex:x ex:p "a"@en .'),
    ("datatype-langString", "sh:property [ sh:path ex:p ; sh:datatype rdf:langString ]", 'ex:x ex:p "a"@en .',
     'ex:x ex:p "a" .'),
    ("datatype-ill-typed", "sh:property [ sh:path ex:p ; sh:datatype xsd:byte ]", 'ex:x ex:p "5"^^xsd:byte .',
     'ex:x ex:p "300"^^xsd:byte .'),
    ("class-with-subclass", "sh:property [ sh:path ex:p ; sh:class ex:C ]",
     "ex:x ex:p ex:y . ex:y a ex:D . ex:D rdfs:subClassOf ex:C .", "ex:x ex:p ex:y . ex:y a ex:E ."),
    ("class-of-a-literal", "sh:property [ sh:path ex:p ; sh:class ex:C ]", "ex:x ex:q 1 .", 'ex:x ex:p "C" .'),
    ("nodeKind", "sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ]", "ex:x ex:p ex:y .", "ex:x ex:p [] ."),
    ("in", 'sh:property [ sh:path ex:p ; sh:in ("a" "b") ]', 'ex:x ex:p "a" .', 'ex:x ex:p "z" .'),
    ("hasValue", "sh:property [ sh:path ex:p ; sh:hasValue 5 ]", "ex:x ex:p 5, 6 .", "ex:x ex:p 6 ."),
    ("range", "sh:property [ sh:path ex:p ; sh:minInclusive 1 ; sh:maxExclusive 10 ]", "ex:x ex:p 5 .",
     "ex:x ex:p 10 ."),
    ("range-of-a-string", "sh:property [ sh:path ex:p ; sh:minInclusive 1 ]", "ex:x ex:p 1 .", 'ex:x ex:p "a" .'),
    ("range-of-dates", 'sh:property [ sh:path ex:p ; sh:minInclusive "2020-01-01"^^xsd:date ]',
     'ex:x ex:p "2020-05-01"^^xsd:date .', 'ex:x ex:p "2019-01-01"^^xsd:date .'),
    ("length", "sh:property [ sh:path ex:p ; sh:minLength 2 ; sh:maxLength 3 ]", 'ex:x ex:p "ab" .',
     'ex:x ex:p "abcd" .'),
    ("length-of-a-blank-node", "sh:property [ sh:path ex:p ; sh:maxLength 30 ]", "ex:x ex:p ex:y .",
     "ex:x ex:p [] ."),
    ("pattern-with-flags", 'sh:property [ sh:path ex:p ; sh:pattern "^ab" ; sh:flags "i" ]', 'ex:x ex:p "ABc" .',
     'ex:x ex:p "cab" .'),
    ("languageIn", 'sh:property [ sh:path ex:p ; sh:languageIn ("en") ]', 'ex:x ex:p "a"@en-US .',
     'ex:x ex:p "a"@de .'),
    ("uniqueLang", "sh:property [ sh:path ex:p ; sh:uniqueLang true ]", 'ex:x ex:p "a"@en, "b"@de .',
     'ex:x ex:p "a"@en, "b"@en .'),
    ("equals", "sh:property [ sh:path ex:p ; sh:equals ex:q ]", "ex:x ex:p 1 ; ex:q 1 .", "ex:x ex:p 1 ; ex:q 2 ."),
    ("disjoint", "sh:property [ sh:path ex:p ; sh:disjoint ex:q ]", "ex:x ex:p 1 ; ex:q 2 .",
     "ex:x ex:p 1 ; ex:q 1 ."),
    ("lessThan", "sh:property [ sh:path ex:p ; sh:lessThan ex:q ]", "ex:x ex:p 1 ; ex:q 2 .",
     "ex:x ex:p 2 ; ex:q 2 ."),
    ("lessThanOrEquals", "sh:property [ sh:path ex:p ; sh:lessThanOrEquals ex:q ]", "ex:x ex:p 2 ; ex:q 2 .",
     "ex:x ex:p 3 ; ex:q 2 ."),
    ("node", "sh:property [ sh:path ex:p ; sh:node ex:T ]", 'ex:x ex:p ex:y . ex:y ex:name "n" .',
     "ex:x ex:p ex:y ."),
    ("nested-property-shape", "sh:property [ sh:path ex:p ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ]",
     'ex:x ex:p ex:y . ex:y ex:name "n" .', "ex:x ex:p ex:y ."),
    # the values of a path with alternatives are those of all of them
    ("alternative-path", "sh:property [ sh:path [ sh:alternativePath ( ex:p [ sh:inversePath ex:q ] ) ] ; "
                         "sh:minCount 2 ; sh:maxCount 2 ]",
     "ex:x ex:p 1 . ex:y ex:q ex:x .", "ex:x ex:p 1, 2 . ex:y ex:q ex:x ."),
    ("one-or-more-path", "sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:maxCount 2 ]",
     "ex:x ex:p ex:y . ex:y ex:p 1 .", "ex:x ex:p ex:y . ex:y ex:p ex:z . ex:z ex:p 1 ."),
    ("zero-or-one-path", "sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:C ; sh:maxCount 2 ]",
     "ex:x a ex:C ; ex:p ex:y . ex:y a ex:C ; ex:p 1 .", "ex:x a ex:D ; ex:p ex:y . ex:y a ex:C ."),
    ("zero-or-more-path", "sh:property [ sh:path [ sh:zeroOrMorePath ex:p ] ; sh:minCount 3 ]",
     "ex:x ex:p ex:y . ex:y ex:p 1 .", "ex:x ex:p ex:y . ex:z ex:p 1 ."),
    ("and", "sh:and ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] )",
     "ex:x ex:a 1 ; ex:b 1 .", "ex:x ex:a 1 ."),
    ("or", "sh:or ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] )",
     "ex:x ex:a 1 .", "ex:x ex:c 1 ."),
    ("xone", "sh:xone ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] )",
     "ex:x ex:a 1 .", "ex:x ex:a 1 ; ex:b 1 ."),
    ("not", "sh:not [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ]", "ex:x ex:b 1 .", "ex:x ex:a 1 ."),
    ("not-on-values", "sh:property [ sh:path ex:p ; sh:not [ sh:in (1 2) ] ]", "ex:x ex:p 3 .", "ex:x ex:p 1 ."),
    ("or-on-values", "sh:property [ sh:path ex:p ; sh:or ( [ sh:datatype xsd:integer ] [ sh:datatype xsd:string ] ) ]",
     'ex:x ex:p 1, "a" .', "ex:x ex:p true ."),
    ("sequence-path", "sh:property [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ]", "ex:x ex:a [ ex:b 1 ] .",
     "ex:x ex:a 1 ."),
    ("inverse-path", "sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 1 ]", "ex:y ex:p ex:x .",
     "ex:x ex:p ex:y ."),
    ("class-of-the-node", "sh:class ex:C", "ex:x a ex:C .", "ex:x a ex:D ."),
    ("property-shapes-with-the-same-path",
     "sh:property [ sh:path ex:p ; sh:minInclusive 1 ] ; sh:property [ sh:path ex:p ; sh:maxInclusive 5 ]",
     "ex:x ex:p 3 .", "ex:x ex:p 7 ."),
    ("qualifiedMinCount", "sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:datatype xsd:integer ] ; "
                          "sh:qualifiedMinCount 2 ]", 'ex:x ex:p 1, 2, "a" .', 'ex:x ex:p 1, "a" .'),
    ("qualifiedMaxCount", "sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:datatype xsd:integer ] ; "
                          "sh:qualifiedMaxCount 1 ]", 'ex:x ex:p 1, "a" .', 'ex:x ex:p 1, 2 .'),
    ("qualifiedValueShape-named", "sh:property [ sh:path ex:p ; sh:qualifiedValueShape ex:T ; sh:qualifiedMinCount 1 ]",
     'ex:x ex:p ex:y, ex:z . ex:y ex:name "n" .', "ex:x ex:p ex:y ."),
    # the hand of the SHACL specification: one thumb and four fingers, each counted only if it is not the other
    ("qualifiedValueShapesDisjoint", """sh:property [ sh:path ex:digit ; sh:qualifiedValueShape [ sh:class ex:Thumb ] ;
            sh:qualifiedValueShapesDisjoint true ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ;
        sh:property [ sh:path ex:digit ; sh:qualifiedValueShape [ sh:class ex:Finger ] ;
            sh:qualifiedValueShapesDisjoint true ; sh:qualifiedMinCount 2 ; sh:qualifiedMaxCount 2 ]""",
     # ex:b is both, so it counts for neither: one thumb and two fingers (without sh:qualifiedValueShapesDisjoint,
     # there would be two thumbs)
     ("ex:x ex:digit ex:t, ex:f1, ex:f2, ex:b . ex:t a ex:Thumb . ex:f1 a ex:Finger . ex:f2 a ex:Finger . "
      "ex:b a ex:Thumb, ex:Finger ."),
     "ex:x ex:digit ex:t, ex:f1, ex:f2 . ex:t a ex:Thumb . ex:f1 a ex:Finger . ex:f2 a ex:Finger, ex:Thumb ."),
    # the parser passes the lower bound of ex:p on to ex:q as a hint for the generator; it is not a constraint
    ("lessThan-without-the-generator-hints", "sh:property [ sh:path ex:p ; sh:minInclusive 0 ; sh:lessThan ex:q ]",
     "ex:x ex:q -5 .", "ex:x ex:p -1 ."),
]

NOT_CHECKED = [
    ("closed", "sh:closed true ; sh:property [ sh:path ex:p ]", "ex:x ex:p 1 ."),
]

T_SHAPE = "ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."


def check(constraints, data):
    """The result of the checker and of pySHACL for ex:x and the shape ex:S."""
    shapes = parse_turtle(f"ex:S a sh:NodeShape ; sh:targetNode ex:x ; {constraints} . {T_SHAPE}")
    graph = Graph().parse(data=PREFIXES + data, format="turtle")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        dictionary = generate_dictionary_from_shapes_graph(shapes)
    result = conforms(graph, URIRef(EX + "x"), dictionary[URIRef(EX + "S")], dictionary)
    return result, pyshacl.validate(graph, shacl_graph=shapes)[0]


@pytest.mark.parametrize("constraints, data, expected", [
    pytest.param(constraints, data, expected, id=f"{name}-{'conforms' if expected else 'does-not-conform'}")
    for name, constraints, conforming, violating in COMPONENTS
    for data, expected in ((conforming, True), (violating, False))
])
def test_the_checker_agrees_with_pyshacl(constraints, data, expected):
    result, pyshacl_result = check(constraints, data)
    assert pyshacl_result == expected, "the test case itself is wrong"
    assert result == expected


@pytest.mark.parametrize("constraints, data", [pytest.param(c, d, id=name) for name, c, d in NOT_CHECKED])
def test_what_the_checker_does_not_check_is_unknown(constraints, data):
    assert check(constraints, data)[0] is None


def test_a_shape_with_a_property_that_was_skipped_is_unknown():
    # a blank node that is not a property path (which pySHACL does not accept)
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:minCount 1 ] ;
            sh:property [ sh:path [ ex:noOperator ex:b ] ; sh:minCount 1 ] .
    """)
    with pytest.warns(UserWarning, match="is not a SHACL property path"):
        dictionary = generate_dictionary_from_shapes_graph(shapes)
    shape = dictionary[URIRef(EX + "S")]
    graph = parse_turtle("ex:x ex:a 1 .")
    assert conforms(graph, URIRef(EX + "x"), shape, dictionary) is None
    assert conforms(graph, URIRef(EX + "y"), shape, dictionary) is False  # whatever the skipped property requires


def test_a_shape_that_is_not_defined_has_no_constraints():
    # SHACL reads every value of sh:node as a shape, so one that is not defined is a shape without constraints
    assert check("sh:property [ sh:path ex:p ; sh:node ex:Undefined ]", "ex:x ex:p ex:y .") == (True, True)


def test_whether_an_unfinished_entity_conforms_is_unknown():
    # its classes and the values of its other properties can still be added
    dictionary = generate_dictionary_from_shapes_graph(parse_turtle("""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ] ."""))
    shape = dictionary[URIRef(EX + "S")]
    graph = Graph()
    node, value = URIRef(EX + "node"), URIRef(EX + "value")
    graph.add((node, URIRef(EX + "p"), value))
    assert conforms(graph, node, shape, dictionary) is False
    graph.unfinished = {value: {}}
    assert conforms(graph, node, shape, dictionary) is None
    graph.unfinished = {}
    graph.add((value, RDF.type, URIRef(EX + "C")))
    assert conforms(graph, node, shape, dictionary) is True


def test_the_checker_agrees_with_pyshacl_on_generated_data():
    # entities generated from a looser shape (all properties optional), so that some of them conform to the shape
    # with logical constraints and some do not
    from rdf_graph_gen.rdf_graph_generator import generate_graph
    from rdflib import SH
    loose = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:minCount 0 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:b ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:c ; sh:minCount 0 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 1 ; sh:in (1 2 3 4 5 6 "x") ] .
    """)
    shapes = parse_turtle("""
        ex:S a sh:NodeShape ;
            sh:xone ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:maxCount 1 ] ] ) ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 1 ;
                          sh:xone ( [ sh:datatype xsd:integer ; sh:maxInclusive 5 ] [ sh:in (1 2 3 "x") ] ) ] ;
            sh:not [ sh:property [ sh:path ex:c ; sh:minCount 1 ] ] .
    """)
    dictionary = generate_dictionary_from_shapes_graph(shapes)
    graph = generate_graph(loose, 30, seed=1)
    shape = dictionary[URIRef(EX + "S")]
    results = {}
    for entity in graph.subjects(SH.description, URIRef(EX + "S")):
        targeted = Graph()
        for triple in shapes:
            targeted.add(triple)
        targeted.add((URIRef(EX + "S"), SH.targetNode, entity))
        results[entity] = (conforms(graph, entity, shape, dictionary), pyshacl.validate(graph, shacl_graph=targeted)[0])
    assert len(results) == 30
    assert {checked for checked, _ in results.values()} == {True, False}  # both kinds of entities are checked
    assert all(checked == validated for checked, validated in results.values())
