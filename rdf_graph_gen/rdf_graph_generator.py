import operator
import random
import re
import unicodedata
import warnings
from collections import Counter, namedtuple
from copy import deepcopy
from urllib.parse import unquote
from rdflib import Graph, BNode, Literal

from rdf_graph_gen.shacl_mapping_generator import *
from rdf_graph_gen.value_generators import *
from rdf_graph_gen.checker import (NOT_CONSTRAINTS, VALUE_CHECKS, all_hold, any_holds, compare, conforms,
                                   exactly_one_holds, has_node_kind, negation, qualified_value_conforms, value_conforms)

# Counters for the identifiers of generated entities (IRIs) and nested values (blank nodes). They are reset at
# the start of every batch, so identifiers depend only on the batch, not on the process that generates it.
COUNTER = 100
BNODE_COUNTER = 0

# Recursive shapes (e.g. a Person who knows a Person): a shape occurs at most this many times on the path from a
# top-level entity to a generated entity. Beyond that, only the required number of values is generated for such a
# property, using earlier entities of that shape where possible, so that generation always ends.
RECURSION_LIMIT = 3

# The number of realistic values (e.g. names from the name lists) that are tried for a value, before a value is
# generated from the constraints of the property instead
REALISTIC_VALUE_ATTEMPTS = 10

"""
Function Explanation:
---------------------
The 'dictionary_to_rdf_graph' function generates RDF triples based on the specified constraints of a SHACL shape
represented as a dictionary.

Parameters:
-----------
shape_dictionary (dict): A dictionary representing a SHACL shape with constraints and properties.
shape_name (str): Name of the SHACL shape.
result (rdflib.Graph): RDF graph to which the generated triples will be added.
parent (rdflib.BNode or None): Parent node in the RDF graph to which the generated triples will be attached.
dictionary (dict): Dictionary containing other SHACL shapes for reference.
property_pair_constraint_components_parent (list): List of property pair constraint components.
parent_class (rdflib.URIRef): URIRef representing the parent class of the SHACL shape.

Returns:
--------
rdflib.BNode or rdflib.URIRef: The RDF node representing the SHACL shape in the generated graph.
"""


def _partners(shape_dictionary):
    """The other properties whose values a property needs: property pairs and dependencies of the heuristics."""
    pairs = {shape_dictionary.get(p) for p in (SH.equals, SH.disjoint, SH.lessThan, SH.lessThanOrEquals)}
    return {p for p in pairs if p is not None} | set(shape_dictionary.get("depends_on", []))


def _branch_as_node_shape(branch):
    """
    A shape of sh:and, sh:or or sh:xone, to be combined with a node shape: a property shape becomes a property of
    the node (and its constraints apply to the node too, if the node is a value, see constraints_on_the_node). Returns
    None for a property shape without a property path (the parser warns).
    """
    sh_path = branch.get(SH.path)
    if sh_path is None:
        return branch
    if not isinstance(sh_path, URIRef) and not branch.get("path_steps") and not branch.get("path_choices"):
        return None
    node_shape = {"properties": {property_key(branch): branch}}
    merge_shape_dictionaries(node_shape, constraints_on_the_node(branch))
    return node_shape


def _ends_with_inverse_step(property_dictionary):
    """Whether the values of the property are reached through an inverse step (they are subjects of triples)."""
    steps = property_dictionary.get("path_steps")
    return bool(steps) and steps[-1][1]


def _add_value(result, node, path, property_dictionary, value, batchID, prefixes=(), incoming=None):
    """
    Add a value of a property to node, following the steps of its path: in the other direction for an inverse step
    (value ex:p node), and through intermediate nodes for a sequence path (node ex:a [ ex:b value ]). An intermediate
    node is a value of the property of node whose path is the start of this path, if there is one (prefixes, see
    _prefix_properties), since it is a value of that property as well: e.g. an alarm on one of the servers that host
    an application, a value of ^ex:hosts/^ex:alarmOn, is raised on one of the values of ^ex:hosts. Otherwise it is a
    fresh blank node. incoming: see _incoming (once linked, that entity is a value of such a property too).
    """
    global BNODE_COUNTER
    steps = property_dictionary.get("path_steps")
    if not steps:
        result.add((node, path, value))
        return
    if steps[-1][1] and isinstance(value, Literal):
        return  # a literal cannot be the subject of a triple (the parser warns about such shapes)
    start, current = 0, node
    for length, _, prefix in prefixes:
        # a literal only before an inverse step (a literal cannot be the subject of a triple)
        candidates = {candidate for candidate in _values(result, node, prefix.get(SH.path), prefix)
                      if steps[length][1] or not isinstance(candidate, Literal)}
        if incoming is not None and _steps(prefix) == incoming[1]:
            candidates = candidates | {incoming[0]}
        if candidates:
            start, current = length, random.choice(sorted(candidates, key=str))
            break
    for index in range(start, len(steps)):
        predicate, inverse = steps[index]
        if index == len(steps) - 1:
            target = value
        else:
            target = _blank_node(batchID, BNODE_COUNTER)
            BNODE_COUNTER += 1
        triple = (target, predicate, current) if inverse else (current, predicate, target)
        if start and triple not in result:
            _LINKS.append(triple)  # it can link two nodes that both existed before (see _remove_nodes_since)
        result.add(triple)
        current = target


def _values(result, node, path, property_dictionary):
    """The current values of a property of node (the nodes reached through the steps of its path)."""
    if "path_expression" in property_dictionary:  # a path with alternatives, which rdflib evaluates
        return set(result.objects(node, property_dictionary["path_expression"]))
    nodes = {node}
    for predicate, inverse in property_dictionary.get("path_steps") or [(path, False)]:
        if inverse:
            nodes = {s for n in nodes for s in result.subjects(predicate, n)}
        else:
            nodes = {o for n in nodes for o in result.objects(n, predicate)}
    return nodes


def _steps(property_dictionary):
    """
    The steps of a property's path, as (predicate, inverse) pairs (see path_steps): one for a predicate path, and none
    for a path with alternatives, whose values are reached through one of several sequences of steps (see
    _realizations).
    """
    if "path_choices" in property_dictionary:
        return []
    return property_dictionary.get("path_steps") or [(property_dictionary.get(SH.path), False)]


def _realizations(property_dictionary):
    """
    The sequences of steps through which the values of a property are reached (see path_choices): one, unless its path
    has alternatives. [] is the node itself, a value of a zero-or-one or zero-or-more path.
    """
    return property_dictionary.get("path_choices") or [_steps(property_dictionary)]


# The constraints of a property that are about all of its values, not about each: sh:minCount, sh:maxCount (see
# _shared_room), sh:hasValue, sh:equals and the qualified cardinality constraints, and the path
_WHOLE_SET_KEYS = {SH.path, "path_steps", "path_choices", "path_expression", "path_repeat", "minimal", SH.minCount,
                   SH.maxCount, SH.hasValue, SH.equals, "qualified", SH.qualifiedValueShape, SH.qualifiedMinCount,
                   SH.qualifiedMaxCount, SH.qualifiedValueShapesDisjoint, "depends_on", "unsupported"}


def _part_constraints(property_dictionary):
    """
    The constraints of a property that the values reached through one of the sequences of steps of its path must
    satisfy too, since they are some of its values: its constraints on each value.
    """
    kept = {key: value for key, value in property_dictionary.items() if key not in _WHOLE_SET_KEYS | {"values"}}
    kept["values"] = {key: value for key, value in property_dictionary.get("values", {}).items()
                      if key not in _WHOLE_SET_KEYS}
    return deepcopy(kept)


def _with_overlapping_properties(property_dictionary, key, properties):
    """
    A property of a node (key: its key in properties, the properties of the node), combined with the constraints that
    its values must satisfy as values of other properties of the node too (see _part_constraints): those whose path
    has alternatives, one of which is its path, and, for a value of a path with alternatives (see _realized), the
    properties with the path of the alternative that it is reached through. The property itself if there are none.
    """
    steps = _steps(property_dictionary)
    others = [other for other_key, other in properties.items() if other_key != key and steps in _realizations(other)
              and ("path_choices" in other or "path_expression" in property_dictionary)]
    if not steps or not others:
        return property_dictionary
    combined = deepcopy(property_dictionary)
    for other in others:
        merge_shape_dictionaries(combined, _part_constraints(other))
        combined = _with_continuation(combined, other, steps)
    return combined


def _continuation(property_dictionary, steps):
    """
    The path from a value of a property, reached through these steps, to other nodes that are values of the property
    too, as the path of a property shape (see path_choices): the one-or-more path at the end of its path (see
    path_repetition), or else the rest of its longer sequences of steps that start with these, e.g. ex:b for a value
    reached through ex:a of ( ex:a [ sh:zeroOrOnePath ex:b ] ). None if there is none.
    """
    repetition = property_dictionary.get("path_repeat")
    if repetition is not None:
        return dict(repetition, path_repeat=repetition)
    rest = [longer[len(steps):] for longer in property_dictionary.get("path_choices", ())
            if len(longer) > len(steps) and longer[:len(steps)] == steps]
    if not rest:
        return None
    return {SH.path: property_dictionary[SH.path], "path_choices": rest, "path_expression": steps_expression(rest)}


def _with_continuation(property_dictionary, other, steps, room=None):
    """
    A property whose values are values of a property of the node (other, possibly the property itself), reached through
    these steps, whose path goes on from them (see _continuation), e.g. ex:p+: the nodes that it reaches from a value
    are values of the other property too. So, if the values are entities, which can have values of their own, they get
    that path as a property with the constraints of the other property on each value, so that those values, and their
    values in turn, satisfy them. It is "minimal": it gets only the values that its sh:minCount requires (none, unless
    a shape of the entity requires some), and it allows no more than the other property has room for (sh:maxCount;
    room: how many values the other property can get besides this one, see _with_room). The property itself for
    other values (e.g. literals).
    """
    continuation = _continuation(other, steps)
    if continuation is None or not (property_dictionary.get(SH.node) is not None
                                    or property_dictionary.get("properties")
                                    or parameter_values(property_dictionary, URIRef(SH['class']))):
        return property_dictionary
    inherited = _part_constraints(other)
    inherited.update(deepcopy(continuation), minimal=True)
    inherited[SH.minCount] = Literal(0)
    if room is not None:
        inherited[SH.maxCount] = Literal(room)
    combined = deepcopy(property_dictionary)
    merge_shape_dictionaries(combined, {"properties": {property_key(inherited): inherited}})
    return combined


def _realized(property_dictionary, steps):
    """
    A property whose path has alternatives, for a value that is reached through one of its sequences of steps: its
    values are still those of the whole path (see _values), and they are added through these steps (see _add_value).
    """
    realized = {key: value for key, value in property_dictionary.items() if key != "path_choices"}
    realized["path_steps"] = steps
    if len(steps) == 1 and not steps[0][1]:
        realized[SH.path] = steps[0][0]  # a predicate (e.g. for the realistic values of some predicates)
    return realized


def _value_property(property_dictionary, key, properties, result, node, dictionary, constant=None):
    """
    The property shape that the next value of a property of node is generated from (key, properties: see
    _with_overlapping_properties). For a path with alternatives, the value is reached through one of its sequences of
    steps, chosen at random, and the property is realized for it (see _realized); None if none can be used (see
    _choice_allowed). constant: the value, if it is given (sh:hasValue). None too if the value would be one too many
    for a property whose path goes on from it (see _with_room).
    """
    choices = property_dictionary.get("path_choices")
    if choices is None:
        return _with_room(property_dictionary, key, properties, result, node, dictionary)
    literal = requires_literal_values(property_dictionary) if constant is None else isinstance(constant, Literal)
    choices = [steps for steps in choices if steps and not (literal and steps[-1][1])
               and _choice_allowed(steps, key, properties, result, node, dictionary, constant)]
    while choices:
        steps = random.choice(choices)
        current = _with_overlapping_properties(_realized(property_dictionary, steps), key, properties)
        current = _with_room(current, key, properties, result, node, dictionary)
        if current is not None:
            return current
        choices.remove(steps)
    return None


def _with_room(property_dictionary, key, properties, result, node, dictionary):
    """
    The property shape that the next value of a property of node is generated from, with the properties of the node
    (properties, with their keys) whose values it is one of and whose path goes on from it (see _with_continuation):
    under sh:maxCount, the value and the nodes that the path reaches from it count, so None if there is no room for
    the value and those that it needs (see _needed_values). (Without sh:maxCount, the other properties are combined
    with the property already, see _with_overlapping_properties.)
    """
    steps, current = _steps(property_dictionary), property_dictionary
    for other_key, other in properties.items():
        continuation = _continuation(other, steps) if steps in _realizations(other) else None
        if continuation is None:
            continue
        room = None
        if SH.maxCount in other:
            room = int(other[SH.maxCount]) - len(_values(result, node, other_key, other)) - 1
            if room < _needed_values(property_dictionary, continuation, dictionary):
                return None
        if other_key == key or room is not None:
            current = _with_continuation(current, other, steps, room)
    return current


def _needed_values(property_dictionary, continuation, dictionary, seen=()):
    """
    The number of nodes that a path (continuation, see _continuation) reaches at least from an entity that is a value
    of a property: the values that the shapes of the entity require (sh:minCount) for its properties that the path goes
    through, and those that these values need in turn (seen: the shapes on the way; a shape that needs entities of its
    own is counted once, since only a cycle ends such a chain).
    """
    names = [name for parameter in (SH.node, URIRef(SH['class']))
             for name in parameter_values(property_dictionary, parameter)]
    if names in seen:
        return 0
    entity = {key: value for key, value in property_dictionary.items()
              if key in (SH.node, URIRef(SH['class']), "properties")}
    entity["values"] = {key: value for key, value in property_dictionary.get("values", {}).items() if key in entity}
    entity = _combined_shape(entity, dictionary, None, _value_targets(property_dictionary, dictionary))
    needed = 0
    for prop in (entity.get("properties") or {}).values():
        steps, required = _steps(prop), int(prop.get(SH.minCount, 0))
        if required and steps in continuation["path_choices"]:
            further = _continuation(continuation, steps)
            needed += required * (1 + (_needed_values(prop, further, dictionary, seen + (names,)) if further else 0))
    return needed


def _choice_allowed(steps, key, properties, result, node, dictionary, constant):
    """
    Whether a value of a property of node (key, properties: see _with_overlapping_properties) can be reached through
    these steps of its path with alternatives (a literal only through steps that end with a forward step, see
    _value_property). If they are the path of another property of node, the value is a value of that one too, so it
    needs room for another value (sh:maxCount), and a given value (constant) must satisfy its constraints on each value
    (the values that are generated are generated from them). The intermediate nodes of the steps are fresh nodes, so the
    steps cannot pass through the path of another property, or through another alternative: the node would be a value
    of it too.
    """
    for other_key, other in properties.items():
        for other_steps in _realizations(other):
            if other_steps == steps:
                if other_key == key:
                    continue
                if (SH.maxCount in other
                        and len(_values(result, node, other.get(SH.path), other)) >= int(other[SH.maxCount])):
                    return False
                if constant is not None and value_conforms(result, constant, other, dictionary) is False:
                    return False
            elif other_steps and len(other_steps) < len(steps) and steps[:len(other_steps)] == other_steps:
                return False
    return True


