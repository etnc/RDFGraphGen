import base64
import csv
import json
import logging
import math
import random
import string
from exrex import *
from exrex import _randone, sre_parse
from rdflib import RDF, XSD, Literal, URIRef, Namespace
import re
from collections import namedtuple
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from rdf_graph_gen.shacl_mapping_generator import SCH, schema_name, schema_namespace
from importlib.resources import files
from urllib.parse import urljoin, urlsplit
import warnings

"""
Reads data from a CSV file and returns the content as a list of values.

Parameters:
-----------
file_name (str): The name of the CSV file from which data will be read.

Returns:
--------
list: A list containing the values read from the CSV file.
"""


def get_path(file_name):
    # Location of a bundled dataset file, resolved via importlib.resources (works for any installation layout)
    return files('rdf_graph_gen') / 'datasets' / file_name


def get_array_from_csv(file_name):
    results = []  # Initialize an empty list to store the values
    # file_name is either a plain path or a Traversable returned by get_path
    with (file_name.open(encoding='utf-8') if hasattr(file_name, 'open') else open(file_name, encoding='utf-8')) as csvfile:
        reader = csv.reader(csvfile)
        for row in reader:  # Iterate through each row in the CSV file
            results = results + row  # Append values from each row to the results list
    return results  # Return the list containing values from the CSV file

dataset_dictionary = {'streetAddress': get_array_from_csv(get_path("street_name.csv")),
                      'givenNameMale': get_array_from_csv(get_path("male_first_name.csv")),
                      'givenNameFemale': get_array_from_csv(get_path("female_first_name.csv")),
                      'familyName': get_array_from_csv(get_path("surnames.csv")),
                      'gender': ['male', 'female', 'non-binary'],
                      'jobTitle': get_array_from_csv(get_path("job_title.csv")),
                      'bookAward': get_array_from_csv(get_path("book_awards.csv")),
                      'bookGenre': get_array_from_csv(get_path("book_genre.csv")),
                      'bookTitle': get_array_from_csv(get_path("book_titles.csv")),
                      'movieGenre': get_array_from_csv(get_path("movie_genre.csv")),
                      'movieAward': get_array_from_csv(get_path("movie_awards.csv")),
                      'movieTitle': get_array_from_csv(get_path("movie_titles.csv")),
                      'tvSeriesTitle': get_array_from_csv(get_path("tvseries_titles.csv"))
                      }


# The domain of generated e-mail addresses: example.com is reserved for examples (RFC 2606), so a generated
# address never belongs to a real person
EMAIL_DOMAIN = "example.com"


def getBookFormat(sch=SCH):
    # a schema:BookFormatType, in the schema.org namespace of the shape (http:// or https://)
    return URIRef(sch[random.choice(["AudiobookFormat", "EBook", "GraphicNovel", "Hardcover", "Paperback"])])


# The value ranges of the XSD integer datatypes (None: unbounded)
INTEGER_DATATYPES = {
    XSD.integer: (None, None),
    XSD.nonNegativeInteger: (0, None), XSD.positiveInteger: (1, None),
    XSD.nonPositiveInteger: (None, 0), XSD.negativeInteger: (None, -1),
    XSD.long: (-2 ** 63, 2 ** 63 - 1), XSD.int: (-2 ** 31, 2 ** 31 - 1),
    XSD.short: (-2 ** 15, 2 ** 15 - 1), XSD.byte: (-2 ** 7, 2 ** 7 - 1),
    XSD.unsignedLong: (0, 2 ** 64 - 1), XSD.unsignedInt: (0, 2 ** 32 - 1),
    XSD.unsignedShort: (0, 2 ** 16 - 1), XSD.unsignedByte: (0, 2 ** 8 - 1),
}

# The XSD datatypes of numbers with a fractional part: xsd:decimal values are generated as decimal numbers, and
# xsd:double and xsd:float values as floating-point numbers
DECIMAL_DATATYPES = {XSD.decimal, XSD.double, XSD.float}


def _number(bound):
    """A bound as a number, or None if it does not limit numbers (e.g. a string, or INF)."""
    value = bound.toPython() if isinstance(bound, Literal) else bound
    return value if isinstance(value, (int, float, Decimal)) and Decimal(value).is_finite() else None


def _text(bound):
    """The text of a bound for strings (of any datatype, or with a language tag), or None if it is not a string."""
    if isinstance(bound, Literal) and bound.datatype not in ORDERED_DATATYPES and bound.datatype != XSD.boolean:
        return str(bound)
    return None


def _bounds(min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than, less_than_or_equals,
            convert=_number):
    """
    The strictest lower and upper bound of a value, each as (number, exclusive) or None, from the value range
    constraints and the values of the sh:lessThan and sh:lessThanOrEquals properties. `convert` turns a bound into a
    number, or into a text (_text), as strings are ordered too (None: a bound that cannot be used).
    """
    lower = [(convert(bound), exclusive) for bound, exclusive in ((min_inclusive, False), (min_exclusive, True))
             if bound is not None]
    upper = [(convert(bound), exclusive) for bound, exclusive in ((max_inclusive, False), (max_exclusive, True))
             if bound is not None]
    upper += [(convert(value), True) for value in less_than or []]
    upper += [(convert(value), False) for value in less_than_or_equals or []]
    lower = [bound for bound in lower if bound[0] is not None]
    upper = [bound for bound in upper if bound[0] is not None]
    # the highest lower bound and the lowest upper bound; of two equal bounds, the exclusive one
    return max(lower, default=None), min(upper, key=lambda bound: (bound[0], not bound[1]), default=None)


def _whole_number_bounds(lower, upper):
    """The lowest and the highest whole number within the bounds given by _bounds (None: unbounded)."""
    lowest = None if lower is None else math.floor(lower[0]) + 1 if lower[1] else math.ceil(lower[0])
    highest = None if upper is None else math.ceil(upper[0]) - 1 if upper[1] else math.floor(upper[0])
    return lowest, highest


def _whole_number(min_n, max_n, is_new, kind, default_start=1, span=50, limits=(None, None), describe=str):
    """
    A random whole number from min_n to max_n (None: unbounded) for which is_new is true, or None. With one bound,
    the number is at most `span` away from it, and without bounds, it is from default_start to default_start + span.
    The number is always within `limits` (the value range of the datatype).
    """
    if max_n is not None:
        if min_n is not None:
            if max_n < min_n:
                replacement = max_n - span
                warnings.warn(f"Invalid {kind} range: ({describe(min_n)}, {describe(max_n)}). The range will be "
                              f"changed to: ({describe(replacement)}, {describe(max_n)}).", stacklevel=3)
                min_n = replacement
        else:
            min_n = max_n - span
    else:
        if min_n is None:
            min_n = default_start
        max_n = min_n + span

    # the default range of values may exceed the range of the datatype (e.g. xsd:byte with sh:minInclusive 100)
    lowest, highest = limits
    if lowest is not None:
        min_n = max(min_n, lowest)
    if highest is not None:
        max_n = min(max_n, highest)
    if min_n > max_n:
        warnings.warn(f"Invalid {kind} range: the value range of the property is outside the range of its datatype, "
                      f"so no value is generated.", stacklevel=3)
        return None

    # Find a value in the range that has not been generated yet
    value_down = value_up = random.randint(min_n, max_n)
    while value_up <= max_n:
        if is_new(value_up):
            return value_up
        value_up += 1
    while value_down >= min_n:
        if is_new(value_down):
            return value_down
        value_down -= 1
    return None


