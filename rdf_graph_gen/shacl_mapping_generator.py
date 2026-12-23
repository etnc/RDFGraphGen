import math
import warnings
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal

from rdflib import SH, RDF, RDFS, XSD, BNode, URIRef, Namespace, Literal
from rdflib.paths import AlternativePath, InvPath, MulPath, OneOrMore, SequencePath, ZeroOrMore, ZeroOrOne

SCH = Namespace("http://schema.org/")

# Schema.org terms are written with http:// or https:// (schema.org recommends https://); the heuristics for
# realistic values recognise both
SCHEMA_NAMESPACES = (Namespace("http://schema.org/"), Namespace("https://schema.org/"))


def schema_namespace(term):
    """The schema.org namespace (http:// or https://) of a term, or None if it is not a schema.org term."""
    return next((namespace for namespace in SCHEMA_NAMESPACES if str(term or "").startswith(namespace)), None)


def schema_name(term):
    """The name of a schema.org term (e.g. givenName for schema:givenName), whichever namespace it uses; else None."""
    namespace = schema_namespace(term)
    return None if namespace is None else str(term)[len(namespace):]

# Parameters that a shape can have at most one value for (SHACL syntax rules, as in the W3C SHACL-SHACL shapes).
# Other parameters, such as sh:class, sh:node, sh:hasValue, sh:not, sh:and, sh:or and sh:xone, can have several
# values in one shape, and each value is a separate constraint that must hold.
SINGLE_VALUED_PARAMETERS = {
    SH.path, SH.datatype, SH.nodeKind, SH.minCount, SH.maxCount, SH.minInclusive, SH.minExclusive, SH.maxInclusive,
    SH.maxExclusive, SH.minLength, SH.maxLength, SH.pattern, SH.flags, SH.languageIn, SH.uniqueLang, URIRef(SH['in']),
    SH.closed, SH.ignoredProperties, SH.qualifiedValueShape, SH.qualifiedMinCount, SH.qualifiedMaxCount,
    SH.qualifiedValueShapesDisjoint, SH.deactivated, SH.severity,
}


def add_parameter_value(shape_dictionary, parameter, value):
    """
    Record a value of a constraint parameter in a shape dictionary. shape_dictionary[parameter] is the first
    value; all values are kept in shape_dictionary["values"][parameter], in the order in which they are read.
    """
    values = shape_dictionary.setdefault("values", {}).setdefault(parameter, [])
    values.append(value)
    if len(values) == 1:
        shape_dictionary[parameter] = value
    elif parameter in SINGLE_VALUED_PARAMETERS:
        warnings.warn(f"{parameter} has several values in one shape, which SHACL does not allow; using the first "
                      f"one ({values[0]}).", stacklevel=2)


def path_to_text(path, shapes_graph):
    """A SHACL property path in SPARQL property path notation, e.g. ex:a/ex:b, ^ex:p, (ex:a|ex:b) or ex:p*."""
    if isinstance(path, URIRef):
        return path.n3(shapes_graph.namespace_manager)

    def inner(p):
        text = path_to_text(p, shapes_graph)
        return text if isinstance(p, URIRef) else f"({text})"

    if (path, RDF.first, None) in shapes_graph:  # sequence path: an RDF list of paths
        return "/".join(inner(p) for p in get_list_from_shacl_list(path, shapes_graph))
    alternatives = shapes_graph.value(path, SH.alternativePath)
    if alternatives is not None:
        return "|".join(inner(p) for p in get_list_from_shacl_list(alternatives, shapes_graph))
    for predicate, template in ((SH.inversePath, "^{}"), (SH.zeroOrMorePath, "{}*"), (SH.oneOrMorePath, "{}+"),
                                (SH.zeroOrOnePath, "{}?")):
        argument = shapes_graph.value(path, predicate)
        if argument is not None:
            return template.format(inner(argument))
    return str(path)


def path_steps(path, shapes_graph):
    """
    The steps of a property path as a list of (predicate, inverse) pairs, e.g. ( ex:a [ sh:inversePath ex:b ] )
    gives [(ex:a, False), (ex:b, True)]. Supported: predicates, sequence paths and inverse paths, also nested.
    Returns None for other paths (alternative, zero-or-more, one-or-more and zero-or-one paths).
    """
    if isinstance(path, URIRef):
        return [(path, False)]
    if (path, RDF.first, None) in shapes_graph:  # sequence path
        steps = []
        for element in get_list_from_shacl_list(path, shapes_graph):
            element_steps = path_steps(element, shapes_graph)
            if element_steps is None:
                return None
            steps += element_steps
        return steps
    inverse = shapes_graph.value(path, SH.inversePath)
    if inverse is not None:  # the steps of the inverted path in reverse order, each in the other direction
        inverse_steps = path_steps(inverse, shapes_graph)
        return None if inverse_steps is None else [(p, not backwards) for p, backwards in reversed(inverse_steps)]
    return None


def property_key(property_dictionary):
    """
    The key of a property shape in the "properties" of a shape dictionary: the IRI of a predicate path, and the
    steps of a sequence or inverse path (see path_steps). Property shapes with the same path are combined under one
    key, since all of them must hold. Each property shape writes a complex path as a blank node of its own, so the
    steps, not the node, tell whether two paths are the same (^(ex:a/ex:b) is also the same path as ^ex:b/^ex:a).
    """
    if "path_expression" in property_dictionary:  # a path with alternatives (see path_choices)
        return property_dictionary["path_expression"]
    steps = property_dictionary.get("path_steps")
    return tuple(steps) if steps else property_dictionary.get(SH.path)


# The constraints that only literals satisfy
VALUE_RANGE_PARAMETERS = (SH.minInclusive, SH.minExclusive, SH.maxInclusive, SH.maxExclusive)
LITERAL_PARAMETERS = (SH.datatype, SH.languageIn) + VALUE_RANGE_PARAMETERS


def requires_literal_values(property_dictionary):
    """Whether a property shape requires its values (or one of them, sh:hasValue) to be literals."""
    in_values = property_dictionary.get(URIRef(SH['in']))
    return (any(property_dictionary.get(parameter) is not None for parameter in LITERAL_PARAMETERS)
            or property_dictionary.get("compared_datatype") is not None
            or property_dictionary.get(SH.nodeKind) == SH.Literal
            or any(isinstance(v, Literal) for v in parameter_values(property_dictionary, SH.hasValue))
            or bool(in_values and all(isinstance(v, Literal) for v in in_values)))