def _shared_room(property_dictionary, key, properties, result, node, planned, incoming):
    """
    How many values a property of node can still get (key, properties: see _with_overlapping_properties) as far as the
    properties whose path has its path as an alternative are concerned, e.g. ex:a|ex:b for ex:a (None if they have no
    sh:maxCount): their values are also those of the other alternatives, so the values that are there count, and those
    that the properties that are not generated yet (not in planned) need keep their room. incoming: see _counts.
    """
    steps, rooms = _steps(property_dictionary), []
    for other in properties.values():
        choices = [choice for choice in other.get("path_choices", ()) if choice]  # (without the node itself)
        if SH.maxCount in other and steps in choices:
            room = int(other[SH.maxCount]) - len(_values(result, node, other.get(SH.path), other))
            room -= incoming is not None and incoming[1] in choices
            for sibling_key, sibling in properties.items():
                if sibling_key != key and sibling_key not in planned and _steps(sibling) in choices:
                    room -= max(int(sibling.get(SH.minCount, 0)), len(parameter_values(sibling, SH.hasValue)))
            rooms.append(room)
    return min(rooms, default=None)


def _prefix_properties(properties):
    """
    For each property of a node with a sequence path: the other properties of the node whose path is the start of its
    path (e.g. ^ex:hosts for ^ex:hosts/^ex:alarmOn), longest first, as (number of steps, key, property shape). The
    intermediate nodes of its values are values of these properties (see _add_value).
    """
    if not any(len(prop.get("path_steps") or ()) > 1 for prop in properties.values()):
        return {}
    steps = {key: _steps(prop) for key, prop in properties.items() if _steps(prop)}
    prefixes = {}
    for key, path in steps.items():
        found = [(len(other), other_key, properties[other_key]) for other_key, other in steps.items()
                 if len(other) < len(path) and path[:len(other)] == other]
        if found:
            prefixes[key] = sorted(found, key=lambda entry: -entry[0])
    return prefixes


def _reverse_steps(property_dictionary):
    """The steps of the reverse of a property's path, from a value back to the node: ex:a/^ex:b gives ex:b/^ex:a."""
    return [(predicate, not inverse) for predicate, inverse in reversed(_steps(property_dictionary))]


def _incoming(parent, shape_dictionary):
    """
    For a value of a property shape: the parent, which the value is linked to after it is generated (see _add_value),
    with the steps of the path from the value back to it. None for an entity of a node shape.
    """
    if parent is None or shape_dictionary.get(SH.path) is None:
        return None
    return parent, _reverse_steps(shape_dictionary)


def _counts(property_dictionary, incoming):
    """
    The minimum and maximum number of values that are generated for a property of an entity (one, without
    sh:minCount), besides the entity itself, if it is one of its values (see _realizations). incoming: the entity that
    this entity is a value of, with the steps of the path back to it (see dictionary_to_rdf_graph), or None. The two
    are linked after this entity is generated, and that link makes the other entity a value of this entity's property
    with these steps, so it counts as one of its values.
    """
    min_count = int(property_dictionary.get(SH.minCount, "1"))
    max_count = int(property_dictionary.get(SH.maxCount, min_count))
    if [] in _realizations(property_dictionary):
        # the node itself is a value; without sh:maxCount, the property can still have another one
        max_count = max(max_count - 1, 0 if SH.maxCount in property_dictionary else min(min_count, 1))
        min_count = max(min_count - 1, 0)
    if incoming is None or incoming[1] not in _realizations(property_dictionary):
        return min_count, max_count
    kind = property_dictionary.get(SH.nodeKind)
    broken = ("sh:maxCount" if SH.maxCount in property_dictionary and max_count < 1
              else "sh:nodeKind" if kind is not None and not has_node_kind(incoming[0], {kind}) else None)
    if broken:
        warnings.warn(f"The entity that a value belongs to is also a value of the value's property "
                      f"{property_dictionary.get(SH.path)} (the reverse path), which breaks its {broken}: the "
                      f"generated data cannot conform.", stacklevel=2)
    max_count = max(max_count - 1, 0)
    return min(max(min_count - 1, 0), max_count), max_count


# sh:nodeKind values that do not allow literals
NON_LITERAL_NODE_KINDS = {SH.IRI, SH.BlankNode, SH.BlankNodeOrIRI}


def _without_node(shape_dictionary):
    shape_dictionary.pop(SH.node, None)
    shape_dictionary.get("values", {}).pop(SH.node, None)


def _with_node_shapes(shape_dictionary, dictionary):
    """
    sh:node on a node shape (e.g. ex:S sh:node ex:T): the entities of the shape must conform to the shapes of sh:node
    as well, so these are combined with it, like the shapes of sh:and (their own sh:node shapes in turn, each once).
    Returns a combined copy without sh:node. (On a property shape, sh:node describes the values instead: they are
    entities of the shapes of sh:node, see dictionary_to_rdf_graph.)
    """
    names = parameter_values(shape_dictionary, SH.node)
    if shape_dictionary.get(SH.path) is not None or not names:
        return shape_dictionary
    combined = deepcopy(shape_dictionary)
    _without_node(combined)
    seen = set()
    while names:
        name = names.pop(0)
        if name in seen:
            continue
        seen.add(name)
        if dictionary.get(name) is None:
            raise Exception("The SHACL shape " + name + " cannot be found!")
        other = deepcopy(dictionary[name])
        names += parameter_values(other, SH.node)
        _without_node(other)
        merge_shape_dictionaries(combined, other)
    return combined


def _classes(shape_dictionary):
    """The classes of a shape's entities (or of a property shape's values): sh:targetClass and sh:class."""
    classes = []
    for parameter in (SH.targetClass, URIRef(SH['class'])):
        classes += [c for c in parameter_values(shape_dictionary, parameter) if c not in classes]
    return classes


# The shapes that target nodes, for the shapes dictionary of the current run (see _targets): [dictionary, targets]. The
# dictionary itself is kept, not its id(), which a new dictionary can get.
_TARGETS = [None, None]


def _targets(dictionary):
    """
    The shapes that target nodes (SHACL section 2.1.3), in name order: by class, {class: names} (sh:targetClass), and
    by the end of a triple that a node is, {(predicate, "subject" or "object"): names} (sh:targetSubjectsOf and
    sh:targetObjectsOf).
    """
    if _TARGETS[0] is not dictionary:
        by_class, by_end = {}, {}
        for name in sorted(dictionary, key=str):
            for target_class in parameter_values(dictionary[name], SH.targetClass):
                by_class.setdefault(target_class, []).append(name)
            for parameter, end in ((SH.targetSubjectsOf, "subject"), (SH.targetObjectsOf, "object")):
                for predicate in parameter_values(dictionary[name], parameter):
                    by_end.setdefault((predicate, end), []).append(name)
        _TARGETS[:] = [dictionary, (by_class, by_end)]
    return _TARGETS[1]


def _targeting_shapes(dictionary):
    """The shapes that target each class (sh:targetClass), {class: names}."""
    return _targets(dictionary)[0]


def _end_shapes(dictionary, step, at_start):
    """
    The shapes that target a node at one end of a step (predicate, inverse) of a path: at its start, the node is the
    subject of the predicate (its object, for an inverse step), and at its end the other way round.
    """
    predicate, inverse = step
    return _targets(dictionary)[1].get((predicate, "object" if inverse == at_start else "subject"), [])


def _value_targets(property_dictionary, dictionary):
    """
    The shapes that target the values of a property, as subjects or objects of the last step of its path (of any of
    its alternatives).
    """
    return list(dict.fromkeys(name for steps in _realizations(property_dictionary)
                              if steps for name in _end_shapes(dictionary, steps[-1], at_start=False)))


def _node_targets(shape_dictionary, dictionary):
    """
    The shapes that target a node (an entity of a shape, or a value of a property shape) for its own triples: as the
    subject or object of the first step of the path of each of its properties (also of those in sh:and, sh:or and
    sh:xone, whichever is chosen), and, if it has classes, as a subject of rdf:type.
    """
    properties = list((shape_dictionary.get("properties") or {}).values())
    for parameter in (SH["and"], SH["or"], SH["xone"]):
        for branches in parameter_values(shape_dictionary, parameter):
            for branch in branches:
                properties += ([branch] if branch.get(SH.path) is not None
                               else list((branch.get("properties") or {}).values()))
    names = [name for prop in properties for steps in _realizations(prop) if steps
             for name in _end_shapes(dictionary, steps[0], at_start=True)]
    if _classes(shape_dictionary):
        names += _end_shapes(dictionary, (RDF.type, False), at_start=True)
    return names


def _with_target_shapes(shape_dictionary, dictionary, shape_name, required=(), present=()):
    """
    Every node must conform to all shapes that target it, whichever shape it is generated from: the shapes that target
    its classes (sh:targetClass), e.g. those of another shape with the same target class, or of the class of a
    property's values (sh:class), and the shapes that target the subjects or objects of a predicate
    (sh:targetSubjectsOf, sh:targetObjectsOf), for its own triples (see _node_targets) and, for the values of a property
    shape, for their triples with the node they are a value of (see _value_targets; required: those of the entities of
    sh:node, which are generated from their own shapes). So these shapes are combined with the shape (also for the
    classes and properties that they add in turn, each shape once; present: those that are already combined with it).
    Returns the shape (a combined copy, if shapes were added) and the names of the added shapes.
    """
    by_class, by_end = _targets(dictionary)
    added = []
    while by_class or by_end or required:
        names = list(required) + [name for c in _classes(shape_dictionary) for name in by_class.get(c, ())]
        if by_end:
            names += _node_targets(shape_dictionary, dictionary)
            if shape_dictionary.get(SH.path) is not None:
                names += _value_targets(shape_dictionary, dictionary)
        names = [name for name in dict.fromkeys(names)
                 if name != shape_name and name not in added and name not in present]
        if not names:
            break
        if not added:
            shape_dictionary = deepcopy(shape_dictionary)
        for name in names:
            added.append(name)
            merge_shape_dictionaries(shape_dictionary, deepcopy(dictionary[name]))
    return shape_dictionary, added


# The parameters whose values are lists of shapes, in the order in which they are combined with their shape
LIST_PARAMETERS = (SH.xone, SH["and"], SH["or"])


def _complete_shape(shape_dictionary, dictionary, shape_name, required=()):
    """
    Everything that a node of a shape is generated from: the shape combined with those of its sh:node (see
    _with_node_shapes), with those that target the node (see _with_target_shapes; required: see there), and, for each of
    its lists of shapes (it can have several, and each must hold), with one random choice of sh:xone and of sh:or, and
    all shapes of sh:and. (One choice is enough for sh:or to hold; combining several could combine constraints that
    contradict each other, e.g. two datatypes, so that none of them holds.) What is added can have classes, sh:node and
    lists in turn, so this is repeated until nothing is added. Returns the shape (a combined copy, if anything was
    added) and the names of the shapes that target the node.
    """
    targeting, used = [], dict.fromkeys(LIST_PARAMETERS, 0)
    while True:
        shape_dictionary = _with_node_shapes(shape_dictionary, dictionary)
        # (Values of sh:in are used as they are, and for values of sh:node, this is done when the entity is generated.)
        if (shape_dictionary.get(SH.path) is None
                or not (parameter_values(shape_dictionary, SH.node) or shape_dictionary.get(URIRef(SH + "in")))):
            shape_dictionary, added = _with_target_shapes(shape_dictionary, dictionary, shape_name, required, targeting)
            targeting += added
            shape_dictionary = _with_node_shapes(shape_dictionary, dictionary)
        if all(len(parameter_values(shape_dictionary, parameter)) == used[parameter] for parameter in LIST_PARAMETERS):
            return shape_dictionary, targeting
        shape_dictionary = deepcopy(shape_dictionary)
        for parameter in LIST_PARAMETERS:
            lists = list(parameter_values(shape_dictionary, parameter))
            for branches in lists[used[parameter]:]:
                # choices that cannot be generated (unsupported paths) are not used
                branches = [branch for branch in map(_branch_as_node_shape, branches) if branch is not None]
                if parameter != SH["and"] and branches:
                    branches = [random.choice(branches)]
                for branch in branches:  # (copies, since the lists are still needed to check the data for sh:xone)
                    merge_shape_dictionaries(shape_dictionary, deepcopy(branch))
            used[parameter] = len(lists)


def _shapes_in_lists(property_dictionary, dictionary):
    """The shapes whose entities the values of a property can be because of its sh:and, sh:or and sh:xone."""
    names = []
    for parameter in LIST_PARAMETERS:
        for branches in parameter_values(property_dictionary, parameter):
            for branch in branches:
                if branch.get(SH.path) is None:
                    names += parameter_values(branch, SH.node)
                    names += [name for c in parameter_values(branch, URIRef(SH["class"]))
                              for name in _targeting_shapes(dictionary).get(c, ())]
                    names += _shapes_in_lists(branch, dictionary)
    return names


def _value_shape(property_dictionary, dictionary, ancestors=()):
    """
    The shape of a property's values, if they are entities of a shape: the (first) shape of sh:node, or else the
    first shape that targets a class of the values (sh:class), or else the first shape that targets them as subjects
    or objects of the last step of the path (see _value_targets), or else, of the shapes in its sh:and, sh:or and
    sh:xone, the one that occurs most often on the path from the top-level entity (ancestors). Used to limit recursion.
    """
    shape = property_dictionary.get(SH.node)
    if shape is None:
        targeting = _targeting_shapes(dictionary)
        shape = next((name for c in parameter_values(property_dictionary, URIRef(SH['class']))
                      for name in targeting.get(c, ())), None)
    if shape is None:
        shape = next(iter(_value_targets(property_dictionary, dictionary)), None)
    if shape is None:
        shape = max(dict.fromkeys(_shapes_in_lists(property_dictionary, dictionary)), default=None,
                    key=lambda name: sum(name == other for other, _ in ancestors))
    return shape


def _number_of_equal_values(property_dictionary, result, node):
    """
    For a property with sh:equals: the number of values of the other property (0 while it has none). The property
    gets at least that many values, since it must have all of them, whatever its own count would have been.
    """
    other = property_dictionary.get(SH.equals)
    return 0 if other is None else len(set(result.objects(node, other)))


def _earlier_entities(ancestors, value_shape, node):
    """
    For a property whose values are entities of value_shape: None if that shape occurs fewer than RECURSION_LIMIT
    times on the path from the top-level entity (new entities are generated as usual); otherwise the earlier
    entities of that shape on the path, nearest first and without the current entity, to be used as values.
    """
    if value_shape is None:
        return None
    earlier = [entity for shape, entity in reversed(ancestors) if shape == value_shape]
    if len(earlier) < RECURSION_LIMIT:
        return None
    return [entity for entity in earlier if entity != node]


# The entities whose properties are being generated: those on the path from the top-level entity to the entity that
# is generated now, which are the earlier entities that can be used as values at the recursion limit. For each: its
# properties, the link to the entity that it is a value of (see _incoming), the number of values of each property as
# far as it is known ("values"), the properties whose number of values is already chosen ("planned"), the classes and
# the shapes that it was generated with ("classes" and "names"), and, while a value that is an entity is generated for
# it, the constraints on that value ("constraints", see _part_constraints).
_UNFINISHED = {}

# At the recursion limit, an earlier entity is used as a value only if it has room for one more value of its property
# with the reverse path (see _has_room). If none has room, a new entity is generated instead, until the shape occurs
# REUSE_LIMIT times on the path: then the nearest earlier entity is used anyway, so that generation always ends.
REUSE_LIMIT = 2 * RECURSION_LIMIT


