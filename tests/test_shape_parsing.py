"""Tests of how SHACL shapes are parsed into the generator's shape dictionaries (rdf_graph_gen.shacl_mapping_generator)."""
import re
import warnings

import pytest
from rdflib import BNode, Literal, SH, URIRef
from rdflib.paths import AlternativePath, InvPath, MulPath, OneOrMore, SequencePath, ZeroOrMore, ZeroOrOne

from support import parse_turtle

from rdf_graph_gen.shacl_mapping_generator import (find_independent_node_shapes, find_node_shapes,
                                                   generate_dictionary_from_shapes_graph, parameter_values)

EX = "http://example.org/"


def parse_shape(ttl, shape="S"):
    return generate_dictionary_from_shapes_graph(parse_turtle(ttl))[URIRef(EX + shape)]


def test_not_is_parsed_as_a_list_of_negated_shapes():
    shape = parse_shape("""
        ex:S a sh:NodeShape ;
            sh:not [ sh:property [ sh:path ex:forbidden ; sh:minCount 1 ] ] ;
            sh:property [ sh:path ex:p ; sh:not [ sh:in (1 2) ] ; sh:not [ sh:hasValue 5 ] ] .
    """)
    # sh:not on the node shape: one negated shape
    negated = shape[SH["not"]]
    assert len(negated) == 1 and URIRef(EX + "forbidden") in negated[0]["properties"]
    # sh:not on a property shape, twice: both negated shapes are kept
    property_negations = shape["properties"][URIRef(EX + "p")][SH["not"]]
    assert [Literal(1), Literal(2)] in [n.get(SH["in"]) for n in property_negations]
    assert Literal(5) in [n.get(SH.hasValue) for n in property_negations]


def test_repeated_values_are_all_kept():
    shape = parse_shape("""
        ex:S a sh:NodeShape ; sh:class ex:A, ex:B ;
            sh:or ( [ sh:property [ sh:path ex:a ] ] ) ; sh:or ( [ sh:property [ sh:path ex:b ] ] ) ;
            sh:property [ sh:path ex:p ; sh:node ex:T, ex:U ; sh:hasValue 1, 2 ] .
        ex:T a sh:NodeShape . ex:U a sh:NodeShape .
    """)
    assert set(parameter_values(shape, SH["class"])) == {URIRef(EX + "A"), URIRef(EX + "B")}
    assert len(parameter_values(shape, SH["or"])) == 2
    p = shape["properties"][URIRef(EX + "p")]
    assert set(parameter_values(p, SH.node)) == {URIRef(EX + "T"), URIRef(EX + "U")}
    assert set(parameter_values(p, SH.hasValue)) == {Literal(1), Literal(2)}


def test_property_shapes_with_the_same_path_are_combined():
    # each property shape is a separate constraint, so all of them must hold
    shape = parse_shape("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 5 ; sh:datatype xsd:integer ;
                          sh:minInclusive 10 ; sh:in (1 12 15 18) ; sh:hasValue 12 ] ;
            sh:property [ sh:path ex:p ; sh:minCount 2 ; sh:maxCount 3 ; sh:minInclusive 5 ; sh:maxInclusive 20 ;
                          sh:in (12 15 30) ; sh:hasValue 15 ] .
    """)
    p = shape["properties"][URIRef(EX + "p")]
    assert (p[SH.minCount], p[SH.maxCount]) == (Literal(2), Literal(3))  # the strictest bounds
    assert (p[SH.minInclusive], p[SH.maxInclusive]) == (Literal(10), Literal(20))
    assert p[SH["in"]] == [Literal(12), Literal(15)]  # the values that both lists allow
    assert set(parameter_values(p, SH.hasValue)) == {Literal(12), Literal(15)}
    assert p[SH.datatype] == URIRef("http://www.w3.org/2001/XMLSchema#integer")  # given in only one of them


@pytest.mark.parametrize("first, second", [
    ("[ sh:inversePath ex:p ]", "[ sh:inversePath ex:p ]"),
    ("( ex:a [ sh:inversePath ex:b ] )", "( ex:a [ sh:inversePath ex:b ] )"),
    ("[ sh:inversePath ( ex:a ex:b ) ]", "( [ sh:inversePath ex:b ] [ sh:inversePath ex:a ] )"),  # written differently
])
def test_property_shapes_with_the_same_complex_path_are_combined(first, second):
    # each property shape writes a complex path as a blank node of its own, so the paths are compared by their steps
    shape = parse_shape(f"""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path {first} ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path {second} ; sh:nodeKind sh:IRI ] .
    """)
    (p,) = shape["properties"].values()
    assert (p[SH.minCount], p[SH.maxCount], p[SH.nodeKind]) == (Literal(2), Literal(2), SH.IRI)


def test_property_shapes_with_different_complex_paths_are_kept_apart():
    shape = parse_shape("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ] ; sh:property [ sh:path ( ex:b ex:a ) ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:a ; sh:minCount 1 ] ; sh:property [ sh:path [ sh:inversePath ex:a ] ; sh:minCount 1 ] .
    """)
    assert len(shape["properties"]) == 4