def warn_if_literal_values_are_required(property_dictionary, shapes_graph):
    """
    The values of a path that ends with an inverse step are the subjects of triples, so they cannot be literals:
    warn if a property shape requires literal values for such a path (for a path with alternatives, if each of them
    ends with one), as that cannot be satisfied.
    """
    choices = property_dictionary.get("path_choices") or [property_dictionary.get("path_steps")]
    if not all(steps and steps[-1][1] for steps in choices):
        return
    if requires_literal_values(property_dictionary):
        warnings.warn(f"The values of the property path {path_to_text(property_dictionary[SH.path], shapes_graph)} "
                      f"are the subjects of triples (the path ends with an inverse step), so they cannot be literals; "
                      f"its constraints that require literal values cannot be satisfied.", stacklevel=2)


def path_choices(path, shapes_graph):
    """
    For a property path with alternatives (sh:alternativePath, also in sequence and inverse paths): the steps (see
    path_steps) of each sequence of predicates that reaches its values, e.g. ( ex:a [ sh:alternativePath ( ex:b ex:c
    ) ] ) gives [[(ex:a, False), (ex:b, False)], [(ex:a, False), (ex:c, False)]]. A one-or-more path
    (sh:oneOrMorePath) gives those of one repetition: the values that are generated are reached through it, and those
    reached through more repetitions are values too (see path_expression). A zero-or-one or zero-or-more path
    (sh:zeroOrOnePath, sh:zeroOrMorePath) also gives [], no steps: the node itself is one of its values (see
    constraints_on_the_node). Returns None for a blank node that is not a property path.
    """
    if isinstance(path, URIRef):
        return [[(path, False)]]
    if (path, RDF.first, None) in shapes_graph:  # sequence path
        choices = [[]]
        for element in get_list_from_shacl_list(path, shapes_graph):
            element_choices = path_choices(element, shapes_graph)
            if element_choices is None:
                return None
            choices = [steps + more for steps in choices for more in element_choices]
        return _distinct(choices)
    alternatives = shapes_graph.value(path, SH.alternativePath)
    if alternatives is not None:
        choices = []
        for element in get_list_from_shacl_list(alternatives, shapes_graph):
            element_choices = path_choices(element, shapes_graph)
            if element_choices is None:
                return None
            choices += element_choices
        return _distinct(choices)
    repeated = shapes_graph.value(path, SH.oneOrMorePath)
    if repeated is not None:
        return path_choices(repeated, shapes_graph)
    for operator in (SH.zeroOrOnePath, SH.zeroOrMorePath):
        optional = shapes_graph.value(path, operator)
        if optional is not None:
            optional_choices = path_choices(optional, shapes_graph)
            return None if optional_choices is None else _distinct([[]] + optional_choices)
    inverse = shapes_graph.value(path, SH.inversePath)
    if inverse is not None:
        inverse_choices = path_choices(inverse, shapes_graph)
        return None if inverse_choices is None else _distinct(
            [[(p, not backwards) for p, backwards in reversed(steps)] for steps in inverse_choices])
    return None


def _distinct(choices):
    return [list(steps) for steps in dict.fromkeys(tuple(steps) for steps in choices)]


def path_expression(path, shapes_graph):
    """
    A property path that path_choices supports as an rdflib path, which rdflib evaluates (e.g. graph.objects(node,
    path) gives the values of the path for node); None for other paths.
    """
    if isinstance(path, URIRef):
        return path
    if (path, RDF.first, None) in shapes_graph:  # sequence path
        elements = [path_expression(element, shapes_graph) for element in get_list_from_shacl_list(path, shapes_graph)]
        return None if None in elements else elements[0] if len(elements) == 1 else SequencePath(*elements)
    alternatives = shapes_graph.value(path, SH.alternativePath)
    if alternatives is not None:
        elements = [path_expression(element, shapes_graph)
                    for element in get_list_from_shacl_list(alternatives, shapes_graph)]
        return None if None in elements else elements[0] if len(elements) == 1 else AlternativePath(*elements)
    inverse = shapes_graph.value(path, SH.inversePath)
    if inverse is not None:
        element = path_expression(inverse, shapes_graph)
        return None if element is None else InvPath(element)
    for operator, modifier in ((SH.oneOrMorePath, OneOrMore), (SH.zeroOrMorePath, ZeroOrMore),
                               (SH.zeroOrOnePath, ZeroOrOne)):
        repeated = shapes_graph.value(path, operator)
        if repeated is not None:
            element = path_expression(repeated, shapes_graph)
            return None if element is None else MulPath(element, modifier)
    return None


def steps_expression(choices):
    """The path that reaches a value through one of these sequences of steps (see path_choices) as an rdflib path."""
    paths = [SequencePath(*(InvPath(predicate) if inverse else predicate for predicate, inverse in steps))
             for steps in choices]
    return paths[0] if len(paths) == 1 else AlternativePath(*paths)


def path_repetition(path, shapes_graph):
    """
    The one-or-more path at the end of a property path, e.g. ex:b+ for ( ex:a [ sh:oneOrMorePath ex:b ] ), and also
    for ( ex:a [ sh:zeroOrMorePath ex:b ] ): the nodes that it reaches from a value are values of the path too. As the
    path of a property shape (sh:path, and path_choices and path_expression, see those), or None if the path does not
    end with one (or with one inside another operator than a sequence or zero-or-one path, e.g. in an alternative).
    """
    if isinstance(path, URIRef):
        return None
    if (path, RDF.first, None) in shapes_graph:  # sequence path
        elements = get_list_from_shacl_list(path, shapes_graph)
        return path_repetition(elements[-1], shapes_graph) if elements else None
    optional = shapes_graph.value(path, SH.zeroOrOnePath)
    if optional is not None:
        return path_repetition(optional, shapes_graph)
    # a repeated path, or the inverse of one: [ sh:inversePath [ sh:oneOrMorePath ex:p ] ] is ^ex:p repeated
    inverse = shapes_graph.value(path, SH.inversePath)
    operator_node = path if inverse is None else inverse
    repeated = next((shapes_graph.value(operator_node, operator) for operator in (SH.oneOrMorePath, SH.zeroOrMorePath)
                     if shapes_graph.value(operator_node, operator) is not None), None)
    expression = None if repeated is None else path_expression(repeated, shapes_graph)
    if expression is None:
        return None
    expression = MulPath(expression, OneOrMore)
    return {SH.path: path, "path_choices": [steps for steps in path_choices(path, shapes_graph) if steps],
            "path_expression": expression if inverse is None else InvPath(expression)}