def _unfinished_property(entity, steps):
    """
    For an unfinished entity (see _UNFINISHED): its record, and the key and the property shape of its property with
    these steps; None if it has no such property (then nothing limits its values through these steps).
    """
    record = _UNFINISHED.get(entity)
    if record is None:
        return None
    return next(((record, key, prop) for key, prop in record["properties"].items() if steps in _realizations(prop)),
                None)


def _has_room(entity, steps):
    """Whether an unfinished entity can get one more value of its property with these steps (see sh:maxCount)."""
    found = _unfinished_property(entity, steps)
    if found is None or found[2].get(SH.maxCount) is None:
        return True
    record, key, prop = found
    known = record["values"].get(key, 0)
    if key not in record["planned"]:  # (see _counts)
        if record["incoming"] is not None and record["incoming"][1] == steps:
            known += 1  # the link to the entity that it is a value of
        known += [] in _realizations(prop)  # the entity itself
    return known < int(prop[SH.maxCount])


def _earlier_value(earlier, property_dictionary, ancestors, value_shape, avoid=None):
    """
    At the recursion limit: the earlier entity to use as the next value of a property, or None to generate a new
    entity. Using an earlier entity as a value also gives it a value of its property with the reverse path, so the
    nearest one that has room for that value is used (see _has_room), and the value is counted. If none has room, a
    new entity is generated, unless the shape already occurs REUSE_LIMIT times on the path: then the nearest one is
    used anyway, with a warning. avoid (with closure, see _repeats): entities that are not used before that point
    either; a new entity is generated instead.
    """
    steps = _reverse_steps(property_dictionary)
    at_limit = sum(shape == value_shape for shape, _ in ancestors) >= REUSE_LIMIT
    chosen = next((entity for entity in earlier if _has_room(entity, steps)
                   and (avoid is None or at_limit or not avoid(entity))), None)
    if chosen is None and earlier and at_limit:
        chosen = earlier[0]
        path = "/".join(f"^{p.n3()}" if inverse else p.n3() for p, inverse in steps)
        warnings.warn(f"At the recursion limit, no earlier entity of {value_shape.n3()} has room for another value of "
                      f"{path} (sh:maxCount); one gets it anyway, so the generated data cannot conform.", stacklevel=2)
    if chosen is not None:
        earlier.remove(chosen)
        _count_value(chosen, steps)
    return chosen


def _count_value(entity, steps):
    """Count a value that an unfinished entity gets for its property with these steps (see _UNFINISHED)."""
    found = _unfinished_property(entity, steps)
    if found is not None:
        record, key, _ = found
        record["values"][key] = record["values"].get(key, 0) + 1


# Closure (close=True, --close): a required value of a property is an existing entity of the current top-level
# entity's subgraph where possible, instead of a new entity. This closes cycles, e.g. links between routers that form
# a full mesh, which nested generation alone never does.

# The entities of the current top-level entity's subgraph, for closure and _value_at_limit: for each, the names
# of the shapes and the classes it was generated with, its properties, whether its shape restricts it further (sh:xone,
# sh:not) or is closed (sh:closed), and the constraints on the value that it was generated as ("constraints", see
# _part_constraints)
_SUBGRAPH = {}

# The constraints of a property shape that closure can check for an existing entity as its value (see _accepts). A
# property shape with any other constraint (e.g. sh:in, sh:pattern, sh:qualifiedValueShape, nested property shapes)
# always gets new entities.
_CHECKABLE_KEYS = {SH.path, "path_steps", "values", "depends_on", SH.minCount, SH.maxCount, URIRef(SH['class']),
                   SH.node, SH.nodeKind, RDF.type, SH.name, SH.description, SH.order, SH.group, SH.message,
                   SH.severity}

PROPERTY_PAIRS = (SH.equals, SH.disjoint, SH.lessThan, SH.lessThanOrEquals)


def _checkable(property_dictionary):
    """Whether closure can check all constraints of a property shape on its values (see _CHECKABLE_KEYS)."""
    return all(key in _CHECKABLE_KEYS for key in property_dictionary) and not property_dictionary.get("depends_on")


def _accepts(property_dictionary, value, classes, names, required=()):
    """
    Whether a node can be a value of a property shape that closure can check (see _checkable): an instance of all
    classes of sh:class and an entity of all shapes of sh:node and of required (classes and names: those it was
    generated with, see dictionary_to_rdf_graph), of the node kind of sh:nodeKind.
    """
    kind = property_dictionary.get(SH.nodeKind)
    return (all(c in classes for c in parameter_values(property_dictionary, URIRef(SH['class'])))
            and all(name in names for name in parameter_values(property_dictionary, SH.node))
            and all(name in names for name in required)
            and (kind is None or has_node_kind(value, {kind})))


def _pending_links():
    """
    The links of the unfinished entities to the entities that they are values of: each is made once the entity is
    generated (see _incoming), so it is not in the graph yet. Only links of one step, which closure uses.
    """
    links = []
    for entity, record in _UNFINISHED.items():
        incoming = record["incoming"]
        if incoming is not None and len(incoming[1]) == 1:
            (predicate, inverse), = incoming[1]
            links.append((incoming[0], predicate, entity) if inverse else (entity, predicate, incoming[0]))
    return links


def _step_values(result, node, step, pending):
    """The values of node through one step of a path, (predicate, inverse), including those of pending links."""
    predicate, inverse = step
    if inverse:
        return set(result.subjects(predicate, node)) | {s for s, p, o in pending if p == predicate and o == node}
    return set(result.objects(node, predicate)) | {o for s, p, o in pending if s == node and p == predicate}


def _repeats(result, node, step, existing, candidate, pending):
    """
    Whether a candidate value of node's property with this step, together with one of its existing values, is
    already a value of this property of another entity: e.g. a network link to a router that is already linked to the
    other router through another network link. Closure avoids such candidates, since they repeat a pair of neighbours:
    two routers linked three times satisfy "every router is on three links" as well as a full mesh does.
    """
    others = _step_values(result, candidate, (step[0], not step[1]), pending)
    return any(_step_values(result, other, step, pending) & existing for other in others if other != node)


def _can_take(result, entity, record, step, node, classes, names, pending):
    """
    Whether an existing entity can get node as a value of its property with this step: the reverse of the property
    whose value the entity becomes. That property (if it has one) must accept node and have room for it (sh:maxCount).
    classes and names: those that node is generated with.
    """
    if record["restricted"]:
        return False
    predicate, inverse = step
    found = None
    for prop in record["properties"].values():
        steps = _steps(prop)
        if not steps and any(choice[:1] == [step] for choice in _realizations(prop)):
            return False  # the link would give a value to a path with alternatives, which is not checked
        if steps and steps[0] == step:
            if len(steps) > 1:
                return False  # the link would give values to a sequence path, which are not checked
            found = prop
        if not inverse and any(prop.get(pair) == predicate for pair in PROPERTY_PAIRS):
            return False
    if found is None:
        return inverse or not record["closed"]  # a closed shape allows no other properties
    if not (_checkable(found) and _accepts(found, node, classes, names)):
        return False
    # The values it has now count, with those of pending links. (Not those that an unfinished entity still plans to
    # generate: with closure, it stops generating values once others have given it enough, see dictionary_to_rdf_graph.
    # So its last value can be an entity that links back to it, which closes a cycle.)
    return found.get(SH.maxCount) is None or len(_step_values(result, entity, step, pending)) < int(found[SH.maxCount])


def _other_properties_allow_links(property_dictionary, properties):
    """
    Whether a property of one step can have existing entities as values, as far as the other properties of the entity
    are concerned (properties: all of them): none has a sequence path through the values (whose values the existing
    entities would need), and, for a property that is not inverse, none compares its values with those of the
    predicate (sh:equals, sh:disjoint, sh:lessThan, sh:lessThanOrEquals).
    """
    step = _steps(property_dictionary)[0]
    predicate, inverse = step
    for other in properties.values():
        if other is not property_dictionary and any(steps[:1] == [step] for steps in _realizations(other)):
            return False
        if not inverse and any(other.get(pair) == predicate for pair in PROPERTY_PAIRS):
            return False
    return True


def _closure_candidates(result, node, property_dictionary, properties, classes, names, dictionary):
    """
    With closure: the existing entities of the current top-level entity's subgraph that can be the next value of a
    property of node (see _can_take), without those that repeat a pair of neighbours (see _repeats); None if closure
    cannot check the property (only properties of one step whose values are entities of sh:node or sh:class, see
    _checkable). properties, classes, names: those of node. A candidate must conform to the shapes that target it as a
    value of the property (see _value_targets): it was generated with them.
    """
    steps = _steps(property_dictionary)
    if (len(steps) != 1 or not _checkable(property_dictionary)
            or not (parameter_values(property_dictionary, SH.node)
                    or parameter_values(property_dictionary, URIRef(SH['class'])))):
        return None
    if not _other_properties_allow_links(property_dictionary, properties):
        return None
    step = steps[0]
    predicate, inverse = step
    pending = _pending_links()
    existing = _step_values(result, node, step, pending)
    reverse = (predicate, not inverse)
    required = _value_targets(property_dictionary, dictionary)
    return [entity for entity, record in _SUBGRAPH.items()
            if entity != node and entity not in existing
            and _accepts(property_dictionary, entity, record["classes"], record["names"], required)
            and _can_take(result, entity, record, reverse, node, classes, names, pending)
            and not _repeats(result, node, step, existing, entity, pending)]


def _closure_value(result, node, property_dictionary, properties, classes, names, dictionary):
    """
    With closure: an existing entity to use as the next value of a property of node (chosen at random from
    _closure_candidates), or None to generate a new entity. The value it gets for its property with the reverse path
    is counted (see _UNFINISHED).
    """
    candidates = _closure_candidates(result, node, property_dictionary, properties, classes, names, dictionary)
    if not candidates:
        return None
    chosen = random.choice(candidates)
    _count_value(chosen, _reverse_steps(property_dictionary))
    return chosen


# Names: the entities of the top-level shapes have IRIs made of a name for the shape and an index (e.g.
# http://example.org/ns#Person_17, see entity_names), so that every batch knows the IRIs of the entities of all batches.
# The other entities with IRIs are named the same way, with indices that the batches interleave (see _NESTED_NAMES).
# Reuse (reuse=P): a value of a property can be an existing entity of the value shape from anywhere in the graph, also
# from another batch: an entity of a top-level shape, or of a population of a shape that the properties use (a
# population is generated like the entities of a top-level shape: scale factor entities, split over the batches in the
# same way, with IRIs like theirs).

def _local_name(term):
    return re.split(r"[#/:]", str(term))[-1] if isinstance(term, URIRef) else ""


# A UUID, e.g. of a shape named urn:uuid:...: not a name
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


def _clean_name(name):
    """
    A local name as it can be part of an IRI: with percent-encoded characters decoded, and only letters (of any
    script), digits, - and _ kept (shapes?id=7 gives shapesid7). "" if it does not start with a letter (e.g. 123), or
    is a UUID: such a name says nothing about the entities.
    """
    name = re.sub(r"[^\w-]", "", unicodedata.normalize("NFC", unquote(name)))
    return name if name[:1].isalpha() and not _UUID.fullmatch(name) else ""


def _short_name(name):
    """A clean name without a trailing "Shape" (in any case, after -, _ or .): Person for PersonShape or person-shape."""
    short = re.sub(r"[-_]?shape$", "", name, flags=re.IGNORECASE)
    return short if short[:1].isalpha() else name


def _usable_name(name):
    """
    A name as it can be used in IRIs: Entity for no name, and never like the numbered IRIs (NodeB1_100, see
    _entity_iri). (The IRIs of two names are never the same: the index is the part after the last "_".)
    """
    return name + "Entity" if not name or re.fullmatch(r"NodeB[0-9]+", name) else name


def _class_name(shape_dictionary):
    """The first clean local name of the classes of a shape's entities (sh:targetClass, then sh:class), or ""."""
    return next(filter(None, (_clean_name(_local_name(c)) for c in _classes(shape_dictionary))), "")


def _path_name(property_dictionary):
    """
    The clean local name of the predicate of the last step of a property's path, with a capital (Author for ex:author):
    a name for its values. "" if the last step is inverse (its values are the subjects of the predicate).
    """
    steps = _steps(property_dictionary)
    if not steps:
        return ""  # a path with alternatives
    predicate, inverse = steps[-1]
    name = "" if inverse else _clean_name(_local_name(predicate))
    return name[:1].upper() + name[1:]


def _parts(value, seen=None, skipped=("values",)):
    """
    All shape dictionaries in a shapes dictionary (also nested ones, and those in lists), each once, except those under
    the keys in skipped (by default "values", the lists of all values of each parameter).
    """
    seen = set() if seen is None else seen
    if isinstance(value, dict):
        if id(value) in seen:
            return
        seen.add(id(value))
        yield value
        for key, item in value.items():
            if key not in skipped:
                yield from _parts(item, seen, skipped)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _parts(item, seen, skipped)


def _node_uses(dictionary):
    """
    For each shape that is used for the values of properties (sh:node, or a named sh:qualifiedValueShape) or for
    other shapes (sh:node), where it is used: the shapes that use it, with the (property) shape dictionaries.
    """
    uses = {}
    for owner in dictionary:
        for part in _parts(dictionary[owner]):
            used = parameter_values(part, SH.node) + [entry["shape"] for entry in part.get("qualified", ())
                                                      if not isinstance(entry["shape"], dict)]
            for shape in used:
                uses.setdefault(shape, []).append((owner, part))
    return uses


def _fingerprint(value, dictionary, seen=()):
    """
    A text of a part of a shapes dictionary, without the labels of its blank nodes (which change with each parse): a
    blank-node shape is given by its constraints.
    """
    if isinstance(value, BNode):
        return "_" + (_fingerprint(dictionary[value], dictionary, seen) if value in dictionary else "")
    if isinstance(value, dict):
        if id(value) in seen:
            return "{}"
        seen += (id(value),)
        return "{" + ",".join(sorted(f"{_fingerprint(k, dictionary, seen)}:{_fingerprint(v, dictionary, seen)}"
                                     for k, v in value.items())) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_fingerprint(item, dictionary, seen) for item in value) + "]"
    return value.n3() if hasattr(value, "n3") else repr(value)


def _shape_key(shape, dictionary, uses, keys, visiting=()):
    """
    A text that orders shapes the same way each time the shapes graph is parsed: the IRI of a named shape; for a
    blank-node shape, where it is used (the keys of the shapes that use it, with the paths) and its constraints.
    keys: the keys found so far.
    """
    if isinstance(shape, URIRef):
        return "0" + str(shape)
    if shape not in keys:
        if shape in visiting:
            return "1"
        places = sorted(_shape_key(owner, dictionary, uses, keys, visiting + (shape,)) + " "
                        + _fingerprint(_steps(part) or _realizations(part), dictionary)
                        for owner, part in uses.get(shape, ()))
        keys[shape] = "1" + ";".join(places) + "|" + _fingerprint(shape, dictionary)
    return keys[shape]