@pytest.mark.parametrize("path, steps", [
    ("( ex:a ex:b ex:c )", [("a", False), ("b", False), ("c", False)]),
    ("[ sh:inversePath ex:p ]", [("p", True)]),
    ("( ex:a [ sh:inversePath ex:b ] )", [("a", False), ("b", True)]),
    ("[ sh:inversePath ( ex:a ex:b ) ]", [("b", True), ("a", True)]),  # the inverse of a/b is ^b/^a
])
def test_sequence_and_inverse_paths_are_supported(path, steps):
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no "not supported" warning
        shape = parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ; sh:minCount 1 ] .")
    (property_dictionary,) = shape["properties"].values()
    assert property_dictionary["path_steps"] == [(URIRef(EX + p), inverse) for p, inverse in steps]


@pytest.mark.parametrize("constraint", ["sh:datatype xsd:string", 'sh:in ("a" "b")', 'sh:hasValue "a"',
                                        "sh:nodeKind sh:Literal"])
def test_literal_values_through_an_inverse_path_produce_a_warning(constraint):
    # the values of an inverse path are subjects of triples, so they cannot be literals
    with pytest.warns(UserWarning, match="cannot be literals"):
        parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:p ] ; {constraint} ] .")


@pytest.mark.parametrize("path, target", [
    ("( ex:a ex:b )", "sh:targetObjectsOf ex:a"),
    ("( ex:a ex:b )", "sh:targetSubjectsOf ex:b"),
    ("( [ sh:inversePath ex:a ] ex:b )", "sh:targetSubjectsOf ex:a"),
    ("( ex:a ex:b ex:c )", "sh:targetObjectsOf ex:b"),
    ("[ sh:alternativePath ( ( ex:a ex:b ) ex:c ) ]", "sh:targetObjectsOf ex:a"),
])
def test_targets_of_the_nodes_in_the_middle_of_a_sequence_path_produce_a_warning(path, target):
    with pytest.warns(UserWarning, match="goes through nodes that the targets of ex:T select"):
        parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ] . ex:T a sh:NodeShape ; {target} .")


@pytest.mark.parametrize("path, target", [
    ("( ex:a ex:b )", "sh:targetSubjectsOf ex:a ; sh:targetObjectsOf ex:b"),
    ("( [ sh:inversePath ex:a ] ex:b )", "sh:targetObjectsOf ex:a"),
])
def test_targets_of_the_ends_of_a_sequence_path_produce_no_warning(path, target):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ] . ex:T a sh:NodeShape ; {target} .")


A, B, C = (URIRef(EX + name) for name in "abc")


@pytest.mark.parametrize("path, choices, expression", [
    ("[ sh:alternativePath ( ex:a ex:b ) ]", [[("a", False)], [("b", False)]], AlternativePath(A, B)),
    ("( ex:a [ sh:alternativePath ( ex:b [ sh:inversePath ex:c ] ) ] )",
     [[("a", False), ("b", False)], [("a", False), ("c", True)]], SequencePath(A, AlternativePath(B, InvPath(C)))),
    ("[ sh:inversePath [ sh:alternativePath ( ex:a ( ex:b ex:c ) ) ] ]", [[("a", True)], [("c", True), ("b", True)]],
     InvPath(AlternativePath(A, SequencePath(B, C)))),
    ("[ sh:alternativePath ( ex:a [ sh:alternativePath ( ex:b ex:a ) ] ) ]", [[("a", False)], [("b", False)]],
     AlternativePath(A, B, A)),
])
def test_paths_with_alternatives_are_parsed_into_the_steps_of_each(path, choices, expression):
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no "not supported" warning
        shape = parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ; sh:minCount 1 ] .")
    (property_dictionary,) = shape["properties"].values()
    assert property_dictionary["path_choices"] == [[(URIRef(EX + p), inverse) for p, inverse in steps]
                                                   for steps in choices]
    assert property_dictionary["path_expression"] == expression  # the path that rdflib evaluates
    assert "path_steps" not in property_dictionary