def warn_unsupported_path(path, shapes_graph):
    warnings.warn(f"The property path {path_to_text(path, shapes_graph)} is not a SHACL property path (an IRI, a list "
                  f"of paths, or a blank node with a path operator, e.g. sh:inversePath); the property is not "
                  f"generated.", stacklevel=2)


# The constraints on each value that a node which is not a literal can satisfy (see constraints_on_the_node)
NODE_PARAMETERS = (URIRef(SH["class"]), SH.nodeKind, SH.node, SH.pattern, SH.flags, SH.minLength, SH.maxLength,
                   SH["and"], SH["or"], SH.xone, SH["not"])


def _has_the_node_as_a_value(property_dictionary):
    """Whether the path of an (active) property shape has the node itself as one of its values (see path_choices)."""
    return ([] in property_dictionary.get("path_choices", [])
            and property_dictionary.get(SH.deactivated) != Literal(True))


def constraints_on_the_node(property_dictionary):
    """
    For a property whose path has the node itself as one of its values (a zero-or-one or zero-or-more path, see
    path_choices): its constraints on each value, as a node shape. The node must satisfy them, since it is a value, so
    a node shape with the property requires the same with and without them, and with them its entities are generated to
    satisfy them (e.g. to have the class of sh:class). Without those that only literals satisfy, and without sh:in
    (see warn_if_the_node_cannot_be_a_value). An empty dictionary for other paths.
    """
    if not _has_the_node_as_a_value(property_dictionary):
        return {}
    constraints = {key: value for key, value in property_dictionary.items() if key in NODE_PARAMETERS + ("properties",)}
    constraints["values"] = {key: list(values) for key, values in property_dictionary.get("values", {}).items()
                             if key in NODE_PARAMETERS}
    if constraints.get(SH.nodeKind) == SH.Literal:
        del constraints[SH.nodeKind], constraints["values"][SH.nodeKind]
    for parameter in (SH["and"], SH["or"], SH.xone):
        # a node does not conform to a shape for literals, so those cannot be its choice
        lists = [[shape for shape in shapes if shape.get(SH.path) is not None or not requires_literal_values(shape)]
                 for shapes in constraints["values"].pop(parameter, [])]
        constraints.pop(parameter, None)
        lists = [shapes for shapes in lists if shapes]
        if lists:
            constraints[parameter] = lists[0]
            constraints["values"][parameter] = lists
    return deepcopy(constraints)


def warn_if_the_node_cannot_be_a_value(property_dictionary, shapes_graph):
    """
    Warn if a property whose path has the node itself as one of its values (see constraints_on_the_node) has
    constraints that the node cannot satisfy, since it is not a literal, or is not generated to satisfy (sh:in).
    """
    if not _has_the_node_as_a_value(property_dictionary):
        return
    names = [parameter.n3(shapes_graph.namespace_manager) for parameter in LITERAL_PARAMETERS + (URIRef(SH["in"]),)
             if property_dictionary.get(parameter) is not None]
    if property_dictionary.get(SH.nodeKind) == SH.Literal:
        names.append("sh:nodeKind")
    names += [parameter.n3(shapes_graph.namespace_manager) for parameter in (SH["and"], SH["or"], SH.xone)
              if any(all(shape.get(SH.path) is None and requires_literal_values(shape) for shape in shapes)
                     for shapes in parameter_values(property_dictionary, parameter))]
    if names:
        warnings.warn(f"The node itself is one of the values of the property path "
                      f"{path_to_text(property_dictionary[SH.path], shapes_graph)}, so {', '.join(names)} must hold "
                      f"for the node too; it is not generated to satisfy {'it' if len(names) == 1 else 'them'}, so the "
                      f"generated data cannot conform.", stacklevel=2)


# The SHACL path operators: each is the predicate of a blank node in a property path, e.g. [ sh:inversePath ex:p ]
PATH_OPERATORS = (SH.inversePath, SH.alternativePath, SH.zeroOrMorePath, SH.oneOrMorePath, SH.zeroOrOnePath)


def _path_operators_used_as_steps(path, shapes_graph):
    """
    The path operators that are plain members of an RDF list in a property path, each with the list member after it
    (None if there is none): ( sh:inversePath ex:p ) gives [(sh:inversePath, ex:p)].
    """
    if isinstance(path, URIRef):
        return []
    found = []
    if (path, RDF.first, None) in shapes_graph:  # a sequence path, or the list of an alternative path
        members = get_list_from_shacl_list(path, shapes_graph)
        for member, following in zip(members, members[1:] + [None]):
            if member in PATH_OPERATORS:
                found.append((member, following))
            else:
                found += _path_operators_used_as_steps(member, shapes_graph)
        return found
    for operator in PATH_OPERATORS:
        for argument in shapes_graph.objects(path, operator):
            found += _path_operators_used_as_steps(argument, shapes_graph)
    return found


def warn_if_path_operators_are_steps(path, shapes_graph):
    """
    Warn if a property path lists a path operator as a step, e.g. ( sh:inversePath ex:p ) instead of
    ( [ sh:inversePath ex:p ] ). That is valid RDF, and SHACL reads the operator as a predicate, so the path is
    generated that way (the data has triples with the operator as their predicate); but it is almost certainly a
    mistake.
    """
    misused = _path_operators_used_as_steps(path, shapes_graph)
    if not misused:
        return
    operators = list(dict.fromkeys(path_to_text(operator, shapes_graph) for operator, _ in misused))
    steps, reading = ("a step", "it as a predicate") if len(operators) == 1 else ("steps", "them as predicates")
    suggestions = [f"[ {path_to_text(operator, shapes_graph)} {path_to_text(following, shapes_graph)} ]"
                   for operator, following in misused
                   if isinstance(following, URIRef) and following not in PATH_OPERATORS]
    hint = f"; did you mean {' and '.join(suggestions)}?" if suggestions else "."
    warnings.warn(f"The property path {path_to_text(path, shapes_graph)} has {' and '.join(operators)} as {steps}, "
                  f"so SHACL reads {reading}{hint} The path is generated as SHACL reads it.", stacklevel=2)


