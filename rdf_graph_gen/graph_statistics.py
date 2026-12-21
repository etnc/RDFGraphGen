"""
Statistics of the structure of a generated graph: how many triples it has, and how its entities are linked.

The nodes are the generated entities, with a shape or not (e.g. the values of sh:nodeKind sh:IRI), and the blank
nodes (e.g. the intermediate nodes of sequence paths). Classes, shapes and constants from the shapes (e.g. the values
of sh:in) are not nodes: many entities link to each of them, so counting them would join entities that are not linked
to each other. A link is a triple between two nodes. The connected components ignore the direction of the links, and
the average degree counts both ends of each link.

The statistics of a graph generated in batches are computed per batch and combined (see StatisticsAccumulator). With
reuse, a batch can link to entities of other batches: such a link counts in the batch that has its triple, and the
entity is a node of its own batch; the components that such links join are merged across the batches. A triple that
several batches generate (between terms of the shapes, e.g. the class of a value of sh:in) counts once. An IRI that
several batches generate from a pattern (sh:pattern: a batch avoids only the IRIs it generated) is a node of each.
"""
from array import array
from dataclasses import dataclass, field
from typing import Optional

from rdflib import BNode
from rdflib.namespace import SH


@dataclass
class BatchComponents:
    """
    The components of a batch of a generated graph that links to entities of other batches or whose entities other
    batches can link to (with reuse), for merging them with those of the other batches (see StatisticsAccumulator).
    """
    sizes: list  # the number of nodes of the batch in each of its components (numbered from 0)
    linkable: list  # (shape, index, component) for each entity of the batch that other batches can link to
    linked: list  # (shape, index, component) for each entity of another batch that the batch links to


@dataclass
class GraphStatistics:
    triples: int = 0
    nodes: int = 0
    links: int = 0
    components: int = 0
    largest_component: int = 0
    # for a batch with links to other batches (see graph_statistics)
    batch_components: Optional[BatchComponents] = field(default=None, compare=False, repr=False)
    # for a batch: the triples that other batches can have as well (see graph_statistics)
    shared_triples: frozenset = field(default=frozenset(), compare=False, repr=False)

    def add(self, other):
        """Add the statistics of another part of a graph that no link joins to this one (see StatisticsAccumulator)."""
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
    The statistics of a graph. The entities are the IRIs that a generated graph generated (with a shape, see
    entity_shapes, or not, see iris_from_constraints), or else, e.g. for a graph read from a file, the nodes that link
    to a shape (sh:description): a file does not tell the other generated IRIs from constants. For a batch of a
    generated graph that links to entities of other batches or whose entities other batches can link to (with reuse),
    batch_components holds what merging needs. For a generated graph, shared_triples are its triples without a node,
    e.g. the class of a value of sh:in: other batches can generate them as well.
    """
    entity_shapes = getattr(graph, "entity_shapes", None)
    if entity_shapes is None:
        entity_shapes = graph.subject_objects(SH.description)
    entities = {entity for entity, _ in entity_shapes}
    generated = getattr(graph, "iris_from_constraints", None)
    if generated is not None:
        entities.update(generated.values())
    # the entities of other batches that this batch links to (see GeneratedGraph): the links to them count here, but
    # they are nodes of their own batches
    others = {entity: target for entity, target in getattr(graph, "linked_entities", {}).items()
              if entity not in entities}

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

    shared = set()

    links = 0
    for triple in graph:
        ends = [number(term) for term in triple[::2] if term in entities or term in others or isinstance(term, BNode)]
        if len(ends) == 2:
            links += 1
            first, second = root(ends[0]), root(ends[1])
            if first != second:
                parent[second] = first
        elif not ends and generated is not None:
            shared.add(triple)

    sizes = {}  # the number of nodes of each component, by its root (the entities of other batches do not count)
    for term, node in numbers.items():
        top = root(node)
        sizes[top] = sizes.get(top, 0) + (term not in others)
    own = [size for size in sizes.values() if size]
    statistics = GraphStatistics(triples=len(graph), nodes=sum(own), links=links, components=len(own),
                                 largest_component=max(own, default=0), shared_triples=frozenset(shared))
    linkable = getattr(graph, "linkable_entities", {})
    if others or linkable:
        components = {top: component for component, top in enumerate(sizes)}

        def located(records):
            return [(target.shape, target.index, components[root(numbers[entity])])
                    for entity, target in records.items() if entity in numbers]

        statistics.batch_components = BatchComponents(sizes=list(sizes.values()), linkable=located(linkable),
                                                      linked=located(others))
    return statistics


class StatisticsAccumulator:
    """
    Combines the statistics of the batches of a generated graph into those of the whole graph. The components that
    links between batches join (see BatchComponents) are merged once all batches are added; the others are counted
    as they are. Memory: a few numbers for each component of such batches, for each entity that other batches can link
    to (by shape and index), and for each link to an entity of another batch.
    """

    def __init__(self):
        self._total = GraphStatistics()
        self._parent, self._sizes = array("q"), array("q")  # union-find over the components of all batches
        self._linkable = {}  # shape: the component of each of its entities by index - 1 (-1: none)
        self._linked = array("q")  # (component, shape number, index) for each link to an entity of another batch
        self._shapes = {}  # shape: its number
        self._shared = set()  # the triples that several batches can have (see GraphStatistics.shared_triples)

    def add(self, statistics):
        """Add the statistics of a batch (see graph_statistics)."""
        self._total.triples -= len(statistics.shared_triples)
        self._shared |= statistics.shared_triples
        batch = statistics.batch_components
        if batch is None:
            self._total.add(statistics)
            return
        self._total.triples += statistics.triples
        self._total.nodes += statistics.nodes
        self._total.links += statistics.links
        offset = len(self._parent)
        self._parent.extend(range(offset, offset + len(batch.sizes)))
        self._sizes.extend(batch.sizes)
        for shape, index, component in batch.linkable:
            components = self._linkable.setdefault(shape, array("q"))
            if len(components) < index:
                components.extend([-1] * (index - len(components)))
            components[index - 1] = offset + component
        for shape, index, component in batch.linked:
            self._linked.extend((offset + component, self._shapes.setdefault(shape, len(self._shapes)), index))

    def summary(self):
        """The statistics of the whole graph (once all batches are added)."""
        total = GraphStatistics(self._total.triples + len(self._shared), self._total.nodes, self._total.links,
                                self._total.components, self._total.largest_component)
        parent, sizes = array("q", self._parent), array("q", self._sizes)

        def root(component):
            top = component
            while parent[top] != top:
                top = parent[top]
            while component != top:
                parent[component], component = top, parent[component]
            return top

        shapes = {number: shape for shape, number in self._shapes.items()}
        only_linked = {}  # the entities that are nodes only through the links to them (no triples in their batch)
        for position in range(0, len(self._linked), 3):
            component, shape, index = self._linked[position:position + 3]
            components = self._linkable.get(shapes[shape], ())
            target = components[index - 1] if index <= len(components) else -1
            if target < 0:
                if (shape, index) not in only_linked:
                    only_linked[shape, index] = len(parent)
                    parent.append(len(parent))
                    sizes.append(1)
                    total.nodes += 1
                target = only_linked[shape, index]
            first, second = root(component), root(target)
            if first != second:
                parent[second] = first
                sizes[first] += sizes[second]
        # (a component without nodes of its own batch has an entity of another batch, and is merged with its component)
        merged = [sizes[component] for component in range(len(parent)) if parent[component] == component]
        total.components += len(merged)
        total.largest_component = max([total.largest_component] + merged)
        return total