@pytest.mark.parametrize("path, choices, expression, repeated", [
    ("[ sh:oneOrMorePath ex:a ]", [[("a", False)]], MulPath(A, OneOrMore), MulPath(A, OneOrMore)),
    ("( ex:a [ sh:oneOrMorePath ex:b ] )", [[("a", False), ("b", False)]], SequencePath(A, MulPath(B, OneOrMore)),
     MulPath(B, OneOrMore)),
    ("( [ sh:oneOrMorePath ex:a ] ex:b )", [[("a", False), ("b", False)]], SequencePath(MulPath(A, OneOrMore), B),
     None),
    ("[ sh:inversePath [ sh:oneOrMorePath ( ex:a ex:b ) ] ]", [[("b", True), ("a", True)]],
     InvPath(MulPath(SequencePath(A, B), OneOrMore)), InvPath(MulPath(SequencePath(A, B), OneOrMore))),
    ("[ sh:oneOrMorePath [ sh:alternativePath ( ex:a ex:b ) ] ]", [[("a", False)], [("b", False)]],
     MulPath(AlternativePath(A, B), OneOrMore), MulPath(AlternativePath(A, B), OneOrMore)),
])
def test_one_or_more_paths_are_parsed_into_the_steps_of_one_repetition(path, choices, expression, repeated):
    # the values that are generated are reached through one repetition, and the path at the end that repeats (if any)
    # reaches the values of their values
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no "not supported" warning
        shape = parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ; sh:minCount 1 ] .")
    (property_dictionary,) = shape["properties"].values()
    assert property_dictionary["path_choices"] == [[(URIRef(EX + p), inverse) for p, inverse in steps]
                                                   for steps in choices]
    assert property_dictionary["path_expression"] == expression
    assert (property_dictionary.get("path_repeat") or {}).get("path_expression") == repeated


@pytest.mark.parametrize("path, choices, expression, repeated", [
    ("[ sh:zeroOrOnePath ex:a ]", [[], [("a", False)]], MulPath(A, ZeroOrOne), None),
    ("[ sh:zeroOrMorePath ex:a ]", [[], [("a", False)]], MulPath(A, ZeroOrMore), MulPath(A, OneOrMore)),
    ("( ex:a [ sh:zeroOrOnePath ex:b ] )", [[("a", False)], [("a", False), ("b", False)]],
     SequencePath(A, MulPath(B, ZeroOrOne)), None),
    ("( ex:a [ sh:zeroOrMorePath ex:b ] )", [[("a", False)], [("a", False), ("b", False)]],
     SequencePath(A, MulPath(B, ZeroOrMore)), MulPath(B, OneOrMore)),
    ("( [ sh:zeroOrOnePath ex:a ] ex:b )", [[("b", False)], [("a", False), ("b", False)]],
     SequencePath(MulPath(A, ZeroOrOne), B), None),
    ("[ sh:inversePath [ sh:zeroOrMorePath ( ex:a ex:b ) ] ]", [[], [("b", True), ("a", True)]],
     InvPath(MulPath(SequencePath(A, B), ZeroOrMore)), InvPath(MulPath(SequencePath(A, B), OneOrMore))),
    ("[ sh:alternativePath ( ex:a [ sh:zeroOrOnePath ex:b ] ) ]", [[("a", False)], [], [("b", False)]],
     AlternativePath(A, MulPath(B, ZeroOrOne)), None),
    ("[ sh:zeroOrOnePath [ sh:oneOrMorePath ex:a ] ]", [[], [("a", False)]],
     MulPath(MulPath(A, OneOrMore), ZeroOrOne), MulPath(A, OneOrMore)),
    ("[ sh:oneOrMorePath [ sh:zeroOrOnePath ex:a ] ]", [[], [("a", False)]],
     MulPath(MulPath(A, ZeroOrOne), OneOrMore), MulPath(MulPath(A, ZeroOrOne), OneOrMore)),
])
def test_zero_or_one_and_zero_or_more_paths_are_parsed_into_no_steps_and_one_repetition(path, choices, expression,
                                                                                         repeated):
    # no steps: the node itself is a value
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        shape = parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ; sh:minCount 1 ] .")
    (property_dictionary,) = shape["properties"].values()
    assert property_dictionary["path_choices"] == [[(URIRef(EX + p), inverse) for p, inverse in steps]
                                                   for steps in choices]
    assert property_dictionary["path_expression"] == expression
    repetition = property_dictionary.get("path_repeat") or {"path_expression": None, "path_choices": [None]}
    assert repetition["path_expression"] == repeated
    assert [] not in repetition["path_choices"]  # a value is not a value because of itself


