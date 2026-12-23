<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/etnc/RDFGraphGen/main/docs/logo/logo-signal-on-dark.png">
    <img alt="RDFGraphGen logo" src="https://raw.githubusercontent.com/etnc/RDFGraphGen/main/docs/logo/logo-signal-on-light.png" width="420">
  </picture>
</p>

# RDFGraphGen: A Synthetic RDF Graph Generator based on SHACL Shapes

This is a Python package which can be used to generate synthetic RDF knowledge graphs, based on SHACL shapes. 

The Shapes Constraint Language (SHACL) is a W3C standard which specifies ways to validate data in RDF graphs, by defining constraining shapes. However, even though the main purpose of SHACL is validation of existing RDF data, in order to solve the problem with the lack of available RDF datasets in multiple RDF-based application development processes, we envisioned and implemented a reverse role for SHACL: we use SHACL shape definitions as a starting point to generate synthetic data for an RDF graph. 

The generation process involves extracting the constraints from the SHACL shapes, converting the specified constraints into rules, and then generating artificial data for a predefined number of RDF entities, based on these rules. The purpose of RDFGraphGen is the generation of small, medium or large RDF knowledge graphs for the purpose of benchmarking, testing, quality control, training and other similar purposes for applications from the RDF, Linked Data and Semantic Web domain.

## Usage

The following functions from `rdf_graph_gen.rdf_graph_generator` can be used to generate RDF data:

__generate_rdf(input-shape.ttl, output-graph.ttl, scale-factor)__
- input-shape.ttl is a Turtle file that contains SHACL shapes
- output-graph.ttl is a Turtle file that will store the generated RDF entities
- scale-factor determines the size of the generated RDF graph
- optional: `batch_size`, `seed` (the same seed always produces the same graph), `processes`, `provenance`, `base_iri`, `output_format`, `close` and `reuse` (see the command line options below)

__generate_graph(shapes, scale-factor, seed=None)__ returns the generated RDF graph as an rdflib `Graph`, instead of writing it to a file (optional: `provenance`, `base_iri`, `close` and `reuse`).

## Installation

RDFGraphGen is available on PyPi: https://pypi.org/project/rdf-graph-gen/

To install it, use:

```pip install rdf-graph-gen```

After installation, this package can be used as a command line tool:

```rdfgen input-shape.ttl output-graph.ttl scale-factor```

There are also some optional parameters. You can find out more by using the:

```rdfgen --help```

For reproducible graphs, e.g. for benchmarks, use `--seed`: the same seed always produces the same graph, regardless of the number of worker processes (`--processes`).

The output file starts with a comment that records how it was generated: the RDFGraphGen version, the shapes file and its SHA-256 hash, the scale factor, the batch size, the seed and the options. With the same values, the same graph is generated again.

The IRIs of the generated entities start with `http://example.org/ns#`; use `--base-iri` to choose another namespace, e.g. `--base-iri https://data.example.com/`. The entities are named after their shape and numbered, e.g. `Person_17` for the 17th entity of `ex:PersonShape`. Names keep only letters, digits, `-` and `_`. Where a shape has no usable name (e.g. it is a blank node, or its name is a number or a UUID), its entities are named after their class, or after the property whose values they are (e.g. `Author_1` for `ex:author`), or else `Entity`. The entities of a top-level shape have the numbers from 1 to the scale factor; other entities, e.g. the tickets of the conferences, are numbered on from there (`Ticket_1`, `Ticket_2`, ...; with several batches, the batches take turns, so some numbers near the end can be skipped). If a shape constrains the IRIs with `sh:pattern`, `sh:minLength` or `sh:maxLength`, the entities keep these names if they satisfy the constraints; otherwise, their IRIs are generated from the pattern, each one different in the whole graph (with a warning where the pattern allows too few IRIs).

The output is written in Turtle, or in N-Triples with `--format ntriples` (the default for an output file ending in `.nt`).

After generating, `rdfgen` prints the structure of the graph:
- the number of triples;
- the number of nodes, i.e. the generated entities (with a shape or not, e.g. the values of a property with `sh:nodeKind sh:IRI`) and blank nodes, and of links between them, i.e. triples between two nodes;
- the number of connected components and the size of the largest;
- the average degree.

Classes, shapes and constant values from the shapes (e.g. of `sh:in`) are not nodes, since many entities link to each of them. Each top-level entity is generated with its own nested entities, so without `--reuse` the graph has at least one connected component per top-level entity. The graph is generated in batches (`--batch_size`), and the statistics of the batches are combined: with `--reuse`, the components that links between batches join are merged.