def entity_names(shapes, dictionary=None):
    """
    For each shape, the name that the IRIs of its entities start with (see _clean_name for the characters it keeps):
    - its local name without a trailing "Shape" (Person for ex:PersonShape), or its whole local name where two shapes
      would get the same name (ex:PersonShape and ex:Person);
    - for a shape without a usable local name (a blank node, a UUID, ex:123), given the shapes dictionary: the local
      name of the class of its entities, else the name of a property whose values it is the shape of (Author for a
      shape used with sh:node on ex:author, see _path_name), else Entity.
    Where two shapes would still get the same name (ex:Person and other:Person), the names are numbered (Person,
    Person2), first those of the shapes with local names, in IRI order, then the others, in an order that does not
    depend on the labels of blank nodes (see _shape_key; only blank-node shapes that are the same in every respect, and
    so interchangeable, are in the order of their labels, like the top-level shapes that they are generated for). See
    _usable_name for the other changes.
    """
    dictionary = dictionary or {}
    local_names = {shape: _clean_name(_local_name(shape)) for shape in shapes}
    named = sorted((shape for shape in shapes if local_names[shape]), key=str)
    shorts = {shape: _short_name(local_names[shape]) for shape in named}
    counts = Counter(shorts.values())
    candidates = {shape: local_names[shape] if counts[shorts[shape]] > 1 else shorts[shape] for shape in named}

    uses, keys = _node_uses(dictionary), {}
    others = sorted((shape for shape in shapes if not local_names[shape]),
                    key=lambda shape: (_shape_key(shape, dictionary, uses, keys), str(shape)))
    for shape in others:
        path_names = sorted(filter(None, (_path_name(part) for _, part in uses.get(shape, ()))))
        candidates[shape] = _class_name(dictionary.get(shape, {})) or next(iter(path_names), "")

    names, used = {}, set()
    for shape in named + others:
        name = _usable_name(candidates[shape])
        base, number = name, 1
        while name in used:
            number += 1
            name = f"{base}{number}"
        used.add(name)
        names[shape] = name
    return names


def _combined_shape(shape_dictionary, dictionary, shape_name, required=()):
    """
    A node shape combined with the shapes that its entities conform to as well (sh:node, and the shapes that target
    them, see _with_target_shapes, also for shape_name and required).
    """
    combined = _with_node_shapes(shape_dictionary, dictionary)
    combined, _ = _with_target_shapes(combined, dictionary, shape_name, required)
    return _with_node_shapes(combined, dictionary)


def _effective_shape(shape, dictionary):
    """A named node shape combined with the shapes that its entities conform to as well (see _combined_shape)."""
    return _combined_shape(dictionary[shape], dictionary, shape)


# The node kinds that an entity with an IRI has
IRI_NODE_KINDS = {SH.IRI, SH.BlankNodeOrIRI, SH.IRIOrLiteral}


def _entities_have_iris(effective):
    """Whether the entities of a node shape (combined, see _effective_shape) are IRIs, not blank nodes."""
    kind = effective.get(SH.nodeKind)
    return kind is None or kind in IRI_NODE_KINDS


def _reusable_shape(effective):
    """
    Whether entities of a node shape (combined, see _effective_shape) can be values from anywhere in the graph: their
    IRIs are made of a name and an index, and their shape has no sh:or, sh:xone or sh:not (or sh:and with these), whose
    choice for each entity is not known in another batch.
    """
    return (_entities_have_iris(effective) and _iri_form(effective) is None
            and not any(effective.get(SH[name]) for name in ("and", "or", "xone", "not")))


def _reverse_property_allows(effective, step):
    """
    Whether an entity of a node shape (combined, see _effective_shape) can get any number of values through this step,
    the reverse of a property whose value it becomes, without knowing its other values (they can be in another
    batch): its property with this step (if it has one) has no sh:maxCount, and only constraints that the new value
    can be checked against when it is linked (see _accepts). Otherwise as in _can_take.
    """
    predicate, inverse = step
    found = None
    for prop in (effective.get("properties") or {}).values():
        steps = _steps(prop)
        if not steps and any(choice[:1] == [step] for choice in _realizations(prop)):
            return False  # a path with alternatives (see _can_take)
        if steps and steps[0] == step:
            if len(steps) > 1:
                return False
            found = prop
        if not inverse and any(prop.get(pair) == predicate for pair in PROPERTY_PAIRS):
            return False
    if found is None:
        return inverse or Literal(True) not in parameter_values(effective, SH.closed)
    return _checkable(found) and SH.maxCount not in found


def _shapes_checked_in_own_batch(shape, dictionary):
    """
    The shapes that an entity of a top-level shape or a population is checked against in its own batch, whatever links
    from other batches add: its shape, the shapes that target its classes, and the shapes of sh:node of these (in turn).
    """
    targeting = _targeting_shapes(dictionary)
    pending = [shape] + [name for c in _classes(_effective_shape(shape, dictionary)) for name in targeting.get(c, ())]
    names = set()
    while pending:
        name = pending.pop()
        if name not in names:
            names.add(name)
            pending += parameter_values(dictionary.get(name, {}), SH.node)
    return names


def _reuse_value_shape(property_dictionary, dictionary, top_level):
    """
    The shape whose entities can be the values of a property with reuse, or None: its one shape of sh:node, or else a
    top-level shape that targets its class (sh:class). The property must have a path of one step and only constraints
    that these entities satisfy (see _checkable), and the entities must be able to take the link (see
    _reverse_property_allows). The shapes that target the values of the property (see _value_targets) must be among
    those that the entities are checked against in their own batch, which may not have the link.
    """
    steps = _steps(property_dictionary)
    if len(steps) != 1 or not _checkable(property_dictionary):
        return None
    nodes = parameter_values(property_dictionary, SH.node)
    classes = parameter_values(property_dictionary, URIRef(SH['class']))
    if len(nodes) > 1 or not (nodes or classes):
        return None
    if nodes:
        shape = nodes[0]
    else:
        targeting = _targeting_shapes(dictionary)
        shape = next((name for c in classes for name in targeting.get(c, ()) if name in top_level), None)
    if shape is None or dictionary.get(shape) is None:
        return None
    effective = _effective_shape(shape, dictionary)
    kind = property_dictionary.get(SH.nodeKind)
    predicate, inverse = steps[0]
    targets = set(_value_targets(property_dictionary, dictionary))
    if (not _reusable_shape(effective) or (kind is not None and kind not in IRI_NODE_KINDS)
            or not all(c in _classes(effective) for c in classes)
            or not _reverse_property_allows(effective, (predicate, not inverse))
            or not targets <= _shapes_checked_in_own_batch(shape, dictionary)):
        return None
    return shape


def _property_shapes(value):
    """All property shapes in a shapes dictionary (also nested ones, and those in lists), each once."""
    return (part for part in _parts(value) if part.get(SH.path) is not None)


def _generated_predicates(shapes, dictionary):
    """
    The predicates of the triples that the entities of these shapes can have, as far as the shapes tell: those of the
    paths of their properties (not of sh:not, nor of properties with sh:maxCount 0), and rdf:type if they have classes,
    also for the shapes that they use (sh:node, sh:qualifiedValueShape, and the shapes that target their classes).
    """
    targeting = _targeting_shapes(dictionary)
    predicates, seen, pending = set(), set(), list(shapes)
    while pending:
        shape = pending.pop()
        if shape in seen or dictionary.get(shape) is None:
            continue
        seen.add(shape)
        for part in _parts(dictionary[shape], skipped=("values", SH["not"])):
            if part.get(SH.path) is not None and int(part.get(SH.maxCount, 1)) > 0:
                predicates.update(predicate for steps in _realizations(part) for predicate, _ in steps)
            classes = _classes(part)
            if classes:
                predicates.add(RDF.type)
            pending += [name for c in classes for name in targeting.get(c, ())] + parameter_values(part, SH.node)
            pending += [entry["shape"] for entry in part.get("qualified", ()) if not isinstance(entry["shape"], dict)]
    return predicates


def _target_steps(shape_dictionary):
    """
    The steps of the paths that make a node a focus node of a shape through its targets, in IRI order: p (the node is
    a subject of p) for sh:targetSubjectsOf p, then ^q for sh:targetObjectsOf q.
    """
    return ([(p, False) for p in sorted(parameter_values(shape_dictionary, SH.targetSubjectsOf), key=str)]
            + [(q, True) for q in sorted(parameter_values(shape_dictionary, SH.targetObjectsOf), key=str)])


def _with_target_triple(shape_dictionary):
    """
    A shape whose entities are focus nodes of its targets (sh:targetSubjectsOf, sh:targetObjectsOf), and the predicate
    of their triple: the shape itself if its entities get a value of a property with one of these steps (a property
    without sh:minCount gets one, see _counts), else the shape with a property of the first step that the shape allows
    (with sh:minCount 1: a value of p, or a node with q to the entity), else the shape itself and None.
    """
    properties = {tuple(_steps(prop)): prop for prop in (shape_dictionary.get("properties") or {}).values()}
    allowed = [step for step in _target_steps(shape_dictionary)
               if int(properties.get((step,), {}).get(SH.maxCount, 1)) > 0]
    given = next((step for step in allowed if (step,) in properties and int(properties[(step,)].get(SH.minCount, 1))),
                 None)
    if given is not None or not allowed:
        return shape_dictionary, given[0] if given else None
    predicate, inverse = allowed[0]
    prop = {}
    add_parameter_value(prop, SH.path, BNode() if inverse else predicate)
    add_parameter_value(prop, SH.minCount, Literal(1))
    if inverse:
        prop["path_steps"] = [(predicate, True)]
    combined = deepcopy(shape_dictionary)
    merge_shape_dictionaries(combined, {"properties": {property_key(prop): prop}})
    return combined, predicate


def _standalone_shapes(dictionary, top_level):
    """
    The top-level shapes that entities are generated for, each with the shape dictionary that they are generated from.
    A shape whose only targets are sh:targetSubjectsOf and sh:targetObjectsOf (no sh:targetClass) has no entities of
    its own if the other entities can have triples with one of their predicates: its focus nodes are their subjects or
    objects, which conform to it (see _with_target_shapes). Otherwise its entities get such a triple, so that its
    targets select them (see _with_target_triple). These shapes are decided in IRI order, as the triples of the
    entities of one can make focus nodes of another.
    """
    focus_only = [shape for shape in top_level if _target_steps(dictionary[shape])
                  and not parameter_values(dictionary[shape], SH.targetClass)]
    standalone = {shape: dictionary[shape] for shape in top_level if shape not in focus_only}
    predicates = _generated_predicates(standalone, dictionary)
    pending = sorted(focus_only, key=str)
    while pending:
        shape = next((shape for shape in pending
                      if any(p in predicates for p, _ in _target_steps(dictionary[shape]))), None)
        if shape is None:
            shape = pending[0]
            standalone[shape], predicate = _with_target_triple(dictionary[shape])
            predicates.add(predicate)
        pending.remove(shape)
        predicates |= _generated_predicates([shape], dictionary)
    return {shape: standalone[shape] for shape in top_level if shape in standalone}


class NamingPlan:
    """
    The names of all shapes (see entity_names), the top-level shapes and populations whose entities have IRIs made of
    their name and an index (named; for a top-level shape, if they satisfy its sh:pattern and lengths), the top-level
    shapes that entities are generated for, with the shape dictionaries that they are generated from (standalone, see
    _standalone_shapes), and, for reuse, the shapes whose entities can be values of a property (link targets, see
    link_shape) and the populations (those that are not top-level).
    """
    def __init__(self, dictionary, top_level):
        self.dictionary = dictionary
        self.top_level = sorted(top_level, key=str)
        self.standalone = _standalone_shapes(dictionary, self.top_level)
        self._link_shapes, self._reverse_properties, self._classes = {}, {}, {}
        value_shapes = {_reuse_value_shape(prop, dictionary, top_level) for prop in _property_shapes(dictionary)}
        self.link_targets = value_shapes - {None}
        self.populations = sorted(self.link_targets - set(top_level), key=str)
        self.names = entity_names(set(dictionary) | set(top_level), dictionary)
        self.named = {shape for shape in self.top_level + self.populations
                      if _entities_have_iris(_effective_shape(shape, dictionary))}

    def iri(self, shape, index, base_iri):
        """The IRI of the entity of a shape with this index (from 1), or None if it is not named (see named)."""
        return URIRef(f"{base_iri}{self.names[shape]}_{index}") if shape in self.named else None

    def link_shape(self, property_dictionary):
        """
        The shape whose entities (with the indices 1 to the scale factor) can be the values of a property with reuse
        (see _reuse_value_shape), or None. It depends only on the parts of the property in the key.
        """
        key = (tuple(_steps(property_dictionary)), _checkable(property_dictionary),
               tuple(parameter_values(property_dictionary, SH.node)),
               tuple(parameter_values(property_dictionary, URIRef(SH['class']))), property_dictionary.get(SH.nodeKind))
        if key not in self._link_shapes:
            self._link_shapes[key] = _reuse_value_shape(property_dictionary, self.dictionary, self.top_level)
        return self._link_shapes[key]

    def classes(self, shape):
        """The classes of the entities of a shape (combined, see _effective_shape)."""
        if shape not in self._classes:
            self._classes[shape] = tuple(_classes(_effective_shape(shape, self.dictionary)))
        return self._classes[shape]

    def reverse_property(self, shape, step):
        """The property with this step of the entities of a shape (combined, see _effective_shape), or None."""
        if (shape, step) not in self._reverse_properties:
            properties = (_effective_shape(shape, self.dictionary).get("properties") or {}).values()
            self._reverse_properties[shape, step] = next((prop for prop in properties if _steps(prop) == [step]), None)
        return self._reverse_properties[shape, step]


# The shapes dictionary of the last naming plan, and the plan (the dictionary is the same one for a whole run; it is
# kept, not its id, which a new dictionary can get once it is gone)
_NAMING_PLAN = [None, None]


def _naming_plan(dictionary, top_level):
    if _NAMING_PLAN[0] is not dictionary:
        _NAMING_PLAN[:] = [dictionary, NamingPlan(dictionary, top_level)]
    return _NAMING_PLAN[1]


# A new entity with an IRI that is not an entity of a top-level shape or a population (and whose IRI is not generated
# from a pattern) gets its name (that of its shape, see entity_names) and an index, e.g. Ticket_3. Batch b of B (batch,
# batches) gives its j-th entity of a name (numbers) the index offset + (j - 1) * B + b, so the batches interleave their
# indices without knowing how many entities the others generate, and one batch gives 1, 2, 3, ... The offset is the
# number of entities of each top-level shape and population (the scale factor) for the names that their entities have
# too (e.g. Person_1 to Person_N), and 0 for the others (offsets), so that only those entities have the indices 1 to N
# (which links to existing entities use). The numbers go back with the nodes of a failed attempt (see _checkpoint), so
# they have no gaps; nothing keeps the removed nodes, so their IRIs can be used again. Outside a generation run (see
# generate_rdf_graphs_from_dictionary), names is None, and such entities are numbered (see _entity_iri).
_NESTED_NAMES = {"names": None, "offsets": {}, "batch": 1, "batches": 1, "numbers": {}}


def _nested_name(shape_name, class_shapes, shape_dictionary):
    """
    The name of a new entity (see _NESTED_NAMES): that of its shape, or of a shape of its class (see entity_names),
    or else the local name of its class, or Entity; None outside a generation run.
    """
    names = _NESTED_NAMES["names"]
    if names is None:
        return None
    shapes = [shape for shape in ([shape_name] if shape_name else []) + class_shapes if shape in names]
    if shapes:
        return names[shapes[0]]
    return _usable_name(_class_name(shape_dictionary))