def warn_if_intermediate_nodes_are_targeted(shapes_graph):
    """
    Warn if a sequence path goes through nodes that sh:targetSubjectsOf or sh:targetObjectsOf select (e.g. ex:a/ex:b
    and a shape with sh:targetObjectsOf ex:a): these intermediate nodes are not generated to conform to such shapes.
    """
    targets = {}
    for parameter, end in ((SH.targetSubjectsOf, "subject"), (SH.targetObjectsOf, "object")):
        for shape, predicate in shapes_graph.subject_objects(parameter):
            targets.setdefault((predicate, end), set()).add(shape)
    if not targets:
        return
    paths = {path_to_text(path, shapes_graph): path for path in shapes_graph.objects(None, SH.path)
             if not isinstance(path, URIRef)}
    for text, path in sorted(paths.items()):
        shapes = set()
        for steps in path_choices(path, shapes_graph) or []:
            for (predicate, inverse), (following, following_inverse) in zip(steps, steps[1:]):
                shapes |= targets.get((predicate, "subject" if inverse else "object"), set())
                shapes |= targets.get((following, "object" if following_inverse else "subject"), set())
        if shapes:
            names = sorted(shape.n3(shapes_graph.namespace_manager) for shape in shapes if isinstance(shape, URIRef))
            names += ["a blank-node shape"] if any(not isinstance(shape, URIRef) for shape in shapes) else []
            warnings.warn(f"The property path {text} goes through nodes that the targets of {', '.join(names)} select "
                          f"(sh:targetSubjectsOf or sh:targetObjectsOf); these nodes are not generated to conform to "
                          f"these shapes, so the generated data may not conform.", stacklevel=2)


def parameter_values(shape_dictionary, parameter):
    """All values of a constraint parameter in a shape dictionary (an empty list if it has none)."""
    values = shape_dictionary.get("values", {}).get(parameter)
    if values:
        return list(values)
    return [shape_dictionary[parameter]] if shape_dictionary.get(parameter) is not None else []


# Bounds: when two shapes that must both hold are combined, the strictest value applies
LOWER_BOUND_PARAMETERS = (SH.minCount, SH.minLength, SH.minInclusive, SH.minExclusive)
UPPER_BOUND_PARAMETERS = (SH.maxCount, SH.maxLength, SH.maxInclusive, SH.maxExclusive)


def _strictest(current, value, lower_bound):
    try:
        if (value > current) if lower_bound else (value < current):
            return value
    except TypeError:  # values that cannot be compared
        pass
    return current


def _next_value(bound, datatype):
    """
    The lowest value above bound, for a datatype whose values lie a step apart: the next integer for the integer
    datatypes (ex:b > 0 is ex:b >= 1), the next day for xsd:date. None for other datatypes (e.g. xsd:decimal), and
    for a number without a datatype, since the values can be decimal numbers then.
    """
    from rdf_graph_gen.value_generators import INTEGER_DATATYPES  # (it imports this module)
    value = bound.toPython()
    if datatype in INTEGER_DATATYPES and isinstance(value, (int, float, Decimal)):
        return Literal(math.floor(value) + 1, datatype=XSD.integer)
    if datatype in (None, XSD.date) and type(value) is date:
        return Literal(value + timedelta(days=1), datatype=XSD.date)
    return None


def merge_shape_dictionaries(target, source):
    """
    Merge the shape dictionary `source` into `target` (in place) as a conjunction: the result requires everything
    that each of them requires. This is used for property shapes with the same path (each property shape is a
    separate constraint, so all of them must hold), and for the shapes of sh:and, sh:or and sh:xone that are
    combined with a shape during generation.
    - bounds (counts, lengths, value ranges): the strictest value
    - sh:in: the values that are in both lists; sh:languageIn: the language tags that both lists allow
    - nested property shapes ("properties"): merged per path, in the same way
    - all values of every parameter are kept ("values"), e.g. all classes and all sh:hasValue values, and all
      negated shapes of sh:not and all qualified cardinality constraints (sh:qualifiedValueShape)
    - any other parameter: the value of `target` is kept, if it has one (if the values differ, they cannot both
      hold anyway)
    """
    for key, value in source.items():
        if key == "properties":
            properties = target.setdefault("properties", {})
            for path, property_dictionary in value.items():
                if path in properties:
                    merge_shape_dictionaries(properties[path], property_dictionary)
                else:
                    properties[path] = property_dictionary
        elif key in ("values", "depends_on"):
            if key == "values":
                merged = target.setdefault("values", {})
                for parameter, values in value.items():
                    kept = merged.setdefault(parameter, [])
                    kept.extend(v for v in values if v not in kept)
            else:
                kept = target.setdefault("depends_on", [])
                kept.extend(v for v in value if v not in kept)
        elif key == SH["not"]:
            # every negated shape must not hold (a new list, so that the lists of the shapes are not changed)
            target[key] = list(target.get(key) or []) + [shape for shape in value if shape not in (target.get(key) or [])]
        elif key == "qualified":
            # every qualified cardinality constraint (sh:qualifiedValueShape) must hold
            target[key] = list(target.get(key) or []) + [entry for entry in value if entry not in (target.get(key) or [])]
        elif target.get(key) is None:
            target[key] = value
        elif key in LOWER_BOUND_PARAMETERS or key in UPPER_BOUND_PARAMETERS:
            target[key] = _strictest(target[key], value, lower_bound=key in LOWER_BOUND_PARAMETERS)
        elif key == URIRef(SH['in']):
            target[key] = [v for v in target[key] if v in value]  # the values that both lists allow
        elif key == SH.languageIn:
            # the language tags that both lists allow (e.g. en-US is allowed by en)
            target[key] = ([tag for tag in target[key] if language_matches(tag, value)]
                           + [tag for tag in value if language_matches(tag, target[key]) and tag not in target[key]])


def language_matches(tag, ranges):
    """Whether a language tag matches one of the language ranges, as in SPARQL's langMatches (e.g. en-US matches en)."""
    tag = tag.lower()
    return any(tag == r.lower() or tag.startswith(r.lower() + "-") for r in ranges)