ZERO_OR_ONE = "sh:path [ sh:zeroOrOnePath ex:p ]"


def test_the_constraints_of_a_path_that_has_the_node_as_a_value_apply_to_the_node():
    shape = parse_shape(f"""
        ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ {ZERO_OR_ONE} ; sh:minCount 2 ; sh:maxCount 3 ; sh:hasValue ex:v ; sh:class ex:D ; sh:node ex:T ;
                          sh:nodeKind sh:IRI ; sh:pattern "x" ; sh:flags "i" ; sh:maxLength 50 ; sh:not [ sh:class ex:E ] ;
                          sh:or ( [ sh:datatype xsd:string ] [ sh:class ex:F ] [ sh:path ex:age ; sh:datatype xsd:integer ] ) ;
                          sh:property [ sh:path ex:name ; sh:maxCount 4 ] ; sh:property [ sh:path ex:age ] ] .
    """)
    assert (shape[SH["class"]], shape[SH.node], shape[SH.nodeKind]) == (URIRef(EX + "D"), URIRef(EX + "T"), SH.IRI)
    assert (str(shape[SH.pattern]), str(shape[SH.flags]), int(shape[SH.maxLength])) == ("x", "i", 50)
    assert [parameter_values(negated, SH["class"]) for negated in shape[SH["not"]]] == [[URIRef(EX + "E")]]
    (choices,) = parameter_values(shape, SH["or"])  # the node is not a string
    assert [choice.get(SH["class"], choice.get(SH.path)) for choice in choices] == [URIRef(EX + "F"), URIRef(EX + "age")]
    assert shape["properties"][URIRef(EX + "age")] is not None
    name = shape["properties"][URIRef(EX + "name")]
    assert (int(name[SH.minCount]), int(name[SH.maxCount])) == (1, 4)
    assert not {SH.minCount, SH.maxCount, SH.hasValue, SH.path} & (set(shape) | set(shape["values"]))


def test_the_constraints_that_apply_to_the_node_do_not_change_those_of_the_property():
    # both properties require values of ex:name for the node, which has them combined; their values have their own
    shape = parse_shape(f"""
        ex:S a sh:NodeShape ;
            sh:property [ {ZERO_OR_ONE} ; sh:property [ sh:path ex:name ; sh:maxCount 4 ] ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:q ] ; sh:property [ sh:path ex:name ; sh:minCount 2 ] ] .
    """)
    name = URIRef(EX + "name")
    combined = shape["properties"][name]
    assert (int(combined[SH.minCount]), int(combined[SH.maxCount])) == (2, 4)
    counts = [{SH.minCount, SH.maxCount} & set(prop["properties"][name]) for key, prop in shape["properties"].items()
              if key != name]
    assert sorted(map(len, counts)) == [1, 1]


@pytest.mark.parametrize("property_shape", [
    "sh:path ( ex:a [ sh:zeroOrOnePath ex:p ] ) ; sh:class ex:D",  # the node itself is not a value
    "sh:path [ sh:oneOrMorePath ex:p ] ; sh:class ex:D",
    f"{ZERO_OR_ONE} ; sh:class ex:D ; sh:deactivated true",
])
def test_the_constraints_of_other_paths_do_not_apply_to_the_node(property_shape):
    assert SH["class"] not in parse_shape(f"ex:S a sh:NodeShape ; sh:property [ {property_shape} ] .")


