"""
Checks of generated values that validation with pySHACL cannot make: the lexical forms of datatypes that pySHACL
does not check, and value ranges of datatypes whose values SPARQL (and pySHACL) cannot compare.
"""
import re

import pytest
from rdflib import Graph, Literal, URIRef

from support import parse_turtle

from rdf_graph_gen.rdf_graph_generator import generate_graph

P = URIRef("http://example.org/p")


def generated_values(datatype, constraints="", count=3, scale=20):
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype {datatype} ; {constraints}
        sh:minCount {count} ; sh:maxCount {count} ] .""")
    return list(generate_graph(shapes, scale, seed=1).objects(None, P))


def names_of_datatypes(values):
    return {str(value.datatype).split("#")[-1] for value in values}


NAME = r"[A-Za-z_:][\w.:-]*"
NC_NAME = r"[A-Za-z_][\w.-]*"
NMTOKEN = r"[\w.:-]+"


@pytest.mark.parametrize("datatype, lexical_form", [
    ("xsd:normalizedString", r"[^\r\n\t]*"),
    ("xsd:token", r"(\S+( \S+)*)?"),
    ("xsd:language", r"[a-zA-Z]{1,8}(-[a-zA-Z0-9]{1,8})*"),
    ("xsd:Name", NAME),
    ("xsd:NCName", NC_NAME), ("xsd:ID", NC_NAME), ("xsd:IDREF", NC_NAME), ("xsd:ENTITY", NC_NAME),
    ("xsd:IDREFS", f"{NC_NAME}( {NC_NAME})*"), ("xsd:ENTITIES", f"{NC_NAME}( {NC_NAME})*"),
    ("xsd:NMTOKEN", NMTOKEN), ("xsd:NMTOKENS", f"{NMTOKEN}( {NMTOKEN})*"),
    ("xsd:anyURI", r"[a-zA-Z][a-zA-Z0-9+.-]*:\S+"),
    ("xsd:dayTimeDuration", r"-?P(?=\d|T\d)(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+S)?)?"),
    ("xsd:yearMonthDuration", r"-?P(?=\d)(\d+Y)?(\d+M)?"),
])
def test_values_have_the_lexical_form_of_their_datatype(datatype, lexical_form):
    values = generated_values(datatype)
    assert len(values) == 3 * 20
    for value in values:
        assert value.datatype == URIRef("http://www.w3.org/2001/XMLSchema#" + datatype[len("xsd:"):])
        assert re.fullmatch(lexical_form, str(value)), f"{value!r} is not a valid {datatype}"


@pytest.mark.parametrize("datatype", ["", "sh:datatype xsd:string ;", "sh:datatype xsd:token ;"])
@pytest.mark.parametrize("prop, form", [
    ("email", r"[a-z]{3,10}([._][a-z]{3,10})?[0-9]{0,2}@example\.com"),
    ("telephone", r"(\([0-9]{3}\) |[0-9]{3}-)[0-9]{3}-[0-9]{4}"),
])
def test_values_from_the_default_patterns_are_well_formed(prop, form, datatype):
    # properties named like an e-mail address or a telephone number, without a pattern of their own
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:{prop} ; {datatype} sh:minCount 3 ; sh:maxCount 3 ] .""")
    values = list(generate_graph(shapes, 20, seed=1).objects(None, URIRef(f"http://example.org/{prop}")))
    assert len(values) == 60
    assert all(re.fullmatch(form, str(value)) for value in values), [str(v) for v in values]