"""
Function Explanation:
---------------------
The `update_dictionary` function facilitates the merging of two dictionaries, `dict1` and `dict2`. It iterates through
the key-value pairs of `dict2` and updates the values in `dict1`. In cases where a key already exists in `dict1` and
corresponds to a dictionary, the function recursively extends the update to nested dictionaries.

Parameters:
-----------
dict1 (dict): The primary dictionary to be updated.
dict2 (dict): The secondary dictionary containing values for the update.

Returns:
--------
None

Example:
--------
update_dictionary({'a': 1, 'b': {'c': 2}}, {'b': {'d': 3}})
# Result: {'a': 1, 'b': {'c': 2, 'd': 3}}
"""


def update_dictionary(dict1, dict2):
    # Iterate through keys and values in dict2
    for key2, value2 in dict2.items():
        # Get the corresponding value from dict1 for the current key
        value1 = dict1.get(key2)

        # Check if value1 is a dictionary
        if type(value1) == dict:
            # If it's a dictionary, recursively call update_dictionary
            update_dictionary(value1, value2)
        else:
            # If it's not a dictionary, update the value in dict1 with the value from dict2
            dict1[key2] = value2


# The targets of a shape (SHACL section 2.1.3)
TARGET_PARAMETERS = (SH.targetClass, SH.targetNode, SH.targetSubjectsOf, SH.targetObjectsOf)


def find_node_shapes(shapes_graph):
    """
    The node shapes of a shapes graph: the shapes without sh:path. Like SHACL (section 2.1) and pySHACL, this counts
    the shapes declared with "a sh:NodeShape", and also the shapes without a declaration: the subjects of targets, of
    sh:property and of sh:node, the values of sh:node, sh:not and sh:qualifiedValueShape, and the members of the lists
    of sh:and, sh:or and sh:xone. Of these, a blank node is a node shape of its own only if it is a value of sh:node or
    is not part of another shape (e.g. "[ sh:targetClass ex:Person ; ... ]"); otherwise (e.g. in an sh:or list) it is
    read as a part of the shape that contains it.
    """
    node_shapes = set(shapes_graph.subjects(RDF.type, SH.NodeShape))
    candidates = {s for p in TARGET_PARAMETERS + (SH.property, SH.node) for s in shapes_graph.subjects(p, None)}
    candidates |= {o for p in (SH["not"], SH.qualifiedValueShape) for o in shapes_graph.objects(None, p)}
    candidates |= {item for p in SHAPE_LIST_PARAMETERS for shape_list in shapes_graph.objects(None, p)
                   for item in shapes_graph.items(shape_list)}
    shapes = {s for s in candidates if isinstance(s, URIRef) or next(shapes_graph.subjects(None, s), None) is None}
    shapes |= {o for o in shapes_graph.objects(None, SH.node) if isinstance(o, (URIRef, BNode))}
    node_shapes |= {s for s in shapes if (s, SH.path, None) not in shapes_graph}
    return node_shapes


def is_implicit_class_target(shape, shapes_graph):
    """
    Whether a shape is also a class, which makes it a target class of itself (an implicit class target, SHACL section
    2.1.3.3): it is an IRI typed in the shapes graph with rdfs:Class or one of its subclasses (rdfs:subClassOf).
    """
    if not isinstance(shape, URIRef):
        return False
    classes = set(shapes_graph.transitive_subjects(RDFS.subClassOf, RDFS.Class))  # (with rdfs:Class itself)
    return any(t in classes for t in shapes_graph.objects(shape, RDF.type))


# The parameters whose values are shapes that another shape uses, either for its property shapes or for the values of a
# property (sh:node, sh:qualifiedValueShape), or for the shape itself (sh:not, and the lists of sh:and, sh:or, sh:xone)
SHAPE_PARAMETERS = (SH.property, SH.node, SH.qualifiedValueShape, SH["not"])
SHAPE_LIST_PARAMETERS = (SH["and"], SH["or"], SH["xone"])


def _owner(node, shapes_graph):
    """The shape that a blank node (e.g. a property shape, or a shape in an sh:or list) is part of."""
    seen = set()
    while isinstance(node, BNode) and node not in seen:
        seen.add(node)
        parent = next(shapes_graph.subjects(None, node), None)
        if parent is None:
            break
        node = parent
    return node


def shape_uses(shapes_graph):
    """
    Map each shape to the shapes it uses: the shapes given (by name) as values of sh:property, sh:node,
    sh:qualifiedValueShape or sh:not, or in the lists of sh:and, sh:or and sh:xone, in the shape or in any of its
    blank-node parts (its property shapes, the shapes in its lists, ...).
    """
    uses = {}
    for parameter in SHAPE_PARAMETERS:
        for subject, shape in shapes_graph.subject_objects(parameter):
            uses.setdefault(_owner(subject, shapes_graph), set()).add(shape)
    for parameter in SHAPE_LIST_PARAMETERS:
        for subject, shape_list in shapes_graph.subject_objects(parameter):
            uses.setdefault(_owner(subject, shapes_graph), set()).update(shapes_graph.items(shape_list))
    return uses


def _reachable(shape, uses):
    """The shapes that a shape uses, directly or through other shapes."""
    reached, stack = set(), [shape]
    while stack:
        for used in uses.get(stack.pop(), ()):
            if used not in reached:
                reached.add(used)
                stack.append(used)
    return reached


"""
Function Explanation:
---------------------
The `find_independent_node_shapes` function returns the top-level SHACL Node Shapes of an RDF Shapes graph: the node
shapes for which entities are generated directly. The entities of the other node shapes are generated as part of the
entities of the shapes that use them (e.g. as the values of a property with sh:node).

A node shape is top-level if no other shape uses it. A shape that only uses itself (e.g. a person who knows other
persons) is top-level. Shapes that use each other in a cycle that no top-level shape uses (e.g. A uses B, and B uses A)
would have no entities, so one shape of each such cycle (the first one, in IRI order) is top-level too.

Parameters:
-----------
shapes_graph (rdflib.Graph): The RDF Shapes graph to analyze.

Returns:
--------
set: The top-level SHACL Node Shapes in the given RDF Shapes graph.
"""