@pytest.mark.parametrize("constraints, named", [
    ("sh:datatype xsd:string", "sh:datatype must hold for the node too; it is not generated to satisfy it"),
    ("sh:minInclusive 1 ; sh:maxExclusive 5", "sh:minInclusive, sh:maxExclusive must hold for the node too; it is not "
                                              "generated to satisfy them"),
    ("sh:languageIn ( \"en\" )", "sh:languageIn must"),
    ("sh:in ( ex:A ex:B )", "sh:in must"),
    ("sh:nodeKind sh:Literal", "sh:nodeKind must"),
    ("sh:or ( [ sh:datatype xsd:string ] [ sh:datatype xsd:integer ] )", "sh:or must"),
    ("sh:class ex:D ; sh:nodeKind sh:IRI ; sh:hasValue 5 ; sh:minCount 2", None),
    ("sh:or ( [ sh:datatype xsd:string ] [ sh:class ex:D ] )", None),
    ("sh:datatype xsd:string ; sh:deactivated true", None),
])
def test_constraints_that_the_node_cannot_satisfy_as_a_value_produce_a_warning(constraints, named):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        shape = parse_shape(f"ex:S a sh:NodeShape ; sh:property [ {ZERO_OR_ONE} ; {constraints} ] .")
    messages = [str(warning.message) for warning in caught]
    start = "The node itself is one of the values of the property path ex:p?, so "
    assert [message.startswith(start + named) for message in messages] == [True] if named else not messages
    # they are not constraints of the node: its entities are generated as without them
    assert not {SH.datatype, SH.minInclusive, SH.languageIn, URIRef(SH["in"])} & set(shape)
    assert shape.get(SH.nodeKind) != SH.Literal and all(parameter_values(shape, SH["or"]))  # (no empty list)


def test_property_shapes_with_the_same_path_with_alternatives_are_combined():
    shape = parse_shape("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:b ex:a ) ] ; sh:maxCount 3 ] .
    """)
    first, second = shape["properties"].values()
    assert (first[SH.minCount], first[SH.maxCount], second[SH.maxCount]) == (Literal(1), Literal(2), Literal(3))


@pytest.mark.parametrize("path, warned", [
    ("[ sh:alternativePath ( [ sh:inversePath ex:a ] [ sh:inversePath ex:b ] ) ]", True),
    ("[ sh:alternativePath ( [ sh:inversePath ex:a ] ex:b ) ]", False),  # its literals are values of ex:b
])
@pytest.mark.parametrize("constraint", ["sh:datatype xsd:string", "sh:maxInclusive 5"])
def test_literal_values_through_inverse_alternatives_only_produce_a_warning(path, warned, constraint):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ; {constraint} ] .")
    assert any("cannot be literals" in str(warning.message) for warning in caught) == warned


@pytest.mark.parametrize("path, text", [
    ("[ ex:noOperator ex:p ]", r"\S+"),
    ("( ex:a [ ex:noOperator ex:b ] )", r"ex:a/\(\S+\)"),
    ("[ sh:alternativePath ( ex:a [ ex:noOperator ex:b ] ) ]", r"ex:a\|\(\S+\)"),
    ("[ sh:inversePath [ ex:noOperator ex:a ] ]", r"\^\(\S+\)"),
    ("[ sh:oneOrMorePath [ ex:noOperator ex:a ] ]", r"\(\S+\)\+"),
    ("[ sh:zeroOrOnePath [ ex:noOperator ex:a ] ]", r"\(\S+\)\?"),
])
def test_properties_without_a_property_path_are_skipped_with_a_warning(path, text):
    with pytest.warns(UserWarning, match=f"The property path {text} is not a SHACL property path"):
        shape = parse_shape(f"""
            ex:S a sh:NodeShape ; sh:property [ sh:path ex:q ] ; sh:property [ sh:path {path} ; sh:minCount 1 ] .
        """)
    assert list(shape["properties"]) == [URIRef(EX + "q")]


@pytest.mark.parametrize("path, message, steps", [
    ("( sh:inversePath ex:a sh:inversePath ex:b )",
     "The property path sh:inversePath/ex:a/sh:inversePath/ex:b has sh:inversePath as a step, so SHACL reads it as a "
     "predicate; did you mean [ sh:inversePath ex:a ] and [ sh:inversePath ex:b ]?",
     [(SH.inversePath, False), ("a", False), (SH.inversePath, False), ("b", False)]),
    ("( ex:a sh:inversePath ex:b sh:oneOrMorePath ex:c )",
     "The property path ex:a/sh:inversePath/ex:b/sh:oneOrMorePath/ex:c has sh:inversePath and sh:oneOrMorePath as "
     "steps, so SHACL reads them as predicates; did you mean [ sh:inversePath ex:b ] and [ sh:oneOrMorePath ex:c ]?",
     [("a", False), (SH.inversePath, False), ("b", False), (SH.oneOrMorePath, False), ("c", False)]),
    # nested in an inverse path, and the last step: there is nothing to suggest
    ("[ sh:inversePath ( ex:a sh:inversePath ) ]",
     "The property path ^(ex:a/sh:inversePath) has sh:inversePath as a step, so SHACL reads it as a predicate. The "
     "path is generated as SHACL reads it.",
     [(SH.inversePath, True), ("a", True)]),
])
def test_a_path_operator_listed_as_a_step_produces_a_warning(path, message, steps):
    # e.g. ( sh:inversePath ex:a ) instead of ( [ sh:inversePath ex:a ] ): valid RDF, in which SHACL reads the
    # operator as a predicate, so the path is generated as it is read
    with pytest.warns(UserWarning, match=re.escape(message)):
        shape = parse_shape(f"ex:S a sh:NodeShape ; sh:property [ sh:path {path} ; sh:minCount 1 ] .")
    (property_dictionary,) = shape["properties"].values()
    assert property_dictionary["path_steps"] == [(p if isinstance(p, URIRef) else URIRef(EX + p), inverse)
                                                 for p, inverse in steps]


def test_languageIn_is_parsed_as_a_list_and_combined_with_the_tags_both_lists_allow():
    shape = parse_shape("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:languageIn ("en" "de" "fr-CA") ] ;
            sh:property [ sh:path ex:p ; sh:languageIn ("en-US" "de" "fr") ] .
    """)
    # en-US is allowed by en, and fr-CA by fr
    assert sorted(shape["properties"][URIRef(EX + "p")][SH.languageIn]) == ["de", "en-US", "fr-CA"]