@pytest.mark.parametrize("prop", ["emailCount", "telephoneCount"])
@pytest.mark.parametrize("datatype", ["integer", "decimal", "boolean", "date"])
def test_the_default_patterns_are_not_used_for_numbers_dates_and_booleans(prop, datatype):
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:{prop} ; sh:datatype xsd:{datatype} ; sh:minCount 1 ; sh:maxCount 1 ] .""")
    values = list(generate_graph(shapes, 5, seed=1).objects(None, URIRef(f"http://example.org/{prop}")))
    assert len(values) == 5 and names_of_datatypes(values) == {datatype}


@pytest.mark.parametrize("constraints, datatype", [
    ("sh:minInclusive 1 ; sh:maxInclusive 9 ;", "integer"),
    ('sh:minInclusive "1"^^xsd:positiveInteger ; sh:maxInclusive "9"^^xsd:int ;', "integer"),
    ("sh:minInclusive 1 ; sh:maxInclusive 9.5 ;", "decimal"),
    ("sh:minInclusive 1 ; sh:maxInclusive 9.5e0 ;", "double"),
    ('sh:minInclusive "1"^^xsd:float ; sh:maxInclusive "9"^^xsd:float ;', "float"),
    ('sh:minInclusive "2000"^^xsd:gYear ;', "gYear"),
    # decimal numbers only once the whole numbers in the range are used up
    ("sh:minInclusive 0 ; sh:maxInclusive 1 ;", "integer"),
    ("sh:minExclusive 0 ; sh:maxExclusive 1 ;", "decimal"),
    # sh:datatype determines the datatype, not the bounds
    ("sh:datatype xsd:decimal ; sh:minInclusive 1 ; sh:maxInclusive 9 ;", "decimal"),
])
def test_without_a_datatype_the_values_have_the_datatype_of_the_bounds(constraints, datatype):
    shapes = parse_turtle(f"ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; {constraints} sh:minCount 2 ; sh:maxCount 2 ] .")
    values = list(generate_graph(shapes, 10, seed=1).objects(None, P))
    assert len(values) == 20 and names_of_datatypes(values) == {datatype}


@pytest.mark.parametrize("lower, higher, datatype", [
    ("sh:datatype xsd:decimal ; sh:minInclusive 0 ;", "", "decimal"),
    ("sh:datatype xsd:short ; sh:minInclusive 0 ;", "", "short"),
    ("sh:maxInclusive 9 ;", "", "integer"),
    ("sh:maxInclusive 9 ;", "sh:minInclusive 0.5 ;", "decimal"),
])
def test_without_a_datatype_the_greater_values_have_the_datatype_of_the_lower_ones_or_of_their_bounds(lower, higher, datatype):
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:lo ; {lower} sh:lessThan ex:p ; sh:minCount 1 ] ;
        sh:property [ sh:path ex:p ; {higher} sh:minCount 1 ; sh:maxCount 1 ] .""")
    values = list(generate_graph(shapes, 5, seed=1).objects(None, P))
    assert len(values) == 5 and names_of_datatypes(values) == {datatype}


