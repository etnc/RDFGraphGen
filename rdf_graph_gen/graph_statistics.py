"""
Statistics of the structure of a generated graph: how many triples it has, and how its entities are linked.

The nodes are the generated entities and the blank nodes (e.g. the intermediate nodes of sequence paths). Classes,
shapes and constants from the shapes (e.g. the values of sh:in) are not nodes: many entities link to each of them,
so counting them would join entities that are not linked to each other. A link is a triple between two nodes. The
connected components ignore the direction of the links, and the average degree counts both ends of each link.
"""
from dataclasses import dataclass

from rdflib import BNode
from rdflib.namespace import SH


@dataclass
class GraphStatistics:
    triples: int = 0
    nodes: int = 0
    links: int = 0
    components: int = 0
    largest_component: int = 0

    def add(self, other):
        """Add the statistics of another batch. Batches are disjoint: no link joins entities of two batches."""
        self.triples += other.triples
        self.nodes += other.nodes
        self.links += other.links
        self.components += other.components
        self.largest_component = max(self.largest_component, other.largest_component)

    @property
    def average_degree(self):
        return 2 * self.links / self.nodes if self.nodes else 0.0

    def format(self):
        """A human-readable summary."""
        return (f"Graph structure: {_count(self.triples, 'triple')}, {_count(self.nodes, 'node')} (entities and "
                f"blank nodes), {_count(self.links, 'link')} between them\n"
                f"  Connected components: {self.components} (the largest has {_count(self.largest_component, 'node')})\n"
                f"  Average degree: {self.average_degree:.2f}")


def _count(number, noun):
    return f"{number} {noun}{'' if number == 1 else 's'}"


def graph_statistics(graph):
    """
    The statistics of a graph. The entities are those of a generated graph (entity_shapes), or else the nodes that
    link to a shape (sh:description).
    """
    entity_shapes = getattr(graph, "entity_shapes", None)
    if entity_shapes is None:
        entity_shapes = graph.subject_objects(SH.description)
    entities = {entity for entity, _ in entity_shapes}

    numbers = {}  # the number of each node
    parent = []  # union-find over the numbers

    def number(term):
        if term not in numbers:
            numbers[term] = len(parent)
            parent.append(len(parent))
        return numbers[term]

    def root(node):
        top = node
        while parent[top] != top:
            top = parent[top]
        while node != top:
            parent[node], node = top, parent[node]
        return top

    links = 0
    for triple in graph:
        ends = [number(term) for term in triple[::2] if term in entities or isinstance(term, BNode)]
        if len(ends) == 2:
            links += 1
            first, second = root(ends[0]), root(ends[1])
            if first != second:
                parent[second] = first

    sizes = {}
    for node in range(len(parent)):
        top = root(node)
        sizes[top] = sizes.get(top, 0) + 1
    return GraphStatistics(triples=len(graph), nodes=len(parent), links=links, components=len(sizes),
                           largest_component=max(sizes.values(), default=0))