# The min_length, max_length, pattern, disjoint, has_value properties are not taken into account at this point for
# integer generation
def generate_integer(existing_values, min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than,
                     less_than_or_equals, datatype=XSD.integer, min_length=None, max_length=None):
    lower, upper = _bounds(min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than, less_than_or_equals)
    min_int, max_int = _whole_number_bounds(lower, upper)
    limits = INTEGER_DATATYPES.get(datatype, (None, None))
    if min_length is not None or max_length is not None:
        value = _integer_with_length(min_int, max_int, limits, min_length, max_length,
                                     lambda n: n not in existing_values)
    else:
        # by default, small positive numbers; for xsd:negativeInteger and xsd:nonPositiveInteger, small negative ones
        default_start = 1 if limits[1] is None else min(1, limits[1] - 50)
        value = _whole_number(min_int, max_int, lambda n: n not in existing_values, "int", default_start, 50, limits)
    return None if value is None else Literal(value, datatype=datatype)


def _integer_with_length(min_int, max_int, limits, min_length, max_length, is_new):
    """
    An integer whose lexical form has a length from min_length to max_length (e.g. 6 to 12 digits), within the bounds
    and the limits of the datatype: a length is chosen at random, then a number of that length.
    """
    lowest = max((bound for bound in (min_int, limits[0]) if bound is not None), default=None)
    highest = min((bound for bound in (max_int, limits[1]) if bound is not None), default=None)
    shortest = max(int(min_length), 1) if min_length is not None else 1
    longest = int(max_length) if max_length is not None else shortest + 2
    lengths = range(shortest, longest + 1)
    for length in random.sample(lengths, len(lengths)):
        # non-negative numbers with `length` digits, then negative numbers with length - 1 digits
        ranges = [(0 if length == 1 else 10 ** (length - 1), 10 ** length - 1)]
        if length >= 2:
            ranges.append((-(10 ** (length - 1) - 1), -(10 ** (length - 2)) if length > 2 else -1))
        for first, last in ranges:
            first = first if lowest is None else max(first, lowest)
            last = last if highest is None else min(last, highest)
            if first <= last:
                value = _whole_number(first, last, is_new, "int")
                if value is not None:
                    return value
    warnings.warn(f"No new integer with a length {_length_range(min_length, max_length)} was found within the value "
                  f"range of the property, so no value is generated.", stacklevel=3)
    return None


# The min_length, max_length, pattern, disjoint, has_value properties are not taken into account at this point for
# decimal generation
def generate_decimal(existing_values, min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than,
                     less_than_or_equals, datatype=XSD.decimal):
    lower, upper = _bounds(min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than, less_than_or_equals)
    lower = None if lower is None else (Decimal(str(lower[0])), lower[1])
    upper = None if upper is None else (Decimal(str(upper[0])), upper[1])
    if upper is not None:
        if lower is not None:
            if upper[0] < lower[0] or (upper[0] == lower[0] and (upper[1] or lower[1])):
                lower_replacement = (upper[0] - 50, False)
                warnings.warn(f"Invalid decimal range: ({lower[0]}, {upper[0]}). The range will be changed to: "
                              f"({lower_replacement[0]}, {upper[0]}).", stacklevel=2)
                lower = lower_replacement
        else:
            lower = (upper[0] - 50, False)
    else:
        if lower is None:
            lower = (Decimal(1), False)
        upper = (lower[0] + 50, False)

    # values with two decimal places, or with more if the range has no such values (e.g. between 0.001 and 0.002)
    for places in range(2, 16):
        scale = Decimal(10) ** places
        first = math.floor(lower[0] * scale) + 1 if lower[1] else math.ceil(lower[0] * scale)
        last = math.ceil(upper[0] * scale) - 1 if upper[1] else math.floor(upper[0] * scale)
        if first <= last:
            break
    else:
        return None

    def literal(scaled):
        value = Decimal(scaled).scaleb(-places)
        # xsd:double and xsd:float values are floating-point numbers
        return Literal(value) if datatype == XSD.decimal else Literal(float(value), datatype=datatype)

    # Find a value in the range that has not been generated yet
    value_down = value_up = random.randint(first, last)
    while value_up <= last:
        if literal(value_up).toPython() not in existing_values:
            return literal(value_up)
        value_up += 1
    while value_down >= first:
        if literal(value_down).toPython() not in existing_values:
            return literal(value_down)
        value_down -= 1
    return None


# The XSD date and time datatypes. Their values are generated as whole numbers of a unit (e.g. days for xsd:date,
# seconds for xsd:dateTime), in the same way as integers.
DURATION_DATATYPES = {XSD.duration, XSD.dayTimeDuration, XSD.yearMonthDuration}
TEMPORAL_DATATYPES = {XSD.date, XSD.dateTime, XSD.dateTimeStamp, XSD.time,
                      XSD.gYear, XSD.gYearMonth, XSD.gMonth, XSD.gDay, XSD.gMonthDay} | DURATION_DATATYPES

# The datatypes of numbers, dates, times and durations (strings are ordered as well, by their characters)
ORDERED_DATATYPES = INTEGER_DATATYPES.keys() | DECIMAL_DATATYPES | TEMPORAL_DATATYPES

# Without bounds, dates are generated in the 50 years from this day
DEFAULT_FIRST_DAY = date(1970, 7, 7)
DEFAULT_DAYS = (date(2020, 7, 7) - DEFAULT_FIRST_DAY).days
EPOCH = datetime(1970, 1, 1)
SECONDS_PER_DAY = 24 * 60 * 60
TIME_ZONE = r"(?:Z|[+-]\d{2}:\d{2})?"

# to_number: a bound (a literal) as a whole number, or None; to_literal: a whole number as a literal of the datatype;
# without bounds, the numbers are from default_start to default_start + span; limits: the range of the numbers
_TimeScale = namedtuple("_TimeScale", "to_number to_literal default_start span limits")


def _parts(pattern, combine=lambda first: first):
    """A to_number function: the numbers in the lexical form of a bound (with an optional time zone), combined."""
    def to_number(bound):
        match = re.fullmatch(pattern + TIME_ZONE, str(bound))
        if match is None:
            return None
        try:
            return combine(*(int(part) for part in match.groups()))
        except ValueError:  # e.g. 2023-02-30
            return None
    return to_number


