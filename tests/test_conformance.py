"""
Conformance tests: data generated from SHACL shapes must conform to those shapes.

Every shapes graph used here is satisfiable, so a non-conforming result is a generator bug. Known bugs are
marked with `known_bug(...)`, which describes the bug.
"""
from pathlib import Path

import pytest
from rdflib import URIRef

from support import (REPO_ROOT, assert_conforms, generate, generate_and_validate, known_bug, load_shapes,
                     validator_bug)

from rdf_graph_gen.value_generators import dataset_dictionary


# --- The shapes shipped with the repository: experiment suite (paper, Table 1) and examples -------------------------

# Every shapes file in these directories is tested, so a new example cannot be added without being tested
SHIPPED_SHAPES = sorted(path.relative_to(REPO_ROOT).as_posix()
                        for directory in ("experiment_suite", "generated_examples/shape_examples")
                        for path in (REPO_ROOT / directory).glob("*.ttl"))


def test_the_shipped_shapes_are_found():
    # the four shapes of the experiment suite and the eight examples (at least): if the files are missing (e.g. from
    # a source distribution), the test below would silently test nothing
    assert len(SHIPPED_SHAPES) >= 12


@pytest.mark.parametrize("relative_path", SHIPPED_SHAPES, ids=lambda p: Path(p).stem)
def test_shipped_shapes(relative_path):
    assert_conforms(generate_and_validate(path=REPO_ROOT / relative_path))


@pytest.mark.parametrize("relative_path", SHIPPED_SHAPES, ids=lambda p: Path(p).stem)
def test_shipped_shapes_with_closure(relative_path):
    assert_conforms(generate_and_validate(path=REPO_ROOT / relative_path, close=True))


@pytest.mark.parametrize("relative_path", SHIPPED_SHAPES, ids=lambda p: Path(p).stem)
def test_shipped_shapes_with_reuse(relative_path):
    assert_conforms(generate_and_validate(path=REPO_ROOT / relative_path, reuse=0.5))


# --- sh:datatype ----------------------------------------------------------------------------------------------------

DATATYPES = [
    "xsd:string", "xsd:boolean",
    # numbers; a value outside the value range of the datatype (e.g. 300 for xsd:byte) does not conform
    "xsd:integer", "xsd:decimal", "xsd:double", "xsd:float",
    "xsd:long", "xsd:int", "xsd:short", "xsd:byte",
    "xsd:nonNegativeInteger", "xsd:positiveInteger", "xsd:nonPositiveInteger", "xsd:negativeInteger",
    "xsd:unsignedLong", "xsd:unsignedInt", "xsd:unsignedShort", "xsd:unsignedByte",
    # dates, times and durations
    "xsd:date", "xsd:dateTime", "xsd:dateTimeStamp", "xsd:time",
    "xsd:gYear", "xsd:gYearMonth", "xsd:gMonth", "xsd:gDay", "xsd:gMonthDay",
    "xsd:duration", "xsd:dayTimeDuration", "xsd:yearMonthDuration",
    # strings of a certain form (pySHACL does not check the form of most of them, see test_values.py), binary data
    "xsd:normalizedString", "xsd:token", "xsd:language", "xsd:Name", "xsd:NCName", "xsd:NMTOKEN", "xsd:NMTOKENS",
    "xsd:ID", "xsd:IDREF", "xsd:IDREFS", "xsd:ENTITY", "xsd:ENTITIES", "xsd:anyURI",
    "rdf:XMLLiteral", "rdf:HTML", "rdf:JSON",
    "xsd:hexBinary", "xsd:base64Binary",
    # strings with a language tag
    "rdf:langString",
]


@pytest.mark.parametrize("datatype", DATATYPES)
def test_datatype(datatype):
    assert_conforms(generate_and_validate(f"""
        ex:S a sh:NodeShape ; sh:property [ sh:path ex:value ; sh:datatype {datatype} ; sh:minCount 1 ; sh:maxCount 3 ] .
    """))


# --- Individual constraint components and combinations -------------------------------------------------------------

def case(name, shapes, *marks):
    return pytest.param(shapes, id=name, marks=marks)


# pySHACL warns when it validates recursive shapes (their semantics is not defined by the SHACL specification)
IGNORE_RECURSION_WARNING = pytest.mark.filterwarnings("ignore:Warning, A Recursive Shape")