@pytest.mark.parametrize("constraints", ["sh:datatype xsd:integer ;", 'sh:pattern "^[0-9]$" ; sh:datatype xsd:integer ;'])
def test_a_property_that_is_compared_with_strings_gets_values(constraints):
    # no number is less than a string, so the data cannot conform, but generation must not fail
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:p ; {constraints} sh:maxInclusive 9 ; sh:lessThan ex:q ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:q ; sh:datatype xsd:string ; sh:minCount 1 ] .""")
    values = list(generate_graph(shapes, 5, seed=1).objects(None, P))
    assert len(values) == 5 and all(value.toPython() <= 9 for value in values)


def test_values_of_unknown_datatypes_are_typed_strings_with_a_warning():
    with pytest.warns(UserWarning, match="The datatype http://example.org/myType is not supported yet"):
        values = generated_values("ex:myType")
    assert values and all(isinstance(value, Literal) and value.datatype == URIRef("http://example.org/myType")
                          for value in values)


@pytest.mark.parametrize("datatype, constraints, warning", [
    ("xsd:string", 'sh:pattern "^[0-9]{6}$" ; sh:maxLength 3 ;', "No value of the pattern"),
    ("xsd:integer", "sh:minInclusive 1 ; sh:maxInclusive 99 ; sh:minLength 3 ;", "No new integer with a length"),
    ("xsd:anyURI", "sh:maxLength 10 ;", "No http://www.w3.org/2001/XMLSchema#anyURI value with a length"),
    ("xsd:date", "sh:maxLength 8 ;", "No http://www.w3.org/2001/XMLSchema#date value with a length"),
    ("xsd:integer", 'sh:pattern "^[a-z]+$" ;', "No http://www.w3.org/2001/XMLSchema#integer value that matches"),
    # 1 and 0 are booleans, but rdflib writes them as true and false (see the next test)
    ("xsd:boolean", 'sh:pattern "^[01]$" ;', "No http://www.w3.org/2001/XMLSchema#boolean value that matches"),
])
def test_constraints_that_no_value_can_satisfy_produce_a_warning_and_no_value(datatype, constraints, warning):
    with pytest.warns(UserWarning, match=warning):
        assert generated_values(datatype, constraints, count=1, scale=1) == []


def test_discarded_candidates_are_not_logged(caplog):
    # values generated from a pattern that are not valid values of the datatype are discarded; rdflib logs an error
    # with a traceback for each of them unless that is switched off
    with pytest.warns(UserWarning, match="No http://www.w3.org/2001/XMLSchema#integer value that matches"):
        generated_values("xsd:integer", 'sh:pattern "^[a-z]+$" ;', count=1, scale=1)
    assert not [record for record in caplog.records if record.name.startswith("rdflib")]


@pytest.mark.parametrize("constraints, form", [
    # a fixed character, or one of a range, where the pattern is open: random characters are added
    ('sh:pattern "^x"', "x[a-z0-9]{3,8}"),
    ('sh:pattern "x$"', "[a-z0-9]{3,8}x"),
    ('sh:pattern "x"', "[a-z0-9]*x[a-z0-9]*"),
    ('sh:pattern "^[A-Z]"', "[A-Z][a-z0-9]{3,8}"),
    ('sh:pattern "[A-Z]$"', "[a-z0-9]{3,8}[A-Z]"),
    ('sh:pattern "^(ab)"', "ab[a-z0-9]{3,8}"),
    ('sh:pattern "^([0-9]{2}-)"', "[0-9]{2}-[a-z0-9]{3,8}"),
    ('sh:pattern "(-[0-9]{2})$"', "[a-z0-9]{3,8}-[0-9]{2}"),
    ('sh:pattern "^foo\\\\b"', "foo-[a-z0-9]{2,7}"),
    ('sh:pattern "^"', "[a-z0-9]{3,8}"),
    ('sh:pattern "$"', "[a-z0-9]{3,8}"),
    ('sh:pattern "^x" ; sh:datatype xsd:token', "x[a-z0-9]{3,8}"),
    # other patterns can be meant for the whole value
    ('sh:pattern "[0-9]{4}"', "[0-9]{4}"),
    ('sh:pattern "[0-9]"', "[0-9]"),
    ('sh:pattern "^[A-Z]{3}"', "[A-Z]{3}"),
    ('sh:pattern "red|green"', "red|green"),
    ('sh:pattern "^(M|F)"', "M|F"),
    # a dot next to a fixed character is meant as a dot
    ('sh:pattern "^http://example.org/"', r"http://example\.org/[a-z0-9]{3,8}"),
    ('sh:pattern "^[a-z]{2}.example$"', r"[a-z]{2}\.example"),
    ('sh:pattern "^(v1.2|v1.3)$"', r"v1\.[23]"),
    ('sh:pattern "^(a.b|cd)$"', r"a\.b|cd"),
    ('sh:pattern "^[0-9]..$"', "[0-9].."),
    # values of a certain form
    ('sh:pattern "^http" ; sh:datatype xsd:anyURI', "http://example.org/[a-zA-Z0-9]+"),
    ('sh:pattern "^https" ; sh:datatype xsd:anyURI', "https://example.org/[a-z0-9]*"),
    ('sh:pattern "^https://" ; sh:datatype xsd:anyURI', "https://example.org/[a-z0-9]+"),
    ('sh:pattern "^/docs/" ; sh:datatype xsd:anyURI', "/docs/[a-z0-9]{3,8}"),
    ('sh:pattern "^en" ; sh:datatype xsd:language', "en|en-US|en-GB"),
    ('sh:pattern "^ab" ; sh:datatype xsd:hexBinary', "ab([0-9a-f]{2})*"),
    ('sh:pattern "^abc" ; sh:datatype xsd:hexBinary', "abc[0-9a-f]([0-9a-f]{2})*"),
    ('sh:pattern "^[0-9a-f]{4}$" ; sh:datatype xsd:hexBinary', "[0-9a-f]{4}"),
])
def test_values_of_open_patterns(constraints, form):
    shapes = parse_turtle(f"ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; {constraints} ; sh:minCount 1 ; sh:maxCount 1 ] .")
    values = [str(value) for value in generate_graph(shapes, 20, seed=1).objects(None, P)]
    assert len(values) == 20 and all(re.fullmatch(form, value) for value in values), values


def test_values_of_open_patterns_vary():
    def values(pattern):
        shapes = parse_turtle(f'ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:pattern "{pattern}" ; sh:minCount 1 ] .')
        return {str(value) for value in generate_graph(shapes, 30, seed=1).objects(None, P)}
    assert any(re.fullmatch("[a-z0-9]+@[a-z0-9]+", value) for value in values("@"))
    assert len(values("^..$")) > 20  # not only the dots themselves


@pytest.mark.parametrize("pattern, form", [
    # the name of the entity, if it matches the pattern
    ("^http", r"http://example\.org/ns#Entity_[0-9]+"),
    ("example", r"http://example\.org/ns#Entity_[0-9]+"),
    # otherwise an IRI from the pattern: complete, or with the host of the names, or relative to them
    ("^http://data.example.com/", r"http://data\.example\.com/[a-z0-9]{3,8}"),
    ("^urn:isbn:", "urn:isbn:[a-z0-9]{3,8}"),
    ("^https", r"https://example\.org/[a-z0-9]*"),
    ("^https://www", r"https://www[a-z0-9]{3,8}"),
    ("/id/[0-9]{3}$", r"http://example\.org/id/[0-9]{3}"),
    ("Q[0-9]{3}$", r"http://example\.org/Q[0-9]{3}"),
])
def test_iris_of_open_patterns(pattern, form):
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ; sh:pattern "{pattern}" ; sh:minCount 1 ; sh:maxCount 1 ] .""")
    values = list(generate_graph(shapes, 20, seed=1).objects(None, P))
    assert len(values) == 20 and all(re.fullmatch(form, str(value)) for value in values), values


