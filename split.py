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

Then each LAYER gets lists of its units for people and for search engines:
  README.md       all the units by name. GitHub cuts a README off at
                  500 KiB, so a layer of more than PAGED units has a page for
                  each initial letter instead (A.md, ..., 0-9.md), and its
                  README.md lists the pages
  OTHER/NAME.md   the units that refer by EID to one unit of another LAYER,
                  for every such LAYER: ULICE/OBCINE/kranj.md has the streets
                  of Kranj. If the units also refer to a LAYER that is itself
                  inside OTHER, as streets do to settlements, the page has a
                  section for each of its units
A list is a table with the name as a link to the unit's file, the unit's
code, the names of the units it refers to, and links to the lists of the
units that refer to it: a municipality's settlements, streets and so on.
Only the LAYERs of the same run are known, so name them all in one run. The
lists carry no date: they change when the units do.

A unit that is no longer in the layer loses its file: every *.geojson and
*.md below DATA_FOLDER/LAYER that this run did not write is removed, and so
is a folder left empty. Other files stay.

Nothing below DATA_FOLDER/LAYER is touched unless the whole layer is fit to
be written.
"""
import collections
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

# What one unit is, where its name does not say it
ONE = {
    "OBCINE": "občina / municipality",
    "UPRAVNE_ENOTE": "upravna enota / administrative unit",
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
    """What the lists of a layer's units are made of."""

    def __init__(self, name, title, units):
        self.name = name  # OBCINE
        self.title = title  # Občine: the description convert.sh gave it
        self.units = units  # the attributes of every unit by EID
        self.field = next(iter(next(iter(units.values()))))  # EID_OBCINA
        # what follows takes all the layers, see relate()
        self.refs = []  # the attributes that refer to units of other layers
        self.rank = {}  # the place of every unit in the order of the names
        self.divisions = []  # its units by those of the other layers
        self.lists = []  # the other way round: who refers to its units


class Division:
    """A layer's units by the units of another layer that they refer to."""

    def __init__(self, by, inner, pages):
        self.by = by  # the other layer: a page for each of its units
        self.inner = inner  # the layer of the sections on a page, or None
        self.pages = pages


class Page:
    """The units of a layer that refer to one unit of another layer."""

    def __init__(self, eid, path, sections):
        self.eid = eid  # of the other layer's unit
        self.path = path  # below the layer's folder: OBCINE/kranj.md
        self.sections = sections
        self.count = sum(len(section.units) for section in sections)


class Section:
    def __init__(self, eid, anchor, units):
        self.eid = eid  # of the unit that the section is for, or None
        self.anchor = anchor
        self.units = units  # EIDs in the order of the names


def clean(folder, suffix, written):
    """Removes the files that this run did not write and empty folders.

    Only files with the suffix count. Returns how many were removed.
    """
    removed = 0
    for parent, _, files in os.walk(folder, topdown=False):
        for name in files:
            path = os.path.join(parent, name)
            if not name.endswith(suffix):
                continue
            if os.path.relpath(path, folder) not in written:
                os.remove(path)
                removed += 1
        if parent != folder and not os.listdir(parent):
            os.rmdir(parent)
    return removed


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

    removed = clean(folder, ".geojson", written)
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


def relate(layers):
    """Finds out how the units of the layers refer to each other."""
    for layer in layers:
        layer.refs = references(layer, layers)
        order = sorted(layer.units, key=lambda eid: unit_key(layer, eid))
        layer.rank = {eid: n for n, eid in enumerate(order)}
    for layer in layers:
        known = set()
        for outer, inner in nested(layer.refs):
            division = divide(layer, outer, inner)
            layer.divisions.append(division)
            for other in (division.by, division.inner):
                if other is not None and other.name not in known:
                    known.add(other.name)
                    links = list_links(layer, division, other)
                    other.lists.append((layer, links))


def unit_key(layer, eid):
    """What the units are sorted by: the name, then whose they are."""
    unit = layer.units[eid]
    name = plain(unit.get(NAME)) or eid
    parents = (parent_name(unit, ref) for ref in layer.refs)
    return (
        name_key(name),
        tuple(name_key(parent) for parent in parents),
        name_key(plain(unit.get(CODE))),
        name,
        eid,
    )


def parent_name(unit, ref):
    field, other = ref
    return plain((referred(unit, field, other) or {}).get(NAME))


