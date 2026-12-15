#!/usr/bin/env python3
"""Writes every unit of a layer to a GeoJSON file of its own, and lists
the units of the layer by name.

Usage: split.py DATA_FOLDER LAYER...

For each LAYER it reads DATA_FOLDER/LAYER.geojson, as convert.sh writes it,
and writes DATA_FOLDER/LAYER/NN/EID.geojson for every unit in it:
  EID  the unit's identifier, the first of its attributes (EID_...): digits
       only, unique in the layer, and what the other layers and
       NASLOVI_HS.csv refer to the unit by
  NN   the last two digits of EID. They are spread evenly, which keeps every
       folder far below the 1000 entries GitHub lists (the first digits are
       the kind of unit, then zeros)

A file is one GeoJSON Feature with what the unit has in the layer's file,
laid out for reading and for diffs: an attribute a line and a coordinate a
line. GDAL has no option for that, it writes a feature a line. Numbers are
copied as the text they are, never parsed.

Then each LAYER gets DATA_FOLDER/LAYER/README.md, a list of its units by
name for people and for search engines: a table with the name as a link to
the unit's file, the unit's code, and the names of the units of the other
LAYERs that it refers to by EID (the municipality and the settlement of a
street). Only the LAYERs of the same run are known, so name them all in one
run. GitHub cuts a README off at 500 KiB, so a layer of more than PAGED
units has a page for each initial letter instead (A.md, ..., 0-9.md), and
its README.md lists the pages. The lists carry no date: they change when
the units do.

A unit that is no longer in the layer loses its file: every *.geojson below
DATA_FOLDER/LAYER that this run did not write is removed, and so is a folder
left empty. The same goes for the *.md in DATA_FOLDER/LAYER itself. Other
files stay.

Nothing below DATA_FOLDER/LAYER is touched unless the whole layer is fit to
be written.
"""
import json
import os
import re
import sys
import unicodedata

NAME = "NAZIV"
SECOND_NAME = "NAZIV_DJ"  # the name in the area's second official language
CODE = "SIFRA"

PAGED = 2000  # a layer of more units is listed on a page a letter
OTHER = "0-9"  # the page of the names that start with no letter of a to z

# The layers in English, as in the table of the repository's README.md
ENGLISH = {
    "OBCINE": "Municipalities",
    "NASELJA": "Settlements",
    "UPRAVNE_ENOTE": "Administrative units",
    "STATISTICNE_REGIJE": "Statistical regions",
    "KOHEZIJSKE_REGIJE": "Cohesion regions",
    "CETRTNE_SKUPNOSTI": "District communities",
    "KRAJEVNE_SKUPNOSTI": "Local communities",
    "VASKE_SKUPNOSTI": "Village communities",
    "ULICE": "Streets",
    "POSTNI_OKOLISI": "Postal areas",
    "SOLSKI_OKOLISI": "School districts",
    "VOLILNE_ENOTE_DZ": "National Assembly voting units",
    "VOLILNI_OKRAJI": "National Assembly voting districts",
    "DZ_VOLISCA": "National Assembly polling stations",
    "LOKALNE_VOLILNE_ENOTE": "Voting units for local elections",
    "LOKALNA_VOLISCA": "Local elections polling stations",
}

# The top of a layer's README.md. The repository's README.md is expected one
# folder above DATA_FOLDER.
INTRO = """\
# %(title)s

Enote sloja **%(slovenian)s** iz Registra prostorskih enot (RPE) Geodetske
uprave Republike Slovenije, urejene po nazivu. Naziv je povezava na datoteko
GeoJSON enote.

The units of the layer **%(english)s** of the Register of Spatial Units (RPE)
of the Surveying and Mapping Authority of the Republic of Slovenia, ordered
by name. A name is a link to the GeoJSON file of the unit.

- Število enot / Units: %(units)d
- Cel sloj / The whole layer: [%(layer)s.geojson](../%(file)s.geojson),
  [%(layer)s.csv](../%(file)s.csv)
- Vsi sloji / All the layers: [README.md](../../README.md)
"""

TOKENS = re.compile(r"\d+|[^\W\d_]+")  # numbers and words, nothing else
SPECIAL = re.compile(r"([\\`*_\[\]<>|~&$])")  # what Markdown reads its way
CARON = "\u030c"


class Number(str):
    """A number of the source, kept as its text."""


def invalid(what):
    raise ValueError("%s is not valid in GeoJSON" % what)


def text(value):
    """A string, null, true or false as JSON; letters stay as they are."""
    return json.dumps(value, ensure_ascii=False)


def compact(value):
    """JSON on one line."""
    if isinstance(value, Number):
        return str(value)
    if isinstance(value, dict):
        pairs = (text(k) + ": " + compact(v) for k, v in value.items())
        return "{" + ", ".join(pairs) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(compact(v) for v in value) + "]"
    return text(value)


def coordinates(value, indent):
    """Nested arrays opened up until a position, which stays on one line."""
    nested = isinstance(value, list) and value and isinstance(value[0], list)
    if not nested:
        return compact(value)
    inner = indent + "  "
    lines = (inner + coordinates(v, inner) for v in value)
    return "[\n" + ",\n".join(lines) + "\n" + indent + "]"


