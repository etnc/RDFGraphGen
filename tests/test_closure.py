"""
Tests of closure (close=True, --close): a required value of a property is an existing entity of the same top-level
entity where possible, instead of a new entity.
"""
from collections import defaultdict
from itertools import combinations

import pytest
from rdflib import RDF, Graph, URIRef

from support import PREFIXES, assert_conforms, load_shapes

from rdf_graph_gen.graph_statistics import graph_statistics
from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
from rdf_graph_gen.rdf_graph_generator import generate_graph
from rdf_graph_gen.script import EXIT_OK, main
from rdf_graph_gen.validation import validate_generated

EX = "http://example.org/"

# Every resource is on at least three links, and every link has two resources as its ends. A full mesh of four
# resources (K4) satisfies this, but so do two resources linked three times
MESH = """
    ex:Mesh a sh:NodeShape ; sh:targetClass ex:Resource ;
        sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:class ex:Link ; sh:nodeKind sh:IRI ; sh:minCount 3 ;
                      sh:node ex:TwoEnds ] .
    ex:TwoEnds a sh:NodeShape ;
        sh:property [ sh:path ex:end ; sh:class ex:Resource ; sh:minCount 2 ; sh:maxCount 2 ; sh:node ex:Corner ] .
    ex:Corner a sh:NodeShape ;
        sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:class ex:Link ; sh:minCount 3 ] .
"""

# An order of two items, each with a buyer: a customer like the one of the order
ORDER = """
    ex:OrderShape a sh:NodeShape ; sh:targetClass ex:Order ;
        sh:property [ sh:path ex:customer ; sh:node ex:CustomerShape ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:item ; sh:node ex:ItemShape ; sh:minCount 2 ; sh:maxCount 2 ] .
    ex:ItemShape a sh:NodeShape {item} ;
        sh:property [ sh:path ex:buyer ; sh:node ex:CustomerShape ; sh:minCount 1 ; sh:maxCount 1 {buyer} ] .
    ex:CustomerShape a sh:NodeShape ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] {customer} .
"""


def order_shapes(item="", buyer="", customer=""):
    return load_shapes(ORDER.format(item=item, buyer=buyer, customer=customer))


def links(graph):
    """The ends of each link of a mesh."""
    ends = defaultdict(set)
    for link, resource in graph.subject_objects(URIRef(EX + "end")):
        ends[link].add(resource)
    return ends


def full_meshes(ends):
    """The sets of four resources that are all linked to each other (K4)."""
    neighbours = defaultdict(set)
    for resources in ends.values():
        for a, b in combinations(resources, 2):
            neighbours[a].add(b)
            neighbours[b].add(a)
    return [four for four in combinations(sorted(neighbours), 4)
            if all(b in neighbours[a] for a, b in combinations(four, 2))]


def buyers(graph, order):
    return {buyer for item in graph.objects(order, URIRef(EX + "item"))
            for buyer in graph.objects(item, URIRef(EX + "buyer"))}


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_closure_generates_a_full_mesh(seed):
    shapes = load_shapes(MESH)
    graph = generate_graph(shapes, 1, seed=seed, close=True)
    assert_conforms(validate_generated(shapes, graph))
    ends = links(graph)
    assert {len(resources) for resources in ends.values()} == {2}
    # no two links have the same ends: a repeated pair of neighbours is avoided
    assert len({frozenset(resources) for resources in ends.values()}) == len(ends)
    assert full_meshes(ends)
    # A resource stops getting new links once others have linked to it often enough: the top-level resource and four
    # resources of ex:Corner (a resource of ex:Mesh is not one of ex:Corner, so closure does not link to it)
    assert len(ends) == 9
    assert len({resource for resources in ends.values() for resource in resources}) == 5