def nested(refs):
    """Pairs of references: one for the pages, one for the sections or None.

    A layer is inside another if its units have an attribute that refers to
    the other's. It then gives the sections on the other's pages.
    """
    def inside(inner, outer):
        units = inner[1].units.values()
        return inner is not outer and any(outer[0] in unit for unit in units)

    for outer in refs:
        if any(inside(outer, other) for other in refs):
            continue
        sections = (ref for ref in refs if inside(ref, outer))
        yield outer, next(sections, None)


def divide(layer, outer, inner):
    """The layer's Division by the units that the references lead to."""
    field, by = outer
    found = {}
    for eid in layer.rank:
        unit = layer.units[eid]
        if referred(unit, field, by) is None:
            continue
        section = None
        if inner and referred(unit, *inner) is not None:
            section = unit[inner[0]]
        sections = found.setdefault(unit[field], {})
        sections.setdefault(section, []).append(eid)

    names = file_names(by)
    pages = []
    for eid in sorted(found, key=by.rank.get):
        # the units without a section come first
        order = [None] if None in found[eid] else []
        if inner:
            named = (section for section in found[eid] if section is not None)
            order += sorted(named, key=inner[1].rank.get)
        used = collections.Counter([anchor(page_title(layer, by, eid))])
        sections = []
        for section in order:
            mark = None
            if section is not None:
                mark = text = anchor(label(inner[1], section))
                if used[text]:
                    mark = "%s-%d" % (text, used[text])
                used[text] += 1
            sections.append(Section(section, mark, found[eid][section]))
        path = "%s/%s.md" % (by.name, names[eid])
        pages.append(Page(eid, path, sections))
    return Division(by, inner[1] if inner else None, pages)


def list_links(layer, division, other):
    """Where the units that refer to a unit of the other layer are listed.

    For each EID of the other layer the lists' sizes and their paths below
    DATA_FOLDER: usually one, more if its units are on more pages.
    """
    links = {}
    for page in division.pages:
        path = "%s/%s" % (layer.name, page.path)
        if other is division.by:
            links[page.eid] = [(page.count, path)]
            continue
        for section in page.sections:
            if section.eid is not None:
                place = (len(section.units), path + "#" + section.anchor)
                links.setdefault(section.eid, []).append(place)
    return links


def file_names(layer):
    """The names of the units as file names: of a to z, 0 to 9 and "-".

    Units that would share a name have the code added, or else the EID.
    """
    names = {}
    for eid, unit in layer.units.items():
        name = unicodedata.normalize("NFC", plain(unit.get(NAME)))
        base = "".join(letter(char)[0] for char in name)
        names[eid] = re.sub(r"[^a-z0-9]+", "-", base).strip("-") or eid
    for field in (CODE, layer.field):
        count = collections.Counter(names.values())
        for eid, name in names.items():
            if count[name] > 1:
                more = plain(layer.units[eid].get(field))
                names[eid] = name + "-" + re.sub(r"[^A-Za-z0-9]+", "-", more)
    return names


def anchor(heading):
    """What GitHub calls a heading in links to it."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def title(layer):
    english = ENGLISH.get(layer.name)
    return layer.title + " / " + english if english else layer.title


def label(layer, eid):
    """The unit's name, or both if it has two; its EID if it has none."""
    unit = layer.units[eid]
    name = plain(unit.get(NAME)) or eid
    second = plain(unit.get(SECOND_NAME))
    return name + " / " + second if second and second != name else name


def page_title(layer, by, eid):
    kind = " (%s)" % ONE[by.name] if by.name in ONE else ""
    return "%s: %s%s" % (title(layer), label(by, eid), kind)


def link(shown, path):
    return "[%s](%s)" % (markdown(shown), path)


def counted(shown, path, count):
    return "%s (%d)" % (link(shown, path), count)


def row(cells):
    return "| " + " | ".join(cells) + " |\n"


def unit_path(eid):
    return "%s/%s.geojson" % (eid[-2:], eid)


def table(layer, eids, up="", told=()):
    """The table of the units.

    up leads from the page to the layer's folder. told are the layers that
    the page itself names the unit of, so they need no column.
    """
    data = up + "../"
    refs = [ref for ref in layer.refs if ref[1] not in told]
    below = [
        (other, links)
        for other, links in layer.lists
        if any(eid in links for eid in eids)
    ]
    head = ["Naziv / Name", "Šifra / Code"]
    for other in [ref[1] for ref in refs] + [other for other, _ in below]:
        head.append(link(title(other), data + other.name + "/README.md"))
    lines = [row(head), "|" + "---|" * len(head) + "\n"]
    for eid in eids:
        unit = layer.units[eid]
        cells = [link(label(layer, eid), up + unit_path(eid))]
        cells.append(markdown(plain(unit.get(CODE))))
        cells += [markdown(parent_name(unit, ref)) for ref in refs]
        for _, links in below:
            places = links.get(eid, ())
            cells.append(
                " · ".join(link(str(n), data + path) for n, path in places)
            )
        lines.append(row(cells))
    return "".join(lines)