def test_values_from_a_pattern_still_match_it_when_the_data_is_read_again():
    # rdflib normalizes lexical forms when it reads data (e.g. 04821 becomes 4821), so values from a pattern must
    # be in canonical form
    shapes = parse_turtle("""ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
        sh:pattern "^[0-9]{5}$" ; sh:minCount 3 ; sh:maxCount 3 ] .""")
    data = generate_graph(shapes, 30, seed=1).serialize(format="turtle")
    values = list(Graph().parse(data=data, format="turtle").objects(None, P))
    assert len(values) == 90 and all(re.fullmatch("[0-9]{5}", str(value)) for value in values)


@pytest.mark.parametrize("datatype, minimum, maximum", [
    ("gYear", "1999", "2001"),
    ("gYearMonth", "1999-11", "2000-02"),
    ("gMonth", "--11", "--12"),
    ("gDay", "---29", "---31"),
    ("gMonthDay", "--02-28", "--03-01"),
])
def test_gregorian_values_are_within_their_bounds(datatype, minimum, maximum):
    # SPARQL (and pySHACL) cannot compare values of these datatypes, so no value conforms to a range of them. Their
    # lexical forms have a fixed width, so they compare as strings.
    values = generated_values(f"xsd:{datatype}", f"""sh:minInclusive "{minimum}"^^xsd:{datatype} ;
        sh:maxInclusive "{maximum}"^^xsd:{datatype} ;""", count=2)
    assert values and all(minimum <= str(value) <= maximum for value in values), values
