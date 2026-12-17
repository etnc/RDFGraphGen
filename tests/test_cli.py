"""Tests of the rdfgen command-line interface."""
import pytest
from rdflib import Graph, RDF, SH

from support import PREFIXES, REPO_ROOT

from rdf_graph_gen import __version__
from rdf_graph_gen.script import EXIT_ERROR, EXIT_NONCONFORMING, EXIT_NOTHING_CHECKED, EXIT_OK, main

SHAPES = PREFIXES + """
ex:ValueShape a sh:NodeShape ;
    sh:property [ sh:path ex:value ; sh:datatype xsd:integer ; sh:minCount 1 ] .
"""
# A shape that no graph can satisfy: generation can never produce conforming data for it.
UNSATISFIABLE_SHAPES = PREFIXES + """
ex:ImpossibleShape a sh:NodeShape ;
    sh:property [ sh:path ex:value ; sh:minCount 3 ; sh:maxCount 2 ] .
"""


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_validate_command_conforming_graph(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    data = write(tmp_path, "data.ttl", PREFIXES + "ex:n1 sh:description ex:ValueShape ; ex:value 7 .")
    assert main(["validate", shapes, data]) == EXIT_OK
    assert "Conformance check: CONFORMS" in capsys.readouterr().out


def test_validate_command_nonconforming_graph_writes_report(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    data = write(tmp_path, "data.ttl", PREFIXES + 'ex:n1 sh:description ex:ValueShape ; ex:value "seven" .')
    report = tmp_path / "report.ttl"
    assert main(["validate", shapes, data, "--report", str(report)]) == EXIT_NONCONFORMING
    assert "DOES NOT CONFORM" in capsys.readouterr().out
    assert (None, RDF.type, SH.ValidationReport) in Graph().parse(report)


def test_validate_command_declared_targets_only(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    data = write(tmp_path, "data.ttl", PREFIXES + 'ex:n1 sh:description ex:ValueShape ; ex:value "seven" .')
    assert main(["validate", shapes, data, "--declared-targets-only"]) == EXIT_NOTHING_CHECKED
    assert "NOTHING CHECKED" in capsys.readouterr().out


def test_validate_command_nothing_checked(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)  # no target declarations
    data = write(tmp_path, "data.ttl", PREFIXES + "ex:n1 ex:value 7 .")  # no provenance links
    assert main(["validate", shapes, data]) == EXIT_NOTHING_CHECKED
    assert "NOTHING CHECKED" in capsys.readouterr().out


def test_validate_command_missing_file(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    assert main(["validate", shapes, str(tmp_path / "missing.ttl")]) == EXIT_ERROR
    assert "cannot read" in capsys.readouterr().err


@pytest.mark.parametrize("content", [None, "ex:a ex:b ."], ids=["missing", "invalid-turtle"])
def test_generate_from_a_shapes_file_that_cannot_be_read(tmp_path, capsys, content):
    shapes = tmp_path / "shapes.ttl"
    if content is not None:
        shapes.write_text(PREFIXES + content, encoding="utf-8")
    output = tmp_path / "out.ttl"
    # an error (not a traceback with exit status 1, which means that the graph does not conform)
    assert main([str(shapes), str(output), "5", "-p", "1"]) == EXIT_ERROR
    assert "cannot read" in capsys.readouterr().err
    assert not output.exists()  # nothing is written


def test_generate_into_a_directory_that_does_not_exist(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    assert main([shapes, str(tmp_path / "missing" / "out.ttl"), "5", "-p", "1"]) == EXIT_ERROR
    assert "cannot write" in capsys.readouterr().err


def test_generation_prints_the_structure_of_the_graph(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    assert main([shapes, str(tmp_path / "out.ttl"), "3", "-p", "1", "-s", "1"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "Graph structure: 6 triples, 3 nodes (entities and blank nodes), 0 links between them" in out
    assert "Connected components: 3 (the largest has 1 node)" in out


def test_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out


@pytest.mark.parametrize("scale_factor", ["0", "-5", "ten"])
def test_scale_factor_must_be_a_positive_integer(tmp_path, scale_factor):
    with pytest.raises(SystemExit) as exit_info:
        main([write(tmp_path, "shapes.ttl", SHAPES), str(tmp_path / "out.ttl"), scale_factor])
    assert exit_info.value.code == EXIT_ERROR


def test_batch_size_must_be_a_positive_integer(tmp_path):
    with pytest.raises(SystemExit) as exit_info:
        main([write(tmp_path, "shapes.ttl", SHAPES), str(tmp_path / "out.ttl"), "10", "-b", "0"])
    assert exit_info.value.code == EXIT_ERROR


def test_report_requires_validate(tmp_path):
    with pytest.raises(SystemExit) as exit_info:
        main([write(tmp_path, "shapes.ttl", SHAPES), str(tmp_path / "out.ttl"), "10", "--report", "r.ttl"])
    assert exit_info.value.code == EXIT_ERROR


def test_generate_with_validate_conforming(tmp_path, capsys):
    # several batches in two worker processes
    shapes = str(REPO_ROOT / "experiment_suite" / "shape-single-simple.ttl")
    output = tmp_path / "out.ttl"
    assert main([shapes, str(output), "25", "-b", "10", "-p", "2", "--validate"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "Conformance check: CONFORMS" in out
    assert "Focus nodes checked: 25 " in out
    assert len(set(Graph().parse(output).subjects(SH.description, None))) == 25


def test_generate_with_validate_nonconforming(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", UNSATISFIABLE_SHAPES)
    assert main([shapes, str(tmp_path / "out.ttl"), "5", "-p", "1", "--validate"]) == EXIT_NONCONFORMING
    assert "DOES NOT CONFORM" in capsys.readouterr().out


def test_generate_with_validate_merges_batch_reports(tmp_path):
    shapes = write(tmp_path, "shapes.ttl", UNSATISFIABLE_SHAPES)
    report = tmp_path / "report.ttl"
    status = main([shapes, str(tmp_path / "out.ttl"), "7", "-b", "3", "-p", "1", "--validate", "--report", str(report)])
    assert status == EXIT_NONCONFORMING
    report_graph = Graph().parse(report)
    reports = list(report_graph.subjects(RDF.type, SH.ValidationReport))
    assert len(reports) == 1  # one report for the whole graph, not one per batch
    assert len(list(report_graph.objects(reports[0], SH.result))) == 7  # one sh:minCount result per entity


def test_generate_rdf_overwrites_the_output_file(tmp_path):
    from rdf_graph_gen.rdf_graph_generator import generate_rdf
    shapes = str(REPO_ROOT / "experiment_suite" / "shape-single-simple.ttl")
    output = tmp_path / "out.ttl"
    generate_rdf(shapes, str(output), 10, seed=1)
    first = output.read_text(encoding="utf-8")
    generate_rdf(shapes, str(output), 10, seed=1)
    assert output.read_text(encoding="utf-8") == first  # previously, the second run was appended


def test_generate_without_provenance(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    output = tmp_path / "out.ttl"
    assert main([shapes, str(output), "20", "--seed", "1", "--processes", "1", "--validate", "--no-provenance"]) == EXIT_OK
    out = capsys.readouterr().out
    # every entity is still checked against its shape during generation
    assert "Conformance check: CONFORMS" in out and "(20 against the shape they were generated from" in out
    data = Graph().parse(output)
    assert len(set(data.subjects(None, None))) == 20 and not list(data.triples((None, SH.description, None)))
    # without the links, 'rdfgen validate' finds nothing to check for shapes without target declarations
    assert main(["validate", shapes, str(output)]) == EXIT_NOTHING_CHECKED


def test_generate_with_a_base_iri(tmp_path):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    output = tmp_path / "out.ttl"
    assert main([shapes, str(output), "5", "--seed", "1", "--processes", "1", "--base-iri",
                 "https://data.example.com/"]) == EXIT_OK
    entities = set(Graph().parse(output).subjects(SH.description, None))
    assert sorted(map(str, entities)) == [f"https://data.example.com/Value_{index}" for index in range(1, 6)]


def test_generate_with_an_invalid_base_iri(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    with pytest.raises(SystemExit) as exit_info:
        main([shapes, str(tmp_path / "out.ttl"), "5", "--base-iri", "data/"])
    assert exit_info.value.code == 2
    assert "absolute IRI" in capsys.readouterr().err


def test_generate_in_ntriples(tmp_path):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    output = tmp_path / "out.txt"
    assert main([shapes, str(output), "5", "--seed", "1", "--processes", "1", "--format", "ntriples"]) == EXIT_OK
    assert len(set(Graph().parse(output, format="nt").subjects(SH.description, None))) == 5


def test_generate_in_an_unknown_format(tmp_path, capsys):
    shapes = write(tmp_path, "shapes.ttl", SHAPES)
    with pytest.raises(SystemExit) as exit_info:
        main([shapes, str(tmp_path / "out.xml"), "5", "--format", "xml"])
    assert exit_info.value.code == 2
    assert "invalid choice" in capsys.readouterr().err