def members(value, indent, layout):
    """An object with a member a line.

    layout(key, value, indent) gives the text of a member's value.
    """
    if not isinstance(value, dict) or not value:
        return compact(value)
    inner = indent + "  "
    lines = (
        inner + text(k) + ": " + layout(k, v, inner)
        for k, v in value.items()
    )
    return "{\n" + ",\n".join(lines) + "\n" + indent + "}"


def property_value(key, value, indent):
    return compact(value)


def geometry_member(key, value, indent):
    if key == "coordinates":
        return coordinates(value, indent)
    return compact(value)


def feature_member(key, value, indent):
    if key == "properties":
        return members(value, indent, property_value)
    if key == "geometry":
        return members(value, indent, geometry_member)
    return compact(value)


def feature_text(feature):
    return members(feature, "", feature_member) + "\n"


def read_units(path):
    """The layer's features by EID, in the file's order, and its description.

    Raises ValueError if the layer is not fit to be written.
    """
    with open(path, encoding="utf-8") as f:
        collection = json.load(
            f, parse_int=Number, parse_float=Number, parse_constant=invalid
        )
    if not isinstance(collection, dict):
        raise ValueError("not a GeoJSON FeatureCollection")
    if collection.get("type") != "FeatureCollection":
        raise ValueError("not a GeoJSON FeatureCollection")
    features = collection.get("features")
    if not isinstance(features, list) or not features:
        raise ValueError("no features")
    units = {}
    field = None
    for n, feature in enumerate(features, 1):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise ValueError("feature %d is not a GeoJSON Feature" % n)
        properties = feature.get("properties")
        if not isinstance(properties, dict) or not properties:
            raise ValueError("feature %d has no attributes" % n)
        first = next(iter(properties))
        if field is None:
            field = first
            if not field.startswith("EID_"):
                raise ValueError(
                    "the first attribute is %s, not an EID_..." % field
                )
        elif first != field:
            raise ValueError(
                "feature %d starts with %s, not %s" % (n, first, field)
            )
        eid = properties[field]
        if not isinstance(eid, str) or not re.fullmatch(r"[0-9]{2,}", eid):
            raise ValueError(
                "feature %d: %s is %r, not digits" % (n, field, eid)
            )
        eid = str(eid)
        if eid in units:
            raise ValueError("%s %s is there twice" % (field, eid))
        units[eid] = feature
    return units, collection.get("description")


class Layer:
    """What the list of a layer's units is made of."""

    def __init__(self, name, title, units):
        self.name = name  # OBCINE
        self.title = title  # Občine: the description convert.sh gave it
        self.units = units  # the attributes of every unit by EID
        self.field = next(iter(next(iter(units.values()))))  # EID_OBCINA


def split(data, layer):
    """Writes the units' files.

    Returns the Layer and how many files were removed.
    """
    units, title = read_units(os.path.join(data, layer + ".geojson"))
    folder = os.path.join(data, layer)
    written = set()  # paths below the layer's folder
    for eid, feature in units.items():
        name = os.path.join(eid[-2:], eid + ".geojson")
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(feature_text(feature))
        written.add(name)

    removed = 0
    for parent, _, files in os.walk(folder, topdown=False):
        for name in files:
            path = os.path.join(parent, name)
            if not name.endswith(".geojson"):
                continue
            if os.path.relpath(path, folder) not in written:
                os.remove(path)
                removed += 1
        if parent != folder and not os.listdir(parent):
            os.rmdir(parent)
    attributes = {eid: unit["properties"] for eid, unit in units.items()}
    return Layer(layer, plain(title) or layer, attributes), removed


def plain(value):
    """A value as text on one line, "" if it is not text."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def markdown(value):
    """Text with nothing in it that Markdown would read its way."""
    return SPECIAL.sub(r"\\\1", value)


def letter(char):
    """A letter's place in the Slovenian alphabet, as text that sorts there.

    č, š and ž are letters of their own, after c, s and z. Case does not
    count, nor does any other mark: ć is filed as c, ö as o.
    """
    char = char.lower()
    if char == "đ":
        return "d"
    parts = unicodedata.normalize("NFD", char)
    if parts[1:] == CARON and parts[0] in "csz":
        return parts
    return parts[0]


def name_key(name):
    """What names are sorted by: words by the alphabet, numbers by value."""
    key = []
    for token in TOKENS.findall(unicodedata.normalize("NFC", name)):
        if token[0].isdecimal():
            key.append((0, int(token), ()))
        else:
            key.append((1, 0, tuple(letter(char) for char in token)))
    return tuple(key)


def initial(name):
    """The page a name is listed on and the initial that stands for it."""
    key = name_key(name)
    first = key[0][2][0] if key and key[0][0] else ""
    if not "a" <= first[:1] <= "z":
        return OTHER, "0–9"
    return first[0].upper(), unicodedata.normalize("NFC", first.upper())


def referred(unit, field, other):
    """The attributes of the other layer's unit that the unit refers to."""
    eid = unit.get(field)
    return other.units.get(eid) if isinstance(eid, str) else None