def letter_pages(layer):
    """The pages by initial letter and the line that lists them."""
    letters = {}  # page: the initials on it and its units, both in order
    for eid in layer.rank:
        name = plain(layer.units[eid].get(NAME)) or eid
        page, shown = initial(name)
        initials, eids = letters.setdefault(page, ([], []))
        if shown not in initials:
            initials.append(shown)
        eids.append(eid)
    found = {}
    for page, (initials, eids) in letters.items():
        here = ", ".join(initials)
        others = " · ".join(
            "**%s**" % here
            if other == page
            else link(", ".join(shown), other + ".md")
            for other, (shown, _) in letters.items()
        )
        found[page + ".md"] = (
            "# %s: %s\n\n" % (markdown(title(layer)), here)
            + "%s: %s\n\n" % (link(title(layer), "README.md"), others)
            + table(layer, eids)
        )
    index = " · ".join(
        counted(", ".join(initials), page + ".md", len(eids))
        for page, (initials, eids) in letters.items()
    )
    return found, index + "\n"


def division_index(division):
    """The list of a division's pages, with the sections if it has them."""
    by, inner = division.by, division.inner
    pages = [
        counted(label(by, page.eid), page.path, page.count)
        for page in division.pages
    ]
    if inner is None:
        return " · ".join(pages) + "\n"
    lines = [row([markdown(title(by)), markdown(title(inner))]), "|---|---|\n"]
    for page, shown in zip(division.pages, pages):
        sections = " · ".join(
            counted(
                label(inner, section.eid),
                page.path + "#" + section.anchor,
                len(section.units),
            )
            for section in page.sections
            if section.eid is not None
        )
        lines.append(row([shown, sections]))
    return "".join(lines)


def division_page(layer, division, page):
    by, inner = division.by, division.inner
    top = " · ".join(
        (
            link(title(layer), "../README.md"),
            "%s: %s"
            % (
                link(title(by), "../../%s/README.md" % by.name),
                link(
                    label(by, page.eid),
                    "../../%s/%s" % (by.name, unit_path(page.eid)),
                ),
            ),
            "Število enot / Units: %d" % page.count,
        )
    )
    parts = ["# %s\n" % markdown(page_title(layer, by, page.eid)), top + "\n"]
    for section in page.sections:
        told = [by]
        if section.eid is not None:
            told.append(inner)
            parts.append("## %s\n" % markdown(label(inner, section.eid)))
        parts.append(table(layer, section.units, "../", told))
    return "\n".join(parts)


def lists(layer):
    """The files of the layer's lists: the text of each by its path."""
    found = {}
    parts = [
        INTRO
        % {
            "title": markdown(title(layer)),
            "slovenian": markdown(layer.title),
            "english": markdown(ENGLISH.get(layer.name, layer.title)),
            "units": len(layer.units),
            "layer": markdown(layer.name),
            "file": layer.name,
        }
    ]
    paged = len(layer.units) > PAGED
    if paged:
        found, index = letter_pages(layer)
        parts += ["## Po začetnici / By initial letter\n", index]
    for division in layer.divisions:
        parts.append("## %s\n" % markdown(title(division.by)))
        parts.append(division_index(division))
        for page in division.pages:
            found[page.path] = division_page(layer, division, page)
    if not paged:
        if layer.divisions:
            parts.append("## Po nazivu / By name\n")
        parts.append(table(layer, list(layer.rank)))
    found["README.md"] = "\n".join(parts)
    return found


def write_lists(folder, found):
    """Returns how many lists of an earlier run were removed."""
    for name, content in found.items():
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
    return clean(folder, ".md", {os.path.normpath(name) for name in found})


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

    # a layer's lists name the units of the other layers and link to theirs
    relate(layers)
    for layer in layers:
        found = lists(layer)
        try:
            removed = write_lists(os.path.join(data, layer.name), found)
        except OSError as e:
            print("%s: %s" % (layer.name, e), file=sys.stderr)
            return 1
        note = " and %d pages" % (len(found) - 1) if len(found) > 1 else ""
        note += ", %d removed" % removed if removed else ""
        target = os.path.join(data, layer.name, "README.md")
        print("%s: lists -> %s%s" % (layer.name, target, note))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
