#!/usr/bin/env python3
"""Writes every unit of a layer to a GeoJSON file of its own.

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

A unit that is no longer in the layer loses its file: every *.geojson below
DATA_FOLDER/LAYER that this run did not write is removed, and so is a folder
left empty. Other files stay.

Nothing below DATA_FOLDER/LAYER is touched unless the whole layer is fit to
be written.
"""
import json
import os
import re
import sys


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
    """The layer's features by EID, in the file's order.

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
    return units


def split(data, layer):
    """Returns how many files were written and how many removed."""
    units = read_units(os.path.join(data, layer + ".geojson"))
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
    return len(written), removed


def main(argv):
    if len(argv) < 3:
        print("Usage: %s DATA_FOLDER LAYER..." % argv[0], file=sys.stderr)
        return 1
    data = argv[1]
    for layer in argv[2:]:
        if not re.fullmatch(r"[A-Za-z0-9_]+", layer):
            print("%s: not the name of a layer" % layer, file=sys.stderr)
            return 1
        try:
            written, removed = split(data, layer)
        except (OSError, ValueError) as e:
            print("%s: %s" % (layer, e), file=sys.stderr)
            return 1
        note = ", %d removed" % removed if removed else ""
        target = os.path.join(data, layer, "")
        print("%s: %d units -> %s%s" % (layer, written, target, note))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