# An entity that links can go to with reuse (an entity of a top-level shape or a population, see NamingPlan): its
# shape, its index (from 1 to the scale factor) and the classes it is generated with
LinkTarget = namedtuple("LinkTarget", "shape index classes")

# Reuse (reuse=P) in a generation run (see generate_rdf_graphs_from_dictionary): the probability that a value of a
# property is an existing entity, the naming plan, the number of entities of each top-level shape and population in
# all batches (total), and the base IRI. Outside a run, the probability is 0.
_REUSE = {"probability": 0.0, "plan": None, "total": 0, "base_iri": None}


def _pick_index(total, excluded):
    """An index from 1 to total, chosen uniformly from those not in excluded; None if there is none."""
    excluded = sorted(index for index in excluded if 1 <= index <= total)
    if len(excluded) >= total:
        return None
    index = random.randint(1, total - len(excluded))
    for other in excluded:
        if other > index:
            break
        index += 1
    return index


def _linked_entity(result, node, key, property_dictionary, properties, classes, names, incoming):
    """
    With reuse: with probability P, an existing entity to use as the next value of a property of node instead of a new
    entity, else None. It is an entity of a top-level shape or a population (see NamingPlan), with an index from 1 to
    the scale factor chosen uniformly, so it can be in any batch; never node itself or one of the property's values.
    Only for properties whose values such entities satisfy, and that these entities can take as values of their own
    property with the reverse path whatever their other values (see _reuse_value_shape), and whose other properties
    allow it (see _other_properties_allow_links). That property of theirs must also accept node (see _accepts).
    classes and names: those that node is generated with. incoming: see _incoming.
    """
    state = _REUSE
    plan = state["plan"]
    if not state["probability"] or plan is None:
        return None
    shape = plan.link_shape(property_dictionary)
    if shape is None or not _other_properties_allow_links(property_dictionary, properties):
        return None
    reverse = plan.reverse_property(shape, _reverse_steps(property_dictionary)[0])
    if reverse is not None and not _accepts(reverse, node, classes, names):
        return None
    if random.random() >= state["probability"]:
        return None
    prefix = f'{state["base_iri"]}{plan.names[shape]}_'
    taken = _values(result, node, key, property_dictionary) | {node}
    if incoming is not None and _steps(property_dictionary) == incoming[1]:
        taken.add(incoming[0])  # the entity that node is a value of (see _counts)
    index = _pick_index(state["total"], {int(str(entity)[len(prefix):]) for entity in taken
                                         if str(entity).startswith(prefix) and str(entity)[len(prefix):].isdigit()})
    if index is None:
        return None
    entity = plan.iri(shape, index, state["base_iri"])
    if isinstance(result, GeneratedGraph):
        result.linked_entities[entity] = LinkTarget(shape, index, plan.classes(shape))
    return entity


def _nested_iri(result, name):
    """A new IRI with this name and the next index of this batch (see _NESTED_NAMES), e.g. ...#Ticket_3."""
    state, numbers = _NESTED_NAMES, _NESTED_NAMES["numbers"]
    numbers[name] = numbers.get(name, 0) + 1
    index = state["offsets"].get(name, 0) + (numbers[name] - 1) * state["batches"] + state["batch"]
    return URIRef(f'{getattr(result, "base_iri", DEFAULT_BASE_IRI)}{name}_{index}')


def _repeat_check(result, node, property_dictionary):
    """With closure, at the recursion limit: _repeats for the earlier entities (see _earlier_value), or None."""
    steps = _steps(property_dictionary)
    if len(steps) != 1:
        return None
    pending = _pending_links()
    existing = _step_values(result, node, steps[0], pending)
    return lambda entity: _repeats(result, node, steps[0], existing, entity, pending)


# The IRIs of generated entities start with this base IRI, unless another one is given (--base-iri)
DEFAULT_BASE_IRI = "http://example.org/ns#"