# pySHACL warns when it validates recursive shapes (their semantics is not defined by the SHACL specification)
@pytest.mark.filterwarnings("ignore:Warning, A Recursive Shape")
def test_closure_closes_a_ring():
    # Every resource is on exactly two links, and every link has exactly two ends. Without closure, generation never
    # ends on its own: at the recursion limit, an earlier entity gets one value too many (see the README)
    shapes = load_shapes("""
        ex:R a sh:NodeShape ; sh:targetClass ex:Resource ;
            sh:property [ sh:path [ sh:inversePath ex:end ] ; sh:node ex:L ; sh:minCount 2 ; sh:maxCount 2 ] .
        ex:L a sh:NodeShape ; sh:property [ sh:path ex:end ; sh:node ex:R ; sh:minCount 2 ; sh:maxCount 2 ] .
    """)
    graph = generate_graph(shapes, 3, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    ends = links(graph)
    assert {len(resources) for resources in ends.values()} == {2}
    assert len({frozenset(resources) for resources in ends.values()}) == len(ends)
    # (checked here as well, since pySHACL stops following recursive shapes after a few levels)
    on_links = defaultdict(int)
    for resources in ends.values():
        for resource in resources:
            on_links[resource] += 1
    assert set(on_links.values()) == {2}
    assert len(on_links) == len(set(graph.subjects(RDF.type, URIRef(EX + "Resource"))))


def test_closure_uses_entities_of_the_same_top_level_entity_only():
    shapes = load_shapes(MESH)
    graph = generate_graph(shapes, 5, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    assert graph_statistics(graph).components == 5


def test_a_required_value_is_an_existing_entity():
    shapes = order_shapes()
    graph = generate_graph(shapes, 4, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    for order in graph.subjects(RDF.type, URIRef(EX + "Order")):
        customers = set(graph.objects(order, URIRef(EX + "customer"))) | buyers(graph, order)
        assert len(customers) == 1


def test_without_closure_every_value_is_a_new_entity():
    graph = generate_graph(order_shapes(), 4, seed=1)
    for order in graph.subjects(RDF.type, URIRef(EX + "Order")):
        assert len(set(graph.objects(order, URIRef(EX + "customer"))) | buyers(graph, order)) == 3


def test_closure_respects_the_maximum_of_the_reverse_path():
    # a customer is the buyer of at most one item
    shapes = order_shapes(customer="; sh:property [ sh:path [ sh:inversePath ex:buyer ] ; sh:maxCount 1 ]")
    graph = generate_graph(shapes, 4, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    for order in graph.subjects(RDF.type, URIRef(EX + "Order")):
        assert len(buyers(graph, order)) == 2


def test_closure_uses_only_entities_of_the_class_of_the_property():
    # the buyers must be members, which the customer of the order is not
    shapes = order_shapes(buyer="; sh:class ex:Member")
    graph = generate_graph(shapes, 4, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    for order in graph.subjects(RDF.type, URIRef(EX + "Order")):
        assert len(buyers(graph, order)) == 1


def test_closure_never_gives_an_entity_another_value_of_a_path_with_alternatives():
    # a customer is the customer or a buyer of one order only, which closure does not check: the buyers are new
    # customers
    shapes = order_shapes(customer="; sh:property [ sh:path [ sh:alternativePath ( [ sh:inversePath ex:customer ] "
                                   "[ sh:inversePath ex:buyer ] ) ] ; sh:maxCount 1 ]")
    graph = generate_graph(shapes, 4, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    for order in graph.subjects(RDF.type, URIRef(EX + "Order")):
        assert len(set(graph.objects(order, URIRef(EX + "customer"))) | buyers(graph, order)) == 3


@pytest.mark.parametrize("seed", range(1, 6))
def test_closure_never_uses_an_entity_of_a_rejected_attempt(seed):
    # Half the items are rejected (sh:not) and generated again. The buyer of the first item is generated with it, so
    # it is removed with a rejected item, and must not be the buyer of a later item
    shapes = load_shapes("""
        ex:OrderShape a sh:NodeShape ;
            sh:property [ sh:path ex:item ; sh:node ex:ItemShape ; sh:minCount 3 ; sh:maxCount 3 ] .
        ex:ItemShape a sh:NodeShape ; sh:not [ sh:property [ sh:path ex:price ; sh:minInclusive 50 ] ] ;
            sh:property [ sh:path ex:price ; sh:datatype xsd:integer ; sh:minInclusive 0 ; sh:maxInclusive 99 ;
                          sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:buyer ; sh:node ex:CustomerShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:CustomerShape a sh:NodeShape ;
            sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    """)
    assert_conforms(validate_generated(shapes, generate_graph(shapes, 10, seed=seed, close=True)))


def test_closure_never_breaks_a_negated_shape_of_an_existing_entity():
    # a customer is the buyer of fewer than two items (sh:not), so the second item needs another buyer
    shapes = order_shapes(customer="; sh:not [ sh:property [ sh:path [ sh:inversePath ex:buyer ] ; sh:minCount 2 ] ]")
    graph = generate_graph(shapes, 4, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    for order in graph.subjects(RDF.type, URIRef(EX + "Order")):
        assert len(buyers(graph, order)) == 2


# The customer of an order is a VIP, and the shape of VIPs constrains the items they buy ({vip}). The buyer of an item
# only has to be a customer, so closure must not use the VIP, whose constraint the item would break
VIP_ORDER = """
    ex:OrderShape a sh:NodeShape ; sh:targetClass ex:Order ;
        sh:property [ sh:path ex:customer ; sh:node ex:CustomerShape ; sh:class ex:VIP ; sh:minCount 1 ;
                      sh:maxCount 1 ] ;
        sh:property [ sh:path ex:item ; sh:node ex:ItemShape ; sh:class ex:Cheap ; sh:minCount 2 ; sh:maxCount 2 ] .
    ex:ItemShape a sh:NodeShape ;
        sh:property [ sh:path ex:buyer ; sh:node ex:CustomerShape ; sh:minCount 1 ; sh:maxCount 1 ] ;
        sh:property [ sh:path ex:category ; sh:class ex:Category ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:CustomerShape a sh:NodeShape ;
        sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
    ex:VIPShape a sh:NodeShape ; sh:targetClass ex:VIP ; sh:property [ {vip} ; sh:minCount 0 ] .
"""


@pytest.mark.parametrize("vip", [
    # the items that a VIP buys are paid items, which these items are not
    "sh:path [ sh:inversePath ex:buyer ] ; sh:class ex:PaidItem",
    # the categories of the items that a VIP buys are cheap: the items are, but their categories are not
    "sh:path ( [ sh:inversePath ex:buyer ] ex:category ) ; sh:class ex:Cheap",
], ids=["reverse-path", "sequence-path"])
def test_closure_never_breaks_a_constraint_of_an_existing_entity_on_its_new_value(vip):
    shapes = load_shapes(VIP_ORDER.replace("{vip}", vip))
    graph = generate_graph(shapes, 4, seed=1, close=True)
    assert_conforms(validate_generated(shapes, graph))
    vips = set(graph.subjects(RDF.type, URIRef(EX + "VIP")))
    assert vips and not vips & {buyer for buyer in graph.objects(None, URIRef(EX + "buyer"))}


def test_closure_never_gives_an_entity_of_a_closed_shape_another_property():
    # The gadget of an order is an instance of ex:Gadget, whose shape is closed. A part of an item must conform only
    # to ex:G, and it is linked to the item with ex:partOf, which the closed shape does not allow
    shapes = load_shapes("""
        ex:OrderShape a sh:NodeShape ; sh:targetClass ex:Order ;
            sh:property [ sh:path ex:gadget ; sh:node ex:G ; sh:class ex:Gadget ; sh:minCount 1 ; sh:maxCount 1 ] ;
            sh:property [ sh:path ex:item ; sh:node ex:ItemShape ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:ItemShape a sh:NodeShape ;
            sh:property [ sh:path [ sh:inversePath ex:partOf ] ; sh:node ex:G ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:G a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:datatype xsd:string ; sh:minCount 1 ; sh:maxCount 1 ] .
        ex:GadgetShape a sh:NodeShape ; sh:targetClass ex:Gadget ; sh:closed true ; sh:ignoredProperties ( rdf:type ) ;
            sh:property [ sh:path ex:name ] .
    """)
    assert_conforms(validate_generated(shapes, generate_graph(shapes, 5, seed=1, close=True)))


def test_the_header_records_closure(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + MESH, encoding="utf-8")
    headers = []
    for close in (False, True):
        generator = MultiprocessGenerator(str(shapes), str(tmp_path / "out.ttl"), 1, processes=1, seed=1, close=close)
        headers.append(generator.header())
    assert "--close" not in headers[0]
    assert "Closure (--close)" in headers[1]


def test_the_close_option(tmp_path):
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(PREFIXES + MESH, encoding="utf-8")
    output = tmp_path / "out.ttl"
    assert main([str(shapes), str(output), "1", "-p", "1", "-s", "1", "--close"]) == EXIT_OK
    assert full_meshes(links(Graph().parse(output)))