def _typed(lexical_form, datatype):
    return lambda number: Literal(lexical_form(number), datatype=datatype)


def _python_value(bound, datatype, python_type):
    """The value of a bound as converted by rdflib, or None if it is not a valid value of the datatype."""
    value = Literal(str(bound), datatype=datatype).toPython()
    return value if isinstance(value, python_type) else None


def _month_day(number):
    """The --MM-DD form of a day of the year 2000 (a leap year, so 29 February is included)."""
    day = date(2000, 1, 1) + timedelta(days=number - 1)
    return f"--{day.month:02d}-{day.day:02d}"


SIMPLE_TIME_SCALES = {
    XSD.date: _TimeScale(_parts(r"(\d{4})-(\d{2})-(\d{2})", lambda y, m, d: date(y, m, d).toordinal()),
                         lambda number: Literal(date.fromordinal(number)),
                         DEFAULT_FIRST_DAY.toordinal(), DEFAULT_DAYS, (1, date.max.toordinal())),
    XSD.gYear: _TimeScale(_parts(r"(\d{4})"), _typed(lambda y: f"{y:04d}", XSD.gYear),
                          DEFAULT_FIRST_DAY.year, 50, (1, 9999)),
    XSD.gYearMonth: _TimeScale(_parts(r"(\d{4})-(\d{2})", lambda y, m: 12 * y + m - 1 if 1 <= m <= 12 else None),
                               _typed(lambda n: f"{n // 12:04d}-{n % 12 + 1:02d}", XSD.gYearMonth),
                               12 * DEFAULT_FIRST_DAY.year + DEFAULT_FIRST_DAY.month - 1, 12 * 50, (12, 12 * 9999 + 11)),
    XSD.gMonth: _TimeScale(_parts(r"--(\d{2})"), _typed(lambda m: f"--{m:02d}", XSD.gMonth), 1, 11, (1, 12)),
    XSD.gDay: _TimeScale(_parts(r"---(\d{2})"), _typed(lambda d: f"---{d:02d}", XSD.gDay), 1, 30, (1, 31)),
    XSD.gMonthDay: _TimeScale(_parts(r"--(\d{2})-(\d{2})", lambda m, d: date(2000, m, d).timetuple().tm_yday),
                              _typed(_month_day, XSD.gMonthDay), 1, 365, (1, 366)),
}


DURATION = r"(-)?P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?"


def _duration_parts(bound):
    """The sign (1 or -1), years, months, days, hours, minutes and seconds of a duration, or None."""
    match = re.fullmatch(DURATION, str(bound))
    if match is None:
        return None
    sign, years, months, days, hours, minutes, seconds = match.groups()
    return ((-1 if sign else 1,) + tuple(int(part or 0) for part in (years, months, days, hours, minutes))
            + (float(seconds or 0),))


def _duration_seconds(bound):
    parts = _duration_parts(bound)
    if parts is None or parts[1] or parts[2]:  # years and months do not have a fixed number of seconds
        return None
    sign, _, _, days, hours, minutes, seconds = parts
    return sign * (((days * 24 + hours) * 60 + minutes) * 60 + seconds)


def _duration_months(bound):
    parts = _duration_parts(bound)
    if parts is None or any(parts[3:]):  # days and times do not have a fixed number of months
        return None
    return parts[0] * (12 * parts[1] + parts[2])


def _day_time_duration(seconds):
    sign, seconds = "-" if seconds < 0 else "", abs(seconds)
    days, seconds = divmod(seconds, SECONDS_PER_DAY)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    time_part = "".join(f"{value}{unit}" for value, unit in ((hours, "H"), (minutes, "M"), (seconds, "S")) if value)
    return f"{sign}P" + ((f"{days}D" if days else "") + (f"T{time_part}" if time_part else "") or "T0S")


def _year_month_duration(months):
    sign, months = "-" if months < 0 else "", abs(months)
    years, months = divmod(months, 12)
    return f"{sign}P" + ((f"{years}Y" if years else "") + (f"{months}M" if months else "") or "0M")