def checked_base_iri(base_iri):
    """The base IRI for generated entities, if it is an absolute IRI; raises ValueError otherwise."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"{}|\\^`]+", base_iri or ""):
        raise ValueError(f"the base IRI must be an absolute IRI, e.g. https://data.example.com/ (not {base_iri!r})")
    return base_iri


def _entity_iri(result, batchID, number):
    """The IRI of the entity with this number: generated from its constraints (see _new_entity_iri), or numbered."""
    iri = getattr(result, "iris_from_constraints", {}).get(number)
    return iri if iri is not None else URIRef(f'{getattr(result, "base_iri", DEFAULT_BASE_IRI)}Node{batchID}_{number}')


def _iri_form(shape_dictionary, iri_form=None):
    """
    The constraints of a shape on the IRI of a node (sh:pattern, sh:minLength, sh:maxLength: they apply to the text of
    an IRI, and never hold for a blank node), combined with iri_form (those of the property whose value the node is,
    for sh:node), as (patterns, minimum length, maximum length); None if there are none.
    """
    patterns = [str(pattern) for pattern in parameter_values(shape_dictionary, SH.pattern)]
    min_length, max_length = shape_dictionary.get(SH.minLength), shape_dictionary.get(SH.maxLength)
    if iri_form is not None:
        patterns += iri_form[0]
        min_length = max((n for n in (min_length, iri_form[1]) if n is not None), key=int, default=None)
        max_length = min((n for n in (max_length, iri_form[2]) if n is not None), key=int, default=None)
    if not patterns and min_length is None and max_length is None:
        return None
    return patterns, min_length, max_length


def _new_entity_iri(result, batchID, form=None, name=None):
    """
    A new IRI for an entity: numbered (e.g. http://example.org/ns#NodeB1_100), or, with a name (see _nested_name),
    named (see _NESTED_NAMES). If the IRI must have a certain form that this one does not have (see _iri_form), it is
    generated from the form instead (and remembered under its number, see _entity_iri).
    """
    global COUNTER
    number = COUNTER
    COUNTER += 1
    usual = _entity_iri(result, batchID, number) if name is None else _nested_iri(result, name)
    if form is not None and not iri_has_form(usual, *form):
        iri = generate_iri(*form, getattr(result, "base_iri", DEFAULT_BASE_IRI),
                           lambda iri: (iri, None, None) not in result and (None, None, iri) not in result)
        if iri is not None:
            if isinstance(result, GeneratedGraph):
                result.iris_from_constraints[number] = iri
                result.iri_forms[iri] = (tuple(form[0]), form[1], form[2])
            if name is not None:
                _NESTED_NAMES["numbers"][name] -= 1  # the name is not used
            return iri
        warnings.warn(f"No new IRI with the pattern(s) {form[0]} and a length from {form[1]} to {form[2]} was "
                      f"found, so the node gets a {'named' if name is not None else 'numbered'} IRI.", stacklevel=2)
    if name is not None and isinstance(result, GeneratedGraph):
        result.iris_from_constraints[number] = usual
    return usual


def _named_entity_iri(result, iri):
    """A new entity with a given IRI (see NamingPlan), remembered under its number (see _entity_iri)."""
    global COUNTER
    number = COUNTER
    COUNTER += 1
    if isinstance(result, GeneratedGraph):
        result.iris_from_constraints[number] = iri
    return iri


def _blank_node(batchID, number):
    # deterministic blank node identifiers (rdflib's default ones are random)
    return BNode(f'{batchID}b{number}')


class GeneratedGraph(Graph):
    """
    A generated graph. entity_shapes: (entity, shape) for every generated entity, with the shape it was generated
    from. The data links an entity to its shape with sh:description, except where that would break the shape (a
    closed shape, see _link_to_shape) or the shape is a blank node (see generate_rdf_graphs_from_dictionary);
    validation of the generated graph uses entity_shapes, so that every entity is validated against its shape.
    linked_entities: for every entity that reuse made a value of a property (see _linked_entity), its LinkTarget; it
    can be an entity of another batch (see rdf_graph_gen.validation and rdf_graph_gen.graph_statistics).
    linkable_entities: with reuse and several batches, the same for every entity of this batch that other batches can
    link to; validation checks that it has its classes, which the other batches take it to have.
    """
    def __init__(self, *args, provenance=True, base_iri=DEFAULT_BASE_IRI, close=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.entity_shapes = []
        self.linked_entities = {}
        self.linkable_entities = {}
        # provenance=False: no entity is linked to its shape in the data (the record is still kept)
        self.provenance = provenance
        # close=True: required values are existing entities where possible (see _closure_value)
        self.close = close
        # the entities that are not finished yet (their conformance is not known, see rdf_graph_gen.checker)
        self.unfinished = _UNFINISHED
        # the IRIs of the generated entities start with this
        self.base_iri = checked_base_iri(base_iri)
        # the IRIs of the generated entities, named (see NamingPlan, _nested_iri) or generated from their constraints
        # (sh:pattern), by the number of the entity (see _entity_iri)
        self.iris_from_constraints = {}
        # the IRIs generated from their constraints, with these constraints (see _iri_form), so that an IRI that
        # another batch has as well can be replaced by a new one (see rdf_graph_gen.multiprocess_generate)
        self.iri_forms = {}


def _link_to_shape(result, entity, shape, written):
    """Record that entity was generated from shape, and link it to the shape in the data if written."""
    if isinstance(result, GeneratedGraph):
        result.entity_shapes.append((entity, shape))
    if written and getattr(result, "provenance", True):
        result.add((entity, SH.description, shape))


def _allows_the_link_to_its_shape(shape_dictionary):
    """
    Whether the entities of a shape can have the link to their shape (sh:description): not if the shape is closed
    (sh:closed true), since a closed shape allows only the properties it declares, unless sh:ignoredProperties
    lists sh:description.
    """
    if Literal(True) not in parameter_values(shape_dictionary, SH.closed):
        return True
    return any(SH.description in ignored for ignored in parameter_values(shape_dictionary, SH.ignoredProperties))


# The triples of the current top-level entity that can link two nodes which both existed before (see _add_value):
# removing the new nodes of a failed attempt does not remove such a triple, so it is removed with these
_LINKS = []


def _checkpoint():
    """The state to go back to after a failed attempt (see _remove_nodes_since)."""
    return COUNTER, BNODE_COUNTER, len(_LINKS), dict(_NESTED_NAMES["numbers"])


def _remove_nodes_since(result, batchID, checkpoint):
    """
    Remove the nodes created since the checkpoint (see _checkpoint), with their triples, and the links since then;
    the numbers of named IRIs go back too (see _NESTED_NAMES).
    """
    counter, bnode_counter, links, numbers = checkpoint
    _NESTED_NAMES["numbers"] = dict(numbers)
    nodes = [_entity_iri(result, batchID, n) for n in range(counter, COUNTER)]
    nodes += [_blank_node(batchID, n) for n in range(bnode_counter, BNODE_COUNTER)]
    for node in nodes:
        result.remove((node, None, None))
        result.remove((None, None, node))
    for triple in _LINKS[links:]:
        result.remove(triple)
    del _LINKS[links:]
    if isinstance(result, GeneratedGraph):
        removed = set(nodes)
        result.entity_shapes = [(entity, shape) for entity, shape in result.entity_shapes if entity not in removed]
    for node in nodes:
        _SUBGRAPH.pop(node, None)


# sh:xone and sh:not: the number of attempts to generate data for which exactly one choice of each sh:xone list holds,
# and no negated shape of sh:not
CHECKED_ATTEMPTS = 20


def _generate_checked(complete, choose_again, generate, result, dictionary, batchID):
    """
    Generate data (an entity or a value, with generate(complete)) for a shape with sh:xone or sh:not (complete: see
    _complete_shape; choose_again() gives it with new choices, for the next attempts). For sh:xone, one choice
    of each list is used, but the data can satisfy another choice as well (e.g. a choice that only limits a property,
    such as sh:maxCount 1, holds for a node without that property); and the data can satisfy a negated shape of
    sh:not. So the data is checked, and generated again until exactly one choice of each sh:xone list holds and no
    negated shape; the nodes of a failed attempt are removed first. After CHECKED_ATTEMPTS attempts, the last one is
    kept, with a warning. Shapes whose conformance the checker cannot tell are assumed not to break this.
    """
    for attempt in range(CHECKED_ATTEMPTS):
        checkpoint = _checkpoint()
        complete = choose_again() if attempt else complete
        xone_lists, negated_shapes = parameter_values(complete[0], SH.xone), complete[0].get(SH["not"], [])
        value = generate(complete)
        if value is None:
            return None  # postponed, or no value can be generated
        if (all(exactly_one_holds(conforms(result, value, choice, dictionary) for choice in choices) is not False
                for choices in xone_lists)
                and all(conforms(result, value, negated, dictionary) is not True for negated in negated_shapes)):
            return value
        if attempt < CHECKED_ATTEMPTS - 1:
            _remove_nodes_since(result, batchID, checkpoint)
    warnings.warn(f"No data was found for which exactly one shape of each sh:xone list holds and no shape of sh:not, "
                  f"after {CHECKED_ATTEMPTS} attempts.", stacklevel=2)
    return value


def _generate_value_until(generate, accept, result, batchID, record, constraints):
    """
    A value from generate() that accept() accepts, trying up to CHECKED_ATTEMPTS times (the nodes of a rejected value
    are removed first); None if generate() gives none (e.g. the property is postponed) or none is accepted.
    record: that of the entity that the value is for (see _UNFINISHED); constraints: those on the value. In a recursive
    shape, each attempt can include attempts for a value with the same constraints further down. If all of those
    failed, no more are made for this value: otherwise, the attempts would multiply with each level.
    """
    record["attempted"], record["hopeless"] = constraints, False
    value = None
    for _ in range(CHECKED_ATTEMPTS):
        checkpoint = _checkpoint()
        value = generate()
        if value is None or accept(value):
            break
        _remove_nodes_since(result, batchID, checkpoint)
        value = None
        if record["hopeless"]:
            break
    else:
        for other in _UNFINISHED.values():
            other["hopeless"] = other.get("hopeless") or other.get("attempted") == constraints
    return value


def _qualified_value_shape(property_dictionary, entry):
    """
    The shape of a value that counts for a qualified cardinality constraint (an entry of "qualified"): the property
    shape (without its qualified cardinality constraints) combined with the qualified shape. A named qualified shape is
    used like sh:node: the value is an entity of it.
    """
    shape = deepcopy({key: value for key, value in property_dictionary.items() if key != "qualified"})
    qualified_shape = entry["shape"]
    if isinstance(qualified_shape, dict):
        branch = _branch_as_node_shape(qualified_shape)
        if branch is not None:
            merge_shape_dictionaries(shape, deepcopy(branch))
    else:
        names = parameter_values(shape, SH.node) + [qualified_shape]
        shape[SH.node] = names[0]
        shape.setdefault("values", {})[SH.node] = names
    return shape


def _counting_constraints(value_shape, entry, siblings):
    """
    The constraints on a value that counts for a qualified cardinality constraint (value_shape: see
    _qualified_value_shape; entry, siblings: see _counts_when_finished), as those of _part_constraints: with
    sh:qualifiedValueShapesDisjoint, they include the sibling shapes, to which the value must not conform.
    """
    constraints = _part_constraints(value_shape)
    if entry["disjoint"]:
        constraints["siblings"] = [sibling["shape"] for sibling in siblings]
    return constraints


# The parameters that _will_conform checks with what is known about an entity before it is finished, and sh:disjoint,
# which depends on the node that the entity becomes a value of (see _disjoint_values)
_KNOWN_IN_ADVANCE = {URIRef(SH["class"]), SH.node, SH.property, SH["not"], *LIST_PARAMETERS, SH.disjoint}


def _will_conform(result, entity, shape, dictionary, seen=()):
    """
    Whether an unfinished entity on the path to the current one will conform to a shape (a shape dictionary) once it is
    finished: True, False, or None if it is not known yet. It has its classes and its node kind, and conforms to the
    shapes that it is generated from; what a shape asks for a property is known once the property has all its values, or
    if the entity will have no such property. (seen: the shapes of sh:node that led to this one.)
    """
    record, path = _UNFINISHED[entity], shape.get(SH.path)
    if path is not None:
        key = property_key(shape)
        if key not in record["properties"]:
            return False if int(shape.get(SH.minCount, 0)) > 0 or SH.hasValue in shape else None
        if key not in record["planned"] or len(_values(result, entity, key, shape)) < record["values"][key]:
            return None
        return conforms(result, entity, shape, dictionary)

    def by_name(name):
        if name in record["names"]:
            return True
        if name in seen or name not in dictionary:
            return None
        return _will_conform(result, entity, dictionary[name], dictionary, (*seen, name))

    def all_of(shapes):
        return [_will_conform(result, entity, other, dictionary, seen) for other in shapes]

    results = [c in record["classes"] for c in parameter_values(shape, URIRef(SH["class"]))]
    results += map(by_name, parameter_values(shape, SH.node))
    results += all_of((shape.get("properties") or {}).values())
    results += map(negation, all_of(shape.get(SH["not"], [])))
    for parameter, holds in ((SH["and"], all_hold), (SH["or"], any_holds), (SH.xone, exactly_one_holds)):
        results += [holds(all_of(shapes)) for shapes in parameter_values(shape, parameter)]
    # the other constraints are on the node itself, whose IRI does not change
    for parameter, values in shape.get("values", {}).items():
        if parameter in _KNOWN_IN_ADVANCE or parameter in NOT_CONSTRAINTS or not str(parameter).startswith(str(SH)):
            continue
        check = VALUE_CHECKS.get(parameter)
        results += [check(result, entity, value, shape["values"], dictionary, 0) if check else None for value in values]
    return all_hold(results + ([None] if shape.get("unsupported") else []))


def _generated_for(entity, constraints):
    """
    Whether an unfinished entity on the path to the current one is generated as a value with these constraints (all of
    those on the value, see _part_constraints).
    """
    path = list(_UNFINISHED)
    position = path.index(entity)
    return position > 0 and _UNFINISHED[path[position - 1]].get("constraints") == constraints


def _counts_when_finished(result, entity, constraints, entry, siblings, dictionary):
    """
    Whether an unfinished entity on the path to the current one will count for a qualified cardinality constraint (an
    entry of "qualified"; siblings: the others of the property), and satisfy the other constraints on the value
    (constraints: all of them, see _counting_constraints): it is generated as a value with the same constraints, or it
    is known that it will conform to them (and with sh:qualifiedValueShapesDisjoint, to no sibling shape).
    """
    return (_generated_for(entity, constraints)
            or _will_conform(result, entity, constraints, dictionary) is True
            and not (entry["disjoint"] and any(
                _will_conform(result, entity, _shape_of(sibling), dictionary) is not False for sibling in siblings)))


def _shape_of(entry):
    """The shape dictionary of a qualified cardinality constraint (an entry of "qualified"): sh:node, if it is named."""
    return entry["shape"] if isinstance(entry["shape"], dict) else {"values": {SH.node: [entry["shape"]]}}


def _counts_for(result, value, property_dictionary, entry, dictionary, possibly=False):
    """
    Whether a value of a property counts for one of its qualified cardinality constraints (an entry of "qualified").
    For an unfinished entity, it can be that this is not known yet: then the result is False, or, with possibly=True,
    whether it can count.
    """
    def others(one):
        return [other for other in property_dictionary["qualified"] if other is not one]

    def counts(one):
        # it satisfies the constraints of the property itself, so those of the qualified shape alone tell it too
        siblings = others(one)
        return any(_counts_when_finished(
            result, value, _counting_constraints(_qualified_value_shape(shape, one), one, siblings), one, siblings,
            dictionary) for shape in (property_dictionary, {}))

    if value not in _UNFINISHED:
        return qualified_value_conforms(result, value, entry, others(entry), dictionary) is True
    if counts(entry):
        return True
    if not possibly or entry["disjoint"] and any(counts(other) for other in others(entry)):
        return False
    return _will_conform(result, value, _shape_of(entry), dictionary) is not False


def _counted_values(result, node, path, property_dictionary, entry, dictionary, linked, possibly=False):
    """
    The number of values of the property of node that count for a qualified cardinality constraint (see _counts_for),
    with those that it gets once node is linked to the entity that it is a value of (linked).
    """
    return sum(_counts_for(result, value, property_dictionary, entry, dictionary, possibly)
               for value in _values(result, node, path, property_dictionary) | linked)


def _within_qualified_maxima(result, node, path, property_dictionary, candidate, dictionary, linked):
    """
    Whether another value of the property keeps every count of a qualified cardinality constraint at its maximum, also
    if the unfinished entities among the values that can count do.
    """
    for entry in property_dictionary.get("qualified", []):
        if entry["max"] is None:
            continue
        if (_counts_for(result, candidate, property_dictionary, entry, dictionary, possibly=True)
                and _counted_values(result, node, path, property_dictionary, entry, dictionary, linked, possibly=True)
                >= int(entry["max"])):
            return False
    return True


def _limit_and_constraints(property_dictionary, ancestors, node, dictionary):
    """
    For the values of a property of node: whether the recursion is at its limit for them (see _earlier_entities), and
    the constraints on each of them (see _part_constraints), or None if they are not entities of a shape.
    """
    shape = _value_shape(property_dictionary, dictionary, ancestors)
    if shape is None:
        return False, None
    return _earlier_entities(ancestors, shape, node) is not None, _part_constraints(property_dictionary)


def _disjoint_values(result, node, property_dictionary, properties):
    """
    The nodes that cannot be values of a property of node since they are values of another one (properties: all of
    them): that of its sh:disjoint, or one with sh:disjoint for the predicate of this property.
    """
    values = {value for other in parameter_values(property_dictionary, SH.disjoint)
              for value in result.objects(node, other)}
    for key, other in properties.items():
        if property_dictionary.get(SH.path) in parameter_values(other, SH.disjoint):
            values |= _values(result, node, key, other)
    return values


def _value_at_limit(result, node, key, property_dictionary, current, entry, constraints, ancestors, dictionary, linked,
                    avoid=None):
    """
    The next value of a property of node, if the recursion is at its limit for it (see _earlier_entities; None if it
    is not): an earlier entity that fits and has room (see _earlier_value), or else a finished entity of the subgraph
    that was generated as a value with the same constraints (see _can_take; only for a path of one step), or None to
    generate a new one. If the shape occurs REUSE_LIMIT times on the path, any entity that fits is used, with a warning.
    So a new one is generated there only if there is none, and it is one that fits for the values further down, so
    generation ends.
    An entity fits if it satisfies the constraints on the value (constraints: see _limit_and_constraints and
    _counting_constraints) once it is finished, and is generated from the shapes that target it as a value of the
    property. entry: for a value that counts for a qualified cardinality constraint of the property (an entry of
    "qualified"), this constraint; else None.
    current: the property, realized for the steps through which the value is reached (see _value_property).
    linked: the values that the property gets once node is linked to the entity that it is a value of; avoid: see
    _earlier_value.
    """
    shape = _value_shape(current if entry is None else _qualified_value_shape(current, entry), dictionary, ancestors)
    earlier = _earlier_entities(ancestors, shape, node)
    if earlier is None:
        return None
    siblings = [other for other in property_dictionary.get("qualified", []) if other is not entry]
    record = _UNFINISHED[node]
    excluded = (_values(result, node, key, property_dictionary) | linked
                | _disjoint_values(result, node, property_dictionary, record["properties"]))
    at_last_limit = sum(name == shape for name, _ in ancestors) >= REUSE_LIMIT
    required = set(_value_targets(current, dictionary))

    def fits(entity):
        if entry is not None:
            return _counts_when_finished(result, entity, constraints, entry, siblings, dictionary)
        return _generated_for(entity, constraints) or _will_conform(result, entity, constraints, dictionary) is True

    def allowed(entity):
        return _within_qualified_maxima(result, node, key, property_dictionary, entity, dictionary, linked)

    earlier = [entity for entity in earlier
               if entity not in excluded and required <= set(_UNFINISHED[entity]["names"]) and fits(entity)]
    finished = [entity for entity, other in _SUBGRAPH.items() if other.get("constraints") == constraints
                and entity not in excluded and required <= set(other["names"])]
    fitting = earlier + finished
    earlier = list(filter(allowed, earlier))
    steps = _steps(current)
    if (finished and not any(_has_room(entity, _reverse_steps(current)) for entity in earlier) and len(steps or ()) == 1
            and _other_properties_allow_links(current, record["properties"])):
        (predicate, inverse), = steps
        pending = _pending_links()
        finished = [entity for entity in filter(allowed, finished)
                    if (avoid is None or at_last_limit or not avoid(entity))
                    and _can_take(result, entity, _SUBGRAPH[entity], (predicate, not inverse), node, record["classes"],
                                  record["names"], pending)]
        if finished:
            return random.choice(finished)
    chosen = _earlier_value(earlier, current, ancestors, shape, avoid)
    if chosen is None and fitting and at_last_limit:
        chosen = fitting[0]
        counted = "" if entry is None else " that counts for its sh:qualifiedValueShape"
        warnings.warn(f"At the recursion limit, an earlier entity of {shape.n3()} is used as another value of "
                      f"{property_dictionary.get(SH.path)}{counted}, although it can break another constraint, so the "
                      f"generated data may not conform.", stacklevel=2)
        _count_value(chosen, _reverse_steps(current))
    return chosen


def dictionary_to_rdf_graph(shape_dictionary, shape_name, result, parent, dictionary,
                            property_pair_constraint_components_parent, parent_class, batchID, final_attempt=False,
                            ancestors=(), node_kind=None, complete=None, iri_form=None, incoming=None, iri=None,
                            required=()):
    # initialization
    property_pair_constraint_components = []
    global COUNTER, BNODE_COUNTER

    # the shape as it was given: a property that is postponed is generated again from it later (with new choices of
    # sh:or and sh:xone, see _complete_shape)
    postponed_shape = shape_dictionary

    # the shape with all shapes that apply to the node too (class_shapes: those that target it) and the choices of its
    # lists of shapes
    checked = complete is not None
    shape_dictionary, class_shapes = complete or _complete_shape(shape_dictionary, dictionary, shape_name, required)

    # sh:xone: exactly one choice of each list must hold; sh:not: no negated shape may hold. The generated data is
    # checked (see _generate_checked).
    xone_lists = parameter_values(shape_dictionary, SH.xone)
    negated_shapes = shape_dictionary.get(SH["not"], [])
    if (xone_lists or negated_shapes) and not checked:
        return _generate_checked(
            (shape_dictionary, class_shapes),
            lambda: _complete_shape(postponed_shape, dictionary, shape_name, required),
            lambda chosen: dictionary_to_rdf_graph(
                postponed_shape, shape_name, result, parent, dictionary, property_pair_constraint_components_parent,
                parent_class, batchID, final_attempt, ancestors, node_kind, complete=chosen, iri_form=iri_form,
                incoming=incoming, iri=iri, required=required), result, dictionary, batchID)

    # The node is created once the shape is complete (its node kind and classes can come from the shapes above)

    # sh:nodeKind of the shape (of a node shape: its entities; of a property shape: its values), and node_kind: the
    # node kind that the property whose value this entity is requires (for sh:node)
    kinds = {kind for kind in (shape_dictionary.get(SH.nodeKind), node_kind) if kind is not None}
    blank = bool(kinds & {SH.BlankNode, SH.BlankNodeOrLiteral})

    # The node is the value (of a property shape, or the entity of a node shape), unless the value comes from
    # elsewhere (an entity of sh:node, a value of sh:in) or is a literal. Its sh:pattern, sh:minLength and
    # sh:maxLength (iri_form: those of the property, for an entity of sh:node) then constrain its IRI.
    from_elsewhere = shape_dictionary.get(SH.path) is not None and bool(
        parameter_values(shape_dictionary, SH.node) or shape_dictionary.get(URIRef(SH + "in")))
    value_node = not from_elsewhere and bool(
        shape_name or kinds & {SH.IRI, SH.BlankNodeOrIRI, SH.IRIOrLiteral} or _classes(shape_dictionary)
        or shape_dictionary.get("properties") or _ends_with_inverse_step(shape_dictionary))
    form = _iri_form(shape_dictionary, iri_form) if value_node else None

    # Entities of a named shape are IRIs, and other nodes (e.g. values with nested properties) blank nodes, unless
    # the node kind requires the other kind, or the IRI must have a certain form
    if iri is not None and not blank and (form is None or iri_has_form(iri, *form)):
        # an entity of a top-level shape or a population (see NamingPlan; sh:or and sh:xone can choose another form)
        node = _named_entity_iri(result, iri)
    elif (shape_name or kinds & {SH.IRI, SH.IRIOrLiteral} or form is not None) and not blank:
        node = _new_entity_iri(result, batchID, form, _nested_name(shape_name, class_shapes, shape_dictionary))
    else:
        node = _blank_node(batchID, BNODE_COUNTER)
        BNODE_COUNTER += 1
    if shape_name:
        # as SH.description add the name of the shape that this node was generated from (see _link_to_shape)
        _link_to_shape(result, node, shape_name, _allows_the_link_to_its_shape(shape_dictionary))

    # the generated entities on the path from the top-level entity to this one, with their shapes (see _earlier_entities)
    if not from_elsewhere:
        for name in ([shape_name] if shape_name else []) + class_shapes:
            ancestors = ancestors + ((name, node),)

    # The entity (or, for a property shape, each value) is an instance of every class given with sh:targetClass and
    # sh:class (all of them must hold). The classes are added to the value that is returned (see typed), which is
    # this node, or e.g. an entity of sh:node or a value of sh:in.
    classes = _classes(shape_dictionary)
    sh_class = classes[0] if classes else parent_class

    def typed(value):
        if value is not None and not isinstance(value, Literal):
            for c in classes:
                result.add((value, RDF.type, c))
        return value

    # Property pairs (sh:equals, sh:disjoint, sh:lessThan, sh:lessThanOrEquals) and the dependencies of the
    # realistic-value heuristics need the values of another property of the parent. While that property has no
    # values yet, this property is postponed: it is generated after the parent's other properties (see the end
    # of the 'properties' branch below). In its final attempt, it uses the values that exist at that point.

    # get the dependent property for sh:equals: this property must have the same values
    sh_equals = shape_dictionary.get(SH.equals)
    if sh_equals:
        equal_values = list(result.objects(parent, sh_equals))
        if not equal_values:
            if final_attempt:
                return None  # the other property has no values, so this one must not have any either
            property_pair_constraint_components_parent.append(postponed_shape)
            return None
        # the values of the other property, one by one (see _number_of_equal_values); this takes precedence over
        # the other constraints of this property, which the values must satisfy anyway
        existing = _values(result, parent, shape_dictionary.get(SH.path), shape_dictionary)
        return next((value for value in equal_values if value not in existing), None)

    # get the dependent property for sh:disjoint: this property must not have any of its values
    sh_disjoint = shape_dictionary.get(SH.disjoint)
    if sh_disjoint:
        sh_disjoint = list(result.objects(parent, sh_disjoint))
        if not sh_disjoint and not final_attempt:
            property_pair_constraint_components_parent.append(postponed_shape)
            return None
    disjoint_values = list(sh_disjoint or [])

    # sh:not with sh:in or sh:hasValue (e.g. sh:not [ sh:in (1 2) ]): a value that is not one of these values does
    # not conform to the negated shape, so these values are avoided in the same way as those of sh:disjoint
    if shape_dictionary.get(SH.path) is not None:
        for negated in shape_dictionary.get(SH["not"], []):
            for excluded in parameter_values(negated, URIRef(SH['in'])) + [parameter_values(negated, SH.hasValue)]:
                disjoint_values += [value for value in excluded if value not in disjoint_values]

    # get the dependent property for sh:lessThan
    sh_less_than = shape_dictionary.get(SH.lessThan)
    if sh_less_than:
        sh_less_than = [o for o in result.objects(parent, sh_less_than)]
        if len(sh_less_than) == 0 and not final_attempt:
            property_pair_constraint_components_parent.append(postponed_shape)
            return None

    # get the dependent property for sh:lessThanOrEquals
    sh_less_than_or_equals = shape_dictionary.get(SH.lessThanOrEquals)
    if sh_less_than_or_equals:
        sh_less_than_or_equals = [o for o in result.objects(parent, sh_less_than_or_equals)]
        if len(sh_less_than_or_equals) == 0 and not final_attempt:
            property_pair_constraint_components_parent.append(postponed_shape)
            return None

    # Define dependencies for the dictionary, so the generated result makes sense
    define_dependencies(shape_dictionary)

    dependencies = {}
    depends_on = shape_dictionary.get("depends_on", [])  # [] is to mot check if there are dependencies
    for dep in depends_on:
        val = [o for o in result.objects(parent, dep)]
        if len(val) == 0:
            if final_attempt:
                continue  # generate without this dependency
            property_pair_constraint_components_parent.append(postponed_shape)
            return None
        dependencies[dep] = val

    # Get the rest of the constraints
    sh_in = shape_dictionary.get(URIRef(SH + "in"))
    sh_datatype = shape_dictionary.get(SH.datatype)
    sh_min_exclusive = shape_dictionary.get(SH.minExclusive)
    sh_min_inclusive = shape_dictionary.get(SH.minInclusive)
    sh_max_exclusive = shape_dictionary.get(SH.maxExclusive)
    sh_max_inclusive = shape_dictionary.get(SH.maxInclusive)
    sh_min_length = shape_dictionary.get(SH.minLength)
    sh_max_length = shape_dictionary.get(SH.maxLength)
    sh_pattern = shape_dictionary.get(SH.pattern)
    sh_path = shape_dictionary.get(SH.path)

    # get the nested properties
    properties = shape_dictionary.get("properties")

    # sh:node on a property shape (on a node shape, it is combined with the shape, see _with_node_shapes): each value
    # is an entity that conforms to all shapes of sh:node, and to the nested property shapes of the property, if any.
    # It is linked to each of these shapes (sh:description), so that it is validated against each of them.
    node_shapes = parameter_values(shape_dictionary, SH.node)
    if node_shapes:
        for name in node_shapes:
            if dictionary.get(name) is None:
                raise Exception("The SHACL shape " + name + " cannot be found!")
        if len(node_shapes) == 1 and not properties and not classes:
            entity_shape = dictionary[node_shapes[0]]
        else:
            entity_shape = {SH.node: node_shapes[0], "values": {SH.node: list(node_shapes)}}
            if classes:  # the entity is an instance of the classes of the property, and conforms to their shapes
                entity_shape[URIRef(SH['class'])] = classes[0]
                entity_shape["values"][URIRef(SH['class'])] = list(classes)
            if properties:
                entity_shape["properties"] = properties
        entity = dictionary_to_rdf_graph(entity_shape, node_shapes[0], result, None, dictionary, [], sh_class, batchID,
                                         ancestors=ancestors, node_kind=shape_dictionary.get(SH.nodeKind),
                                         iri_form=_iri_form(shape_dictionary),
                                         incoming=incoming or _incoming(parent, shape_dictionary),
                                         required=_value_targets(shape_dictionary, dictionary))
        linked = (entity, SH.description, node_shapes[0]) in result  # not for entities of closed shapes
        for name in node_shapes[1:]:
            _link_to_shape(result, entity, name, linked)
        return typed(entity)

    # The entities of the subgraph can be the values of other entities' properties (see _SUBGRAPH)
    names = ([shape_name] if shape_name else []) + class_shapes
    closing = getattr(result, "close", False)
    if (names or classes) and not sh_in:
        _SUBGRAPH[node] = {"names": names, "classes": classes, "properties": properties or {},
                           "restricted": bool(xone_lists or negated_shapes),
                           "closed": Literal(True) in parameter_values(shape_dictionary, SH.closed)}

    # for each nested property generate a rdf graph recursively
    if properties:
        # incoming: the entity that this node becomes a value of, with the steps of the path back to it (an entity of
        # sh:node gets it from the value of the property shape). The property of this node with these steps
        # already has that entity as a value once the two are linked, so it counts as one of its values (see _counts).
        incoming = incoming or _incoming(parent, shape_dictionary)
        unfinished = _UNFINISHED[node] = {"properties": properties, "incoming": incoming, "classes": classes,
                                          "names": names, "values": {}, "planned": set()}
        # A property whose path is the start of the sequence path of another property (e.g. ^ex:hosts of
        # ^ex:hosts/^ex:alarmOn) is generated first: the intermediate nodes of the other's values are its values
        prefixes = _prefix_properties(properties)
        needed = {prefix_key for entries in prefixes.values() for _, prefix_key, _ in entries}
        # A property whose path has alternatives is generated last, so that it counts the values that its alternatives
        # got from the other properties of the node, and those must satisfy its constraints too (and the other way
        # round, see _with_overlapping_properties and _value_property)
        alternatives = any("path_choices" in prop for prop in properties.values())
        for key, value in (sorted(properties.items(), key=lambda item: ("path_choices" in item[1],
                                                                        len(prefixes.get(item[0], ()))))
                           if prefixes or alternatives else properties.items()):
            if alternatives:
                value = _with_overlapping_properties(value, key, properties)
            
            # the min count of the property that is generated (generate at least 1), without the values it gets when
            # this node is linked to the entity that it is a value of, and without the values that entities further
            # down the path already gave it by using this node as their value at the recursion limit (for a sequence
            # path, also those reached through the values of the property whose path is its start: see _add_value)
            itself = {node} if [] in _realizations(value) else set()  # (a value too, see _counts)
            sh_min_count, sh_max_count = _counts(value, incoming)
            added = unfinished["values"].get(key, 0)
            if key in prefixes or "path_choices" in value:
                added = max(added, len(_values(result, node, key, value) - itself))
            sh_min_count, sh_max_count = max(sh_min_count - added, 0), max(sh_max_count - added, 0)
            room = (_shared_room(value, key, properties, result, node, unfinished["planned"], incoming)
                    if alternatives else None)
            if room is not None:
                sh_max_count = min(sh_max_count, max(room, 0))

            # check if property has hasValue, and if it has add one tuple and go on with that property
            # sh:hasValue: each of its values must be one of the values (a property can have several)
            has_values = parameter_values(value, SH.hasValue)
            for has_value in has_values:
                current = (_value_property(value, key, properties, result, node, dictionary, has_value) if alternatives
                           else value)
                if current is not None:
                    _add_value(result, node, key, current, has_value, batchID, prefixes.get(key, ()), incoming)
            sh_max_count -= len(has_values)
            
            # decrease sh_max_count because one value is generated. If the new value is lesser than sh_min_count, decrease sh_min_count to sh_max_count 
            if sh_max_count < sh_min_count:
                sh_min_count = sh_max_count
            
            # the intermediate nodes of a sequence path are values of the property whose path is its start (see
            # above), so that property gets a value if it would have none, unless its sh:maxCount does not allow one
            linked_back = incoming is not None and incoming[1] in _realizations(value)
            if (key in needed and sh_min_count < 1 and not (linked_back or added or has_values)
                    and (SH.maxCount not in value or sh_max_count >= 1) and (room is None or room >= 1)):
                sh_min_count, sh_max_count = 1, max(sh_max_count, 1)

            # Recursion: if the values are entities of a shape that already occurs RECURSION_LIMIT times on the path
            # from the top-level entity, generate only the required number of values, using earlier entities of that
            # shape where possible (e.g. a cycle P2 knows P1), so that generation ends
            limit = _limit_and_constraints(value, ancestors, node, dictionary)
            at_limit = limit[0]
            # (a "minimal" property gets only the values that it requires, see _with_continuation)
            count = (max(sh_min_count, 0) if at_limit or value.get("minimal")
                     else random.randint(sh_min_count, sh_max_count))
            if (itself and count < 1 <= sh_max_count and not at_limit and not (linked_back or added or has_values)
                    and int(value.get(SH.minCount, 1))):
                count = 1  # the node itself is enough for sh:minCount, but like other properties, it gets a value
            count = max(count, _number_of_equal_values(value, result, node))

            # the number of values that the property will have, for _has_room (values given to it later count too)
            unfinished["values"][key] = planned = (len(itself) + linked_back + added + len(has_values)
                                                   + max(count, 0))
            unfinished["planned"].add(key)

            # Qualified cardinality constraints (sh:qualifiedValueShape): first the values that count for them (from
            # the property shape combined with the qualified shape; for disjoint shapes, values that do not conform to
            # a sibling shape), as many as sh:qualifiedMinCount requires. They are values of the property as well.
            # Their shape can come from the qualified shape, so the recursion can be at its limit for them alone (see
            # _value_at_limit).
            qualified = value.get("qualified", [])
            linked = {incoming[0]} if linked_back else set()
            for entry in qualified:
                siblings = [other for other in qualified if other is not entry]
                value_shape = _qualified_value_shape(value, entry)
                missing = int(entry["min"] or 0) - _counted_values(result, node, key, value, entry, dictionary, linked)
                for i in range(max(missing, 0)):
                    current = (_value_property(value, key, properties, result, node, dictionary) if alternatives
                               else value)
                    if current is None:
                        break
                    current_shape = value_shape if current is value else _qualified_value_shape(current, entry)
                    constraints = _counting_constraints(current_shape, entry, siblings)
                    generated_prop = _value_at_limit(result, node, key, value, current, entry, constraints, ancestors,
                                                     dictionary, linked)
                    if generated_prop is not None:
                        _add_value(result, node, key, current, generated_prop, batchID, prefixes.get(key, ()), incoming)
                        count -= 1
                        continue
                    unfinished["constraints"] = constraints
                    generated_prop = _generate_value_until(
                        lambda: dictionary_to_rdf_graph(current_shape, None, result, node, dictionary,
                                                        property_pair_constraint_components, sh_class, batchID,
                                                        ancestors=ancestors),
                        lambda candidate: (qualified_value_conforms(result, candidate, entry, siblings, dictionary)
                                           is not False
                                           and _within_qualified_maxima(result, node, key, value, candidate, dictionary,
                                                                        linked)),
                        result, batchID, unfinished, constraints)
                    unfinished["constraints"] = None
                    if generated_prop is None:
                        warnings.warn(f"No value of {value.get(SH.path)} that counts for its sh:qualifiedValueShape "
                                      f"was found.",
                                      stacklevel=2)
                        break
                    if generated_prop in _SUBGRAPH:
                        _SUBGRAPH[generated_prop]["constraints"] = constraints
                    _add_value(result, node, key, current, generated_prop, batchID, prefixes.get(key, ()), incoming)
                    count -= 1

            for i in range(0, count):
                if closing:
                    # with closure, entities further down the path can use this node as a value (see _closure_value),
                    # which gives it a value of this property as well: such values count among its values
                    given = unfinished["values"][key] - planned
                    if i + given >= count:
                        unfinished["values"][key] = planned - count + i + given
                        break
                postponed_before = len(property_pair_constraint_components)
                if "path_choices" in value and len(_values(result, node, key, value)) + linked_back >= planned:
                    break  # nodes that the path reaches from the values can be values too, and count
                # (for a path with alternatives: the property realized for the steps through which the value is reached)
                current = _value_property(value, key, properties, result, node, dictionary) if alternatives else value
                if current is None:
                    break
                at_limit, constraints = limit
                if current is not value:
                    # the shape of the value can come from another property of the node too (e.g. that of ex:p for a
                    # value of ex:p+), so the recursion can be at its limit only for this value
                    at_limit, constraints = _limit_and_constraints(current, ancestors, node, dictionary)
                    if at_limit and i >= sh_min_count:
                        break
                reused = None
                if closing and i + given < sh_min_count:  # a required value
                    reused = _closure_value(result, node, current, properties, classes, names, dictionary)
                if reused is None:
                    reused = _linked_entity(result, node, key, current, properties, classes, names, incoming)
                if reused is None and at_limit and SH.equals not in current:  # (those are values of another property)
                    reused = _value_at_limit(result, node, key, value, current, None, constraints, ancestors,
                                             dictionary, linked,
                                             _repeat_check(result, node, current) if closing else None)
                unfinished["constraints"] = constraints
                if reused is not None:
                    generated_prop = reused
                elif any(entry["max"] is not None for entry in qualified):
                    # other values must not raise a count above sh:qualifiedMaxCount
                    generated_prop = _generate_value_until(
                        lambda: dictionary_to_rdf_graph(current, None, result, node, dictionary,
                                                        property_pair_constraint_components, sh_class, batchID,
                                                        ancestors=ancestors),
                        lambda candidate: _within_qualified_maxima(result, node, key, current, candidate, dictionary,
                                                                   linked),
                        result, batchID, unfinished, _part_constraints(current))
                else:
                    generated_prop = dictionary_to_rdf_graph(current, None, result, node, dictionary,
                                                             property_pair_constraint_components, sh_class, batchID,
                                                             ancestors=ancestors)
                unfinished["constraints"] = None
                if generated_prop is not None:
                    if reused is None and generated_prop in _SUBGRAPH:
                        _SUBGRAPH[generated_prop]["constraints"] = constraints
                    _add_value(result, node, key, current, generated_prop, batchID, prefixes.get(key, ()), incoming)
                elif len(property_pair_constraint_components) > postponed_before:
                    break  # postponed: all its values are generated later (postpone it once, not once per value)

        # Generate the postponed properties. They are retried as long as some of them can be generated. When none
        # can, the properties they wait for will not get values anymore, so one of them is generated in a final
        # attempt with the values that exist at that point (preferably one that does not wait for another
        # postponed property). This guarantees that generation ends.
        postponed = property_pair_constraint_components
        forced = None
        while postponed:
            still_postponed = []
            for value in postponed:
                sh_min_count, sh_max_count = _counts(value, incoming)
                at_limit, constraints = _limit_and_constraints(value, ancestors, node, dictionary)
                count = max(sh_min_count if at_limit else random.randint(sh_min_count, sh_max_count),
                            _number_of_equal_values(value, result, node))
                # at the recursion limit, it can have values already: earlier entities, which need not wait
                count -= len(_values(result, node, property_key(value), value))
                for i in range(0, count):
                    unfinished["constraints"] = constraints
                    generated_prop = dictionary_to_rdf_graph(value, None, result, node, dictionary, still_postponed,
                                                             sh_class, batchID, final_attempt=value is forced,
                                                             ancestors=ancestors)
                    unfinished["constraints"] = None
                    if generated_prop is None:
                        break
                    _add_value(result, node, value.get(SH.path), value, generated_prop, batchID,
                               prefixes.get(property_key(value), ()), incoming)
            forced = None
            if len(still_postponed) == len(postponed):  # no progress
                waiting_for = {value.get(SH.path) for value in still_postponed}
                forced = next((value for value in still_postponed if not _partners(value) & waiting_for),
                              still_postponed[0])
            postponed = still_postponed
        del _UNFINISHED[node]
        return typed(node)

    # if sh:in exists, return a value from it's predefined set. 
    # Check the parent shape so you dont add the same tuple multiple times.
    elif sh_in:
        existing = _values(result, parent, sh_path, shape_dictionary)
        # keep the order of the sh:in list (set order varies between runs, which breaks reproducibility);
        # prefer new values, and never values of the sh:disjoint property if that can be avoided
        candidates = ([value for value in sh_in if value not in existing and value not in disjoint_values]
                      or [value for value in sh_in if value not in disjoint_values] or sh_in)
        # only values of the node kind; values reached through an inverse step are subjects of triples, so they
        # cannot be literals
        allowed_kinds = kinds | ({SH.BlankNodeOrIRI} if _ends_with_inverse_step(shape_dictionary) else set())
        if allowed_kinds:
            candidates = ([value for value in candidates if has_node_kind(value, allowed_kinds)]
                          or [value for value in sh_in if has_node_kind(value, allowed_kinds)])
            if not candidates:
                return None
        return typed(random.choice(candidates))

    # The value is the fresh node created above, with the classes of the shape: for an entity of a node shape (e.g.
    # one without properties), for values that must be instances of a class (sh:class), for values of a node kind
    # other than literals (sh:nodeKind), and for values reached through an inverse step (they are subjects of
    # triples, so they cannot be literals)
    if (shape_name or classes or kinds & NON_LITERAL_NODE_KINDS
            or _ends_with_inverse_step(shape_dictionary)):
        return typed(node)

    # language-tagged strings (sh:datatype rdf:langString, or sh:languageIn): the string gets a language tag; with
    # sh:uniqueLang, one that the other values of the property do not have
    language_in = shape_dictionary.get(SH.languageIn)

    def with_language(value):
        if ((language_in is not None or sh_datatype == RDF.langString) and sh_datatype in (None, RDF.langString)
                and isinstance(value, Literal) and value.datatype is None and value.language is None):
            used_languages = {o.language.lower() for o in _values(result, parent, sh_path, shape_dictionary)
                              if isinstance(o, Literal) and o.language}
            value = add_language_tag(value, used_languages, language_in, bool(shape_dictionary.get(SH.uniqueLang)))
        return value

    # A realistic value (e.g. a name from the name lists for schema:givenName) is used if it satisfies the constraints
    # of the property on its values (e.g. sh:maxLength or sh:pattern), is not yet a value of the property, and is not
    # excluded (sh:disjoint, sh:not); a few are tried, and otherwise a value is generated from the constraints
    existing = _values(result, parent, sh_path, shape_dictionary)
    for _ in range(REALISTIC_VALUE_ATTEMPTS):
        value = generate_intuitive_value(sh_path, sh_class, dependencies)
        if not value:
            break
        value = with_language(value)
        if (value is not None and value not in disjoint_values and value not in existing
                and all(compare(value, other, operator.lt) for other in sh_less_than or [])
                and all(compare(value, other, operator.le) for other in sh_less_than_or_equals or [])
                and value_conforms(result, value, shape_dictionary, dictionary) is not False):
            return value

    # a generated value based on multiple constraints; values of the sh:disjoint property are excluded in the same
    # way as the values that this property already has
    existing_values = {o.toPython() for o in existing} | {o.toPython() for o in disjoint_values}
    value = generate_default_value(existing_values, sh_datatype, sh_min_exclusive, sh_min_inclusive, sh_max_exclusive,
                                   sh_max_inclusive, sh_min_length, sh_max_length, sh_pattern, sh_equals, sh_disjoint,
                                   sh_less_than, sh_less_than_or_equals, sh_path, sh_class,
                                   shape_dictionary.get("compared_datatype"),
                                   shape_dictionary.get("has_lower_values", False))
    return with_language(value)


"""
    Function Explanation:
    ---------------------
    The 'generate_rdf_graph' function generates RDF graphs by processing SHACL shapes from the provided shapes_graph.
    For each independent node shape, it generates the specified number of RDF samples using the 'dictionary_to_rdf_graph'
    function.

    Parameters:
    -----------
    shapes_graph (rdflib.Graph): The RDF Shapes graph containing SHACL shapes and related information.
    dictionary (dict): Dictionary of SHACL shapes.
    number_of_samples (int): The number of RDF samples to generate for each independent node shape.

    Returns:
    --------
    rdflib.Graph: The resulting RDF graph containing generated samples based on SHACL shapes.

    Explanation:
    ------------
    - The function initializes an empty RDF graph ('result_graph') to store the generated triples.
    - It identifies independent node shapes using the 'find_independent_node_shapes' function.
    - For each independent node shape, it iteratively calls the 'dictionary_to_rdf_graph' function to generate
      RDF samples and adds them to 'result_graph'.
    - Finally, it returns the resulting RDF graph containing the generated samples.

    Note: The 'dictionary_to_rdf_graph' function is responsible for generating RDF triples based on SHACL constraints.
"""


def generate_rdf_graphs_from_dictionary(shapes_graph, dictionary, number_of_samples, batchID, provenance=True,
                                        base_iri=DEFAULT_BASE_IRI, close=False, reuse=0.0, first_index=0, batch=1,
                                        batches=1, total=None):
    global COUNTER, BNODE_COUNTER
    COUNTER, BNODE_COUNTER = 100, 0  # identifiers are unique per batch (batchID) and independent of the process
    _UNFINISHED.clear()  # left over only if an earlier generation failed

    result_graph = GeneratedGraph(provenance=provenance, base_iri=base_iri, close=close)
    result_graph.bind("schemaorg", SCH)
    # The prefixes of the shapes (e.g. ex: and schema:) are used in the output too, instead of rdflib's own ones
    # (e.g. ns1:, or schema: for https://schema.org/); Turtle output declares only the prefixes it uses
    for prefix, namespace in sorted(shapes_graph.namespaces()):
        result_graph.bind(prefix, namespace, override=True, replace=True)

    # Find independent node shapes in the provided shapes_graph (in a fixed order, for reproducibility)
    independent_node_shapes = sorted(find_independent_node_shapes(shapes_graph), key=str)

    # The entities of the top-level shapes (and, with reuse, of the populations) get IRIs made of a name and an index
    # (first_index + 1, ...: the indices of this batch, batch of batches; total: the number of entities of each of
    # these shapes in all batches), see NamingPlan, and the other entities with IRIs are named too (see _NESTED_NAMES)
    plan = _naming_plan(dictionary, independent_node_shapes)
    root_shapes = list(plan.standalone) + (plan.populations if reuse else [])
    total = first_index + number_of_samples if total is None else total
    offsets = {plan.names[shape]: total for shape in root_shapes if shape in plan.named}
    _NESTED_NAMES.update(names=plan.names, offsets=offsets, batch=batch, batches=batches, numbers={})
    _REUSE.update(probability=reuse, plan=plan, total=total, base_iri=base_iri)

    # Generate RDF samples for each independent node shape that entities are generated for (and population)
    try:
        for key in root_shapes:
            for i in range(0, number_of_samples):
                # Call 'dictionary_to_rdf_graph' to generate RDF triples for the current shape (a failed attempt never
                # goes back further than the start of a top-level entity, see _remove_nodes_since); closure uses only
                # the entities of the current top-level entity
                _LINKS.clear()
                _SUBGRAPH.clear()
                iri = plan.iri(key, first_index + i + 1, base_iri)
                dictionary_to_rdf_graph(plan.standalone.get(key, dictionary[key]), key, result_graph, None, dictionary,
                                        [], None, batchID, iri=iri)
                if reuse and batches > 1 and key in plan.link_targets and iri is not None:
                    result_graph.linkable_entities[iri] = LinkTarget(key, first_index + i + 1, plan.classes(key))
    finally:
        _SUBGRAPH.clear()
        _NESTED_NAMES.update(names=None, offsets={}, batch=1, batches=1, numbers={})
        _REUSE.update(probability=0.0, plan=None, total=0, base_iri=None)

    # The links of entities to blank-node shapes (e.g. sh:node [ ... ]) are removed: a blank node in the data does not
    # denote the shape (blank nodes are local to their graph), and its label is made up anew whenever the shapes are
    # parsed, so the output would differ from run to run. (They are written while generating: whether an entity of
    # sh:node is linked to its first shape decides whether it is linked to its other shapes.) The record of the shapes
    # of the entities (entity_shapes) keeps them, so that validation still checks these entities against them.
    for entity, shape in result_graph.entity_shapes:
        if isinstance(shape, BNode):
            result_graph.remove((entity, SH.description, shape))

    return result_graph


"""
    Function Explanation:
    ---------------------
    The 'generate_rdf_graphs_from_shacl_constraints' function streamlines the process of generating RDF graphs based on
    SHACL (Shapes Constraint Language) constraints specified in a given file. It parses the SHACL shapes from the input
    file, converts them into a dictionary representation, and utilizes this dictionary to create RDF graphs conforming to
    the specified constraints.

    Parameters:
    -----------
    shape_file (str): The path to the file containing SHACL shapes.
    number (int): The number of RDF graphs to generate.

    Returns:
    --------
    rdflib.Graph: The resulting RDF graph conforming to the SHACL constraints.

    Explanation:
    ------------
    - The function begins by creating an empty RDF graph ('shape') using the 'rdflib' library and parses the SHACL
      shapes from the given file into this graph.
    - It then calls the helper function 'generate_dictionary_from_shapes_graph' to convert the parsed SHACL shapes
      graph into a dictionary representation. This dictionary encompasses the properties and constraints specified
      in SHACL shapes.
    - The function proceeds to invoke 'generate_rdf_graph', passing the parsed SHACL shapes graph, the generated
      dictionary, and the specified number of samples. This function creates RDF graphs conforming to the SHACL
      constraints.
    - Finally, the function returns the resulting RDF graph, providing easy access to a representation of RDF data
      structures compliant with the specified SHACL constraints.
"""


def generate_rdf_graphs_from_shacl_constraints(shape_file, number):
    return generate_graph(shape_file, number)


def generate_batch(shapes_graph, dictionary, number, batch_index, seed=None, provenance=True,
                   base_iri=DEFAULT_BASE_IRI, close=False, reuse=0.0, first_index=None, batches=1, total=None):
    """
    Generate batch batch_index of batches: `number` entities per top-level node shape, with identifiers that are
    unique to the batch. With a seed, the batch depends only on (seed, batch_index), not on the process that
    generates it. provenance=False: the entities are not linked to their shapes (sh:description) in the data.
    base_iri: the IRIs of the generated entities start with it.
    close=True: a required value is an existing entity of the same top-level entity where possible (closure).
    reuse: see generate_graph. first_index: the number of entities per top-level shape in the batches before this
    one (by default, as if they all had `number` entities). total: the number of entities per top-level shape in all
    batches; it must be given if there are several batches (the IRIs of the batches depend on both, see
    _NESTED_NAMES).
    """
    if not 1 <= batch_index <= batches:
        raise ValueError(f"The batch index must be from 1 to the number of batches ({batches}), not {batch_index}.")
    if batches > 1 and total is None:
        raise ValueError("The total number of entities per top-level shape must be given for several batches.")
    if not 0 <= reuse <= 1:
        raise ValueError(f"The probability of reuse must be from 0 to 1, not {reuse}.")
    if seed is not None:
        # The generator (and exrex) use the global random module; seeding with a string is stable across runs
        random.seed(f"{seed}/{batch_index}")
    if first_index is None:
        first_index = (batch_index - 1) * number
    return generate_rdf_graphs_from_dictionary(shapes_graph, dictionary, number, f'B{batch_index}', provenance,
                                               base_iri, close, reuse, first_index, batch_index, batches, total)


def generate_graph(shapes, scale_factor, seed=None, provenance=True, base_iri=DEFAULT_BASE_IRI, close=False,
                   reuse=0.0):
    """
    Generate a synthetic RDF graph in memory and return it as an rdflib Graph.

    shapes: an rdflib Graph with SHACL shapes, or the path to a file with SHACL shapes.
    scale_factor: the number of entities generated for each top-level node shape.
    seed: optional; the same seed always produces the same graph. The result is the same as the first batch
          of 'rdfgen ... --seed SEED' with a batch size of at least scale_factor.
    provenance: link each entity to the shape it was generated from (entity sh:description shape), so that a
          validation of the graph can check each entity against its shape (see rdf_graph_gen.validation). With
          provenance=False, the data has no such links; validate_generated still uses them for the returned graph.
    base_iri: the IRIs of the generated entities start with it (default: http://example.org/ns#). The entities have
          IRIs made of a name for their shape and an index, e.g. http://example.org/ns#Person_17: the entities of
          a top-level shape have the indices 1 to scale_factor, and the others the next ones (IRIs with sh:pattern
          keep their form).
    close: a required value is an existing entity of the same top-level entity where possible, instead of a new one
          (closure, see 'rdfgen --help').
    reuse: the probability (from 0 to 1) that a value of a property is an existing entity from anywhere in the graph,
          chosen uniformly, instead of a new one: an entity of the shape of sh:node, or of a top-level shape that
          targets the class of sh:class. Only for properties of one step whose other constraints these entities
          satisfy, and only if they can take any number of values of their property with the reverse path (no
          sh:maxCount) and their shape has no sh:or, sh:xone or sh:not. With reuse, the shapes used this way also get
          scale_factor entities each (a population), named like those of the top-level shapes.
    """
    # bind_namespaces="core": the prefixes of the shapes file win over rdflib's defaults (also in the generated graph)
    shapes_graph = shapes if isinstance(shapes, Graph) else Graph(bind_namespaces="core").parse(shapes)
    dictionary = generate_dictionary_from_shapes_graph(shapes_graph)
    return generate_batch(shapes_graph, dictionary, scale_factor, 1, seed, provenance, base_iri, close, reuse, 0)


def generate_rdf(shape_file, output_file, number, batch_size=1000, seed=None, processes=1, provenance=True,
                 base_iri=DEFAULT_BASE_IRI, output_format=None, close=False, reuse=0.0):
    """
    Generate a synthetic RDF graph and write it to output_file, in batches of batch_size entities. output_format:
    "turtle" or "ntriples" (default: ntriples for an output file ending in .nt, else turtle).
    With processes > 1, the batches are generated in parallel. The same seed always produces the same file,
    regardless of the number of processes. provenance=False: the entities are not linked to their shapes
    (sh:description) in the output. base_iri: the IRIs of the generated entities start with it. close=True: a
    required value is an existing entity of the same top-level entity where possible (closure). reuse: see
    generate_graph.
    """
    from rdf_graph_gen.multiprocess_generate import MultiprocessGenerator
    MultiprocessGenerator(shape_file, output_file, number, batch_size, processes=processes, seed=seed,
                          provenance=provenance, base_iri=base_iri, output_format=output_format,
                          close=close, reuse=reuse).generate()
