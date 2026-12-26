#!/usr/bin/env python3
"""Convert the Natural Earth 110m TopoJSON into Meridian's tiny map dataset."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tools" / "world-atlas-countries-110m.json"
OUTPUT = ROOT / "static" / "world.json"


def decode_arcs(topology):
    scale = topology["transform"]["scale"]
    translate = topology["transform"]["translate"]
    arcs = []
    for arc in topology["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x += dx
            y += dy
            points.append([round(x * scale[0] + translate[0], 2), round(y * scale[1] + translate[1], 2)])
        arcs.append(points)
    return arcs


def join_arcs(indices, arcs):
    out = []
    for index in indices:
        segment = arcs[index] if index >= 0 else list(reversed(arcs[~index]))
        if out:
            out.extend(segment[1:])
        else:
            out.extend(segment)
    return out


def polygon_rings(indices, arcs):
    return [join_arcs(ring, arcs) for ring in indices]


def main():
    topology = json.loads(SOURCE.read_text(encoding="utf-8"))
    arcs = decode_arcs(topology)
    polygons = []
    for geometry in topology["objects"]["countries"]["geometries"]:
        name = (geometry.get("properties") or {}).get("name")
        if name == "Antarctica" or geometry.get("id") == "010":
            continue
        if geometry["type"] == "Polygon":
            polygons.append(polygon_rings(geometry["arcs"], arcs))
        elif geometry["type"] == "MultiPolygon":
            for polygon in geometry["arcs"]:
                polygons.append(polygon_rings(polygon, arcs))
    payload = {
        "projection": "equirectangular",
        "source": "Natural Earth 1:110m admin-0 countries via world-atlas@2 (public domain)",
        "source_url": "https://cdn.jsdelivr.net/npm/world-atlas@2/countries-110m.json",
        "polygons": polygons,
    }
    OUTPUT.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print("wrote", OUTPUT, OUTPUT.stat().st_size, "bytes;", len(polygons), "polygons")


if __name__ == "__main__":
    main()
