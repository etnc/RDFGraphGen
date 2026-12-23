"""
Checks of generated values that validation with pySHACL cannot make: the lexical forms of datatypes that pySHACL
does not check, and value ranges of datatypes whose values SPARQL (and pySHACL) cannot compare.
"""
import re
import warnings

import pytest
from rdflib import Graph, Literal, Namespace, URIRef

from support import parse_turtle

from rdf_graph_gen.rdf_graph_generator import generate_graph

EX = Namespace("http://example.org/")
P = EX.p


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


def test_values_of_an_open_pattern_with_fewer_strings_than_values():
    values = generated_values("xsd:anyURI", 'sh:pattern "^(urn:a|urn:b)" ;', count=6, scale=5)
    assert len(values) == 30 and all(re.fullmatch("urn:[ab][a-z0-9]*", str(value)) for value in values), values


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


def strings_that_are_compared(lower, higher="", number=20):
    """The values of ex:p, which must be less than those of ex:q, and the values of ex:q, for each entity."""
    data = generate_graph(parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:p ; {lower} sh:lessThan ex:q ; sh:minCount 1 ] ;
        sh:property [ sh:path ex:q ; {higher} sh:minCount 1 ] ."""), number, seed=1)
    return [({str(value) for value in data.objects(entity, P)}, {str(value) for value in data.objects(entity, EX.q)})
            for entity in set(data.subjects(EX.q))]


@pytest.mark.parametrize("lower, higher", [
    ("", ""),
    ('sh:pattern "^[a-z]{5}$" ;', ""),
    ('sh:pattern "^[0-9]{4}$" ;', 'sh:pattern "^[0-9]{4}$" ;'),
    ("sh:datatype xsd:NCName ;", "sh:datatype xsd:NCName ;"),
    # only a few of the strings of the pattern are possible, so not every attempt finds one
    ("", 'sh:pattern "^[0-9]{4}$" ; sh:maxInclusive "0050" ;'),
])
def test_strings_leave_room_for_the_strings_that_are_less(lower, higher):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        entities = strings_that_are_compared(lower, higher, number=100)
    assert len(entities) == 100 and all(lo and max(lo) < min(hi) for lo, hi in entities)


def test_strings_that_are_less_than_others_vary():
    entities = strings_that_are_compared("", 'sh:hasValue "Vienna" ; sh:maxCount 1 ;')
    # some start like the other value, others do not
    values = {value for lo, _ in entities for value in lo}
    assert len(values) >= 20 and 0 < sum(value.startswith("V") for value in values) < len(values) / 2


@pytest.mark.parametrize("prop, middle", [("p", "a"), ("email", "m")])
def test_strings_that_are_not_compared_do_not_come_last(prop, middle):
    shapes = parse_turtle(f"ex:S a sh:NodeShape ; sh:property [ sh:path ex:{prop} ; sh:minCount 1 ; sh:maxCount 1 ] .")
    values = [str(value) for value in generate_graph(shapes, 50, seed=1).objects(None, EX[prop])]
    assert len(values) == 50 and sum(value < middle for value in values) > 15


@pytest.mark.parametrize("prop, constraint", [
    ("email", 'sh:maxExclusive "M" ;'),
    ("telephone", 'sh:minInclusive "M" ;'),
    ("email", "sh:maxLength 5 ;"),
])
def test_the_default_patterns_are_not_used_if_they_do_not_fit_the_constraints(prop, constraint):
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:{prop} ; {constraint} sh:minCount 1 ; sh:maxCount 1 ] .""")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert len(list(generate_graph(shapes, 5, seed=1).objects(None, EX[prop]))) == 5


