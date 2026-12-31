"""Deterministic, atomic CityJSON postprocessing."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path


def load(path, *, expected=None):
    with path.open(encoding="utf-8") as file:
        data = json.load(file)
    if (
        not isinstance(data, dict)
        or data.get("type") != "CityJSON"
        or not isinstance(data.get("CityObjects"), dict)
        or not data["CityObjects"]
    ):
        raise ValueError(f"Invalid or empty CityJSON in {path}")
    objects = data["CityObjects"]
    if any(not isinstance(obj, dict) or not obj.get("type") for obj in objects.values()):
        raise ValueError(f"Missing CityObject type in {path}")
    if expected is not None:
        count = sum(obj["type"] == "Building" for obj in objects.values())
        if count != expected:
            raise ValueError(f"Expected {expected} buildings, found {count} in {path}")
    for key, obj in objects.items():
        for field in ("parents", "children", "members"):
            refs = obj.get(field, [])
            if not isinstance(refs, list) or any(ref not in objects for ref in refs):
                raise ValueError(f"Broken {field} reference for {key} in {path}")
    return data


def postprocess(path: Path, tile_id: int, *, expected=None):
    data = load(path, expected=expected)
    prefix = f"T{tile_id}_"
    objects = data["CityObjects"]
    if all(key.startswith(prefix) for key in objects):
        return
    metadata = data.get("metadata", {})
    for field in ("identifier", "referenceDate"):
        if metadata.get(field) == "":
            del metadata[field]
    names = {key: prefix + key for key in objects}
    for obj in objects.values():
        for field in ("parents", "children", "members"):
            if field in obj:
                obj[field] = [names[key] for key in obj[field]]
    data["CityObjects"] = {names[key]: obj for key, obj in objects.items()}
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        tmp = Path(work) / path.name
        with tmp.open("w", encoding="utf-8") as file:
            json.dump(data, file, separators=(",", ":"), allow_nan=False)
        tmp.replace(path)