def test_a_repeated_single_valued_parameter_warns_and_uses_the_first_value():
    # SHACL allows at most one value for parameters such as sh:maxCount, sh:datatype or sh:pattern
    with pytest.warns(UserWarning, match="several values in one shape, which SHACL does not allow"):
        shape = parse_shape("ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:maxCount 3, 5 ] .")
    assert shape["properties"][URIRef(EX + "p")][SH.maxCount] == Literal(3)


def top_level_shapes(ttl):
    return {str(shape)[len(EX):] for shape in find_independent_node_shapes(parse_turtle(ttl))}


def test_shapes_used_by_other_shapes_are_not_top_level():
    assert top_level_shapes("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:node ex:Node ] ;
            sh:property [ sh:path ex:b ; sh:qualifiedValueShape ex:Qualified ; sh:qualifiedMinCount 1 ] ;
            sh:property ex:NamedPropertyShape ;
            sh:or ( ex:InOr [ sh:property [ sh:path ex:c ; sh:xone ( ex:InNestedXone ) ] ] ) ;
            sh:not ex:Negated .
        ex:NamedPropertyShape a sh:PropertyShape ; sh:path ex:d ; sh:node ex:ViaPropertyShape .
        ex:Node a sh:NodeShape . ex:Qualified a sh:NodeShape . ex:InOr a sh:NodeShape .
        ex:InNestedXone a sh:NodeShape . ex:Negated a sh:NodeShape . ex:ViaPropertyShape a sh:NodeShape .
    """) == {"S"}


UNTYPED_SHAPES = """
    ex:Targeted sh:targetClass ex:C .
    ex:WithProperties
        sh:property [ sh:path ex:a ; sh:node ex:Node ; sh:qualifiedValueShape ex:Qualified ; sh:qualifiedMinCount 1 ] ;
        sh:or ( ex:InOr [ sh:property [ sh:path ex:b ] ] ) ; sh:not ex:Negated .
    ex:WithANode sh:node ex:NodeOfTheShape .
    ex:PropertyShapeWithATarget sh:targetClass ex:C ; sh:path ex:c .
    ex:NotAShape ex:p ex:q .
    [ sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:node [ sh:property [ sh:path ex:e ] ] ] ] .