def find_independent_node_shapes(shapes_graph):
    node_shapes = find_node_shapes(shapes_graph)
    uses = shape_uses(shapes_graph)

    # the node shapes that another shape uses (a shape that uses itself does not count)
    used = {shape for owner, shapes in uses.items() for shape in shapes if shape != owner}
    top_level = node_shapes - used

    reached = set(top_level)
    for shape in top_level:
        reached |= _reachable(shape, uses)
    unreached = sorted(node_shapes - reached, key=str)
    while unreached:
        # start from a shape that no other unreached shape uses (the first shape of a cycle), so that all shapes of
        # the cycle, and the shapes they use, are generated as its parts
        shape = unreached[0]
        while True:
            upstream = [s for s in unreached if shape in _reachable(s, uses) and s not in _reachable(shape, uses)]
            if not upstream:
                break
            shape = upstream[0]
        top_level.add(shape)
        reached |= {shape} | _reachable(shape, uses)
        unreached = [s for s in unreached if s not in reached]
    return top_level


# given a rdf list, it returns a python list containing the items in the RDF list.
"""
Function Explanation:
---------------------
The function 'get_list_from_shacl_list' extracts a list from a SHACL list in an RDF Shapes graph, starting from a given node.

Parameters:
-----------
start (rdflib.term.Identifier): The starting node of the SHACL list.
shapes_graph (rdflib.Graph): The RDF Shapes graph containing the SHACL list.

Returns:
--------
list: A Python list containing the elements of the SHACL list.
"""


def get_list_from_shacl_list(start, shapes_graph):
    # Initialize an empty list to store SHACL list elements
    _list = []

    # Get the value of the first element in the SHACL list
    first = next(shapes_graph.objects(start, RDF.first))
    _list.append(first)

    # Get the value of the rest of the list
    rest = next(shapes_graph.objects(start, RDF.rest))

    # Check if the rest is RDF.nil, indicating the end of the list
    if rest == RDF.nil:
        return _list
    else:
        # If the rest is not RDF.nil, recursively call the function with the rest as the new starting node
        # Append the result to the current list
        return _list + get_list_from_shacl_list(rest, shapes_graph)


"""
Function Explanation:
---------------------
The function 'get_dict_list_from_shacl_list' extracts a list of dictionaries from a SHACL list in an RDF Shapes graph, starting from a given node.

Parameters:
-----------
start (rdflib.term.Identifier): The starting node of the SHACL list.
shapes_graph (rdflib.Graph): The RDF Shapes graph containing the SHACL list.
property_pair_constraint_components (list): List of property pair constraint components.

Returns:
--------
list: A Python list containing dictionaries converted from SHACL shapes in the list.
"""


def get_dict_list_from_shacl_list(start, shapes_graph, property_pair_constraint_components):
    # Initialize an empty list to store dictionaries converted from SHACL shapes
    items = []

    # Get the value of the first element in the SHACL list
    first = next(shapes_graph.objects(start, RDF.first))

    # Convert the SHACL shape to a dictionary and append it to the list
    items.append(shape_to_dictionary(first, shapes_graph, property_pair_constraint_components))

    # Get the value of the rest of the list
    rest = next(shapes_graph.objects(start, RDF.rest))

    # Check if the rest is RDF.nil, indicating the end of the list
    if rest == RDF.nil:
        return items
    else:
        # If the rest is not RDF.nil, recursively call the function with the rest as the new starting node
        # Append the result to the current list
        return items + get_dict_list_from_shacl_list(rest, shapes_graph, property_pair_constraint_components)


"""
Function Explanation:
---------------------
The 'shape_to_dictionary' function converts a SHACL shape into a dictionary representation, capturing its properties and 
constraints. It recursively processes nested shapes, property paths, and other SHACL constructs.

Parameters:
-----------
shape (rdflib.term.Identifier): The SHACL shape to be converted into a dictionary.
shapes_graph (rdflib.Graph): The RDF Shapes graph containing the SHACL shape and related information.
property_pair_constraint_components_parent (list): List of property pair constraint components from the parent shape.

Returns:
--------
dict: A Python dictionary representing the converted SHACL shape.

Explanation:
------------
- The function begins by retrieving all triples associated with the given SHACL shape from the RDF Shapes graph.
- It initializes several old_shapes structures to store property information, dictionaries, and the final shape dictionary.

# Handling SHACL Properties and Nested Constructs
- The function iterates through the triples, handling different cases for SHACL properties, paths, and nested constructs.
- For properties represented by SH:path, SH:in, SH:or, SH:and, SH:xone, and SH:not, the function recursively calls itself or other specific functions.
- The resulting dictionaries and values are added to the shape dictionary.

# Special Handling for Property Pair Constraint Components
- Special handling is performed for Property Pair Constraint Components, ensuring proper dependencies and constraints are captured.
- This includes checking for SH:equals, SH:disjoint, SH:lessThan, SH:lessThanOrEquals constraints and updating the shape dictionary accordingly.

# Finalization and Return
- The function returns the final shape dictionary, representing the SHACL shape in a structured Python format.

Note: The function utilizes other helper functions such as 'get_list_from_shacl_list' and 'get_dict_list_from_shacl_list'.
"""