CASES = [
    # cardinality, value ranges, strings
    case("cardinality", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 2 ; sh:maxCount 4 ] ."),
    case("string-length", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minLength 5 ; sh:maxLength 8 ] ."),
    case("pattern", 'ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:pattern "^[A-Z]{3}-[0-9]{4}$" ] .'),
    case("integer-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:minInclusive 10 ; sh:maxExclusive 20 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("date-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:date ;
            sh:minInclusive "2020-01-01"^^xsd:date ; sh:maxInclusive "2020-12-31"^^xsd:date ] ."""),
    case("date-range-exclusive", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:date ;
            sh:minExclusive "2020-02-27"^^xsd:date ; sh:maxExclusive "2020-03-02"^^xsd:date ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("dateTime-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:dateTime ;
            sh:minExclusive "2024-03-01T12:00:00"^^xsd:dateTime ; sh:maxInclusive "2024-03-01T12:00:03"^^xsd:dateTime ;
            sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("dateTime-range-with-time-zones", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:dateTime ;
            sh:minInclusive "2024-03-01T12:00:00+01:00"^^xsd:dateTime ; sh:maxInclusive "2024-03-01T11:00:02Z"^^xsd:dateTime ;
            sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("time-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:time ;
            sh:minInclusive "23:59:57"^^xsd:time ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("dayTimeDuration-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:dayTimeDuration ;
            sh:minInclusive "PT1H"^^xsd:dayTimeDuration ; sh:maxExclusive "PT1H0M3S"^^xsd:dayTimeDuration ;
            sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("yearMonthDuration-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:yearMonthDuration ;
            sh:minExclusive "P1Y"^^xsd:yearMonthDuration ; sh:maxInclusive "P1Y3M"^^xsd:yearMonthDuration ;
            sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("negative-duration-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:duration ;
            sh:maxInclusive "-P1D"^^xsd:duration ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("anyURI-with-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:anyURI ;
            sh:pattern "^https://example[.]org/[a-z]{5}$" ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("in", 'ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:in ("a" "b" "c") ; sh:minCount 1 ; sh:maxCount 2 ] .'),
    case("hasValue", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:hasValue ex:v ; sh:minCount 1 ] ."),
    case("hasValue-with-several-values", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:hasValue ex:v1, ex:v2 ] ."),

    # sh:minLength and sh:maxLength: the length of the lexical form of any value
    case("pattern-with-length", 'ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:pattern "^[a-z]+$" ; sh:maxLength 3 ] .'),
    # sh:pattern has to match only a part of a value, so a pattern without ^ or $ allows other characters there
    case("pattern-for-the-beginning", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:pattern "^x" ; sh:minCount 3 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:q ; sh:pattern "^[A-Z]" ; sh:minCount 30 ; sh:maxCount 30 ] ;
            sh:property [ sh:path ex:r ; sh:pattern "^(INV-)" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("pattern-for-the-end", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:pattern "x$" ; sh:minCount 3 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:q ; sh:pattern "[.]pdf$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("pattern-for-a-part", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:pattern "@" ; sh:minCount 3 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:q ; sh:pattern "" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("pattern-with-fewer-strings-than-values", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:pattern "^(red|green)" ; sh:minCount 4 ; sh:maxCount 4 ] ;
            sh:property [ sh:path ex:q ; sh:pattern "^a|b$" ; sh:minCount 4 ; sh:maxCount 4 ] ;
            sh:property [ sh:path ex:r ; sh:pattern "(red|green)$" ; sh:minCount 4 ; sh:maxCount 4 ] ;
            sh:property [ sh:path ex:s ; sh:datatype xsd:token ; sh:pattern "^(red|green)" ; sh:minCount 4 ; sh:maxCount 4 ] ."""),
    case("pattern-at-a-word-boundary", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:pattern "^foo\\\\b" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("pattern-for-the-beginning-with-length", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:pattern "^x" ; sh:minLength 12 ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:q ; sh:pattern "^x" ; sh:maxLength 3 ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:r ; sh:pattern "^[A-Z]{3}" ; sh:minLength 5 ; sh:maxLength 5 ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:s ; sh:pattern "[0-9]{3}$" ; sh:minLength 5 ; sh:maxLength 5 ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:t ; sh:pattern "^x" ; sh:maxLength 1 ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:u ; sh:pattern "x[a-z]+y" ; sh:maxLength 4 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("pattern-with-a-dot", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:pattern "^a.b$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("pattern-for-the-beginning-with-language-tags", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:pattern "^x" ; sh:languageIn ( "en" ) ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("default-email-pattern-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:email ;
            sh:maxLength 20 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),

    # realistic values (e.g. names from the name lists) satisfy the constraints of the property
    case("realistic-name-with-a-maximum-length", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:maxLength 5 ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("realistic-name-with-a-pattern", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:pattern "^A" ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("realistic-name-with-sh-not", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:not [ sh:pattern "^[A-M]" ] ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("realistic-email-with-a-pattern", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path schema:familyName ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path schema:email ; sh:pattern "^[a-z]+@uni[.]edu$" ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("several-realistic-names", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    # no datatype is guessed from the name of a property with a pattern (e.g. ...Number, ...Date)
    case("number-in-the-name-of-a-property-with-a-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:phoneNumber ;
            sh:pattern "^[0-9]{3}-[0-9]{4}$" ; sh:minCount 1 ] ."""),
    case("date-in-the-name-of-a-property-with-a-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:birthDate ;
            sh:pattern "^[0-9]{2}/[0-9]{2}/[0-9]{4}$" ; sh:minCount 1 ] ."""),
    case("pattern-with-minimum-and-maximum-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:string ;
            sh:pattern "^[a-z]*$" ; sh:minLength 4 ; sh:maxLength 5 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("string-with-maximum-length-zero", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:string ;
            sh:maxLength 0 ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("integer-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:minLength 6 ; sh:maxLength 12 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("negative-integer-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:minInclusive -50 ; sh:maxInclusive -5 ; sh:maxLength 2 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("decimal-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:decimal ;
            sh:maxLength 4 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("boolean-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:boolean ;
            sh:maxLength 4 ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("anyURI-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:anyURI ;
            sh:maxLength 24 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("language-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:language ;
            sh:minLength 5 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("hexBinary-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:hexBinary ;
            sh:minLength 4 ; sh:maxLength 6 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("base64Binary-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:base64Binary ;
            sh:maxLength 8 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),

    # sh:pattern: the lexical form of any value matches it
    case("integer-with-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:pattern "^[0-9]{5}$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("integer-with-a-loose-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:pattern "^[0-9]+$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("integer-with-pattern-and-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:pattern "^[1-9][0-9]{4}$" ; sh:minInclusive 10000 ; sh:maxInclusive 19999 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("byte-with-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:byte ;
            sh:pattern "^[0-9]{3}$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("decimal-with-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:decimal ;
            sh:pattern "^[0-9]{3}[.]5$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("date-with-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:date ;
            sh:pattern "^2021-0[1-6]-1[0-9]$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("gYear-with-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:gYear ;
            sh:pattern "^19[0-9]{2}$" ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("boolean-with-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:boolean ;
            sh:pattern "^t" ; sh:minCount 1 ; sh:maxCount 1 ] ."""),

    case("decimal-range-with-zero-bound", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:decimal ;
            sh:minInclusive -5 ; sh:maxInclusive 0 ] ."""),
    case("decimal-range-exclusive", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:decimal ;
            sh:minExclusive 0.1 ; sh:maxExclusive 0.2 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("decimal-range-narrower-than-two-decimal-places", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:datatype xsd:decimal ; sh:minExclusive 0.001 ; sh:maxExclusive 0.002 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("double-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:double ;
            sh:minInclusive -1.5 ; sh:maxInclusive 1.5 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("integer-range-with-decimal-bounds", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:minInclusive 1.5 ; sh:maxInclusive 3.5 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("byte-with-a-lower-bound", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:byte ;
            sh:minInclusive 100 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),

    # with a pattern for the beginning or the end only, a part of a usual value completes the value
    case("numbers-with-a-pattern-for-one-end", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:datatype xsd:integer ; sh:pattern "^9" ; sh:minCount 4 ; sh:maxCount 4 ] ;
            sh:property [ sh:path ex:q ; sh:datatype xsd:integer ; sh:pattern "7$" ; sh:minCount 8 ; sh:maxCount 8 ] ;
            sh:property [ sh:path ex:r ; sh:datatype xsd:decimal ; sh:pattern "^9" ; sh:minCount 4 ; sh:maxCount 4 ] ;
            sh:property [ sh:path ex:s ; sh:datatype xsd:integer ; sh:pattern "^-99" ; sh:minCount 4 ; sh:maxCount 4 ] ;
            sh:property [ sh:path ex:t ; sh:datatype xsd:integer ; sh:pattern "77$" ; sh:minCount 4 ; sh:maxCount 4 ] ."""),
    case("dates-with-a-pattern-for-one-end", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:datatype xsd:date ; sh:pattern "^2021" ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:q ; sh:datatype xsd:date ; sh:pattern "-31$" ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:r ; sh:datatype xsd:dateTime ; sh:pattern "^2021-0" ; sh:minCount 2 ; sh:maxCount 2 ] ."""),

    # value ranges without sh:datatype: the bounds determine the datatype (strings cannot be compared with them)
    case("range-of-integers-without-datatype", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:minInclusive 1 ; sh:maxInclusive 9 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("range-with-one-bound-without-datatype", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:minInclusive 0 ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:maxExclusive 5.5 ; sh:minCount 1 ] ."""),
    case("range-with-bounds-of-two-datatypes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:minInclusive 1 ; sh:maxInclusive 1.5 ; sh:minCount 3 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:q ; sh:minInclusive 0.5 ; sh:maxInclusive 1.5e0 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("range-without-a-whole-number", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:minExclusive 0 ; sh:maxExclusive 1 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("range-with-too-few-whole-numbers", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:minInclusive 0 ; sh:maxInclusive 1 ; sh:minCount 4 ; sh:maxCount 4 ] ."""),
    case("range-with-infinity-as-a-bound", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:minInclusive 0 ; sh:maxInclusive "INF"^^xsd:double ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:datatype xsd:float ; sh:minInclusive "-INF"^^xsd:float ; sh:minCount 1 ] ."""),
    case("ranges-of-dates-and-times-without-datatype", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:day ; sh:minInclusive "2020-01-01"^^xsd:date ; sh:maxInclusive "2020-01-03"^^xsd:date ;
                          sh:minCount 3 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:moment ; sh:minExclusive "2020-01-01T00:00:00Z"^^xsd:dateTime ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hour ; sh:maxInclusive "10:00:00"^^xsd:time ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:duration ; sh:minInclusive "PT1H"^^xsd:dayTimeDuration ; sh:minCount 1 ] ."""),
    case("range-with-a-pattern-without-datatype", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:pattern "^[0-9]{3}$" ; sh:minInclusive 200 ; sh:maxInclusive 299 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("range-with-a-pattern-that-few-numbers-in-it-match", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:pattern "^[0-9]{3}$" ; sh:minInclusive -100000 ; sh:maxInclusive 150 ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    # the bounds take precedence over the values that are usual for the name of a property
    case("range-that-does-not-fit-the-name-of-the-property", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:dateCount ; sh:minInclusive 1 ; sh:maxInclusive 9 ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:number ; sh:minExclusive 0.1 ; sh:maxExclusive 0.9 ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:emailCount ; sh:minInclusive 1 ; sh:maxInclusive 9 ; sh:minCount 1 ] ."""),
    case("ranges-without-datatype-in-lists", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:or ( [ sh:minInclusive 1 ; sh:maxInclusive 9 ] [ sh:minInclusive 20.5 ] ) ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:and ( [ sh:minInclusive 1 ] [ sh:maxInclusive 9.5 ] ) ; sh:minCount 1 ] ."""),
    case("range-without-datatype-in-a-qualified-value-shape", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:qualifiedValueShape [ sh:minInclusive 1 ; sh:maxInclusive 9 ] ; sh:qualifiedMinCount 2 ] ."""),

    # language-tagged strings
    case("languageIn-uniqueLang", 'ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:languageIn ("en" "de") ; sh:uniqueLang true ; sh:minCount 1 ] .'),
    case("languageIn-uniqueLang-with-as-many-values-as-tags", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:languageIn ("en" "de" "fr") ; sh:uniqueLang true ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("languageIn-uniqueLang-with-more-values-allowed-than-tags", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:languageIn ("en" "de") ; sh:uniqueLang true ; sh:minCount 1 ; sh:maxCount 5 ] ."""),
    case("langString-uniqueLang", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype rdf:langString ;
            sh:uniqueLang true ; sh:minCount 4 ; sh:maxCount 4 ] ."""),
    case("langString-with-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype rdf:langString ;
            sh:minLength 3 ; sh:maxLength 6 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("languageIn-on-a-realistic-value", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:languageIn ("de") ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("languageIn-of-two-property-shapes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:languageIn ("en" "de") ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:languageIn ("en-US" "fr") ] ."""),

    # property pairs
    case("lessThan-integers", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:lessThan ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:integer ] ."""),
    case("lessThan-with-a-maximum", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:maxInclusive 10 ; sh:lessThan ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:integer ; sh:minInclusive 100 ; sh:maxInclusive 200 ] ."""),
    case("lessThanOrEquals-integers","""ex:S a sh:NodeShape ; sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:lessThanOrEquals ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:integer ] ."""),
    case("lessThan-dates-is-strict", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:date ; sh:minInclusive "2020-01-01"^^xsd:date ; sh:lessThan ex:hi ;
                          sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:date ; sh:minInclusive "2020-01-03"^^xsd:date ;
                          sh:maxInclusive "2020-01-03"^^xsd:date ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("lessThan-dates-with-a-maximum", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:date ; sh:maxInclusive "2000-01-01"^^xsd:date ; sh:lessThan ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:date ; sh:minInclusive "2020-01-01"^^xsd:date ] ."""),
    case("disjoint", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:datatype xsd:string ; sh:disjoint ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:string ] ."""),
    case("equals-keeps-constraints-of-other-property", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:equals ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minInclusive 5 ; sh:maxInclusive 9 ] ."""),
    case("equals-other-property-declared-first", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minInclusive 5 ; sh:maxInclusive 9 ] ;
            sh:property [ sh:path ex:a ; sh:equals ex:b ] ."""),
    case("equals-with-several-values", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:equals ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("equals-with-several-values-declared-first", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minCount 3 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:a ; sh:equals ex:b ] ."""),
    case("equals-copies-zero", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:equals ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minInclusive 0 ; sh:maxInclusive 0 ] ."""),
    case("equals-with-sh-in", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:in ("x" "y" "z") ; sh:equals ex:b ] ;
            sh:property [ sh:path ex:b ; sh:in ("x" "y" "z") ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("lessThan-leaves-a-valid-range", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:minInclusive 0 ; sh:lessThan ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:integer ; sh:minInclusive 0 ; sh:maxInclusive 1 ] ."""),
    # the other property must not get a value that leaves this one no valid value: ex:hi = 0, or ex:hi < 5
    case("lessThan-leaves-a-valid-range-for-dates", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:date ; sh:minInclusive "2020-01-01"^^xsd:date ; sh:lessThan ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:date ; sh:maxInclusive "2020-01-02"^^xsd:date ] ."""),
    case("lessThanOrEquals-leaves-a-valid-range", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:minInclusive 5 ; sh:lessThanOrEquals ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:integer ; sh:minInclusive 0 ; sh:maxInclusive 5 ] ."""),
    # in a chain, a lower bound rises by one step between integers (or days) per property: ex:a >= 0 gives ex:b >= 1
    # and ex:c >= 2, so ex:c = 1, which leaves no integer for ex:b, is never generated
    case("lessThan-leaves-a-valid-range-in-a-chain", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:minInclusive 0 ; sh:lessThan ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:maxInclusive 2 ; sh:lessThan ex:c ] ;
            sh:property [ sh:path ex:c ; sh:datatype xsd:integer ; sh:maxInclusive 2 ] ."""),
    case("lessThan-leaves-a-valid-range-in-a-chain-of-four", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:minInclusive 0 ; sh:lessThan ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:lessThan ex:c ] ;
            sh:property [ sh:path ex:c ; sh:datatype xsd:integer ; sh:lessThan ex:d ] ;
            sh:property [ sh:path ex:d ; sh:datatype xsd:integer ; sh:maxInclusive 3 ] ."""),
    case("lessThan-leaves-a-valid-range-in-a-chain-of-dates", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:date ; sh:minInclusive "2020-01-01"^^xsd:date ; sh:lessThan ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:date ; sh:lessThan ex:c ] ;
            sh:property [ sh:path ex:c ; sh:datatype xsd:date ; sh:maxInclusive "2020-01-03"^^xsd:date ] ."""),
    case("lessThanOrEquals-and-lessThan-leave-a-valid-range-in-a-chain", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:minExclusive 0 ; sh:lessThanOrEquals ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:lessThan ex:c ] ;
            sh:property [ sh:path ex:c ; sh:datatype xsd:integer ; sh:maxInclusive 2 ] ."""),
    case("lessThan-other-property-not-declared", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:minInclusive 10 ; sh:lessThan ex:hi ] ."""),
    case("lessThan-other-property-declared-without-datatype", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:lessThan ex:hi ] ;
            sh:property [ sh:path ex:hi ; sh:minCount 1 ] ."""),
    # without sh:datatype, the values of the pair get the datatype of the bounds or of the values of either property
    case("lessThan-without-datatypes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:minInclusive 0 ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:maxInclusive 5 ; sh:minCount 1 ] ."""),
    case("lessThan-without-datatypes-leaves-no-whole-number", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:minExclusive 0 ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:maxInclusive 1 ; sh:minCount 1 ] ."""),
    case("lessThan-with-only-a-maximum-without-datatypes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:maxInclusive 9 ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:first ; sh:maxExclusive "2020-01-09"^^xsd:date ; sh:lessThanOrEquals ex:last ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:last ; sh:minCount 1 ] ."""),
    case("lessThan-this-property-without-datatype", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:integer ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:first ; sh:lessThanOrEquals ex:last ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:last ; sh:datatype xsd:date ; sh:minCount 1 ] ."""),
    case("lessThan-in-a-chain-of-dates-without-datatypes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:minInclusive "2020-01-01"^^xsd:date ; sh:lessThan ex:b ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:b ; sh:lessThan ex:c ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:maxInclusive "2020-01-03"^^xsd:date ; sh:minCount 1 ] ."""),
    case("lessThan-in-a-chain-with-only-a-maximum-without-datatypes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:maxInclusive 2 ; sh:lessThan ex:b ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:b ; sh:lessThan ex:c ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:minCount 1 ] ."""),
    # the datatype of this property is not a constraint on the other one
    case("lessThan-other-property-without-a-whole-number-in-its-range", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:int ; sh:minInclusive 0 ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:maxInclusive 0.8 ; sh:minCount 1 ] ."""),
    case("lessThan-other-property-with-another-datatype-in-sh-or", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:or ( [ sh:datatype xsd:decimal ] [ sh:datatype xsd:double ] ) ; sh:minCount 1 ] ."""),
    case("lessThan-other-property-with-another-datatype-in-sh-node", """ex:S a sh:NodeShape ; sh:node ex:T ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:lessThan ex:hi ; sh:minCount 1 ] .
        ex:T a sh:NodeShape ; sh:property [ sh:path ex:hi ; sh:datatype xsd:decimal ; sh:minCount 1 ] ."""),
    # strings are ordered by their characters
    case("lessThan-strings", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:string ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:string ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:first ; sh:lessThanOrEquals ex:last ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:last ; sh:minCount 1 ] ."""),
    case("lessThan-strings-with-several-values", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:lessThan ex:hi ; sh:minCount 5 ] ;
            sh:property [ sh:path ex:hi ; sh:minCount 3 ] ."""),
    case("lessThan-strings-of-other-datatypes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:token ; sh:lessThan ex:b ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:token ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:datatype xsd:anyURI ; sh:lessThan ex:d ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:d ; sh:datatype xsd:anyURI ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:e ; sh:datatype xsd:language ; sh:lessThan ex:f ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:f ; sh:datatype xsd:language ; sh:minCount 1 ] ."""),
    case("lessThan-strings-with-language-tags", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:datatype rdf:langString ; sh:lessThan ex:hi ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:hi ; sh:languageIn ( "en" "de" ) ; sh:minCount 1 ] ."""),
    case("lessThan-strings-with-lengths", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:minLength 5 ; sh:maxLength 5 ; sh:lessThan ex:b ; sh:minCount 3 ] ;
            sh:property [ sh:path ex:b ; sh:maxLength 1 ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:maxLength 1 ; sh:lessThan ex:d ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:d ; sh:minLength 20 ; sh:minCount 1 ] ."""),
    case("lessThan-strings-with-patterns", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:pattern "^INV-[0-9]{4}$" ; sh:lessThan ex:b ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:b ; sh:pattern "^INV-[0-9]{4}$" ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:c ; sh:pattern "^[0-9]" ; sh:lessThan ex:d ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:d ; sh:datatype xsd:token ; sh:pattern "^[0-9]{3}$" ; sh:minCount 1 ] ."""),
    case("lessThan-strings-in-a-chain", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:lessThan ex:b ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:b ; sh:lessThan ex:c ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:c ; sh:lessThanOrEquals ex:d ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:d ; sh:minCount 2 ] ."""),
    case("lessThan-a-given-string", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:lessThan ex:b ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:b ; sh:hasValue "0" ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:lessThan ex:d ; sh:minCount 3 ] ;
            sh:property [ sh:path ex:d ; sh:in ( "New York" "Vienna" ) ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:e ; sh:lessThanOrEquals ex:f ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:f ; sh:hasValue "" ; sh:maxCount 1 ] ."""),
    case("lessThan-realistic-values", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:lessThan schema:familyName ; sh:minCount 1 ] ;
            sh:property [ sh:path schema:familyName ; sh:lessThanOrEquals ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:email ; sh:lessThan ex:telephone ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:telephone ; sh:minCount 1 ] ."""),
    case("value-range-of-strings", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:string ; sh:minInclusive "M" ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:b ; sh:minExclusive "abc" ; sh:maxExclusive "abd" ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:c ; sh:maxInclusive "M" ; sh:pattern "^[A-Z]{3}$" ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:d ; sh:minInclusive "b" ; sh:maxLength 2 ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:e ; sh:datatype xsd:token ; sh:minInclusive "x"^^xsd:token ; sh:minCount 2 ] ;
            sh:property [ sh:path ex:f ; sh:minInclusive "abc" ; sh:maxInclusive "abc" ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:email ; sh:maxInclusive "9" ; sh:minCount 1 ] ."""),
    case("lessThan-strings-with-a-value-range", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:lo ; sh:minInclusive "x" ; sh:lessThan ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:hi ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:first ; sh:minInclusive "b" ; sh:lessThan ex:last ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:last ; sh:maxInclusive "bb" ; sh:minCount 1 ] ."""),
    case("disjoint-keeps-constraints-of-other-property", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:disjoint ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minInclusive 5 ; sh:maxInclusive 9 ] ."""),
    # a property that needs the values of another one is generated after it; generation must always end
    case("disjoint-other-property-declared-first", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minInclusive 1 ; sh:maxInclusive 3 ] ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:minInclusive 1 ; sh:maxInclusive 3 ; sh:disjoint ex:b ] ."""),
    case("equals-other-property-may-be-empty", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:a ; sh:equals ex:b ] ;
            sh:property [ sh:path ex:b ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    case("lessThan-other-property-may-be-empty", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:lessThan ex:b ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    case("postponed-property-keeps-its-cardinality", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:lessThan ex:b ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:b ; sh:datatype xsd:integer ; sh:minInclusive 100 ; sh:maxInclusive 200 ] ."""),
    case("person-dependency-may-be-empty", """ex:S a sh:NodeShape ; sh:targetClass schema:Person ;
            sh:property [ sh:path schema:givenName ; sh:minCount 1 ] ;
            sh:property [ sh:path schema:gender ; sh:minCount 0 ; sh:maxCount 1 ] ."""),

    # shape references and node values
    case("node", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:q ; sh:datatype xsd:integer ; sh:minCount 1 ] ."""),
    # shapes without "a sh:NodeShape", which SHACL does not require
    case("shapes-without-a-type", """ex:S sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:node [ sh:property [ sh:path ex:r ; sh:datatype xsd:integer ; sh:minCount 1 ] ] ;
                          sh:minCount 1 ] ;
            sh:property [ sh:path ex:s ; sh:qualifiedValueShape ex:U ; sh:qualifiedMinCount 1 ] .
            ex:T sh:property [ sh:path ex:t ; sh:datatype xsd:integer ; sh:minCount 1 ] .
            ex:U sh:class ex:D ; sh:property [ sh:path ex:u ; sh:minCount 1 ] ."""),
    case("shape-without-a-type-or-target", "ex:S sh:property [ sh:path ex:p ; sh:datatype xsd:integer ; sh:minCount 1 ] ."),
    case("blank-node-shape-without-a-type", "[ sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ] ."),
    case("nested-property-shape", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:address ; sh:property [ sh:path ex:street ; sh:minCount 1 ] ] ."""),
    case("node-on-node-shape", """ex:S a sh:NodeShape ; sh:node ex:T ; sh:property [ sh:path ex:p ; sh:datatype xsd:string ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:q ; sh:datatype xsd:integer ; sh:minCount 1 ] ."""),
    case("node-on-node-shape-with-class", """ex:S a sh:NodeShape ; sh:node ex:T ; sh:property [ sh:path ex:p ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:class ex:C ; sh:property [ sh:path ex:q ; sh:minCount 1 ] ."""),
    case("node-on-node-shape-transitive", """ex:S a sh:NodeShape ; sh:node ex:T ; sh:property [ sh:path ex:p ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:node ex:U ; sh:property [ sh:path ex:q ; sh:minCount 1 ] .
            ex:U a sh:NodeShape ; sh:property [ sh:path ex:r ; sh:datatype xsd:integer ; sh:minCount 1 ] ."""),
    case("node-on-node-shape-in-a-cycle", """ex:S a sh:NodeShape ; sh:node ex:T ; sh:property [ sh:path ex:p ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:node ex:S ; sh:property [ sh:path ex:q ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("node-in-an-and-branch", """ex:S a sh:NodeShape ; sh:and ( [ sh:node ex:T ] [ sh:property [ sh:path ex:p ; sh:minCount 1 ] ] ) .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:q ; sh:datatype xsd:integer ; sh:minCount 1 ] ."""),
    case("two-nodes-on-one-property", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:node ex:T, ex:U ; sh:minCount 2 ; sh:maxCount 2 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:t ; sh:minCount 1 ] .
            ex:U a sh:NodeShape ; sh:property [ sh:path ex:u ; sh:minCount 1 ] ."""),
    case("two-nodes-on-one-property-with-the-same-path", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:node ex:T, ex:U ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:age ; sh:datatype xsd:integer ; sh:minInclusive 18 ; sh:minCount 1 ] .
            ex:U a sh:NodeShape ; sh:property [ sh:path ex:age ; sh:maxInclusive 30 ; sh:maxCount 1 ] ."""),
    case("node-and-nested-properties-on-one-property", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:node ex:T ; sh:minCount 1 ; sh:property [ sh:path ex:extra ; sh:minCount 1 ] ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:t ; sh:minCount 1 ] ."""),
    case("two-nodes-on-one-property-in-two-property-shapes", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:node ex:U ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:t ; sh:minCount 1 ] .
            ex:U a sh:NodeShape ; sh:class ex:C ."""),
    case("several-classes-on-node-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:Thing ; sh:class ex:A, ex:B ;
            sh:property [ sh:path ex:p ] ."""),
    case("class-on-property", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:class ex:Person ; sh:minCount 1 ] ."),
    case("class-on-property-with-node", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:author ; sh:node ex:T ; sh:class ex:Person ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("class-on-property-with-in", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:in ( ex:alice ex:bob ) ; sh:class ex:Person ; sh:minCount 1 ] ."""),
    case("class-on-property-with-nested-properties", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:class ex:Person ; sh:minCount 2 ; sh:maxCount 2 ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ] ."""),
    case("node-shape-without-properties", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:class ex:C ."""),
    case("nodeKind-IRI", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ; sh:minCount 1 ] ."),
    case("nodeKind-BlankNode", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:BlankNode ; sh:minCount 1 ] ."),
    case("nodeKind-BlankNodeOrIRI", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:BlankNodeOrIRI ;
            sh:minCount 1 ] ."""),
    case("nodeKind-Literal", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:Literal ; sh:minCount 1 ] ."),
    case("nodeKind-IRIOrLiteral", "ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:IRIOrLiteral ; sh:minCount 1 ] ."),
    case("nodeKind-IRI-with-class", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ;
            sh:class ex:Person ; sh:minCount 1 ] ."""),
    case("nodeKind-IRI-with-nested-properties", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ;
            sh:minCount 1 ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ] ."""),
    case("nodeKind-IRI-with-in", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ;
            sh:in ( "x" ex:a "y" ) ; sh:minCount 1 ] ."""),
    case("nodeKind-BlankNode-with-node", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:BlankNode ;
            sh:node ex:T ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("nodeKind-BlankNode-on-node-shape", """ex:S a sh:NodeShape ; sh:nodeKind sh:BlankNode ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ] ."""),
    case("nodeKind-IRI-on-node-shape-used-as-blank-node", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:node ex:T ; sh:nodeKind sh:BlankNodeOrIRI ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:nodeKind sh:IRI ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    # sh:pattern and lengths apply to the text of IRIs (and never hold for blank nodes)
    case("iri-values-with-a-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ;
            sh:pattern "^https://www[.]wikidata[.]org/entity/Q[1-9][0-9]{0,5}$" ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("iri-values-with-a-maximum-length", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ;
            sh:maxLength 30 ; sh:minCount 1 ] ."""),
    case("iri-values-with-a-pattern-for-the-beginning", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ; sh:pattern "^https" ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:q ; sh:nodeKind sh:IRI ; sh:pattern "^urn:isbn:" ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:r ; sh:nodeKind sh:IRI ; sh:pattern "^http://data.example.com/" ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("iri-values-with-a-pattern-for-the-end", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ; sh:pattern "/id/[0-9]+$" ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:q ; sh:nodeKind sh:IRI ; sh:pattern "/doc/" ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("instances-of-a-class-with-a-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:class ex:Person ;
            sh:pattern "^https://people[.]example[.]com/[a-z]{6}$" ; sh:minCount 1 ] ."""),
    case("entities-of-sh-node-with-a-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:node ex:T ;
            sh:pattern "^https://t[.]example[.]com/[0-9]{6}$" ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("node-shape-with-a-pattern", """ex:S a sh:NodeShape ; sh:pattern "^https://s[.]example[.]com/[a-z0-9]{8}$" ;
            sh:property [ sh:path ex:q ; sh:minCount 1 ] ."""),
    case("two-shapes-targeting-one-class", """ex:A a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ] .
            ex:B a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:q ; sh:minCount 1 ] ."""),
    # every instance of a class conforms to the shapes that target the class
    case("class-on-property-with-a-shape-for-the-class", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:minCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("class-and-node-on-property-with-a-shape-for-the-class", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:author ; sh:node ex:T ; sh:class ex:Person ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:t ; sh:minCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    # a shape that is also a class targets its instances (an implicit class target)
    case("class-on-property-with-a-shape-that-is-the-class", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:minCount 1 ] .
            ex:Person a rdfs:Class, sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("class-on-property-with-a-shape-typed-with-a-subclass-of-rdfs-class", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:minCount 1 ] .
            ex:Kind rdfs:subClassOf rdfs:Class .
            ex:Person a ex:Kind ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("class-of-a-node-shape-with-a-shape-for-the-class", """ex:S a sh:NodeShape ; sh:class ex:Person ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("shape-for-a-class-that-adds-another-class", """ex:S a sh:NodeShape ; sh:targetClass ex:Student ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ] .
            ex:StudentShape a sh:NodeShape ; sh:targetClass ex:Student ; sh:class ex:Person .
            ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    # every subject or object of a predicate conforms to the shapes that target the subjects or objects of it
    case("objects-of-a-predicate", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:minCount 1 ; sh:maxCount 2 ] .
            ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ] ."""),
    case("subjects-of-a-predicate", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:review ; sh:minCount 1 ] .
            ex:ReviewedShape a sh:NodeShape ; sh:targetSubjectsOf ex:review ;
            sh:property [ sh:path ex:rating ; sh:datatype xsd:integer ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("subjects-of-a-predicate-in-sh-or", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:or ( [ sh:path ex:review ; sh:minCount 1 ] [ sh:path ex:score ; sh:minCount 1 ] ) .
            ex:ReviewedShape a sh:NodeShape ; sh:targetSubjectsOf ex:review ;
            sh:property [ sh:path ex:rating ; sh:datatype xsd:integer ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("subjects-of-rdf-type", """ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:minCount 1 ] .
            ex:TypedShape a sh:NodeShape ; sh:targetSubjectsOf rdf:type ; sh:property [ sh:path ex:label ; sh:minCount 1 ] ."""),
    case("objects-of-a-predicate-with-sh-node", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:node ex:PersonShape ; sh:minCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
            ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ; sh:property [ sh:path ex:email ; sh:minCount 1 ] ."""),
    case("objects-of-a-predicate-with-sh-node-with-sh-xone", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:node ex:PersonShape ; sh:minCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:xone ( [ sh:path ex:name ; sh:minCount 1 ] [ sh:path ex:alias ; sh:minCount 1 ] ) .
            ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ; sh:property [ sh:path ex:email ; sh:minCount 1 ] ."""),
    case("objects-of-a-predicate-with-sh-class", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:minCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
            ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ; sh:property [ sh:path ex:email ; sh:minCount 1 ] ."""),
    # with closure, the editor of a book is not its author: the editor need not conform to the shape of the authors
    case("objects-of-a-predicate-and-another-property-with-the-class", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:editor ; sh:class ex:Person ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:minCount 1 ; sh:maxCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
            ex:AuthorShape a sh:NodeShape ; sh:targetObjectsOf ex:author ; sh:property [ sh:path ex:email ; sh:minCount 1 ] ."""),
    case("objects-of-a-predicate-of-a-nested-value", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path ex:publisher ; sh:minCount 1 ; sh:property [ sh:path ex:address ; sh:minCount 1 ] ] .
            ex:AddressShape a sh:NodeShape ; sh:targetObjectsOf ex:address ; sh:property [ sh:path ex:city ; sh:minCount 1 ] ."""),
    case("subjects-of-an-inverse-path", """ex:BookShape a sh:NodeShape ; sh:targetClass ex:Book ;
            sh:property [ sh:path [ sh:inversePath ex:wrote ] ; sh:minCount 1 ; sh:maxCount 2 ] .
            ex:WriterShape a sh:NodeShape ; sh:targetSubjectsOf ex:wrote ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("ends-of-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:targetObjectsOf ex:b ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
            ex:U a sh:NodeShape ; sh:targetSubjectsOf ex:a ; sh:property [ sh:path ex:code ; sh:minCount 1 ] ."""),
    case("recursion-through-the-objects-of-a-predicate", """ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:minCount 1 ; sh:maxCount 2 ] .
            ex:KnownShape a sh:NodeShape ; sh:targetObjectsOf ex:knows ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] ; sh:property [ sh:path ex:knows ; sh:minCount 1 ] ."""),
    # the shape of the ages has no entities of its own (IRIs, which are not numbers): its focus nodes are the ages
    case("objects-of-a-predicate-with-literal-values", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:age ; sh:datatype xsd:integer ; sh:minCount 1 ] .
            ex:AgeShape a sh:NodeShape ; sh:targetObjectsOf ex:age ; sh:minInclusive 18 ; sh:maxInclusive 99 ."""),
    # no other shape has these predicates: the entities of the shapes get triples with them
    case("subjects-of-a-predicate-that-no-other-shape-has", """ex:S a sh:NodeShape ; sh:targetSubjectsOf ex:p ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:targetObjectsOf ex:p ; sh:property [ sh:path ex:code ; sh:minCount 1 ] ."""),
    case("objects-of-a-predicate-that-no-other-shape-has", """ex:S a sh:NodeShape ; sh:targetObjectsOf ex:p ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:targetSubjectsOf ex:p ; sh:property [ sh:path ex:code ; sh:minCount 1 ] ."""),
    case("recursion-through-a-class", """ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:Person ; sh:minCount 1 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    case("optional-recursion", """ex:A a sh:NodeShape ; sh:property [ sh:path ex:toB ; sh:node ex:B ; sh:minCount 0 ; sh:maxCount 1 ] .
            ex:B a sh:NodeShape ; sh:property [ sh:path ex:toA ; sh:node ex:A ; sh:minCount 0 ; sh:maxCount 1 ] .
            ex:Root a sh:NodeShape ; sh:property [ sh:path ex:r ; sh:node ex:A ] .""",
         IGNORE_RECURSION_WARNING),
    case("required-recursion", """ex:A a sh:NodeShape ; sh:property [ sh:path ex:toB ; sh:node ex:B ; sh:minCount 1 ] .
            ex:B a sh:NodeShape ; sh:property [ sh:path ex:toA ; sh:node ex:A ; sh:minCount 1 ] .
            ex:Root a sh:NodeShape ; sh:property [ sh:path ex:r ; sh:node ex:A ] .""",
         IGNORE_RECURSION_WARNING),
    case("optional-self-recursion", """ex:Root a sh:NodeShape ; sh:property [ sh:path ex:person ; sh:node ex:P ; sh:minCount 1 ] .
            ex:P a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ; sh:maxCount 1 ] ;
                sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount 0 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    case("required-self-recursion", """ex:Root a sh:NodeShape ; sh:property [ sh:path ex:person ; sh:node ex:P ; sh:minCount 1 ] .
            ex:P a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ; sh:maxCount 1 ] ;
                sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount 1 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    case("required-self-recursion-with-more-values-than-earlier-entities", """ex:Root a sh:NodeShape ;
                sh:property [ sh:path ex:person ; sh:node ex:P ; sh:minCount 1 ] .
            ex:P a sh:NodeShape ; sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount 3 ; sh:maxCount 3 ] .""",
         IGNORE_RECURSION_WARNING),
    case("self-recursive-shape", """ex:P a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:datatype xsd:string ] ;
            sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount 0 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    # at the recursion limit, an earlier entity that is used as a value gets a value of its property with the reverse
    # path, so only one with room for it under sh:maxCount is used (or a new entity is generated)
    case("recursion-with-a-maximum-on-the-reverse-path", """ex:P a sh:NodeShape ;
            sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:knows ] ; sh:minCount 1 ; sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-with-a-maximum-on-a-path-with-the-reverse-path-as-an-alternative", """ex:P a sh:NodeShape ;
            sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( [ sh:inversePath ex:knows ] ex:likes ) ] ; sh:minCount 1 ;
                          sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-a-path-with-the-reverse-path-as-an-alternative", """ex:P a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path [ sh:alternativePath ( ex:knows [ sh:inversePath ex:knows ] ) ] ; sh:node ex:P ;
                          sh:minCount 2 ; sh:maxCount 3 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-an-alternative-whose-values-are-targeted", """ex:T a sh:NodeShape ; sh:targetClass ex:C ;
            sh:targetObjectsOf ex:b ; sh:property [ sh:path ex:a ; sh:maxCount 0 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:nodeKind sh:IRI ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-links-with-two-ends", """ex:Corner a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:class ex:Link ; sh:minCount 3 ] .
            ex:TwoEnds a sh:NodeShape ; sh:property [ sh:path ex:end ; sh:class ex:Resource ; sh:minCount 2 ;
                                                      sh:maxCount 2 ; sh:node ex:Corner ] .
            ex:Mesh a sh:NodeShape ; sh:targetClass ex:Resource ;
            sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:class ex:Link ; sh:nodeKind sh:IRI ; sh:minCount 3 ;
                          sh:node ex:TwoEnds ] ."""),
    case("required-self-recursive-shape", """ex:P a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:node ex:P ; sh:minCount 1 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-without-a-top-level-shape", """ex:A a sh:NodeShape ; sh:property [ sh:path ex:toB ; sh:node ex:B ; sh:minCount 1 ] .
            ex:B a sh:NodeShape ; sh:property [ sh:path ex:toA ; sh:node ex:A ; sh:minCount 0 ; sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),

    # property paths
    case("sequence-path", "ex:S a sh:NodeShape ; sh:property [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ] ."),
    case("sequence-path-of-three-predicates", "ex:S a sh:NodeShape ; sh:property [ sh:path ( ex:a ex:b ex:c ) ; sh:minCount 1 ] ."),
    case("sequence-path-with-value-constraints", """ex:S a sh:NodeShape ; sh:property [ sh:path ( ex:address ex:postalCode ) ;
            sh:datatype xsd:integer ; sh:minInclusive 1000 ; sh:maxInclusive 9999 ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("sequence-path-with-distinct-values", """ex:S a sh:NodeShape ; sh:property [ sh:path ( ex:a ex:b ) ;
            sh:in ("x" "y") ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("sequence-path-to-a-node-shape", """ex:S a sh:NodeShape ; sh:property [ sh:path ( ex:a ex:b ) ; sh:node ex:T ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:q ; sh:datatype xsd:integer ; sh:minCount 1 ] ."""),
    case("sequence-path-in-a-branch", """ex:S a sh:NodeShape ;
            sh:xone ( [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ] [ sh:path ex:c ; sh:minCount 1 ] ) ."""),
    case("inverse-path", "ex:S a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 1 ] ."),
    case("inverse-path-to-a-node-shape", """ex:PersonShape a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:author ] ; sh:node ex:BookShape ; sh:minCount 1 ; sh:maxCount 3 ] .
            ex:BookShape a sh:NodeShape ; sh:property [ sh:path ex:title ; sh:datatype xsd:string ; sh:minCount 1 ] ."""),
    case("inverse-path-with-sh-in", """ex:S a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:member ] ;
            sh:in ( ex:groupA ex:groupB "a literal cannot be a subject" ) ; sh:minCount 1 ; sh:maxCount 2 ] ."""),
    case("inverse-path-with-sh-class", """ex:S a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:memberOf ] ;
            sh:class ex:Group ; sh:minCount 1 ] ."""),
    case("inverse-path-with-nested-properties", """ex:S a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:p ] ;
            sh:minCount 1 ; sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ] ] ."""),
    case("sequence-path-with-an-inverse-step", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ( ex:a [ sh:inversePath ex:b ] ) ; sh:minCount 1 ] ."""),
    # the link from an entity to its value makes the entity a value of the value's property with the reverse path:
    # it counts as one of that property's values
    case("a-value-linked-back-through-an-inverse-path", """ex:S a sh:NodeShape ; sh:targetClass ex:Node ;
            sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:node ex:Link ; sh:minCount 1 ; sh:maxCount 1 ] .
            ex:Link a sh:NodeShape ; sh:property [ sh:path ex:end ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("a-value-linked-back-through-a-forward-path", """ex:Book a sh:NodeShape ;
            sh:property [ sh:path ex:author ; sh:node ex:Person ; sh:minCount 1 ; sh:maxCount 3 ] .
            ex:Person a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:author ] ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("a-value-with-nested-properties-linked-back", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 2 ;
                          sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 1 ; sh:maxCount 1 ] ] ."""),
    # a path operator listed as a step (a mistake for [ sh:inversePath ex:a ]): SHACL reads it as a predicate, and
    # it is generated that way, with a warning
    case("sequence-path-with-a-path-operator-as-a-step", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ( sh:inversePath ex:a sh:inversePath ex:b ) ; sh:minCount 1 ] .""",
         pytest.mark.filterwarnings("ignore:The property path")),
    case("inverse-of-a-sequence-path", """ex:S a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ( ex:a ex:b ) ] ; sh:minCount 1 ] .""",
         validator_bug("the inverse of the sequence path ex:a/ex:b is evaluated as ^ex:a/^ex:b instead of ^ex:b/^ex:a "
                       "(checked with SPARQL in test_generation.py)")),
    # paths with alternatives: each value is reached through one of them, and the values of all of them count
    case("alternative-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:datatype xsd:integer ; sh:minCount 2 ; sh:maxCount 3 ] ."""),
    case("alternative-path-with-an-inverse-alternative-and-literal-values", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( [ sh:inversePath ex:a ] ex:b ) ] ; sh:datatype xsd:string ; sh:minCount 3 ] ."""),
    case("alternative-path-with-an-inverse-alternative-and-sh-class", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( [ sh:inversePath ex:a ] ex:b ) ] ; sh:class ex:D ; sh:minCount 4 ] ."""),
    case("alternative-path-with-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ( ex:a ex:b ) ex:c ) ] ; sh:datatype xsd:date ; sh:minCount 2 ] ."""),
    case("alternative-path-in-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:alternativePath ( ex:b ex:c ) ] ) ; sh:minCount 2 ] ."""),
    case("inverse-of-an-alternative-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:inversePath [ sh:alternativePath ( ex:a ex:b ) ] ] ; sh:nodeKind sh:IRI ; sh:minCount 2 ] ."""),
    case("alternative-path-with-sh-hasValue", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( [ sh:inversePath ex:a ] ex:b ) ] ; sh:hasValue 5 ] ."""),
    case("alternative-path-to-a-node-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:author ex:editor ) ] ; sh:node ex:T ; sh:minCount 2 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("alternative-path-with-a-qualified-value-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:qualifiedValueShape [ sh:datatype xsd:integer ] ;
                          sh:qualifiedMinCount 2 ; sh:qualifiedMaxCount 2 ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("alternative-path-with-unique-languages", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( rdfs:label rdfs:comment ) ] ; sh:datatype rdf:langString ;
                          sh:uniqueLang true ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("alternative-path-in-a-branch", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:xone ( [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 1 ] [ sh:path ex:c ; sh:minCount 1 ] ) ."""),
    # the values of an alternative that another property has are values of both, so they satisfy both, and their number
    # counts for both
    case("alternative-path-and-a-property-with-one-of-its-alternatives", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 2 ; sh:maxCount 2 ; sh:pattern "^x[a-z]{2,9}$" ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 3 ; sh:maxCount 4 ; sh:maxLength 6 ] ."""),
    case("alternative-path-and-a-property-with-one-of-its-alternatives-and-sh-maxCount", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 3 ; sh:maxCount 3 ] ."""),
    case("alternative-path-and-a-property-with-more-values", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 0 ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 2 ] ."""),
    case("two-alternative-paths-with-a-common-alternative", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:datatype xsd:integer ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:c ) ] ; sh:datatype xsd:integer ; sh:minInclusive 10 ;
                          sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("alternative-path-before-a-property-with-one-of-its-alternatives", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:a ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("alternative-path-with-sh-hasValue-and-a-property-with-one-of-its-alternatives", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:a ; sh:class ex:K ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:hasValue ex:v ] ."""),
    case("alternative-path-with-a-qualified-value-shape-and-a-property-with-one-of-its-alternatives", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:a ; sh:datatype xsd:integer ; sh:maxInclusive 5 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:qualifiedValueShape [ sh:datatype xsd:integer ] ;
                          sh:qualifiedMinCount 3 ] ."""),
    # the intermediate nodes of the alternatives are new nodes, so an alternative that passes through the path of
    # another property is not used: its intermediate node would be a value of that one too
    case("alternative-path-and-a-property-with-the-start-of-one-of-its-alternatives", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:a ; sh:node ex:T ] ;
            sh:property [ sh:path [ sh:alternativePath ( ( ex:a ex:c ) ex:b ) ] ; sh:minCount 3 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("alternative-path-and-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 1 ] ;
            sh:property [ sh:path ( ex:c ex:d ) ; sh:minCount 1 ] ."""),
    case("alternative-path-in-sh-and", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:and ( [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 2 ] ) ."""),
    case("alternative-path-in-a-qualified-value-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:x ; sh:qualifiedValueShape [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:minCount 1 ] ;
                          sh:qualifiedMinCount 2 ] ."""),
    case("alternative-path-with-an-alternative-whose-triples-target-the-node", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a [ sh:inversePath ex:b ] ) ] ; sh:nodeKind sh:IRI ; sh:minCount 3 ] .
            ex:T a sh:NodeShape ; sh:targetObjectsOf ex:b ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    # one-or-more paths: each value is reached through one repetition, and the nodes that the path reaches from it are
    # values too, so they satisfy the constraints on each value, and they count
    case("one-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:datatype xsd:integer ; sh:minCount 2 ; sh:maxCount 3 ] ."""),
    case("one-or-more-path-in-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:oneOrMorePath ex:b ] ) ; sh:minCount 2 ] ."""),
    case("one-or-more-path-of-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ( ex:a ex:b ) ] ; sh:nodeKind sh:IRI ; sh:minCount 2 ] ."""),
    case("one-or-more-path-of-an-alternative-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath [ sh:alternativePath ( ex:a ex:b ) ] ] ; sh:nodeKind sh:IRI ;
                          sh:minCount 3 ] ."""),
    case("inverse-of-a-one-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:inversePath [ sh:oneOrMorePath ex:p ] ] ; sh:nodeKind sh:IRI ; sh:minCount 2 ;
                          sh:maxCount 4 ] ."""),
    case("one-or-more-path-with-sh-hasValue", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath rdfs:subClassOf ] ; sh:hasValue ex:Root ] ."""),
    case("one-or-more-path-with-a-qualified-value-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:qualifiedValueShape [ sh:class ex:D ] ; sh:qualifiedMinCount 2 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:p ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    case("one-or-more-path-in-sh-or", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:or ( [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:class ex:D ; sh:minCount 2 ] [ sh:path ex:q ; sh:minCount 1 ] ) .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:p ; sh:maxCount 1 ] ."""),
    case("one-or-more-path-of-a-class-whose-shape-has-it-too", """ex:S a sh:NodeShape ; sh:targetClass ex:Concept ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:broader ] ; sh:class ex:Concept ; sh:minCount 1 ] ."""),
    case("one-or-more-path-to-entities-whose-shape-gives-them-values-of-it", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:class ex:D ; sh:minCount 1 ; sh:maxCount 4 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path ex:p ; sh:nodeKind sh:IRI ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    case("one-or-more-path-to-a-node-shape-that-gives-its-entities-values-of-it", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:node ex:T ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:minCount 0 ; sh:maxCount 2 ] ."""),
    case("inverse-of-a-one-or-more-path-to-entities-whose-shape-gives-them-values-of-it", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:inversePath [ sh:oneOrMorePath ex:partOf ] ] ; sh:class ex:Part ; sh:minCount 2 ] .
            ex:PartShape a sh:NodeShape ; sh:targetClass ex:Part ;
            sh:property [ sh:path [ sh:inversePath ex:partOf ] ; sh:minCount 0 ; sh:maxCount 2 ] ."""),
    case("sequence-path-that-ends-with-a-one-or-more-path-to-entities-whose-shape-gives-them-values-of-it",
         """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:oneOrMorePath ex:b ] ) ; sh:class ex:D ; sh:minCount 2 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path ex:b ; sh:nodeKind sh:IRI ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    case("one-or-more-path-with-a-property-shape-of-its-values-with-its-predicate", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:nodeKind sh:IRI ; sh:minCount 1 ;
                          sh:property [ sh:path ex:p ; sh:minCount 0 ; sh:maxCount 1 ] ] ."""),
    case("one-or-more-path-and-a-property-with-its-predicate", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:nodeKind sh:IRI ; sh:maxCount 3 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("one-or-more-path-under-a-maximum-and-a-property-with-its-predicate", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:maxCount 4 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 0 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    # a value needs values of the path of its own, and those need some too: there is room for one such value
    case("one-or-more-path-under-a-maximum-to-entities-that-need-values-of-it", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:minCount 3 ; sh:maxCount 5 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:D ; sh:minCount 1 ; sh:maxCount 3 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:p ; sh:class ex:E ; sh:minCount 1 ; sh:maxCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:p ; sh:class ex:F ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    # recursion through a path whose values get their class from another property of the node
    case("one-or-more-path-whose-values-have-the-class-of-the-node-by-another-property", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 0 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:minCount 2 ] ."""),
    case("alternative-path-whose-values-have-the-class-of-the-node-by-other-properties", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 0 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:q ; sh:class ex:C ; sh:minCount 0 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:p ex:q ) ] ; sh:minCount 1 ] ."""),
    # at the recursion limit, the values are different earlier entities
    case("alternative-path-with-several-values-of-the-class-of-the-node-by-other-properties", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:q ; sh:class ex:C ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:p ex:q ) ] ; sh:minCount 2 ] ."""),
    case("alternative-path-of-a-property-and-its-inverse-between-entities-of-the-class-of-the-node", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 0 ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:p [ sh:inversePath ex:p ] ) ] ; sh:minCount 3 ] ."""),
    case("inverse-zero-or-one-path-under-a-maximum-in-a-recursion", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:D ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath [ sh:inversePath ex:p ] ] ; sh:nodeKind sh:IRI ; sh:maxCount 2 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("alternative-path-with-an-alternative-that-starts-with-another", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ( ex:a ex:b ) ) ] ; sh:class ex:D ; sh:minCount 2 ; sh:maxCount 3 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    # the values of the properties with one of the alternatives are values of the path, so they share its maximum
    case("alternative-path-whose-maximum-two-properties-share", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 2 ] ."""),
    case("alternative-path-whose-maximum-is-what-two-properties-need", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 1 ; sh:maxCount 1 ] ; sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 2 ] ."""),
    case("alternative-path-whose-maximum-is-what-one-of-two-properties-needs", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 2 ; sh:maxCount 2 ] ; sh:property [ sh:path ex:b ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 2 ] ."""),
    case("alternative-path-whose-maximum-two-properties-without-counts-share", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:nodeKind sh:IRI ] ; sh:property [ sh:path ex:b ; sh:nodeKind sh:IRI ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:minCount 2 ] ."""),
    case("alternative-path-without-room-for-a-property-whose-path-starts-a-sequence-path", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:a ; sh:nodeKind sh:IRI ; sh:minCount 0 ] ;
            sh:property [ sh:path ( ex:a ex:c ) ; sh:minCount 0 ] ; sh:property [ sh:path ex:b ; sh:minCount 1 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 1 ] ."""),
    case("alternative-path-whose-maximum-a-property-with-sh-hasValue-shares", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 0 ; sh:maxCount 2 ] ; sh:property [ sh:path ex:b ; sh:hasValue ex:v, ex:w ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 2 ] ."""),
    case("alternative-paths-whose-maxima-a-property-shares", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:a ; sh:minCount 0 ; sh:maxCount 3 ] ; sh:property [ sh:path ex:b ; sh:minCount 0 ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a ex:b ) ] ; sh:maxCount 4 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:b ex:c ex:a ) ] ; sh:maxCount 2 ] ."""),
    case("alternative-path-whose-maximum-the-node-that-the-entity-is-a-value-of-shares", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:D ; sh:minCount 1 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:a ; sh:nodeKind sh:IRI ; sh:minCount 0 ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a [ sh:inversePath ex:p ] ) ] ; sh:maxCount 2 ] ."""),
    # zero-or-one and zero-or-more paths: the node itself is a value, so it satisfies the constraints on each value,
    # and it counts
    case("zero-or-one-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:D ; sh:minCount 2 ; sh:maxCount 3 ] ."""),
    case("zero-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrMorePath ex:p ] ; sh:class ex:D ; sh:minCount 2 ; sh:maxCount 3 ] ."""),
    case("zero-or-one-path-with-room-for-the-node-only", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:D ; sh:maxCount 1 ] ."""),
    case("zero-or-one-path-with-sh-node", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:node ex:T ] ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 2 ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:q ] ; sh:class ex:D ] ."""),
    case("zero-or-more-path-with-sh-node-whose-entities-have-values-of-it", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrMorePath ex:p ] ; sh:node ex:T ; sh:maxCount 4 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    case("zero-or-one-path-with-a-nested-property-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:minCount 2 ;
                          sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ] ] ."""),
    case("zero-or-one-path-of-the-values-of-a-property", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:q ; sh:minCount 1 ;
                          sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:D ] ] ."""),
    case("zero-or-one-path-with-sh-pattern", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:nodeKind sh:IRI ; sh:minCount 2 ;
                          sh:pattern "^http://data.example/[0-9]{6}$" ] ."""),
    case("zero-or-one-path-with-sh-or-and-sh-not", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:minCount 2 ; sh:not [ sh:class ex:F ] ;
                          sh:or ( [ sh:datatype xsd:string ] [ sh:class ex:D ] [ sh:class ex:E ] ) ] ."""),
    case("zero-or-one-path-with-sh-hasValue", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:hasValue 5 ; sh:maxCount 2 ] ."""),
    case("zero-or-one-path-with-a-qualified-value-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:minCount 3 ;
                          sh:qualifiedValueShape [ sh:class ex:D ] ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ."""),
    case("zero-or-more-path-that-always-holds-in-sh-xone", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:xone ( [ sh:path [ sh:zeroOrMorePath ex:a ] ; sh:minCount 1 ] [ sh:path ex:b ; sh:minCount 1 ] ) ."""),
    case("inverse-of-a-zero-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:inversePath [ sh:zeroOrMorePath ex:p ] ] ; sh:class ex:D ; sh:minCount 2 ; sh:maxCount 4 ] ."""),
    case("alternative-path-with-a-zero-or-one-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:a [ sh:zeroOrOnePath ex:b ] ) ] ; sh:class ex:D ; sh:minCount 3 ] ."""),
    case("zero-or-one-path-of-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ( ex:a ex:b ) ] ; sh:class ex:D ; sh:minCount 2 ] ."""),
    case("one-or-more-path-of-a-zero-or-one-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:oneOrMorePath [ sh:zeroOrOnePath ex:p ] ] ; sh:class ex:D ; sh:minCount 2 ; sh:maxCount 3 ] ."""),
    case("zero-or-one-and-zero-or-more-path-and-a-property-with-their-predicate", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:class ex:D ; sh:minCount 1 ; sh:maxCount 5 ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:E ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:zeroOrMorePath ex:p ] ; sh:nodeKind sh:IRI ; sh:maxCount 4 ] ."""),
    case("zero-or-one-path-with-the-predicate-of-sh-targetSubjectsOf", """ex:S a sh:NodeShape ; sh:targetSubjectsOf ex:p ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:D ; sh:maxCount 3 ] ."""),
    case("zero-or-one-path-with-the-predicate-of-sh-targetObjectsOf", """ex:S a sh:NodeShape ; sh:targetObjectsOf ex:p ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:D ; sh:maxCount 3 ] ."""),
    case("zero-or-one-path-and-one-with-the-inverse-of-it", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:p ] ; sh:class ex:C ; sh:minCount 2 ; sh:maxCount 3 ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath [ sh:inversePath ex:p ] ] ; sh:class ex:C ; sh:maxCount 3 ] ."""),
    case("zero-or-more-path-of-a-hierarchy", """ex:S a sh:NodeShape ; sh:targetClass ex:Concept ;
            sh:property [ sh:path ex:broader ; sh:class ex:Concept ; sh:minCount 0 ; sh:maxCount 1 ] ;
            sh:property [ sh:path [ sh:zeroOrMorePath ex:broader ] ; sh:class ex:Concept ; sh:nodeKind sh:IRI ] ."""),
    # in a sequence path: the values of the steps before it are values too, if it is at the end, and a value can be
    # reached without it, if it is at the start
    case("sequence-path-that-ends-with-a-zero-or-one-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] ) ; sh:class ex:D ; sh:minCount 2 ; sh:maxCount 3 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("sequence-path-that-ends-with-the-inverse-of-a-zero-or-one-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath [ sh:inversePath ex:b ] ] ) ; sh:class ex:D ; sh:minCount 2 ;
                          sh:maxCount 3 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path [ sh:inversePath ex:b ] ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    # the values that an entity gets from its shape for the rest of the path count, whichever of its properties has them
    case("sequence-path-that-ends-with-a-zero-or-one-path-of-alternatives", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath [ sh:alternativePath ( ex:c [ sh:inversePath ex:b ] ) ] ] ) ;
                          sh:nodeKind sh:IRI ; sh:class ex:D ; sh:maxCount 3 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path [ sh:inversePath ex:b ] ; sh:nodeKind sh:IRI ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:c ; sh:nodeKind sh:IRI ; sh:minCount 0 ; sh:maxCount 2 ] ."""),
    # a value is used only if there is room for the values of the path that it needs: those that the shapes of sh:node,
    # of its class and of the targets of the path, and the nested property shapes require
    case("alternative-path-with-room-for-a-value-that-needs-no-other-values", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ( ex:a [ sh:zeroOrOnePath ex:b ] ) ex:c ) ] ; sh:class ex:D ;
                          sh:minCount 3 ; sh:maxCount 3 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("zero-or-one-path-to-entities-that-need-two-values-of-it", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] ) ; sh:class ex:D ; sh:minCount 3 ; sh:maxCount 5 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("zero-or-one-path-to-entities-that-need-values-of-it-by-the-shapes-of-sh-node", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] ) ; sh:node ex:T ; sh:minCount 2 ; sh:maxCount 3 ] .
            ex:T a sh:NodeShape ; sh:class ex:D ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:node ex:U .
            ex:U a sh:NodeShape ; sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("zero-or-one-path-to-entities-that-need-values-of-it-by-the-targets-of-the-path", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] ) ; sh:nodeKind sh:IRI ; sh:minCount 2 ; sh:maxCount 3 ] .
            ex:T a sh:NodeShape ; sh:targetObjectsOf ex:a ; sh:property [ sh:path ex:b ; sh:nodeKind sh:IRI ; sh:minCount 1 ;
                                                                          sh:maxCount 1 ] ."""),
    case("zero-or-one-path-to-entities-that-need-values-of-it-by-nested-property-shapes", """ex:S a sh:NodeShape ;
            sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] ) ; sh:minCount 2 ; sh:maxCount 3 ;
                          sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 1 ] ] ."""),
    case("zero-or-one-path-to-entities-that-need-no-values-of-it", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] ) ; sh:class ex:D ; sh:minCount 1 ; sh:maxCount 1 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ] ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    case("sequence-path-that-ends-with-two-zero-or-one-paths", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrOnePath ex:b ] [ sh:zeroOrOnePath ex:c ] ) ; sh:class ex:D ;
                          sh:minCount 2 ; sh:maxCount 5 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ;
            sh:property [ sh:path ex:b ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("sequence-path-that-ends-with-a-zero-or-more-path-to-literals", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( ex:a [ sh:zeroOrMorePath ex:b ] ) ; sh:datatype xsd:integer ; sh:minCount 2 ; sh:maxCount 3 ] ."""),
    case("sequence-path-of-two-zero-or-one-paths", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ( [ sh:zeroOrOnePath ex:a ] [ sh:zeroOrOnePath ex:b ] ) ; sh:class ex:D ; sh:minCount 3 ;
                          sh:maxCount 5 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:b ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("sequence-path-that-starts-with-a-zero-or-one-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:address ; sh:node ex:A ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ( [ sh:zeroOrOnePath ex:address ] ex:city ) ; sh:datatype xsd:string ; sh:minCount 1 ;
                          sh:maxCount 2 ] .
            ex:A a sh:NodeShape ; sh:property [ sh:path ex:city ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("sequence-path-that-starts-with-a-zero-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:List ;
            sh:property [ sh:path [ sh:zeroOrMorePath rdf:rest ] ; sh:hasValue rdf:nil ] ;
            sh:property [ sh:path ( [ sh:zeroOrMorePath rdf:rest ] rdf:first ) ; sh:datatype xsd:integer ; sh:minCount 1 ] ."""),
    case("type-of-a-subclass", """ex:S a sh:NodeShape ; sh:targetSubjectsOf ex:q ;
            sh:property [ sh:path ( rdf:type [ sh:zeroOrMorePath rdfs:subClassOf ] ) ; sh:hasValue ex:Base ] ."""),
    # the intermediate nodes of a sequence path are values of the property whose path is the start of the sequence
    # path, so they must conform to its shape too (e.g. an alarm on one of the servers that host an application)
    case("sequence-path-through-the-values-of-another-property", """ex:AppShape a sh:NodeShape ; sh:targetClass ex:App ;
            sh:property [ sh:path [ sh:inversePath ex:hosts ] ; sh:class ex:Server ; sh:nodeKind sh:IRI ; sh:minCount 2 ] ;
            sh:property [ sh:path ( [ sh:inversePath ex:hosts ] [ sh:inversePath ex:alarmOn ] ) ; sh:class ex:Alarm ;
                          sh:minCount 1 ] ."""),
    case("forward-sequence-path-through-the-values-of-another-property", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:address ; sh:class ex:Address ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ( ex:address ex:postalCode ) ; sh:datatype xsd:integer ; sh:minCount 1 ] ."""),
    # whatever the order of the property shapes; a property that needs no values gets one for the intermediate nodes
    case("sequence-path-listed-before-the-properties-with-its-start", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ( ex:a ex:b ex:c ) ; sh:minCount 1 ] ;
            sh:property [ sh:path ( ex:a ex:b ) ; sh:class ex:B ; sh:minCount 0 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:a ; sh:class ex:A ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    # the last step of the sequence path is the path of another property: the alarms of an application, and an alarm
    # on one of its servers
    case("sequence-path-and-a-property-with-its-last-step", """ex:AppShape a sh:NodeShape ; sh:targetClass ex:App ;
            sh:property [ sh:path [ sh:inversePath ex:alarmOn ] ; sh:class ex:Alarm ; sh:nodeKind sh:IRI ; sh:minCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:hosts ] ; sh:class ex:Server ; sh:nodeKind sh:IRI ; sh:minCount 2 ] ;
            sh:property [ sh:path ( [ sh:inversePath ex:hosts ] [ sh:inversePath ex:alarmOn ] ) ; sh:class ex:Alarm ;
                          sh:nodeKind sh:IRI ; sh:minCount 1 ] ."""),

    # logical constraints
    case("or-of-datatypes", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:postalCode ; sh:minCount 1 ;
            sh:or ( [ sh:datatype xsd:integer ; sh:minInclusive 10100 ; sh:maxInclusive 10999 ] [ sh:datatype xsd:string ] ) ] ."""),
    case("or-with-incompatible-choices", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:maxCount 1 ;
            sh:or ( [ sh:datatype xsd:integer ] [ sh:datatype xsd:string ; sh:pattern "^[a-z]+$" ] ) ] ."""),
    case("or-with-a-zero-or-more-path-in-a-choice", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:or ( [ sh:path [ sh:zeroOrMorePath ex:a ] ; sh:class ex:D ; sh:minCount 2 ] [ sh:path ex:b ; sh:minCount 1 ] ) ."""),
    case("xone-of-property-groups", """ex:S a sh:NodeShape ; sh:xone (
            [ sh:property [ sh:path ex:givenName ; sh:minCount 1 ] ; sh:property [ sh:path ex:familyName ; sh:minCount 1 ] ]
            [ sh:path ex:fullName ; sh:minCount 1 ] ) ."""),
    # several property shapes with the same path, and branches combined with a shape: all of them must hold
    # sh:xone: exactly one choice holds, also when another choice holds without data of its own
    case("xone-with-a-choice-that-holds-by-default", """ex:S a sh:NodeShape ; sh:xone (
            [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:maxCount 1 ] ] ) ."""),
    case("xone-on-values-with-overlapping-choices", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
            sh:maxCount 1 ; sh:xone ( [ sh:datatype xsd:integer ; sh:maxInclusive 5 ] [ sh:in (1 2 3 "x") ] ) ] ."""),
    case("xone-with-a-postponed-property", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:hi ; sh:datatype xsd:integer ; sh:minInclusive 10 ; sh:maxInclusive 20 ] ;
            sh:property [ sh:path ex:lo ; sh:datatype xsd:integer ; sh:lessThan ex:hi ; sh:minCount 1 ; sh:maxCount 1 ;
                          sh:xone ( [ sh:maxInclusive 5 ] [ sh:in (1 2 3) ] ) ] ."""),
    case("xone-of-nested-entities", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:member ; sh:node ex:T ; sh:minCount 2 ] .
            ex:T a sh:NodeShape ; sh:xone ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ]
                                            [ sh:property [ sh:path ex:b ; sh:maxCount 0 ] ] ) ;
                sh:property [ sh:path ex:b ; sh:minCount 0 ; sh:maxCount 1 ] ."""),
    case("two-property-shapes-with-the-same-path", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:datatype xsd:integer ; sh:minInclusive 40 ; sh:minCount 3 ] ;
            sh:property [ sh:path ex:p ; sh:minInclusive 1 ; sh:maxInclusive 45 ; sh:maxCount 3 ] ."""),
    case("two-property-shapes-with-the-same-path-and-sh-in", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:in ("a" "b" "c") ] ; sh:property [ sh:path ex:p ; sh:in ("b" "c" "d") ] ."""),
    # the same complex path: each property shape writes it as a blank node of its own
    case("two-property-shapes-with-the-same-inverse-path", """ex:S a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:nodeKind sh:IRI ] ."""),
    case("two-property-shapes-with-the-same-sequence-path", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ( ex:a ex:b ) ; sh:datatype xsd:integer ] ."""),
    case("the-same-inverse-path-in-a-branch", """ex:S a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:and ( [ sh:path [ sh:inversePath ex:p ] ; sh:nodeKind sh:IRI ] ) ."""),
    case("the-same-inverse-path-in-a-shape-of-sh-node", """ex:S a sh:NodeShape ; sh:node ex:T ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 2 ; sh:maxCount 2 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:nodeKind sh:IRI ] ."""),
    case("and-keeps-the-stricter-bound", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:datatype xsd:integer ; sh:minInclusive 40 ; sh:maxInclusive 45 ] ;
            sh:and ( [ sh:property [ sh:path ex:p ; sh:minInclusive 1 ] ] ) ."""),
    case("and", """ex:S a sh:NodeShape ; sh:and (
            [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] ) ."""),
    # a shape can have several sh:and / sh:or / sh:xone lists, and each of them must hold
    case("two-and-lists", """ex:S a sh:NodeShape ;
            sh:and ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] ) ;
            sh:and ( [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] ) ."""),
    case("two-or-lists", """ex:S a sh:NodeShape ;
            sh:or ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] ) ;
            sh:or ( [ sh:property [ sh:path ex:c ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:d ; sh:minCount 1 ] ] ) ."""),
    case("two-xone-lists", """ex:S a sh:NodeShape ;
            sh:xone ( [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] ) ;
            sh:xone ( [ sh:property [ sh:path ex:c ; sh:minCount 1 ] ] [ sh:property [ sh:path ex:d ; sh:minCount 1 ] ] ) ."""),
    # the shapes that target a class of a shape in sh:and, sh:or or sh:xone apply to its instances too
    case("or-of-classes", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("and-of-classes", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:and ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("xone-of-classes", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:xone ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("or-of-a-class-and-a-datatype", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 2 ;
                          sh:or ( [ sh:class ex:D ] [ sh:datatype xsd:string ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] ."""),
    case("or-of-classes-with-other-constraints", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ; sh:nodeKind sh:IRI ]
                                  [ sh:class ex:E ; sh:property [ sh:path ex:z ; sh:minCount 2 ] ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("or-of-classes-with-negated-classes", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ; sh:not [ sh:class ex:E ] ] [ sh:class ex:E ; sh:not [ sh:class ex:D ] ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("or-of-classes-on-values-of-a-shape", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:node ex:XS ; sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] .
            ex:XS a sh:NodeShape ; sh:property [ sh:path ex:x ; sh:minCount 1 ] ."""),
    case("or-of-classes-on-a-node-shape", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ; sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("xone-of-classes-on-a-node-shape", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ; sh:xone ( [ sh:class ex:D ] [ sh:class ex:E ] ) .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("or-of-a-class-of-blank-nodes-on-a-node-shape", """ex:S a sh:NodeShape ; sh:or ( [ sh:class ex:D ] ) .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:nodeKind sh:BlankNode ; sh:property [ sh:path ex:d ; sh:minCount 1 ] ."""),
    case("or-of-node-kinds-and-patterns-on-a-node-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ;
            sh:or ( [ sh:nodeKind sh:BlankNode ] [ sh:pattern "^http://example[.]org/s/[0-9]{5}$" ] ) ."""),
    case("or-of-classes-in-a-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:qualifiedMinCount 2 ;
                          sh:qualifiedValueShape [ sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("or-of-classes-of-a-sequence-path", """ex:S a sh:NodeShape ; sh:property [ sh:path ( ex:p ex:q ) ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("or-of-classes-of-a-reverse-path", """ex:S a sh:NodeShape ; sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("or-of-classes-and-a-shape-that-targets-the-values", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] .
            ex:OS a sh:NodeShape ; sh:targetObjectsOf ex:p ; sh:property [ sh:path ex:o ; sh:minCount 1 ] ."""),
    case("xone-of-classes-one-of-which-needs-the-other", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:xone ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:class ex:E ."""),
    # those shapes can have sh:node, sh:not and lists of shapes in turn, and the lists can be nested
    case("or-of-classes-whose-shapes-have-lists", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:or ( [ sh:path ex:a ; sh:minCount 1 ] [ sh:path ex:b ; sh:minCount 1 ] ) .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:xone ( [ sh:path ex:a ; sh:minCount 1 ] [ sh:path ex:b ; sh:minCount 1 ] ) ."""),
    case("or-of-classes-whose-shapes-have-sh-node-and-sh-not", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:node ex:XS .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 0 ; sh:maxCount 3 ] ;
                sh:not [ sh:path ex:e ; sh:minCount 2 ] .
            ex:XS a sh:NodeShape ; sh:property [ sh:path ex:x ; sh:minCount 1 ] ."""),
    case("node-with-sh-not-and-a-shape-that-targets-the-values", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:node ex:T ; sh:minCount 1 ] .
            ex:T a sh:NodeShape ; sh:property [ sh:path ex:t ; sh:minCount 1 ; sh:maxCount 3 ] ;
                sh:not [ sh:path ex:t ; sh:minCount 2 ] .
            ex:OS a sh:NodeShape ; sh:targetObjectsOf ex:p ; sh:property [ sh:path ex:o ; sh:minCount 1 ] ."""),
    case("lists-of-classes-in-lists", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:xone ( [ sh:and ( [ sh:or ( [ sh:class ex:D ] [ sh:class ex:E ] ) ] ) ] [ sh:datatype xsd:string ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:e ; sh:minCount 1 ] ."""),
    case("xone-in-an-and", """ex:S a sh:NodeShape ; sh:and ( [ sh:xone ( [ sh:path ex:a ; sh:minCount 2 ] [ sh:path ex:b ; sh:minCount 2 ] ) ] ) ."""),
    # recursion through the classes and shapes in the lists
    case("recursion-through-the-class-in-an-or", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:C ] ) ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-through-the-class-in-an-and", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:and ( [ sh:class ex:C ] ) ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-through-the-class-in-a-xone", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:xone ( [ sh:class ex:C ] ) ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-through-the-class-in-nested-lists", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:or ( [ sh:and ( [ sh:class ex:C ] ) ] ) ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-a-property-in-an-or", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:path ex:q ; sh:class ex:C ; sh:minCount 1 ] ) ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-through-the-second-class-in-an-or", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 3 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:C ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-the-second-class-in-an-or-of-an-alternative-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path [ sh:alternativePath ( ex:p ex:q ) ] ; sh:minCount 3 ;
                          sh:or ( [ sh:class ex:D ] [ sh:class ex:C ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-the-second-class-in-an-or-in-a-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:qualifiedMinCount 3 ;
                          sh:qualifiedValueShape [ sh:or ( [ sh:class ex:D ] [ sh:class ex:C ] ) ] ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-the-classes-in-lists-of-several-shapes", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:E ] [ sh:class ex:D ] ) ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:q ; sh:minCount 1 ; sh:or ( [ sh:class ex:C ] [ sh:class ex:E ] ) ] .
            ex:ES a sh:NodeShape ; sh:targetClass ex:E ; sh:property [ sh:path ex:r ; sh:minCount 1 ; sh:xone ( [ sh:class ex:D ] [ sh:class ex:C ] ) ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-the-class-in-an-or-with-a-maximum-on-the-reverse-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ; sh:or ( [ sh:class ex:C ] [ sh:class ex:D ] ) ] ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:maxCount 1 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-sh-node-in-an-or", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:node ex:S ] ) ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-through-sh-node-in-an-and", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:and ( [ sh:node ex:S ] ) ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-through-sh-node-in-an-or-on-the-node-shape", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ; sh:or ( [ sh:node ex:S ] [ sh:path ex:q ; sh:minCount 1 ] ) .""",
         IGNORE_RECURSION_WARNING),
    case("own-class-in-the-shape-of-sh-node-in-an-or", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:node ex:DS ] ) ] .
            ex:DS a sh:NodeShape ; sh:class ex:C .""", IGNORE_RECURSION_WARNING),
    # the values are entities of sh:node, although the shapes for their class are known before the choice of sh:or
    case("own-class-and-sh-node-in-an-or", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:class ex:C ; sh:or ( [ sh:node ex:XS ] ) ] .
            ex:XS a sh:NodeShape ; sh:property [ sh:path ex:x ; sh:minCount 1 ] .""", IGNORE_RECURSION_WARNING),
    # at the recursion limit, an earlier entity is a value only if it satisfies all constraints on the value
    case("recursion-limit-with-a-node-kind", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:nodeKind sh:IRI ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:nodeKind sh:BlankNode ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-classes", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C , ex:D ; sh:minCount 1 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-classes-of-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ( ex:p ex:q ) ; sh:class ex:C , ex:E ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-classes-of-an-alternative-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:alternativePath ( ex:p ex:q ) ] ; sh:class ex:C , ex:E ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-classes-of-a-one-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:p ] ; sh:class ex:C , ex:E ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-classes-and-a-maximum-on-the-reverse-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C , ex:E ; sh:minCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:maxCount 2 ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-classes-and-a-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C , ex:E ; sh:qualifiedValueShape [ sh:class ex:D ] ; sh:qualifiedMinCount 1 ; sh:minCount 2 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-classes-of-a-closed-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:closed true ; sh:ignoredProperties ( rdf:type ) ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C , ex:E ; sh:minCount 1 ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-two-shapes-of-sh-node", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:knows ; sh:node ex:S ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:node ex:S , ex:XS ; sh:minCount 1 ] .
            ex:XS a sh:NodeShape ; sh:property [ sh:path ex:x ; sh:minCount 1 ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-value-of-a-property-that-is-known", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ;
                          sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-value-of-a-property-that-is-not-known-yet", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ;
                          sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-values-of-two-properties", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ;
                          sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] ;
            sh:property [ sh:path ex:q ; sh:class ex:C ; sh:minCount 1 ;
                          sh:property [ sh:path ex:kind ; sh:hasValue "b" ] ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-number-of-values-of-a-property", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:property [ sh:path ex:z ; sh:minCount 2 ] ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-pattern", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:nodeKind sh:IRI ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:pattern "^http://example[.]org/p/[0-9]{5}$" ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-not", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ;
                          sh:not [ sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-an-or-of-a-class-with-a-node-kind", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:or ( [ sh:class ex:C ; sh:nodeKind sh:IRI ] ) ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-an-or-of-a-class-with-a-value-of-a-property", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ;
                          sh:or ( [ sh:class ex:C ; sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] ) ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-an-and-of-two-classes", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:and ( [ sh:class ex:C ] [ sh:class ex:D ] ) ; sh:minCount 1 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-class-and-an-or-of-other-shapes", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:or ( [ sh:node ex:XS ] [ sh:class ex:D ] ) ; sh:minCount 2 ] .
            ex:DS a sh:NodeShape ; sh:targetClass ex:D ; sh:property [ sh:path ex:d ; sh:minCount 1 ] .
            ex:XS a sh:NodeShape ; sh:property [ sh:path ex:x ; sh:minCount 1 ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-shape-that-targets-the-values", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ] .
            ex:OS a sh:NodeShape ; sh:targetObjectsOf ex:p ; sh:property [ sh:path ex:o ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-shape-that-targets-the-values-of-a-reverse-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:inversePath ex:q ] ; sh:class ex:C ; sh:minCount 1 ] .
            ex:OS a sh:NodeShape ; sh:targetSubjectsOf ex:q ; sh:property [ sh:path ex:o ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-disjoint", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:disjoint ex:knows ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-disjoint-from-a-later-property", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:disjoint ex:knows ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-disjoint-from-a-later-property-and-two-classes", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C , ex:E ; sh:disjoint ex:knows ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-disjoint-with-a-reverse-path", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path [ sh:inversePath ex:p ] ; sh:class ex:C ; sh:disjoint ex:knows ; sh:minCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-xone-that-earlier-entities-can-break", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:nodeKind sh:IRI ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ;
                          sh:xone ( [ sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] [ sh:nodeKind sh:IRI ] ) ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-a-maximum-that-an-earlier-entity-can-exceed", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 3 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 1 ;
                          sh:property [ sh:path ex:knows ; sh:maxCount 1 ] ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-disjoint-from-a-later-property-and-two-values", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:disjoint ex:knows ; sh:minCount 2 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-disjoint-and-values-that-are-not-known-yet", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:disjoint ex:knows ; sh:minCount 1 ;
                          sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-disjoint-and-a-maximum-of-the-property-itself", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:disjoint ex:knows ; sh:minCount 1 ;
                          sh:property [ sh:path ex:p ; sh:maxCount 2 ] ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-disjoint-qualifiedValueShapes-that-are-not-known-yet", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:class ex:C ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShapesDisjoint true ] ;
            sh:property [ sh:path ex:p ; sh:qualifiedValueShape [ sh:property [ sh:path ex:kind ; sh:hasValue "a" ] ] ;
                          sh:qualifiedMinCount 1 ; sh:qualifiedValueShapesDisjoint true ] ;
            sh:property [ sh:path ex:kind ; sh:in ( "a" "b" ) ; sh:minCount 1 ; sh:maxCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-equals-to-a-property-with-more-constraints", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:other ; sh:class ex:C ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C , ex:E ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:equals ex:knows ] .""", IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-equals-to-a-later-property-with-more-constraints", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:other ; sh:class ex:C ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:equals ex:knows ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:C , ex:E ; sh:minCount 1 ; sh:maxCount 2 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-limit-with-sh-equals", """ex:S a sh:NodeShape ; sh:targetClass ex:C ;
            sh:property [ sh:path ex:knows ; sh:class ex:C ; sh:minCount 1 ; sh:maxCount 2 ] ;
            sh:property [ sh:path ex:p ; sh:class ex:C ; sh:equals ex:knows ] .""", IGNORE_RECURSION_WARNING),
    case("not", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:minInclusive 1 ; sh:maxInclusive 3 ; sh:not [ sh:in (1 2) ] ] ."""),
    case("not-leaves-one-value-of-a-range", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:integer ;
            sh:minInclusive 1 ; sh:maxInclusive 10 ; sh:not [ sh:in (1 2 3 4 5 6 7 8 9) ] ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("not-hasValue", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:in ("a" "b") ;
            sh:not [ sh:hasValue "a" ] ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("not-pattern", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:datatype xsd:string ;
            sh:not [ sh:pattern "^[a-m]" ] ; sh:minCount 2 ; sh:maxCount 2 ] ."""),
    case("not-on-a-node-shape-forbidding-an-optional-property", """ex:S a sh:NodeShape ;
            sh:property [ sh:path ex:p ; sh:minCount 0 ; sh:maxCount 1 ] ; sh:property [ sh:path ex:q ; sh:minCount 1 ] ;
            sh:not [ sh:property [ sh:path ex:p ; sh:minCount 1 ] ] ."""),
    case("not-of-two-combined-shapes", """ex:S a sh:NodeShape ; sh:node ex:T ;
            sh:property [ sh:path ex:a ; sh:minCount 0 ; sh:maxCount 1 ] ; sh:property [ sh:path ex:b ; sh:minCount 0 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:c ; sh:minCount 1 ] ; sh:not [ sh:property [ sh:path ex:a ; sh:minCount 1 ] ] .
            ex:T a sh:NodeShape ; sh:not [ sh:property [ sh:path ex:b ; sh:minCount 1 ] ] ."""),
    case("not-that-the-usual-values-satisfy", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ;
            sh:not [ sh:property [ sh:path ex:p ; sh:datatype xsd:string ] ] .""",
         known_bug("the negated shape holds for the values the generator always gives (strings); making the data "
                   "break a shape on purpose is not supported yet"),
         pytest.mark.filterwarnings("ignore:No data was found")),

    # other
    # closed shapes: the entities are not linked to their shape in the data (sh:description), but still validated
    case("closed", """ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:closed true ; sh:ignoredProperties ( rdf:type ) ;
            sh:property [ sh:path ex:p ] ."""),
    case("closed-without-targets", """ex:S a sh:NodeShape ; sh:closed true ;
            sh:property [ sh:path ex:p ; sh:minCount 1 ] ."""),
    case("closed-that-ignores-the-link-to-the-shape", """ex:S a sh:NodeShape ; sh:closed true ;
            sh:ignoredProperties ( sh:description ) ; sh:property [ sh:path ex:p ; sh:minCount 1 ] ."""),
    case("closed-through-sh-node", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:address ; sh:node ex:A ; sh:minCount 1 ] .
            ex:A a sh:NodeShape ; sh:closed true ; sh:property [ sh:path ex:street ; sh:minCount 1 ] ."""),
    case("closed-shape-for-a-class", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:author ; sh:class ex:Person ; sh:minCount 1 ] .
            ex:PersonShape a sh:NodeShape ; sh:targetClass ex:Person ; sh:closed true ; sh:ignoredProperties ( rdf:type ) ;
                sh:property [ sh:path ex:name ; sh:minCount 1 ] ."""),
    # qualified cardinality constraints
    case("qualifiedValueShape", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:qualifiedValueShape [ sh:datatype xsd:integer ] ; sh:qualifiedMinCount 2 ] ."""),
    case("qualifiedMaxCount-that-other-values-could-exceed", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:p ;
            sh:datatype xsd:integer ; sh:minInclusive 1 ; sh:maxInclusive 3 ; sh:minCount 2 ; sh:maxCount 2 ;
            sh:qualifiedValueShape [ sh:maxInclusive 2 ] ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ."""),
    case("qualifiedValueShape-named", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:member ;
            sh:qualifiedValueShape ex:Admin ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ; sh:minCount 3 ; sh:maxCount 3 ] .
            ex:Admin a sh:NodeShape ; sh:property [ sh:path ex:role ; sh:hasValue "admin" ] ."""),
    case("qualifiedValueShape-with-properties", """ex:S a sh:NodeShape ; sh:property [ sh:path ex:author ;
            sh:qualifiedValueShape [ sh:property [ sh:path ex:orcid ; sh:minCount 1 ] ] ; sh:qualifiedMinCount 2 ] ."""),
    # the hand of the SHACL specification: one thumb and four fingers
    case("qualifiedValueShapesDisjoint", """ex:Hand a sh:NodeShape ;
            sh:property [ sh:path ex:digit ; sh:maxCount 5 ; sh:qualifiedValueShape [ sh:class ex:Thumb ] ;
                          sh:qualifiedValueShapesDisjoint true ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ;
            sh:property [ sh:path ex:digit ; sh:qualifiedValueShape [ sh:class ex:Finger ] ;
                          sh:qualifiedValueShapesDisjoint true ; sh:qualifiedMinCount 4 ; sh:qualifiedMaxCount 4 ] ."""),
    # a qualified shape can lead back to the shape itself: at the recursion limit, the values that count are entities
    # generated before too, and only those that are known to count
    case("recursion-through-a-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-a-named-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:name ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape ex:S ; sh:qualifiedMinCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-sh-node-in-a-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:node ex:S ] ; sh:qualifiedMinCount 1 ] .""",
         IGNORE_RECURSION_WARNING),
    case("recursion-through-qualifiedValueShapes-of-two-classes", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:owns ; sh:qualifiedValueShape [ sh:class ex:Pet ] ; sh:qualifiedMinCount 1 ] .
            ex:PetShape a sh:NodeShape ; sh:targetClass ex:Pet ;
            sh:property [ sh:path ex:likes ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-a-qualifiedValueShape-in-a-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:owns ; sh:qualifiedMinCount 1 ; sh:qualifiedValueShape [
                sh:property [ sh:path ex:likes ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                              sh:qualifiedMinCount 1 ] ] ] ."""),
    case("recursion-through-a-property-in-a-qualifiedValueShape", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMinCount 1 ; sh:qualifiedValueShape [ sh:class ex:Person ;
                sh:property [ sh:path ex:likes ; sh:class ex:Person ; sh:minCount 1 ; sh:maxCount 1 ] ] ] ."""),
    case("recursion-through-a-qualifiedValueShape-with-several-values", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:maxCount 3 ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                          sh:qualifiedMinCount 3 ] ."""),
    case("recursion-through-a-qualifiedValueShape-in-both-directions", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path [ sh:inversePath ex:knows ] ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                          sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-a-qualifiedValueShape-with-a-maximum-on-the-reverse-path", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedMaxCount 2 ; sh:qualifiedValueShapesDisjoint true ] ;
            sh:property [ sh:path [ sh:inversePath ex:knows ] ; sh:maxCount 1 ] ."""),
    case("recursion-through-a-qualifiedValueShape-of-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ( ex:account ex:knows ) ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                          sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-a-qualifiedValueShape-of-a-one-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path [ sh:oneOrMorePath ex:knows ] ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                          sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-a-qualifiedValueShape-of-a-zero-or-more-path", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path [ sh:zeroOrMorePath ex:knows ] ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                          sh:qualifiedMinCount 2 ] ."""),
    # the node itself is the one value that counts
    case("qualifiedMaxCount-of-a-path-with-the-node-itself-as-a-value", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:knows ] ; sh:minCount 2 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ."""),
    # the entity that a value belongs to is the one value of its reverse path that counts
    case("qualifiedMaxCount-of-a-reverse-path", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:owns ; sh:class ex:Pet ; sh:minCount 1 ] .
            ex:PetShape a sh:NodeShape ; sh:targetClass ex:Pet ;
            sh:property [ sh:path [ sh:inversePath ex:owns ] ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                          sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ."""),
    # the property's own class leads back to the shape, but its qualified shape asks for more than the class
    case("qualifiedValueShape-with-a-property-at-the-recursion-limit", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:class ex:Person ; sh:minCount 2 ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedMaxCount 1 ;
                          sh:qualifiedValueShape [ sh:property [ sh:path ex:age ; sh:minCount 1 ] ] ] ."""),
    # the S entities are IRIs, and the entities generated as values are blank nodes
    case("qualifiedMaxCount-of-another-shape-at-the-recursion-limit", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ;
                          sh:qualifiedMaxCount 3 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:nodeKind sh:IRI ] ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ."""),
    case("qualifiedMaxCount-that-an-earlier-entity-would-exceed", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:class ex:Person ; sh:minCount 2 ;
                          sh:qualifiedValueShape [ sh:nodeKind sh:IRI ] ; sh:qualifiedMaxCount 0 ] ."""),
    case("recursion-through-disjoint-qualifiedValueShapes", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:likes ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShapesDisjoint true ; sh:qualifiedMaxCount 1 ] ;
            sh:property [ sh:path ex:likes ; sh:qualifiedValueShape [ sh:class ex:Pet ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShapesDisjoint true ; sh:qualifiedMaxCount 1 ] .
            ex:PetShape a sh:NodeShape ; sh:targetClass ex:Pet ;
            sh:property [ sh:path ex:owner ; sh:class ex:Person ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    # a mother and a father, and friends: at the recursion limit, no earlier entity may count for one of the parents
    case("recursion-through-several-qualifiedValueShapes", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:f ex:m ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:parent ; sh:class ex:Person ; sh:minCount 2 ; sh:maxCount 2 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ;
                              sh:property [ sh:path ex:kind ; sh:hasValue ex:f ] ] ;
                          sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ;
            sh:property [ sh:path ex:parent ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:m ] ] ;
                          sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:Person ; sh:minCount 1 ; sh:maxCount 3 ] ."""),
    case("recursion-through-disjoint-qualifiedValueShapes-of-one-class", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ex:c ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShapesDisjoint true ;
                          sh:qualifiedValueShape [ sh:class ex:Person ;
                              sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ] ;
                          sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShapesDisjoint true ;
                          sh:qualifiedValueShape [ sh:class ex:Person ;
                              sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ;
                          sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShapesDisjoint true ;
                          sh:qualifiedValueShape [ sh:class ex:Person ;
                              sh:property [ sh:path ex:kind ; sh:hasValue ex:c ] ] ;
                          sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-qualifiedValueShapes-of-several-properties-of-a-closed-shape", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:closed true ; sh:ignoredProperties ( rdf:type ) ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ex:c ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ] ;
                          sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:likes ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ;
                          sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:helps ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:c ] ] ;
                          sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-two-qualifiedValueShapes-with-a-maximum-on-the-reverse-path", """ex:S a sh:NodeShape ;
            sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedMaxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:nodeKind sh:BlankNodeOrIRI ] ] ;
            sh:property [ sh:path [ sh:inversePath ex:knows ] ; sh:maxCount 1 ] ."""),
    case("recursion-through-a-qualifiedValueShape-with-other-values", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:class ex:Person ; sh:minCount 2 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ] ."""),
    case("recursion-through-qualifiedValueShapes-with-two-values-each", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMinCount 2 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ] ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMinCount 2 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ] ."""),
    case("recursion-through-qualifiedValueShapes-of-a-sequence-path", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ( ex:account ex:knows ) ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ] ] ;
            sh:property [ sh:path ( ex:account ex:knows ) ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ] ."""),
    case("recursion-through-a-qualifiedValueShape-with-two-values-in-both-directions", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path [ sh:inversePath ex:knows ] ; sh:qualifiedValueShape [ sh:class ex:Person ] ;
                          sh:qualifiedMinCount 2 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ] ."""),
    # the values of ex:likes are of both classes, so they count for neither shape
    case("recursion-through-disjoint-qualifiedValueShapes-with-an-entity-of-both", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:likes ; sh:qualifiedValueShape [ sh:class ex:Person, ex:Pet ] ;
                          sh:qualifiedMinCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShapesDisjoint true ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Pet ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShapesDisjoint true ] ."""),
    case("recursion-through-disjoint-qualifiedValueShapes-one-of-them-named", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ;
                          sh:qualifiedMaxCount 2 ; sh:qualifiedValueShapesDisjoint true ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape ex:A ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedMaxCount 1 ; sh:qualifiedValueShapesDisjoint true ] .
            ex:A a sh:NodeShape ; sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ."""),
    # what is known about the entities that are not finished yet: whether they are IRIs, and the values they have
    case("qualifiedMaxCount-that-an-earlier-entity-would-exceed-as-a-value-that-counts", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:nodeKind sh:IRI ] ;
                          sh:qualifiedMaxCount 0 ] ."""),
    case("qualifiedMaxCount-that-an-earlier-entity-can-exceed", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMaxCount 1 ;
                          sh:qualifiedValueShape [ sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ] ."""),
    case("qualifiedMaxCount-of-a-named-shape-that-an-earlier-entity-can-exceed", """ex:S a sh:NodeShape ;
            sh:targetClass ex:Person ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape ex:A ; sh:qualifiedMaxCount 1 ] .
            ex:A a sh:NodeShape ; sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ."""),
    case("qualifiedMaxCount-that-an-earlier-entity-can-exceed-with-a-property-generated-later", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ] ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMaxCount 1 ;
                          sh:qualifiedValueShape [ sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ] ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] ."""),
    case("qualifiedMaxCount-that-an-earlier-entity-can-exceed-with-a-value-that-is-not-known-yet", """ex:S a sh:NodeShape ;
            sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMaxCount 1 ;
                          sh:qualifiedValueShape [ sh:property [ sh:path ex:kind ; sh:hasValue ex:b ] ] ] ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] .""",
         pytest.mark.filterwarnings("ignore:At the recursion limit")),
    # an entity without ex:age conforms to the second shape, unless it is a blank node
    case("qualifiedMaxCount-of-a-shape-with-an-optional-property", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:knows ; sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 2 ] ;
            sh:property [ sh:path ex:knows ; sh:qualifiedMaxCount 0 ; sh:qualifiedValueShape [ sh:nodeKind sh:IRI ;
                              sh:property [ sh:path ex:age ; sh:minCount 0 ; sh:datatype xsd:integer ] ] ] ."""),
    # the earlier entities are the values of ex:likes: all are IRIs, so ex:knows needs a new one
    case("qualifiedMaxCount-that-every-earlier-entity-would-exceed", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:likes ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:nodeKind sh:IRI ] ] ;
            sh:property [ sh:path ex:knows ; sh:class ex:Person ; sh:minCount 1 ;
                          sh:qualifiedValueShape [ sh:nodeKind sh:IRI ] ; sh:qualifiedMaxCount 0 ] ."""),
    case("qualifiedMaxCounts-of-a-path-with-the-node-itself-as-a-value", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:knows ] ; sh:minCount 2 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ] ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ;
            sh:property [ sh:path [ sh:zeroOrOnePath ex:knows ] ; sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ;
                          sh:qualifiedValueShape [ sh:class ex:Person ; sh:nodeKind sh:BlankNodeOrIRI ] ] ."""),
    # whether the entity that a value belongs to counts is not known yet when the values of its reverse path are generated
    case("qualifiedValueShape-of-a-reverse-path-with-a-property-generated-later", """ex:S a sh:NodeShape ;
            sh:targetClass ex:Person ; sh:property [ sh:path ex:owns ; sh:class ex:Pet ; sh:minCount 1 ] ;
            sh:property [ sh:path ex:kind ; sh:in ( ex:a ex:b ) ; sh:minCount 1 ; sh:maxCount 1 ] .
            ex:PetShape a sh:NodeShape ; sh:targetClass ex:Pet ;
            sh:property [ sh:path [ sh:inversePath ex:owns ] ; sh:qualifiedMinCount 1 ;
                          sh:qualifiedValueShape [ sh:property [ sh:path ex:kind ; sh:hasValue ex:a ] ] ] ."""),
    # the entity that a value belongs to is an IRI, so the other values of the reverse path are blank nodes
    case("qualifiedMaxCount-of-a-reverse-path-with-other-values", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:owns ; sh:class ex:Pet ; sh:minCount 1 ] .
            ex:PetShape a sh:NodeShape ; sh:targetClass ex:Pet ;
            sh:property [ sh:path [ sh:inversePath ex:owns ] ; sh:minCount 3 ; sh:maxCount 3 ;
                          sh:or ( [ sh:nodeKind sh:IRI ] [ sh:nodeKind sh:BlankNode ] ) ;
                          sh:qualifiedValueShape [ sh:nodeKind sh:IRI ] ; sh:qualifiedMaxCount 1 ] ."""),
    case("qualifiedMaxCount-of-a-reverse-path-with-other-values-that-count", """ex:S a sh:NodeShape ; sh:targetClass ex:Person ;
            sh:property [ sh:path ex:owns ; sh:class ex:Pet ; sh:minCount 1 ] .
            ex:PetShape a sh:NodeShape ; sh:targetClass ex:Pet ;
            sh:property [ sh:path [ sh:inversePath ex:owns ] ; sh:maxCount 3 ;
                          sh:or ( [ sh:nodeKind sh:IRI ] [ sh:nodeKind sh:BlankNode ] ) ;
                          sh:qualifiedValueShape [ sh:nodeKind sh:IRI ] ; sh:qualifiedMaxCount 1 ] ;
            sh:property [ sh:path [ sh:inversePath ex:owns ] ; sh:qualifiedMinCount 2 ;
                          sh:qualifiedValueShape [ sh:property [ sh:path ex:age ; sh:minCount 1 ] ] ] ."""),
]