def _time_scale(datatype, bounds):
    """
    How the values of a date or time datatype are generated. The values of xsd:dateTime and xsd:time have the time
    zone of the first bound that has one (xsd:dateTimeStamp values always have a time zone, by default UTC).
    """
    if datatype in SIMPLE_TIME_SCALES:
        return SIMPLE_TIME_SCALES[datatype]
    if datatype in DURATION_DATATYPES:
        # durations of up to 30 days (as seconds), or of up to 10 years (as months, for xsd:yearMonthDuration);
        # negative durations only if a bound is negative
        to_number = _duration_months if datatype == XSD.yearMonthDuration else _duration_seconds
        numbers = [to_number(bound) for bound in bounds]
        limits = (None if any(number is not None and number < 0 for number in numbers) else 0, None)
        if datatype == XSD.yearMonthDuration:
            return _TimeScale(to_number, _typed(_year_month_duration, datatype), 1, 12 * 10 - 1, limits)
        return _TimeScale(to_number, _typed(_day_time_duration, datatype), 1, 30 * SECONDS_PER_DAY, limits)
    if datatype == XSD.time:
        values = [_python_value(bound, XSD.time, time) for bound in bounds]
        zone = next((value.tzinfo for value in values if value is not None and value.tzinfo is not None), None)

        def to_number(bound):
            value = _python_value(bound, XSD.time, time)
            if value is None:
                return None
            return value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6

        def to_literal(number):
            return Literal(time(number // 3600, number % 3600 // 60, number % 60, tzinfo=zone))

        return _TimeScale(to_number, to_literal, 0, SECONDS_PER_DAY - 1, (0, SECONDS_PER_DAY - 1))

    # xsd:dateTime and xsd:dateTimeStamp
    values = [_python_value(bound, XSD.dateTime, datetime) for bound in bounds]
    zone = next((value.tzinfo for value in values if value is not None and value.tzinfo is not None),
                timezone.utc if datatype == XSD.dateTimeStamp else None)

    def to_number(bound):
        value = _python_value(bound, XSD.dateTime, datetime)
        if value is None:
            return None
        if value.tzinfo is not None:
            value = value.astimezone(zone)
        return (value.replace(tzinfo=None) - EPOCH).total_seconds()

    def to_literal(number):
        return Literal((EPOCH + timedelta(seconds=number)).replace(tzinfo=zone), datatype=datatype)

    second = timedelta(seconds=1)
    return _TimeScale(to_number, to_literal, (datetime.combine(DEFAULT_FIRST_DAY, time()) - EPOCH) // second,
                      DEFAULT_DAYS * SECONDS_PER_DAY, ((datetime.min - EPOCH) // second, (datetime.max - EPOCH) // second))


def generate_temporal(existing_values, datatype, min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than,
                      less_than_or_equals):
    bounds = [bound for bound in (min_inclusive, min_exclusive, max_inclusive, max_exclusive) if bound is not None]
    bounds += list(less_than or []) + list(less_than_or_equals or [])
    scale = _time_scale(datatype, bounds)
    lower, upper = _bounds(min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than, less_than_or_equals,
                           convert=scale.to_number)
    min_n, max_n = _whole_number_bounds(lower, upper)

    def describe(number):
        try:
            return str(scale.to_literal(number))
        except (ValueError, OverflowError):  # outside the range of the datatype
            return str(number)

    value = _whole_number(min_n, max_n, lambda n: scale.to_literal(n).toPython() not in existing_values,
                          datatype.split("#")[-1], scale.default_start, scale.span, scale.limits, describe)
    return None if value is None else scale.to_literal(value)


# The min_exclusive, min_inclusive, max_exclusive, max_inclusive, disjoint, less_than, less_than_or_equals, has_value
# properties are not taken into account at this point for string generation
def _has_length(text, min_length, max_length):
    """Whether a lexical form satisfies sh:minLength and sh:maxLength (None: no constraint)."""
    return ((min_length is None or len(text) >= int(min_length))
            and (max_length is None or len(text) <= int(max_length)))


def _length_range(min_length, max_length):
    if min_length is None:
        return f"at most {max_length}"
    return f"at least {min_length}" if max_length is None else f"from {min_length} to {max_length}"


def _with_dots(items):
    """
    The items of a parsed pattern in which a single . next to a fixed character stands for a dot, as is meant in e.g.
    ^http://example.org/, although it matches any character.
    """
    items = list(items)
    fixed = [kind == sre_parse.LITERAL for kind, _ in items] + [False]
    for i, (kind, value) in enumerate(items):
        if kind == sre_parse.ANY and (fixed[i - 1] or fixed[i + 1]):
            items[i] = (sre_parse.LITERAL, ord("."))
        elif kind == sre_parse.SUBPATTERN:
            items[i] = (kind, (*value[:-1], _with_dots(value[-1])))
        elif kind == sre_parse.BRANCH:
            items[i] = (kind, (value[0], [_with_dots(branch) for branch in value[1]]))
    return items


def _end_of_pattern(items, anchors):
    """
    How a pattern ends, for its items from this end on: "closed" (with one of the anchors, e.g. $), "fixed" (with a
    fixed character, or it has no characters at all), "class" (with one character of a range, e.g. [A-Z]) or "other".
    """
    for kind, value in items:
        if kind == sre_parse.AT and value in anchors:
            return "closed"
        if kind == sre_parse.LITERAL:
            return "fixed"
        if kind == sre_parse.IN and any(part in (sre_parse.RANGE, sre_parse.CATEGORY) for part, _ in value):
            return "class"
        if kind == sre_parse.SUBPATTERN:
            step = 1 if sre_parse.AT_BEGINNING in anchors else -1
            return _end_of_pattern(list(value[-1])[::step], anchors)
        if kind not in (sre_parse.AT, sre_parse.ASSERT, sre_parse.ASSERT_NOT):
            return "other"
    return "fixed"


_Pattern = namedtuple("_Pattern", "items items_with_dots start end is_open")


@lru_cache(maxsize=1024)
def _parsed_pattern(pattern):
    """
    A pattern of sh:pattern: its parsed items, how it starts and ends (see _end_of_pattern), and whether it is open,
    i.e. whether other characters can come before or after the strings that it describes.
    """
    items = list(parse(pattern))
    start = _end_of_pattern(items, (sre_parse.AT_BEGINNING, sre_parse.AT_BEGINNING_STRING))
    end = _end_of_pattern(items[::-1], (sre_parse.AT_END, sre_parse.AT_END_STRING))
    return _Pattern(items, _with_dots(items), start, end, start != "closed" or end != "closed")


def _extended(text, pattern, before, after, min_length, max_length):
    """
    A text that matches a pattern, with random characters before or after it (as many as the lengths need and allow),
    or None if it does not match the pattern then (e.g. x followed by other characters does not match ^x$).
    """
    size = random.randint(3, 8)
    if min_length is not None:
        size = max(size, min_length - len(text))
    if max_length is not None:
        size = min(size, max_length - len(text))
    if size < 1:
        return None
    word = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(size))
    cut = 0 if not before else size if not after else random.randint(0, size)
    start, end = word[:cut], word[cut:]
    # a pattern can end at a word boundary (e.g. ^foo\b), so that no letter can follow
    for candidate in (start + text + end, (start and start[:-1] + "-") + text + (end and "-" + end[1:])):
        if re.search(pattern, candidate):
            return candidate
    return None


def _completed(text, usual, parsed):
    """
    A text generated from an open pattern, completed with (a part of) a usual value of the datatype where the pattern
    is open: e.g. 2021 and 1987-08-12 give 2021-08-12 for ^2021. The result can be an invalid value.
    """
    return random.choice(([text + usual, text + usual[len(text):]] if parsed.end != "closed" else [])
                         + ([usual + text, usual[:-len(text)] + text] if parsed.start != "closed" else []))


def _string_from_pattern(pattern, min_length=None, max_length=None, varied=False, before=True):
    """
    A random string that matches sh:pattern and has the required length, or None if none is found.
    sh:pattern has to match only a part of a value, so other characters can come before it, unless it begins with ^,
    and after it, unless it ends with $. A pattern with a fixed character at such an open end (e.g. ^x or
    ^https://example.org/) or with one character of a range (e.g. ^[A-Z]) describes how the values begin or end, so
    random characters are added there. Other patterns (e.g. [0-9]{4} or red|green) are extended only if the string is
    too short, or if `varied` is true: when the strings of the pattern itself are used up.
    before: whether characters can be added before the string (not for an IRI, see _iris_from_text).
    """
    parsed = _parsed_pattern(pattern)
    items = parsed.items if varied else parsed.items_with_dots
    start, end = parsed.start, parsed.end
    # with sh:minLength or sh:maxLength, the repetitions in the pattern are limited to the maximum length, and
    # strings of another length are discarded
    limit = 20 if min_length is None and max_length is None else (
        max_length + 1 if max_length is not None else max(20, min_length + 10))
    for _ in range(100):
        text = _randone(items, limit)
        short = min_length is not None and len(text) < min_length
        if parsed.is_open:
            ends = [(before and (start == "fixed" or (start == "class" and end == "closed")),
                     end == "fixed" or (end == "class" and start == "closed"))]
            if varied or short:
                ends += [(False, True), (before, False)]
            for add_before, add_after in ends:
                extended = (_extended(text, pattern, add_before, add_after, min_length, max_length)
                            if add_before or add_after else None)
                if extended is not None:
                    text = extended
                    break
        if _has_length(text, min_length, max_length):
            return text
    return None


def generate_string(existing_values, min_length, max_length, pattern, lower=None, upper=None, warn=True):
    """
    A random string that matches sh:pattern, or else of letters and digits, with a length and a place in the order of
    strings within the bounds (lower, upper: see _bounds), that is not one of existing_values. If none is found, the
    result is None, with a warning if `warn` is set.
    """
    min_length = None if min_length is None else int(min_length)
    max_length = None if max_length is None else int(max_length)

    # If pattern is present, generate a literal using it. Try to find a value that has not been generated yet.
    if pattern:
        repeated = 0
        for _ in range(100):
            text = _string_from_pattern(pattern, min_length, max_length, varied=repeated >= 10)
            if text is None:
                if warn:
                    warnings.warn(f"No value of the pattern {pattern} with a length "
                                  f"{_length_range(min_length, max_length)} was found, so no value is generated.",
                                  stacklevel=2)
                return None
            if text in existing_values:
                repeated += 1
            elif _within(text, lower, upper):
                return Literal(text)
        if warn and repeated < 100:
            _warn_of_no_string(lower, upper)
        return None
    required_length = min_length, max_length

    if min_length is not None:
        if max_length is not None:
            if min_length > max_length:
                max_length_replacement = min_length + 10
                warnings.warn(f"Invalid string length range: ({min_length}, {max_length}). The range will be changed to: ({min_length}, {max_length_replacement}).", stacklevel=2)
                max_length = max_length_replacement
        else:
            max_length = min_length + 10
    else:
        if max_length is not None:
            min_length = max_length - 5 if max_length > 5 else 0
        else:
            min_length, max_length = 8, 15

    # If a pattern is not present, use this one
    letters_and_digits = parse('^([a-zA-Z0-9])*')
    # Try to find a value that is not allready generated 10 times, if u cant, give up. With bounds, more often, also
    # with strings that start like one of the bounds (e.g. abc7 between abc and abd)
    limits = [bound[0] for bound in (lower, upper) if bound is not None]
    for i in range(200 if limits else 10):
        length = random.randint(min_length, max_length)
        strp = ''
        while len(strp) < length:
            strp = strp + _randone(letters_and_digits)
        if len(strp) > length:
            strp = strp[:length]
        if i % 2 and limits:
            limit = random.choice(limits)
            start = limit[:random.choice((len(limit), random.randint(0, len(limit))))]
            strp = (start + strp[:random.randint(0, length)])[:required_length[1]]
            if not _has_length(strp, *required_length):
                continue
        if strp not in existing_values and _within(strp, lower, upper):
            return Literal(strp)
    # There may be only a few such strings, e.g. only the bound itself, or only an empty string before 0
    for text in (limit[:end] for limit in limits for end in range(len(limit), -1, -1)):
        if text not in existing_values and _within(text, lower, upper) and _has_length(text, *required_length):
            return Literal(text)
    if warn and limits:
        _warn_of_no_string(lower, upper)
    return None


def _warn_of_no_string(lower, upper):
    limits = [f"{'after' if bound[1] else 'from'} {bound[0]!r}" for bound in (lower,) if bound is not None]
    limits += [f"{'before' if bound[1] else 'up to'} {bound[0]!r}" for bound in (upper,) if bound is not None]
    warnings.warn(f"No new string {' and '.join(limits)} (in the order of the characters) was found within the "
                  f"constraints of the property, so no value is generated.", stacklevel=3)


def _candidate_literal(text, datatype):
    """
    A literal with a generated lexical form that may not be valid for the datatype (such candidates are checked and
    discarded). rdflib logs an error with a traceback for each invalid one, so its logging is off while it is created.
    """
    logger = logging.getLogger("rdflib.term")
    disabled, logger.disabled = logger.disabled, True
    try:
        return Literal(text, datatype=datatype)
    finally:
        logger.disabled = disabled


def _within(number, lower, upper):
    """Whether a number (or a text) is within the bounds given by _bounds."""
    if lower is not None and (number < lower[0] or (lower[1] and number == lower[0])):
        return False
    return upper is None or not (number > upper[0] or (upper[1] and number == upper[0]))


def generate_with_pattern(existing_values, datatype, pattern, min_length, max_length, bounds, generate):
    """
    A value of a datatype other than strings (e.g. xsd:integer) whose lexical form matches sh:pattern and has the
    required length: a value generated as usual (with `generate`) that matches the pattern (e.g. for ^[0-9]+$), or
    else a value generated from the pattern that is a valid value of the datatype within the bounds of the property
    (e.g. 48213 for ^[0-9]{5}$), also with a part of a usual value before or after it if the pattern is open there
    (e.g. 2021-05-17 for ^2021). `bounds`: the value range constraints and the sh:lessThan(OrEquals) values.
    Only values in canonical form are used: rdflib normalizes lexical forms (e.g. 04821 to 4821, 1 to true), also
    when it reads the generated data, so other forms would no longer match the pattern.
    """
    if datatype in TEMPORAL_DATATYPES:
        bound_values = [bound for bound in bounds[:4] if bound is not None] + list(bounds[4] or []) + list(bounds[5] or [])
        to_number = _time_scale(datatype, bound_values).to_number
    else:
        to_number = _number
    lower, upper = _bounds(*bounds, convert=to_number)

    def acceptable(value):
        text = str(value)
        return (re.search(pattern, text) is not None and _has_length(text, min_length, max_length)
                and value.toPython() not in existing_values)

    usual = [""]
    for _ in range(20):
        value = generate()
        if value is not None and acceptable(value):
            return value
        if value is not None:
            usual.append(str(value))
    parsed = _parsed_pattern(pattern)
    for i in range(200):
        text = _randone(parsed.items_with_dots if i < 100 else parsed.items)
        if parsed.is_open and i % 2:
            text = _completed(text, random.choice(usual), parsed)
        value = _candidate_literal(text, datatype)
        number = None if value.ill_typed or str(value) != text else to_number(value)
        if number is not None and _within(number, lower, upper) and acceptable(value):
            return value
    warnings.warn(f"No {datatype} value that matches the pattern {pattern} was found within the constraints of the "
                  f"property, so no value is generated.", stacklevel=3)
    return None


def _name(word):
    """A name (e.g. an xsd:NCName): a word that starts with a letter."""
    return word if word[:1].isalpha() else random.choice(string.ascii_letters) + word[1:]


# Datatypes whose values are strings of a certain form, made from a random word of letters and digits
STRING_DATATYPES = {
    XSD.normalizedString: str, XSD.token: str, XSD.NMTOKEN: str, XSD.NMTOKENS: str,
    XSD.Name: _name, XSD.NCName: _name, XSD.ID: _name, XSD.IDREF: _name, XSD.IDREFS: _name,
    XSD.ENTITY: _name, XSD.ENTITIES: _name,
    XSD.anyURI: lambda word: f"http://example.org/{word}",
    RDF.XMLLiteral: str, RDF.HTML: str,
    URIRef(str(RDF) + "JSON"): json.dumps,  # a JSON string
}
LANGUAGE_TAGS = ["en", "de", "fr", "es", "it", "nl", "pt", "en-US", "en-GB", "de-AT", "pt-BR"]
def add_language_tag(value, used_languages, language_in=None, unique_lang=False):
    """
    The value (a string) as a language-tagged string (rdf:langString), with a tag from sh:languageIn, or else a common
    one. With sh:uniqueLang, the tag is one that the other values of the property (used_languages, in lower case) do
    not have yet; None if there is no such tag left.
    """
    tags = list(language_in) if language_in is not None else LANGUAGE_TAGS
    if unique_lang:
        tags = [tag for tag in tags if tag.lower() not in used_languages]
    if not tags:
        return None
    return Literal(str(value), lang=random.choice(tags))


BINARY_DATATYPES = {
    XSD.hexBinary: lambda data: data.hex().upper(),
    XSD.base64Binary: lambda data: base64.b64encode(data).decode("ascii"),
}


# The string-based datatypes whose values have a certain form, unlike e.g. xsd:token
DATATYPES_WITH_A_FORM = {XSD.anyURI, XSD.language, *BINARY_DATATYPES}


ABSOLUTE_IRI = r"[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"{}|\\^`]+"


def iri_has_form(iri, patterns, min_length, max_length):
    """Whether the text of an IRI matches sh:pattern (all of patterns) and has a length within the bounds."""
    return (_has_length(str(iri), min_length, max_length)
            and all(re.search(str(pattern), str(iri)) for pattern in patterns))


def _iris_from_text(text, base_iri):
    """
    The absolute IRIs that a string generated from a pattern can stand for: with the host of the base IRI if it has
    only a scheme and a word (e.g. https or https://abc), as it is, or relative to the base IRI (e.g. /id/7).
    """
    match = re.fullmatch(r"(https?)(?::/{0,2})?([^./:]*)", text)
    if match:
        yield f"{match[1]}://{urlsplit(base_iri).netloc or 'example.org'}/{match[2]}"
    yield text if re.fullmatch(ABSOLUTE_IRI, text) else urljoin(base_iri, text)


def generate_iri(patterns, min_length, max_length, base_iri, is_new):
    """
    An IRI for a node whose IRI must match sh:pattern (all of patterns) and have a length within the bounds (None:
    no bound), for which is_new is true (e.g. an IRI that the graph does not use yet), or None if none is found. With
    a pattern, the IRI is generated from it (see _iris_from_text); without one, it is base_iri followed by a random
    word of a length that fits the bounds.
    """
    min_length = None if min_length is None else int(min_length)
    max_length = None if max_length is None else int(max_length)
    for i in range(20):
        if patterns:
            text = _string_from_pattern(patterns[0], min_length, max_length, varied=i >= 10, before=False)
            texts = [] if text is None else _iris_from_text(text, base_iri)
        else:
            word_min = None if min_length is None else max(min_length - len(base_iri), 1)
            word_max = None if max_length is None else max_length - len(base_iri)
            if word_max is not None and word_max < 1:
                return None
            word = generate_string(set(), word_min, word_max, None)
            texts = [] if word is None else [base_iri + str(word)]
        for text in texts:
            if (re.fullmatch(ABSOLUTE_IRI, text) and iri_has_form(text, patterns, min_length, max_length)
                    and is_new(URIRef(text))):
                return URIRef(text)
    return None


def generate_typed_string(existing_values, datatype, min_length, max_length, pattern, lower=None, upper=None,
                          warn=True):
    """
    A value of a datatype whose values are written as strings (e.g. xsd:token, xsd:anyURI, xsd:hexBinary), typed
    with the datatype. With sh:pattern, the value is generated from the pattern; for datatypes whose values have a
    certain form (e.g. xsd:anyURI), a usual value that matches the pattern is preferred if the pattern is open (e.g.
    ^http). Values of other datatypes (e.g. custom datatypes) are random words, with a warning. sh:minLength and
    sh:maxLength apply to the whole lexical form (e.g. including the http://example.org/ of an xsd:anyURI value), and
    so do lower and upper (see generate_string, also for `warn`).
    """
    min_length = None if min_length is None else int(min_length)
    max_length = None if max_length is None else int(max_length)
    usual_form = pattern and datatype in DATATYPES_WITH_A_FORM and _parsed_pattern(pattern).is_open
    if pattern and not usual_form:
        def lexical_form():
            return _string_from_pattern(pattern, min_length, max_length, varied=repeated >= 5)
    elif datatype == XSD.language:
        tags = [tag for tag in LANGUAGE_TAGS if _has_length(tag, min_length, max_length)]

        def lexical_form():
            return random.choice(tags) if tags else None
    elif datatype in BINARY_DATATYPES:
        encode = BINARY_DATATYPES[datatype]
        # the numbers of bytes whose encoding has the required length (by default: 4 to 16 bytes)
        sizes = None if min_length is None and max_length is None else [
            size for size in range(1, 257) if _has_length(encode(bytes(size)), min_length, max_length)]

        def lexical_form():
            if sizes == []:
                return None
            size = random.randint(4, 16) if sizes is None else random.choice(sizes)
            return encode(bytes(random.getrandbits(8) for _ in range(size)))
    else:
        if datatype not in STRING_DATATYPES:
            warnings.warn(f"The datatype {datatype} is not supported yet: its values are generated as random words, "
                          f"which may not be valid values of the datatype.", stacklevel=3)
        make = STRING_DATATYPES.get(datatype, str)
        # the length of the word: the required length, without what is added to it (e.g. http://example.org/)
        added = len(make("a")) - 1
        word_min = None if min_length is None else max(min_length - added, 0)
        word_max = None if max_length is None else max_length - added

        def lexical_form():
            if word_max is not None and word_max < 0:
                return None
            word = generate_string(set(), word_min, word_max, None)
            return None if word is None else make(str(word))

    if usual_form:
        usual = lexical_form

        def lexical_form():
            candidates = [usual() for _ in range(50)]
            text = _string_from_pattern(pattern, min_length, max_length, varied=repeated >= 5)
            if datatype != XSD.anyURI:
                parsed = _parsed_pattern(pattern)
                candidates += [_completed(_randone(parsed.items_with_dots), value, parsed)
                               for value in candidates if value]
            elif text is not None:
                candidates += _iris_from_text(text, "http://example.org/")
            return next((value for value in candidates if value and re.search(pattern, value)
                         and _has_length(value, min_length, max_length)
                         and not _candidate_literal(value, datatype).ill_typed), text)

    # Try to find a value that has not been generated yet
    found_length, repeated = False, 0
    for _ in range(10 if lower is None and upper is None else 200):
        text = lexical_form()
        if text is not None and _has_length(text, min_length, max_length):
            found_length = True
            value = _candidate_literal(text, datatype)
            if value.toPython() in existing_values:
                repeated += 1
            elif _within(str(value), lower, upper):
                return value
    if not warn:
        return None
    if not found_length and (min_length is not None or max_length is not None):
        warnings.warn(f"No {datatype} value with a length {_length_range(min_length, max_length)} was found, so no "
                      f"value is generated.", stacklevel=3)
    elif lower is not None or upper is not None:
        _warn_of_no_string(lower, upper)
    return None


def datatype_of_bounds(bounds):
    """
    The datatype of the values that can be compared with all bounds (literals): the datatype of the bounds, or
    xsd:integer for all integer datatypes. For numbers of different datatypes, e.g. 1 and 5.5, it is the one that
    includes all of them. None if there are no bounds, or if no value can be compared with all of them.
    """
    datatypes = {XSD.integer if bound.datatype in INTEGER_DATATYPES else bound.datatype
                 for bound in bounds if isinstance(bound, Literal)}
    if len(datatypes) == 1:
        return datatypes.pop()
    if datatypes and datatypes <= {XSD.integer} | DECIMAL_DATATYPES:
        return XSD.decimal if datatypes == {XSD.integer, XSD.decimal} else XSD.double
    return None


def _datatype_in_range(existing_values, value_range, less_than, less_than_or_equals, compared_datatype):
    """
    The datatype of the values of a property without sh:datatype, or None if nothing determines it. A string can be
    compared neither with the bounds of a value range, nor with the numbers or dates of another property (sh:lessThan
    and sh:lessThanOrEquals: `less_than` and `less_than_or_equals` are the values of the property that must have the
    greater values, and `compared_datatype` is the datatype of the one that must have the lower values).
    """
    datatype = (compared_datatype or datatype_of_bounds(value_range)
                or datatype_of_bounds([*(less_than or []), *(less_than_or_equals or [])]))
    if datatype in INTEGER_DATATYPES:
        lowest, highest = _whole_number_bounds(*_bounds(*value_range, less_than, less_than_or_equals))
        if (lowest is not None and highest is not None
                and all(number in existing_values for number in range(lowest, highest + 1))):
            return XSD.decimal  # no (other) whole number is in the range, e.g. between 0 and 1
    return datatype


"""
    Generate a random value based on the specified constraints for a given SHACL property.

    Parameters:
    - datatype (URIRef): The datatype of the SHACL property.
    - min_exclusive, min_inclusive, max_exclusive, max_inclusive: Numeric constraints for the property.
    - min_length, max_length: String length constraints.
    - pattern (str): Regular expression pattern for string values.
    - equals, disjoint, less_than, less_than_or_equals, has_value: Specific constraints for certain values.
    - path (URIRef): SHACL path for the property.
    - sh_class (URIRef): SHACL class to which the property belongs.

    Returns:
    - Literal or None: The generated RDF literal value for the SHACL property, or None if it cannot be generated.

    Explanation:
    - The function starts by extracting the specific class (cl) and property path (path) from the given SHACL class.
    - It handles special cases and applies standard constraints based on the SHACL class and property path.
    - For specific properties like 'isbn', 'numberOfPages', 'abridged', 'bookEdition', 'date', 'number', 'email',
      and 'telephone', it sets standard data types and patterns if not explicitly specified.
    - If constraints like 'equals' are specified, the function returns the specified value.
    - For different data types (integer, decimal, boolean, date, string), it invokes specific helper functions
      to generate values based on constraints.
    - The function returns the generated value or None if a value cannot be generated based on constraints.
"""


def generate_default_value(existing_values, datatype, min_exclusive, min_inclusive, max_exclusive, max_inclusive, min_length, max_length,
                           pattern, equals, disjoint, less_than, less_than_or_equals, path, sh_class,
                           compared_datatype=None, has_lower_values=False):

    # Return specified value if 'equals' constraint is present
    if equals is not None:
        return equals

    # Extract the class and property path from URIs
    cl = str(sh_class).split('/')[-1]
    path = str(path).split('/')[-1]

    if not datatype:
        datatype = _datatype_in_range(existing_values, (min_exclusive, min_inclusive, max_exclusive, max_inclusive),
                                      less_than, less_than_or_equals, compared_datatype)

    # Apply default datatype and pattern for certain property paths. A datatype is guessed from the name of the
    # property only if the shape gives neither a datatype nor a pattern (a pattern describes the form of the values,
    # e.g. ^[0-9]{3}-[0-9]{4}$ for a phoneNumber, which is not an integer). The default patterns are for strings.
    guess_datatype = not datatype and not pattern
    guess_pattern = not pattern and datatype not in ORDERED_DATATYPES and datatype != XSD.boolean
    required_pattern = pattern
    if ('date' in path or 'Date' in path) and guess_datatype:
        datatype = XSD.date
    elif ('number' in path or 'Number' in path) and guess_datatype:
        datatype = XSD.integer

    # Apply default patterns for certain property paths
    elif 'email' in path and guess_pattern:
        # e.g. lena.ross42@example.com (a dot is written as [.], since . matches any character)
        pattern = '^[a-z]{3,10}([._][a-z]{3,10})?[0-9]{0,2}@' + EMAIL_DOMAIN.replace('.', '[.]') + '$'
    elif 'telephone' in path and guess_pattern:
        # e.g. (339) 217-3216 or 847-135-0049
        pattern = '^([(][0-9]{3}[)] |[0-9]{3}-)[0-9]{3}-[0-9]{4}$'

    # Special handling for certain properties and their constraints
    if cl == 'Person':
        if 'taxID' == path and guess_pattern:
            pattern = '[0-9]{9}'
    if cl == 'Book':
        if 'isbn' in path and guess_pattern:
            pattern = '[0-9]{3}-[0-9]-[0-9]{2}-[0-9]{6}-[0-9]'
        elif 'numberOfPages' in path and guess_datatype:
            datatype = XSD.integer
            if not min_inclusive:
                min_inclusive = 100
        elif 'abridged' in path and guess_datatype:
            datatype = XSD.boolean
        elif 'bookEdition' in path and guess_datatype:
            datatype = XSD.integer

    # Generate values based on datatype and constraints
    if datatype in ORDERED_DATATYPES or datatype == XSD.boolean:
        bounds = (min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than, less_than_or_equals)

        def generate():
            if datatype in INTEGER_DATATYPES:
                return generate_integer(existing_values, *bounds, datatype, min_length, max_length)
            if datatype in DECIMAL_DATATYPES:
                return generate_decimal(existing_values, *bounds, datatype)
            if datatype == XSD.boolean:
                return Literal(bool(random.getrandbits(1)))
            return generate_temporal(existing_values, datatype, *bounds)

        if pattern:
            return generate_with_pattern(existing_values, datatype, pattern, min_length, max_length, bounds, generate)
        if datatype in INTEGER_DATATYPES or (min_length is None and max_length is None):
            return generate()
        # sh:minLength and sh:maxLength apply to the lexical form of any value (e.g. "true" and "false" have
        # different lengths): values of another length are discarded
        for _ in range(100):
            value = generate()
            if value is None or _has_length(str(value), min_length, max_length):
                return value
        warnings.warn(f"No {datatype} value with a length {_length_range(min_length, max_length)} was found, so no "
                      f"value is generated.", stacklevel=2)
        return None

    # Default case: Generate a string value
    lower, upper = _bounds(min_exclusive, min_inclusive, max_exclusive, max_inclusive, less_than, less_than_or_equals,
                           convert=_text)

    def generate_text(form, warn=True):
        if datatype not in (None, XSD.string, RDF.langString):
            return generate_typed_string(existing_values, datatype, min_length, max_length, form, lower, upper, warn)
        return generate_string(existing_values, min_length, max_length, form, lower, upper, warn)

    # The default patterns are not constraints: without a value of this form, any other string is fine. If the values
    # of another property must come before this one (sh:lessThan), this value is the last one of several, as there are
    # no strings before e.g. an empty one, and only a few before 0.
    if has_lower_values or pattern != required_pattern:
        values = [generate_text(pattern, warn=False) for _ in range(16 if has_lower_values else 1)]
        values = [value for value in values if value is not None]
        if values:
            return max(values, key=str)
    return generate_text(required_pattern)


"""
    Function Explanation:
    ---------------------
    The 'get_predefined_value' function generates predefined values for specific SHACL properties based on the provided
    constraints. It handles different cases for SHACL classes such as 'Person', 'Book', 'Movie', and 'TVSeries' and
    generates values accordingly.

    Parameters:
    -----------
    sh_path (rdflib.term.Identifier): SHACL property for which to generate a predefined value.
    sh_class (rdflib.term.Identifier): SHACL class to which the property belongs.
    dependencies (dict): Dictionary containing required dependencies for generating predefined values.

    Returns:
    --------
    rdflib.term.Literal or None: The generated predefined value or None if a predefined value cannot be generated.

    Explanation:
    ------------
    - The function starts by extracting the specific property ('prop') and class ('cl') from the given SHACL path and class.
    - For each case (class-property combination), it generates a predefined value using the 'values_dict' dictionary.
    - The function supports various properties such as 'givenName', 'familyName', 'name', 'streetAddress', 'gender',
      'jobTitle', 'bookTitle', 'bookAward', 'bookGenre', 'movieTitle', 'movieAward', 'movieGenre', 'tvSeriesTitle', etc.
    - 'random.choice' is used to select values from predefined data, ensuring diversity in the generated values.
    - The function returns the generated predefined value or None if a predefined value cannot be generated for the given constraints.
"""


def _is_female(gender):
    return gender in ('female', 'f', 'fem') or schema_name(gender) == "Female"


def _is_male(gender):
    return gender in ('male', 'm') or schema_name(gender) == "Male"


def generate_intuitive_value(sh_path, sh_class, dependencies):
    # schema.org classes and properties, with http:// or https://; the properties that a value depends on are in the
    # namespace of the property
    cls, prop = schema_name(sh_class), schema_name(sh_path)
    sch = schema_namespace(sh_path) or SCH

    # Handle cases for Person class
    if cls == "Person":
        gender = URIRef(sch.gender)
        given_name = URIRef(sch.givenName)
        family_name = URIRef(sch.familyName)
        name = URIRef(sch.name)

        if prop in ("additionalName", "givenName"):
            # Generate predefined value based on gender dependency
            gender = str(dependencies.get(gender, ["none"])[0])
            if _is_female(gender):
                return Literal(random.choice(dataset_dictionary.get('givenNameFemale')))
            elif _is_male(gender):
                return Literal(random.choice(dataset_dictionary.get('givenNameMale')))
            else:
                return Literal(
                    random.choice(dataset_dictionary.get('givenNameMale') + dataset_dictionary.get('givenNameFemale')))

        if prop == "email":
            given_name = dependencies.get(given_name)
            family_name = dependencies.get(family_name)
            name = dependencies.get(name)

            # Generate email based on given_name, family_name, or name dependencies
            if given_name and family_name:
                return Literal(given_name[0].lower() + "_" + family_name[0].lower() + "@" + EMAIL_DOMAIN)
            elif name:
                email = ""
                for p in name[0].split(' '):
                    email = email + p.lower()
                return Literal(email + "@" + EMAIL_DOMAIN)
            elif given_name:
                return Literal(given_name[0].lower() + "_" + str(random.randrange(100, 1000)) + "@" + EMAIL_DOMAIN)

        # Handle other properties for Person class
        if prop == "familyName":
            return Literal(random.choice(dataset_dictionary.get('familyName')))
        if prop == "name":
            gender = str(dependencies.get(gender, ["none"])[0])
            if _is_female(gender):
                return Literal(random.choice(dataset_dictionary.get('givenNameFemale')) + " " + random.choice(
                    dataset_dictionary.get('familyName')))
            elif _is_male(gender):
                return Literal(random.choice(dataset_dictionary.get('givenNameMale')) + " " + random.choice(
                    dataset_dictionary.get('familyName')))
            else:
                return Literal(
                    random.choice(dataset_dictionary.get('givenNameMale') + dataset_dictionary.get('givenNameFemale')) +
                    " " + random.choice(dataset_dictionary.get('familyName')))
        if prop == "streetAddress":
            return Literal(
                "no. " + str(random.randint(1, 100)) + " " + random.choice(dataset_dictionary.get('streetAddress')))
        if prop == "gender":
            return Literal(random.choice(dataset_dictionary.get('gender')))
        if prop == "jobTitle":
            return Literal(random.choice(dataset_dictionary.get('jobTitle')))

    # Handle cases for Book class
    elif cls == "Book":
        # Handle properties for Book class
        if prop == "name":
            return Literal(random.choice(dataset_dictionary.get("bookTitle")))
        if prop == "award":
            return Literal(random.choice(dataset_dictionary.get('bookAward')))
        if prop == "genre":
            return Literal(random.choice(dataset_dictionary.get('bookGenre')))
        if prop == "bookEdition":
            return getBookFormat(sch)

    # Handle cases for Movie class
    elif cls == "Movie":
        # Handle properties for Movie class
        if prop == "name":
            return Literal(random.choice(dataset_dictionary.get("movieTitle")))
        if prop == "award":
            return Literal(random.choice(dataset_dictionary.get('movieAward')))
        if prop == "genre":
            return Literal(random.choice(dataset_dictionary.get('movieGenre')))

    # Handle cases for TVSeries class
    elif cls == "TVSeries":
        # Handle properties for TVSeries class
        if prop == "name":
            return Literal(random.choice(dataset_dictionary.get("tvSeriesTitle")))
        if prop == "genre":
            return Literal(random.choice(dataset_dictionary.get('movieGenre')))

    return None