def references(layer, layers):
    """The attributes that refer to units of other layers, in their order.

    Each comes with the layer it refers to. An attribute that leads to no
    unit at all is left out.
    """
    others = {other.field: other for other in layers if other is not layer}
    units = layer.units.values()
    found = []
    for field in dict.fromkeys(field for unit in units for field in unit):
        other = others.get(field)
        if other is None or field == layer.field:
            continue
        if any(referred(unit, field, other) for unit in units):
            found.append((field, other))
    return found


def title(layer):
    english = ENGLISH.get(layer.name)
    return layer.title + " / " + english if english else layer.title


def row(cells):
    return "| " + " | ".join(cells) + " |\n"


def table(layer, layers):
    """The head of the layer's table and its rows in the order of the names.

    A row comes with the page and the initial of its name.
    """
    refs = references(layer, layers)
    head = ["Naziv / Name", "Šifra / Code"]
    for _, other in refs:
        text = markdown(title(other))
        head.append("[%s](../%s/README.md)" % (text, other.name))
    rows = []
    for eid, unit in layer.units.items():
        name = plain(unit.get(NAME)) or eid
        second = plain(unit.get(SECOND_NAME))
        shown = markdown(name)
        if second and second != name:
            shown += " / " + markdown(second)
        code = plain(unit.get(CODE))
        parents = [
            plain((referred(unit, field, other) or {}).get(NAME))
            for field, other in refs
        ]
        cells = ["[%s](%s/%s.geojson)" % (shown, eid[-2:], eid)]
        cells += [markdown(cell) for cell in [code] + parents]
        key = (
            name_key(name),
            tuple(name_key(parent) for parent in parents),
            name_key(code),
            name,
            eid,
        )
        rows.append((key, initial(name), row(cells)))
    rows.sort()
    head = row(head) + "|" + "---|" * len(head) + "\n"
    return head, [(where, line) for _, where, line in rows]


def pages(layer, layers):
    """The files of the layer's list: the text of each by its name."""
    head, rows = table(layer, layers)
    intro = INTRO % {
        "title": markdown(title(layer)),
        "slovenian": markdown(layer.title),
        "english": markdown(ENGLISH.get(layer.name, layer.title)),
        "units": len(rows),
        "layer": markdown(layer.name),
        "file": layer.name,
    }
    if len(rows) <= PAGED:
        lines = "".join(line for _, line in rows)
        return {"README.md": intro + "\n" + head + lines}

    letters = {}  # page: the initials on it and its rows, both in order
    for (page, shown), line in rows:
        initials, lines = letters.setdefault(page, ([], []))
        if shown not in initials:
            initials.append(shown)
        lines.append(line)
    links = {
        page: "[%s](%s.md)" % (", ".join(initials), page)
        for page, (initials, _) in letters.items()
    }
    counted = (
        "%s (%d)" % (links[page], len(lines))
        for page, (_, lines) in letters.items()
    )
    found = {
        "README.md": intro
        + "\nPo začetnici / By initial letter: "
        + " · ".join(counted)
        + "\n"
    }
    for page, (initials, lines) in letters.items():
        here = ", ".join(initials)
        others = " · ".join(
            "**%s**" % here if other == page else link
            for other, link in links.items()
        )
        found[page + ".md"] = (
            "# %s: %s\n\n" % (markdown(title(layer)), here)
            + "[%s](README.md): %s\n\n" % (markdown(title(layer)), others)
            + head
            + "".join(lines)
        )
    return found


def write_pages(folder, found):
    """Returns how many pages of an earlier run were removed."""
    removed = 0
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        old = name.endswith(".md") and name not in found
        if old and os.path.isfile(path):
            os.remove(path)
            removed += 1
    for name, content in found.items():
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
    return removed


def main(argv):
    if len(argv) < 3:
        print("Usage: %s DATA_FOLDER LAYER..." % argv[0], file=sys.stderr)
        return 1
    data = argv[1]
    layers = []
    for name in dict.fromkeys(argv[2:]):
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            print("%s: not the name of a layer" % name, file=sys.stderr)
            return 1
        try:
            layer, removed = split(data, name)
        except (OSError, ValueError) as e:
            print("%s: %s" % (name, e), file=sys.stderr)
            return 1
        note = ", %d removed" % removed if removed else ""
        target = os.path.join(data, name, "")
        print("%s: %d units -> %s%s" % (name, len(layer.units), target, note))
        layers.append(layer)

    # the lists need the names of the units of the other layers
    for layer in layers:
        found = pages(layer, layers)
        try:
            removed = write_pages(os.path.join(data, layer.name), found)
        except OSError as e:
            print("%s: %s" % (layer.name, e), file=sys.stderr)
            return 1
        note = " and %d pages" % (len(found) - 1) if len(found) > 1 else ""
        note += ", %d removed" % removed if removed else ""
        target = os.path.join(data, layer.name, "README.md")
        print("%s: units by name -> %s%s" % (layer.name, target, note))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