"""


def test_shapes_without_a_type_are_found():
    # SHACL does not require "a sh:NodeShape": the subjects of targets, sh:property and sh:node, and the values of
    # sh:node, sh:not, sh:qualifiedValueShape and in the lists of sh:and, sh:or and sh:xone are shapes too
    shapes = find_node_shapes(parse_turtle(UNTYPED_SHAPES))
    assert {str(shape)[len(EX):] for shape in shapes if isinstance(shape, URIRef)} == {
        "Targeted", "WithProperties", "Node", "Qualified", "InOr", "Negated", "WithANode", "NodeOfTheShape"}
    # of the blank nodes, the shape with a target and the shape of its sh:node; the one in the sh:or list is a part
    # of the shape that contains it, and the property shapes have sh:path
    assert sum(isinstance(shape, BNode) for shape in shapes) == 2


def test_shapes_without_a_type_are_top_level_unless_used():
    top_level = find_independent_node_shapes(parse_turtle(UNTYPED_SHAPES))
    assert {str(shape)[len(EX):] for shape in top_level if isinstance(shape, URIRef)} == {
        "Targeted", "WithProperties", "WithANode"}
    assert sum(isinstance(shape, BNode) for shape in top_level) == 1


def test_a_shape_that_is_used_but_not_defined_produces_a_warning():
    with pytest.warns(UserWarning, match=f"The shape {EX}Undefined is used but not defined in the shapes graph"):
        shape = parse_shape("ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:node ex:Undefined ] .", "Undefined")
    assert shape == {}


def test_a_shape_that_uses_only_itself_is_top_level():
    assert top_level_shapes("""
        ex:Person a sh:NodeShape ; sh:property [ sh:path ex:knows ; sh:node ex:Person ] .
        ex:Address a sh:NodeShape ; sh:or ( [ sh:property [ sh:path ex:partOf ; sh:node ex:Address ] ] ) .
    """) == {"Person", "Address"}


def test_one_shape_of_a_cycle_without_a_top_level_shape_is_top_level():
    # each entity of the top-level shape includes entities of the other shapes of the cycle
    assert top_level_shapes("""
        ex:A a sh:NodeShape ; sh:property [ sh:path ex:toB ; sh:node ex:B ] .
        ex:B a sh:NodeShape ; sh:property [ sh:path ex:toA ; sh:node ex:A ] .
    """) == {"A"}
    # a shape that a cycle uses is not top-level, and neither is a cycle used by a top-level shape
    assert top_level_shapes("""
        ex:A a sh:NodeShape .
        ex:Y a sh:NodeShape ; sh:property [ sh:path ex:toZ ; sh:node ex:Z ] ; sh:property [ sh:path ex:a ; sh:node ex:A ] .
        ex:Z a sh:NodeShape ; sh:property [ sh:path ex:toY ; sh:node ex:Y ] .
        ex:Root a sh:NodeShape ; sh:property [ sh:path ex:c ; sh:node ex:C ] .
        ex:C a sh:NodeShape ; sh:property [ sh:path ex:toD ; sh:node ex:D ] .
        ex:D a sh:NodeShape ; sh:property [ sh:path ex:toC ; sh:node ex:C ] .
    """) == {"Y", "Root"}


def test_equals_and_disjoint_keep_the_constraints_of_the_other_property():
    from rdflib import XSD  # imported here: pytest probes module-level objects, and rdflib's XSD warns about that
    shape = parse_shape("""
        ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:equals ex:b ; sh:disjoint ex:c ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ] ;
            sh:property [ sh:path ex:c ; sh:datatype xsd:date ] .
    """)
    assert shape["properties"][URIRef(EX + "b")][SH.datatype] == XSD.integer
    assert shape["properties"][URIRef(EX + "c")][SH.datatype] == XSD.date


def test_equals_and_disjoint_add_the_other_property_if_it_is_not_declared():
    shape = parse_shape("ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:equals ex:b ; sh:disjoint ex:c ] .")
    assert shape["properties"][URIRef(EX + "b")] == {SH.path: URIRef(EX + "b")}
    assert shape["properties"][URIRef(EX + "c")] == {SH.path: URIRef(EX + "c")}