def shape_to_dictionary(shape, shapes_graph, property_pair_constraint_components_parent):
    # Get all triples related to the SHACL shape
    triples = shapes_graph.triples((shape, None, None))

    # Initialize old_shapes structures
    property_pair_constraint_components = []
    sh_properties = {}
    shape_dictionary = {}

    # Iterate through triples and process SHACL properties and constructs
    for s, p, o in triples:
        if p == SH.property:
            # Handle SH:path property and nested shapes
            property_path = next(shapes_graph.objects(o, SH.path))
            if not isinstance(property_path, URIRef) and path_choices(property_path, shapes_graph) is None:
                # a blank node that is not a property path: the property is skipped (writing the path as a predicate
                # would be invalid RDF)
                warn_unsupported_path(property_path, shapes_graph)
                shape_dictionary["unsupported"] = True  # its conformance cannot be checked (see checker.py)
                continue

            # Recursively call the function to process nested shapes within the property
            new_prop_dict = shape_to_dictionary(o, shapes_graph, property_pair_constraint_components)

            # several property shapes with the same path must all hold: they are combined under the key of the path
            key = property_key(new_prop_dict)
            property_dict = sh_properties.get(key, {})
            merge_shape_dictionaries(property_dict, new_prop_dict)
            sh_properties[key] = property_dict

        elif p == URIRef(SH['in']):
            # Handle SH:in property
            add_parameter_value(shape_dictionary, p, get_list_from_shacl_list(o, shapes_graph))

        elif p == SH.languageIn:
            # a list of language tags
            add_parameter_value(shape_dictionary, p, [str(tag) for tag in shapes_graph.items(o)])

        elif p == SH.ignoredProperties:
            # a list of properties (that a closed shape allows in addition to the ones it declares)
            add_parameter_value(shape_dictionary, p, list(shapes_graph.items(o)))

        elif p in {URIRef(SH['or']), URIRef(SH['and']), URIRef(SH['xone'])}:
            # Handle SH:or, SH:and, SH:xone properties: their value is an RDF list of shapes (a shape can have
            # several such lists, and each must hold)
            add_parameter_value(shape_dictionary, p, get_dict_list_from_shacl_list(
                o, shapes_graph, property_pair_constraint_components_parent))

        elif p == URIRef(SH['not']):
            # Handle SH:not: its value is a single shape (not a list), and a shape can have several sh:not.
            # The negated shape is parsed in isolation (its property pairs must not affect this shape).
            shape_dictionary.setdefault(p, []).append(shape_to_dictionary(o, shapes_graph, []))

        else:
            # Handle other SHACL properties
            if p == SH.lessThan or p == SH.lessThanOrEquals or p == SH.equals or p == SH.disjoint:
                # Add the current shape_dictionary to the list of property pair constraint components
                property_pair_constraint_components_parent.append(shape_dictionary)

            if p == SH.path and not isinstance(o, URIRef):
                steps = path_steps(o, shapes_graph)
                choices = path_choices(o, shapes_graph) if steps is None else None
                if steps is not None:
                    # a sequence or inverse path: its values are reached through these steps, one by one
                    shape_dictionary["path_steps"] = steps
                    warn_if_path_operators_are_steps(o, shapes_graph)
                elif choices is not None:
                    # a path with alternatives, or a one-or-more, zero-or-more or zero-or-one path: each value is
                    # reached through the steps of one of them (of one repetition; the node itself through none), and
                    # rdflib gives the values of the whole path
                    shape_dictionary["path_choices"] = choices
                    shape_dictionary["path_expression"] = path_expression(o, shapes_graph)
                    repetition = path_repetition(o, shapes_graph)
                    if repetition is not None:
                        shape_dictionary["path_repeat"] = repetition
                    warn_if_path_operators_are_steps(o, shapes_graph)
                else:
                    # a property shape used in sh:and, sh:or or sh:xone without a property path (see above)
                    warn_unsupported_path(o, shapes_graph)

            # a parameter can have several values (e.g. sh:class ex:A, ex:B), which must all hold
            add_parameter_value(shape_dictionary, p, o)

    # Add properties dictionary only if the node has properties
    if bool(sh_properties):
        shape_dictionary["properties"] = sh_properties
        # the node is itself a value of a zero-or-one or zero-or-more path, so it must satisfy the constraints of such
        # a property on each value
        for constraints in [constraints_on_the_node(prop) for prop in sh_properties.values()]:
            merge_shape_dictionaries(shape_dictionary, constraints)

    # Fix dependencies caused by Property Pair Constraint Components
    from rdf_graph_gen.value_generators import datatype_of_bounds  # (it imports this module)
    for d in property_pair_constraint_components:
        # Handle SH:equals, SH:disjoint constraints (sh:lessThan and sh:lessThanOrEquals: see below)
        equals = d.get(SH.equals)
        disjoint = d.get(SH.disjoint)

        # Additional handling for constraints
        # Make sure the other property of the pair is generated; if the shape declares it, keep its constraints
        if equals and not sh_properties.get(equals):
            sh_properties[equals] = {SH.path: equals}
        if disjoint and not sh_properties.get(disjoint):
            sh_properties[disjoint] = {SH.path: disjoint}

    # sh:lessThan and sh:lessThanOrEquals: the values of the other property must be greater than (or equal to) the
    # values of this property, so they are also above its lower bound. Otherwise, the other property could get a
    # value that leaves this one no valid value (e.g. 0, when this property is at least 0). Repeated, so that chains
    # (a < b < c) are handled as well: for integers and dates, a lower bound that this property must be above is raised
    # to the next value first (a >= 0 and a < b give b > 0, so b >= 1, and b < c gives c > 1).
    # The values of the other property also get the datatype of this one, or that of its upper bounds, unless its own
    # constraints determine their datatype ("compared_datatype": not a constraint, so sh:or can give another one). If
    # they are strings, they should leave room for the values of this property ("has_lower_values").
    for _ in range(len(property_pair_constraint_components)):
        for d in property_pair_constraint_components:
            this = sh_properties.get(property_key(d), d)  # all property shapes of this path, combined
            for pair, strict in ((SH.lessThan, True), (SH.lessThanOrEquals, False)):
                other = d.get(pair)
                if other is None:
                    continue
                other_dictionary = sh_properties.setdefault(other, {SH.path: other})
                other_dictionary["has_lower_values"] = True
                datatype = this.get(SH.datatype) or this.get("compared_datatype")
                if this.get(SH.minInclusive) is not None:
                    merge_shape_dictionaries(other_dictionary,
                                             {SH.minExclusive if strict else SH.minInclusive: this[SH.minInclusive]})
                if this.get(SH.minExclusive) is not None:
                    lowest = _next_value(this[SH.minExclusive], datatype)
                    merge_shape_dictionaries(other_dictionary,
                                             {SH.minExclusive: this[SH.minExclusive]} if lowest is None
                                             else {SH.minExclusive if strict else SH.minInclusive: lowest})
                if datatype is None and not any(bound in other_dictionary for bound in VALUE_RANGE_PARAMETERS):
                    datatype = datatype_of_bounds([this.get(SH.maxInclusive), this.get(SH.maxExclusive)])
                if datatype is not None:
                    other_dictionary.setdefault("compared_datatype", datatype)

    # sh:qualifiedValueShape: a qualified cardinality constraint, kept as one entry with its shape (parsed, or the
    # name of a named shape), its counts and sh:qualifiedValueShapesDisjoint. Property shapes with the same path can
    # each have one, so the entries are kept as a list (see merge_shape_dictionaries).
    qualified_shapes = parameter_values(shape_dictionary, SH.qualifiedValueShape)
    if qualified_shapes:
        qualified_shape = qualified_shapes[0]
        shape_dictionary["qualified"] = [{
            "shape": (qualified_shape if isinstance(qualified_shape, URIRef)
                      else shape_to_dictionary(qualified_shape, shapes_graph, [])),
            "min": shape_dictionary.get(SH.qualifiedMinCount),
            "max": shape_dictionary.get(SH.qualifiedMaxCount),
            "disjoint": shape_dictionary.get(SH.qualifiedValueShapesDisjoint) == Literal(True),
        }]

    warn_if_literal_values_are_required(shape_dictionary, shapes_graph)
    warn_if_the_node_cannot_be_a_value(shape_dictionary, shapes_graph)
    return shape_dictionary