With `--close` (closure), a required value of a property (`sh:minCount`) is an existing entity of the same top-level entity where possible, instead of a new entity. This closes cycles. For example, take routers that must each be on at least three network links, where each link has two routers as its ends. Without closure, every link leads to a new router, so the routers form a tree. With closure, the links return to routers that already exist, and four of the routers form a full mesh. Closure avoids a second link between the same two routers.

An existing entity is used only where closure can check that it fits:
- it was generated with the shape and the class that the property requires (`sh:node`, `sh:class`);
- the property's path is a single step, and its constraints are only `sh:node`, `sh:class`, `sh:nodeKind` and the counts;
- the entity's own property with the reverse path accepts the link and has room for it (`sh:maxCount`), and its shape has no `sh:xone` or `sh:not`.

Otherwise, a new entity is generated as usual.

With `--reuse P` (reuse), a value of a property is, with probability P (from 0 to 1), an existing entity from anywhere in the graph instead of a new entity. This links the entities of different top-level entities, e.g. books that share their authors, so the graph no longer falls apart into one component per top-level entity. Reuse applies to properties whose values are entities of a shape (`sh:node`), or instances of a class (`sh:class`) that a top-level shape targets. The shapes used this way get entities of their own: as many as the scale factor, named like the entities of top-level shapes (e.g. `Author_1` to `Author_100` for `ex:AuthorShape` at scale factor 100). A link goes to one of them, chosen uniformly, in any batch; the other entities of these shapes are numbered on from there.

An existing entity is used only where it fits whatever its other values are, since it can be in another batch:
- the property's path is a single step, and its constraints are only `sh:node`, `sh:class`, `sh:nodeKind` and the counts; no other property of the entity has a path that starts with the same step or compares its values with this property's (`sh:equals`, `sh:disjoint`, `sh:lessThan`, `sh:lessThanOrEquals`);
- the existing entity's shape gives its entities IRIs without `sh:pattern` and has no `sh:and`, `sh:or`, `sh:xone` or `sh:not`, and its property with the reverse path (if it has one) accepts the link and has no `sh:maxCount`;
- it is not the entity itself or one of the property's values already.

Otherwise, a new entity is generated as usual. With `--close`, closure is tried first for the required values, then reuse. The same seed gives the same graph for any number of processes, as without reuse.

## Checking Conformance

RDFGraphGen can check whether a generated RDF graph conforms to the input SHACL shapes. This requires the optional validation dependencies:

```pip install "rdf-graph-gen[validate]"```

To check the graph right after it is generated, add the `--validate` flag:

```rdfgen input-shape.ttl output-graph.ttl scale-factor --validate```

To check any existing RDF graph against SHACL shapes, use the `validate` command:

```rdfgen validate input-shape.ttl output-graph.ttl```

A generated graph conforms if every generated entity conforms to the shape it was generated from (the generator links each entity to its shape with `sh:description`), and every focus node selected by the target declarations of the shapes conforms to its shape. This makes the check meaningful even for shapes without target declarations. The command prints a summary of the validation results per constraint, distinguishing entities that fail only because a nested entity fails; `--report FILE` writes the full SHACL validation report. The exit status is `0` if the graph conforms, `1` if it does not, and `3` if nothing was checked.

With `--validate`, each batch is checked right after it is generated, so the check scales with the generation. The `validate` command loads the whole graph into memory, so it is intended for small and medium-sized graphs.

With `--reuse`, a batch can link to entities of other batches. Each entity is checked in its own batch, which also checks that it has the classes it was generated with; the other batches take it to have them and to conform to its shape. So an entity that fails only because an entity of another batch that it links to fails (`sh:node`) is not reported in its batch; the failing entity is, in its own. A link that makes an entity of another batch a focus node of a shape with `sh:targetSubjectsOf` or `sh:targetObjectsOf` goes only to entities that their own batch checks against that shape.

Entities of closed shapes (`sh:closed true`) are not linked to their shape, since the link would break the shape, and `--no-provenance` leaves out all links. `--validate` still checks every entity against its shape; the `validate` command checks such entities only through the target declarations of the shapes and the shapes that refer to them (`sh:node`).

## Examples