@pytest.mark.parametrize("constraints, limits", [
    ('sh:lessThan ex:q ;', "before ''"),
    ('sh:pattern "^[a-z]+$" ; sh:lessThan ex:q ;', "before ''"),
    ('sh:datatype xsd:token ; sh:lessThan ex:q ;', "before ''"),
    ('sh:minInclusive "d" ; sh:maxInclusive "b" ;', "from 'd' and up to 'b'"),
    ('sh:minExclusive "b" ; sh:maxExclusive "b" ;', "after 'b' and before 'b'"),
    ('sh:pattern "^[a-z]{3}$" ; sh:minInclusive "zzzz" ;', "from 'zzzz'"),
    ('sh:minInclusive "abc" ; sh:maxInclusive "abc" ; sh:minLength 5 ;', "from 'abc' and up to 'abc'"),
])
def test_warning_if_no_string_is_within_the_bounds(constraints, limits):
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:p ; {constraints} sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:q ; sh:hasValue "" ; sh:maxCount 1 ] .""")
    with pytest.warns(UserWarning, match=re.escape(f"No new string {limits} (in the order of the characters)")):
        assert not list(generate_graph(shapes, 1, seed=1).objects(None, P))


@pytest.mark.parametrize("datatype", ["", "sh:datatype xsd:token ;"])
def test_one_warning_for_a_value_that_others_must_be_less_than(datatype):
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:p ; sh:lessThan ex:q ; sh:minCount 0 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:q ; {datatype} sh:minInclusive "d" ; sh:maxInclusive "b" ; sh:minCount 1 ; sh:maxCount 1 ] .""")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert not list(generate_graph(shapes, 1, seed=1).objects(None, EX.q))
    assert len([warning for warning in caught if "No new string" in str(warning.message)]) == 1


def test_warning_if_there_are_fewer_strings_within_the_bounds_than_values():
    shapes = parse_turtle("""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:p ; sh:minInclusive "b" ; sh:maxInclusive "b" ; sh:minCount 2 ] .""")
    with pytest.warns(UserWarning, match="No new string from 'b' and up to 'b'"):
        assert list(generate_graph(shapes, 1, seed=1).objects(None, P)) == [Literal("b")]


@pytest.mark.parametrize("constraints", [
    'sh:pattern "^[ab]$" ;', "sh:maxLength 0 ;", 'sh:datatype xsd:token ; sh:pattern "^[ab]$" ;',
])
def test_no_warning_about_bounds_without_bounds(constraints):
    shapes = parse_turtle(f"ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; {constraints} sh:minCount 3 ] .")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert list(generate_graph(shapes, 1, seed=1).objects(None, P))
    assert not [warning for warning in caught if "No new string" in str(warning.message)]


@pytest.mark.parametrize("constraints, form", [
    # nothing is added to the strings of a pattern just because many of them are not within the bounds
    ('sh:pattern "[0-9]{4}" ; sh:maxInclusive "0500" ;', "0[0-5][0-9]{2}"),
    ('sh:datatype xsd:token ; sh:pattern "[0-9]{4}" ; sh:maxInclusive "0500" ;', "0[0-5][0-9]{2}"),
    ('sh:minExclusive "http://example.org/a" ; sh:maxExclusive "http://example.org/b" ; sh:maxLength 21 ;',
     "http://example.org/a[A-Za-z0-9]"),
])
def test_strings_within_narrow_bounds(constraints, form):
    shapes = parse_turtle(f"ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; {constraints} sh:minCount 1 ; sh:maxCount 1 ] .")
    values = [str(value) for value in generate_graph(shapes, 20, seed=1).objects(None, P)]
    assert len(values) == 20 and all(re.fullmatch(form, value) for value in values), values


@pytest.mark.parametrize("constraints, other", [
    ("sh:minInclusive 5 ; sh:maxInclusive 10 ;", ""),
    ("sh:minInclusive true ; sh:maxInclusive false ;", ""),
    ("sh:lessThan ex:q ;", "sh:nodeKind sh:IRI ;"),
])
def test_strings_are_not_compared_with_other_values(constraints, other):
    # the data cannot conform, but generation must not fail
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ;
        sh:property [ sh:path ex:p ; sh:datatype xsd:string ; {constraints} sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:q ; {other} sh:minCount 1 ] .""")
    assert len(list(generate_graph(shapes, 5, seed=1).objects(None, P))) == 5


@pytest.mark.parametrize("constraint, other, form", [
    ("sh:lessThan", "male", "female"),
    ("sh:lessThanOrEquals", "female", "female"),
    ("sh:lessThan", "female", "(?!female|male).*"),
])
def test_realistic_values_that_are_less_than_others(constraint, other, form):
    gender = URIRef("http://schema.org/gender")
    shapes = parse_turtle(f"""ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
        sh:property [ sh:path schema:gender ; {constraint} ex:q ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:q ; sh:hasValue "{other}" ; sh:maxCount 1 ] .""")
    values = [str(value) for value in generate_graph(shapes, 20, seed=1).objects(None, gender)]
    assert len(values) == 20 and all(re.fullmatch(form, value) and value <= other for value in values), values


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