@pytest.mark.parametrize("shapes", CASES)
def test_constraint(shapes):
    assert_conforms(generate_and_validate(shapes))


# Closure (see test_closure.py) uses existing entities as values only where it can check that they conform, so all
# cases conform with it as well
@pytest.mark.parametrize("shapes", CASES)
def test_constraint_with_closure(shapes):
    assert_conforms(generate_and_validate(shapes, close=True))


# With reuse, values are existing entities only where they conform (see test_reuse.py), so all cases conform with it
# as well
@pytest.mark.parametrize("shapes", CASES)
def test_constraint_with_reuse(shapes):
    assert_conforms(generate_and_validate(shapes, reuse=0.5))


# --- The example from the paper (IJCKG 2025, Listing 1) -------------------------------------------------------------

PAPER_LISTING_1 = """
ex:PersonShape a sh:NodeShape ;
    sh:targetClass schema:Person ;
    sh:xone ( [ sh:property [ sh:path schema:givenName ; sh:datatype xsd:string ; sh:minCount 1 ] ;
                sh:property [ sh:path schema:familyName ; sh:datatype xsd:string ; sh:minCount 1 ] ]
              [ sh:path schema:name ; sh:datatype xsd:string ; sh:minCount 1 ] ) ;
    sh:property [ sh:path schema:birthDate ; sh:lessThan schema:deathDate ; sh:minCount 1 ; sh:maxCount 1 ] ;
    sh:property [ sh:path schema:gender ; sh:in ( "female" "male" ) ; sh:maxCount 1 ] ;
    sh:property [ sh:path ex:workMail ; sh:pattern "^[a-z0-9]+\\\\.[a-z0-9]+@work\\\\.[a-z]{2,3}$" ] ;
    sh:property [ sh:path schema:email ; sh:maxCount 1 ] ;
    sh:property [ sh:path schema:telephone ] ;
    sh:property [ sh:path schema:jobTitle ] ;
    sh:property [ sh:path schema:address ; sh:node ex:AddressShape ; sh:minCount 1 ] .

ex:AddressShape a sh:NodeShape ;
    sh:class schema:PostalAddress ;
    sh:property [ sh:path schema:streetAddress ; sh:datatype xsd:string ] ;
    sh:property [ sh:path schema:postalCode ;
                  sh:or ( [ sh:datatype xsd:integer ; sh:minInclusive 10100 ; sh:maxInclusive 10999 ]
                          [ sh:datatype xsd:string ] ) ] .
"""


def test_paper_listing_1():
    assert_conforms(generate_and_validate(PAPER_LISTING_1))


# --- Realistic values ------------------------------------------------------------------------------------------------

def _generated_given_names(schema_namespace):
    shapes = load_shapes(f"""
        @prefix s: <{schema_namespace}> .
        ex:PersonShape a sh:NodeShape ; sh:targetClass s:Person ; sh:property [ sh:path s:givenName ; sh:minCount 1 ] .
    """)
    data = generate(shapes)
    return {str(o) for o in data.objects(None, URIRef(schema_namespace + "givenName"))}


KNOWN_GIVEN_NAMES = set(dataset_dictionary["givenNameMale"]) | set(dataset_dictionary["givenNameFemale"])


def test_schema_org_given_names_come_from_the_name_lists():
    names = _generated_given_names("http://schema.org/")
    assert names and names <= KNOWN_GIVEN_NAMES


def test_https_schema_org_given_names_come_from_the_name_lists():
    names = _generated_given_names("https://schema.org/")
    assert names and names <= KNOWN_GIVEN_NAMES