Examples of SHACL shapes based on Schema.org and other types, along with generated synthetic RDF graphs based on these shapes, can be found in the [generated examples](https://github.com/etnc/RDFGraphGen/tree/main/generated_examples) directory in this repo. The [conference example](https://github.com/etnc/RDFGraphGen/blob/main/generated_examples/shape_examples/conference_shape.ttl) uses most of the supported SHACL features in one file.

## Publications

* Milos Jovanovik, Marija Vecovska, Maxime Jakubowski, Katja Hose. "[RDFGraphGen: An RDF Graph Generator based on SHACL Shapes](https://link.springer.com/chapter/10.1007/978-981-95-5009-8_8)". Knowledge Graphs. IJCKG 2025. Lecture Notes in Computer Science, Volume 16297, pp. 111-125, 2026.
* (preprint) Milos Jovanovik, Marija Vecovska, Maxime Jakubowski, Katja Hose. "[RDFGraphGen: An RDF Graph Generator based on SHACL Shapes](https://arxiv.org/abs/2407.17941)". arXiv:2407.17941.

## Supported SHACL Features

RDFGraphGen generates data for the constraints of SHACL Core, except for those listed as not supported below.

| Feature | Support |
|---|---|
| Node shapes | Shapes without `sh:path`, declared with `a sh:NodeShape` or not: as in SHACL, e.g. a shape with a target or with `sh:property`, or one used with `sh:node`, is a shape too. Entities are generated for each top-level node shape, i.e. a shape that no other shape uses (for a shape whose only targets are `sh:targetSubjectsOf` and `sh:targetObjectsOf`, see Targets); the other shapes are generated as parts of these entities. |
| Targets | `sh:targetClass`, and a shape that is also a class (typed with `rdfs:Class` or a subclass of it): the generated entities are instances of the class. `sh:targetSubjectsOf` and `sh:targetObjectsOf`: the nodes that the generated triples make subjects or objects of the predicate conform to the shape, except values of `sh:in` and `sh:hasValue`, which are used as they are, and the nodes in the middle of a sequence path (with a warning). A top-level shape whose only targets are these has no entities of its own if the other shapes have properties with one of their predicates: its focus nodes are the subjects or objects of those triples. Otherwise each of its entities gets a triple with one of the predicates, so that its targets select it (a value of the predicate, or a node with the entity as its value). `sh:targetNode` is not used for generation (the conformance check still checks the nodes it selects). |
| Property paths | All property paths: predicate, sequence, inverse, alternative, one-or-more, zero-or-more and zero-or-one paths, also nested. Each value of a path with alternatives is reached through one of them, chosen at random (a literal only through one that ends with a forward step); the values that other properties of the node give through one of them are values of the path too, so these properties share its `sh:maxCount`. An alternative that passes through the path of another property of the node (e.g. `( ex:author ex:name )` next to `ex:author`), or through another alternative, is not used, since its intermediate node would be a new value of that property. Each value of a one-or-more path is reached through one repetition of it; the nodes that the path reaches from a value are values too, so they count for `sh:maxCount`, and an entity that is a value gets the constraints of the property on each value for its own values of the path. The node itself is a value of a zero-or-more or zero-or-one path, so it counts for `sh:minCount` and `sh:maxCount`, and it is generated to satisfy the constraints of the property on each value (e.g. it gets the class of `sh:class`), except those that only literals satisfy (e.g. `sh:datatype`) and `sh:in`, which produce a warning. |
| Value type | `sh:class`, `sh:datatype` (see below), `sh:nodeKind` |
| Cardinality | `sh:minCount`, `sh:maxCount` |
| Value range | `sh:minInclusive`, `sh:minExclusive`, `sh:maxInclusive`, `sh:maxExclusive`, for numbers, dates and times, durations, and strings (in the order of their characters) |
| String-based | `sh:minLength`, `sh:maxLength`, `sh:pattern`, `sh:languageIn`, `sh:uniqueLang`; lengths and patterns also apply to IRIs and to values of other datatypes. As in SHACL, a pattern without `^` or `$` has to match only a part of a value (see below) |
| Property pairs | `sh:equals`, `sh:disjoint`, `sh:lessThan`, `sh:lessThanOrEquals` |
| Logical | `sh:and`, `sh:or`, `sh:xone`, also nested: an entity or value is generated for all shapes of `sh:and` and for one random choice of each `sh:or` and `sh:xone`. `sh:not` (see the limitations below) |
| Shape-based | `sh:node`, `sh:property`, `sh:qualifiedValueShape` with `sh:qualifiedMinCount`, `sh:qualifiedMaxCount` and `sh:qualifiedValueShapesDisjoint` |
| Other | `sh:closed` with `sh:ignoredProperties`, `sh:hasValue`, `sh:in` |
| Not used | `sh:name`, `sh:description`, `sh:order`, `sh:group`, `sh:defaultValue`, `sh:severity`, `sh:message`, `sh:deactivated` (the data follows deactivated shapes too) |
| Not supported | SHACL-SPARQL (`sh:sparql`), SHACL Advanced Features, SHACL 1.2 |

Datatypes:
- `xsd:string`, `rdf:langString` (with language tags), `xsd:boolean`
- all XSD integer types (`xsd:integer`, `xsd:int`, `xsd:positiveInteger`, `xsd:unsignedByte`, ...), within their value ranges; `xsd:decimal`, `xsd:float`, `xsd:double`
- dates and times (`xsd:date`, `xsd:dateTime`, `xsd:dateTimeStamp`, `xsd:time`, `xsd:gYear`, `xsd:gYearMonth`, `xsd:gMonth`, `xsd:gMonthDay`, `xsd:gDay`), with the time zone of their bounds; durations (`xsd:duration`, `xsd:dayTimeDuration`, `xsd:yearMonthDuration`)
- string-based types (`xsd:anyURI`, `xsd:language`, `xsd:token`, `xsd:NCName`, ...), `xsd:hexBinary`, `xsd:base64Binary`, `rdf:HTML`, `rdf:XMLLiteral`
- other datatypes (e.g. custom ones): random words typed with the datatype, with a warning

For some Schema.org properties of persons, books, movies and TV series (e.g. names, e-mail addresses, genres), realistic values are taken from lists, if they satisfy the constraints of the property. Without `sh:datatype`, a property with a value range gets values of the datatype of its bounds (e.g. integers for `sh:minInclusive 1`, dates for a bound of type `xsd:date`), and a property that `sh:lessThan` or `sh:lessThanOrEquals` compares with numbers or dates gets numbers or dates too. Strings are compared by their characters (digits, then uppercase letters, then lowercase letters), and the greater values of `sh:lessThan` tend to be late in this order, so that there are other values before them. Without `sh:datatype`, `sh:pattern` and a value range, a property whose name contains `date` or `number` gets dates or integers, and without `sh:pattern`, a property with string values whose name contains `email` or `telephone` gets values in the form of e-mail addresses or telephone numbers, if the constraints allow it.

For a pattern without `^` or `$`, the generated values have random characters at that end if the pattern has a fixed character or a single character range there, e.g. `x7ka2` for `^x`, or `https://example.org/7ka2` for `^https://example.org/`. A pattern such as `[0-9]{4}` or `red|green` can be meant for the whole value, so characters are added only if the values need them, e.g. to be long enough or different. A single `.` next to a fixed character is written as a dot.

Known limitations:
- The constraints are satisfied one value at a time, not solved together, so combinations that leave very few possible values can fail, e.g. a property with `sh:in ( 5 6 )` and `sh:lessThan` another property whose values can be smaller.
- `sh:not` is satisfied by avoiding the values of `sh:in` and `sh:hasValue` in the negated shape, and otherwise by generating again until the negated shape does not hold. Data that must break a shape that the generated values usually satisfy (e.g. `sh:not [ sh:datatype xsd:string ]` for a property without a datatype) is not generated.
- A shape that uses itself, directly or through other shapes, is generated up to three levels deep; deeper values reuse entities generated before that satisfy the constraints on the value (for a value that has to count for `sh:qualifiedValueShape`, also those of this shape) and have room for another value of the reverse path (`sh:maxCount`; `sh:qualifiedMaxCount` and `sh:disjoint` of the reverse path are not checked). If there is none, new entities are generated. From the sixth level on, an entity that satisfies the constraints on the value is reused even if it has no room, with a warning. So a structure that has to close, such as resources with exactly two links each and links with exactly two ends each, does not conform unless closure (`--close`) closes it.
- The intermediate nodes of a sequence path that starts with one of the alternatives of another property's path (e.g. `( ex:a ex:c )` next to `[ sh:alternativePath ( ex:a ex:b ) ]`) are values of that path too, but they are generated for the sequence path alone, so they can break constraints of the other path, such as its `sh:maxCount`. In the same way, if another property has the start of a sequence path as its path (e.g. `ex:address` next to `( ex:address ex:city )`), the values that its entities get for the rest of the path from their own shape are not generated to satisfy the constraints of the sequence path.
- A one-or-more or zero-or-more path with `sh:maxCount` whose values all need values of the path (e.g. every person has one to three ancestors, who are persons) is satisfied only by cycles, which generation does not plan for, so such data does not conform. The same holds for a `sh:minCount` of such a path that the values of the node are not enough for, since another property limits them (e.g. at least three ancestors, but at most one parent).
- `sh:flags` is not used for generation: the values match the pattern without flags, which is enough for the flags `i`, `m` and `s`.
- pySHACL evaluates the inverse of a sequence path (`[ sh:inversePath ( ex:a ex:b ) ]`) incorrectly, so `--validate` can report violations of such paths that are not there.

When the generated data does not conform because of one of these limitations, `--validate` reports it.