"""
Function Explanation:
---------------------
The 'define_dependencies' function establishes dependencies between properties within a SHACL shape based on the 
specified target class. It specifically addresses the 'Person' class, examining properties such as 'gender', 
'givenName', 'familyName', 'name', and 'email', and updates the 'depends_on' list accordingly.

Parameters:
-----------
dictionary (dict): A dictionary representing a SHACL shape.
    - SH.targetClass (rdflib.term.Identifier): The target class of the SHACL shape.
    - "properties" (dict): Dictionary containing properties of the SHACL shape.

Returns:
--------
None: The function modifies the input dictionary in place.

Explanation:
------------
- The function begins by retrieving the target class and properties dictionary from the input SHACL shape dictionary.
- It then extracts the last segment of the target class URI as a string for further processing.

# Handling Dependencies for 'Person' Class Properties
- The function checks if the target class is 'Person' and proceeds to handle dependencies for specific properties.
- Dependencies are established between 'givenName' and 'gender' and between 'name' and 'gender'.
- Additionally, dependencies are considered for 'email' based on other properties such as 'givenName' and 'familyName'.

# Modifying 'depends_on' Lists
- The function updates the 'depends_on' lists for relevant properties to reflect the established dependencies.

Note: This function assumes the presence of certain SHACL properties ('gender', 'givenName', 'familyName', 'name', 
'email') and may need adaptation for other contexts.
"""


def define_dependencies(dictionary):
    # Retrieve the class of the generated entities (sh:targetClass, or sh:class as for shapes used via sh:node,
    # the same way the generator assigns rdf:type) and the properties from the SHACL shape dictionary
    t_class = dictionary.get(SH.targetClass, dictionary.get(SH['class']))
    properties = dictionary.get("properties")

    # This function is called for every generated entity, on shape dictionaries that are shared between
    # entities, so it must be idempotent: dependencies are added only once (see _add_dependency).
    if t_class and properties:

        # Check if the target class is 'Person'
        if schema_name(t_class) == "Person":
            # Define URIs for specific properties (in the namespace of the class: http:// or https://)
            sch = schema_namespace(t_class)
            gender = URIRef(sch.gender)
            given_name = URIRef(sch.givenName)
            family_name = URIRef(sch.familyName)
            name = URIRef(sch.name)
            email = URIRef(sch.email)

            # Retrieve dictionaries for each property
            gender_dict = properties.get(gender)
            given_name_dict = properties.get(given_name)
            family_name_dict = properties.get(family_name)
            name_dict = properties.get(name)
            email_dict = properties.get(email)

            # Check and establish dependencies for 'givenName' and 'gender'
            if gender_dict and given_name_dict:
                _add_dependency(given_name_dict, gender)

            # Check and establish dependencies for 'name' and 'gender'
            if gender_dict and name_dict:
                _add_dependency(name_dict, gender)

            # Check and establish dependencies for 'email' based on other properties
            if email_dict:
                # Check for 'givenName' and 'familyName' dependencies
                if given_name_dict and family_name_dict:
                    _add_dependency(email_dict, given_name)
                    _add_dependency(email_dict, family_name)
                # Check for 'name' dependency
                elif name_dict:
                    _add_dependency(email_dict, name)
                # Check for 'givenName' dependency
                elif given_name_dict:
                    _add_dependency(email_dict, given_name)


def _add_dependency(property_dict, dependency):
    dependency_list = property_dict.setdefault('depends_on', [])
    if dependency not in dependency_list:
        dependency_list.append(dependency)


"""
Function Explanation:
---------------------
The 'generate_dictionary_from_shapes_graph' function creates a dictionary representation of SHACL shapes within an RDF Shapes graph. It utilizes the 'find_node_shapes' function to identify node shapes, and the 'shape_to_dictionary' function to convert each shape into a dictionary format.

Parameters:
-----------
shapes_graph (rdflib.Graph): The RDF Shapes graph containing SHACL shapes.

Returns:
--------
dict: A Python dictionary representing SHACL shapes and their properties.

Explanation:
------------
- The function begins by identifying all node shapes in the RDF Shapes graph using the 'find_node_shapes' function.
- It initializes an empty dictionary to store the converted shapes.
- For each node shape found, the 'shape_to_dictionary' function is called to convert the shape into a dictionary.
- The resulting dictionary is added to the main dictionary with the node shape URI as the key.

# Note:
- The function currently calls the 'define_dependencies' function to establish dependencies for each shape. However, this line is commented out, as it may require adaptation based on specific use cases or constraints.

Note: This function assumes the presence of the 'find_node_shapes' and 'shape_to_dictionary' functions.
"""


def generate_dictionary_from_shapes_graph(shapes_graph):
    # Identify all node shapes in the RDF Shapes graph
    node_shapes = find_node_shapes(shapes_graph)
    for n in sorted(node_shapes, key=str):
        if next(shapes_graph.predicate_objects(n), None) is None:
            warnings.warn(f"The shape {n} is used but not defined in the shapes graph, so it has no constraints.",
                          stacklevel=2)

    # Initialize an empty dictionary to store converted shapes
    dictionary = {}

    # Process each node shape and convert it into a dictionary
    for n in node_shapes:
        # Convert the shape into a dictionary
        d = shape_to_dictionary(n, shapes_graph, [])
        # a shape that is also a class targets its instances, as with sh:targetClass, so its entities are instances
        if is_implicit_class_target(n, shapes_graph) and n not in parameter_values(d, SH.targetClass):
            add_parameter_value(d, SH.targetClass, n)

        # Add the dictionary to the main dictionary with the node shape URI as the key
        dictionary[n] = d

    warn_if_intermediate_nodes_are_targeted(shapes_graph)
    return dictionary
