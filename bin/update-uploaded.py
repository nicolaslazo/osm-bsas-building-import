#!/usr/bin/env python3
"""Bring buildings the import account already uploaded up to date with a pipeline run (PLAN 6.10).

Usage:
    .venv/bin/python bin/update-uploaded.py SCHEMA --uploaded CHANGESET.osc --live LIVE.osm --out OUT.osc
                                            [--held move|delete] [--add-blocks BKEY,BKEY,...]

CHANGESET.osc is the upload's own osmChange (api/0.6/changeset/ID/download); it gives which objects
were uploaded. LIVE.osm is a fetch taken now (bin/fetch-live.sh with BBOX) that still holds them:
it gives their versions and whatever else uses their nodes. SCHEMA is a run whose Live had the
uploaded objects taken out, so its structures are what the pipeline would publish today.

Each uploaded building=yes way or relation is matched to the structure it overlaps best once
moved by that structure's block vector (087), and each of its parts to a part of that structure.
Matched objects keep their id and take the run's shape and tags; nodes keep their id where a node
of the run lies within 0.5 m of the moved old node, are created otherwise, and old nodes left
unused are deleted. Uploaded objects matched to nothing are deleted.

A matched structure the run classifies New is updated. One it classifies Conflicts or Reshape is
held: --held move updates it like a New one, --held delete deletes it (it then goes through the
Conflicts files like any other). --add-blocks also creates the run's New structures in those
blocks that match no uploaded building.

Objects another account edited since the upload are never changed: the script stops instead.
Writes OUT.osc for the import account (6.7) and prints what it does. Uploads nothing.
"""

import argparse
import importlib.util
import math
import os
import sys
from collections import defaultdict

import psycopg2
from lxml import etree
from ogr2osm.osm_geometries import OsmRelation, OsmWay
from osgeo import ogr

spec = importlib.util.spec_from_file_location(
    "changefiles", os.path.join(os.path.dirname(__file__), "..", "migrations", "500-create-changefiles.py"))
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)

NODE_TOLERANCE_M = 0.5
MIN_IOU = 0.5


class Translation(cf.BuildingTranslation):
    """Also records which structure and part each output object comes from."""

    def __init__(self):
        super().__init__()
        self.features = {}

    def process_feature_post(self, osmgeometry, ogrfeature, ogrgeometry):
        self.features[ogrfeature.GetField("_role")] = osmgeometry


def build(rows):
    translation = Translation()
    osmdata = cf.ogr2osm.OsmData(translation, rounding_digits=cf.DIGITS, significant_digits=cf.DIGITS)
    osmdata.process(cf.MemorySource(rows))
    osmdata.output(cf.ogr2osm.DataWriterBase())
    return translation


def read_osm(path):
    nodes, ways, rels = {}, {}, {}
    for _, el in etree.iterparse(path, events=("end",), tag=("node", "way", "relation")):
        oid = int(el.get("id"))
        meta = (el.get("version"), el.get("uid"))
        tags = {t.get("k"): t.get("v") for t in el.iterfind("tag")}
        if el.tag == "node":
            nodes[oid] = (meta, float(el.get("lat")), float(el.get("lon")), tags)
        elif el.tag == "way":
            ways[oid] = (meta, [int(n.get("ref")) for n in el.iterfind("nd")], tags)
        else:
            rels[oid] = (meta, [(m.get("type"), int(m.get("ref")), m.get("role"))
                                for m in el.iterfind("member")], tags)
        el.clear()
    return nodes, ways, rels


def read_uploaded(path):
    ids = {"node": set(), "way": set(), "relation": set()}
    uids = set()
    for _, el in etree.iterparse(path, events=("end",), tag=("node", "way", "relation")):
        ids[el.tag].add(int(el.get("id")))
        uids.add(el.get("uid"))
        el.clear()
    if len(uids) != 1:
        sys.exit("The upload holds objects of several accounts: %s" % uids)
    return ids, uids.pop()


def ring(coords):
    r = ogr.Geometry(ogr.wkbLinearRing)
    for lat, lon in coords:
        r.AddPoint_2D(lon, lat)
    return r


def polygon(rings):
    p = ogr.Geometry(ogr.wkbPolygon)
    for r in rings:
        p.AddGeometry(r)
    return p


def overlap(a, b):
    """Area of the intersection; a shared wall or corner counts zero."""
    g = a.Intersection(b)
    if ogr.GT_Flatten(g.GetGeometryType()) in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
        return g.GetArea()
    return sum(g.GetGeometryRef(i).GetArea() for i in range(g.GetGeometryCount())
               if ogr.GT_Flatten(g.GetGeometryRef(i).GetGeometryType()) == ogr.wkbPolygon)


def iou(a, b):
    inter = overlap(a, b)
    return inter / (a.GetArea() + b.GetArea() - inter) if inter else 0.0


def greedy(pairs):
    """Pairs (score, a, b), best first, each a and b used once."""
    used_a, used_b, out = set(), set(), {}
    for score, a, b in sorted(pairs, key=lambda p: -p[0]):
        if score >= MIN_IOU and a not in used_a and b not in used_b:
            used_a.add(a)
            used_b.add(b)
            out[a] = b
    return out


STRUCTURES_SQL = """
WITH m AS (
    SELECT ST_Distance(c::geography, ST_Translate(c, 0, 0.01)::geography) / 0.01 AS lat_m,
           ST_Distance(c::geography, ST_Translate(c, 0.01, 0)::geography) / 0.01 AS lon_m
    FROM (SELECT ST_SetSRID(ST_MakePoint(-58.44, -34.61), 4326) AS c) x
)
SELECT s.sid, s.bkey, k.result, k.reasons, s.ref_cadastre, s.height, s.asentamiento_informal,
       COALESCE(o.east, -0.41) / m.lon_m, COALESCE(o.north, 1.86) / m.lat_m, ST_AsBinary(s.geom)
FROM structures s JOIN classification k USING (sid) LEFT JOIN offset_blocks o ON o.block = s.bkey, m
WHERE s.geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("schema")
    parser.add_argument("--uploaded", required=True)
    parser.add_argument("--live", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--held", choices=("move", "delete"), default="move")
    parser.add_argument("--add-blocks", type=lambda s: s.split(","), default=[])
    args = parser.parse_args()

    ids, account = read_uploaded(args.uploaded)
    nodes, ways, rels = read_osm(args.live)
    missing = [(t, i) for t, s in ids.items() for i in s
               if i not in {"node": nodes, "way": ways, "relation": rels}[t]]
    if missing:
        sys.exit("%d uploaded objects are not in the Live fetch (deleted, or outside it): %s"
                 % (len(missing), missing[:10]))
    edited = [(t, i) for t, s in ids.items() for i in s
              if {"node": nodes, "way": ways, "relation": rels}[t][i][0][1] != account]
    if edited:
        sys.exit("%d uploaded objects were edited by another account since: %s" % (len(edited), edited[:10]))
    # Anything outside the upload that uses an uploaded node or way keeps it
    foreign_nodes = {n for w, (_, nds, _) in ways.items() if w not in ids["way"] for n in nds} & ids["node"]
    foreign_ways = {ref for r, (_, ms, _) in rels.items() if r not in ids["relation"]
                    for t, ref, _ in ms if t == "way"} & ids["way"]

    def coords(nds):
        return [(nodes[n][1], nodes[n][2]) for n in nds]

    # Uploaded features: building=yes outlines and building:part parts, as polygons
    up_geom, up_kind = {}, {}
    for t, store in (("way", ways), ("relation", rels)):
        for i in ids[t]:
            tags = store[i][2]
            kind = "outline" if "building" in tags else "part" if "building:part" in tags else None
            if kind is None:
                continue
            if t == "way":
                up_geom[("w", i)] = polygon([ring(coords(ways[i][1]))])
            else:
                members = store[i][1]
                rings = [ring(coords(ways[ref][1])) for role in ("outer", "inner")
                         for mt, ref, r in members if mt == "way" and r == role]
                up_geom[("r", i)] = polygon(rings)
            up_kind[("w" if t == "way" else "r", i)] = kind

    env = [float("inf"), float("inf"), float("-inf"), float("-inf")]
    for g in up_geom.values():
        minx, maxx, miny, maxy = g.GetEnvelope()
        env = [min(env[0], minx), min(env[1], miny), max(env[2], maxx), max(env[3], maxy)]
    pad = 0.003
    conn = psycopg2.connect(cf.DSN, options="-c search_path=%s,public" % args.schema)
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute(STRUCTURES_SQL, (env[0] - pad, env[1] - pad, env[2] + pad, env[3] + pad))
        st = {r[0]: r for r in cur}
        cur.execute("SELECT sid, ogr_fid, altura, ST_AsBinary(geom) FROM parts WHERE sid = ANY(%s)",
                    (list(st),))
        parts = defaultdict(list)
        for sid, fid, altura, wkb in cur:
            parts[sid].append((fid, altura, bytes(wkb)))
        cur.execute("SELECT tag FROM changeset_source")
        source_tag = cur.fetchone()[0]
    st_geom = {sid: ogr.CreateGeometryFromWkb(bytes(r[9])) for sid, r in st.items()}

    def moved(geom, sid):
        g = geom.Clone()
        dx, dy = st[sid][7], st[sid][8]
        for i in range(g.GetGeometryCount()):
            r = g.GetGeometryRef(i)
            for j in range(r.GetPointCount()):
                x, y = r.GetPoint_2D(j)
                r.SetPoint_2D(j, x + dx, y + dy)
        return g

    # Outlines: the structure each one overlaps best once moved by that structure's block vector
    pairs = []
    for key, g in up_geom.items():
        if up_kind[key] != "outline":
            continue
        for sid, sg in st_geom.items():
            if g.Intersects(sg) or moved(g, sid).Intersects(sg):
                pairs.append((iou(moved(g, sid), sg), key, sid))
    outline_of = greedy(pairs)
    unmatched_outlines = [k for k, v in up_kind.items() if v == "outline" and k not in outline_of]

    # Parts: each uploaded part belongs to the outline it overlaps most, and goes to a part of
    # that outline's structure
    part_parent = {}
    for key, g in up_geom.items():
        if up_kind[key] == "part":
            best = max(((overlap(g, up_geom[o]), o) for o in up_kind
                        if up_kind[o] == "outline" and g.Intersects(up_geom[o])), default=(0, None))
            part_parent[key] = best[1]
    part_of = {}
    for o, sid in outline_of.items():
        pairs = [(iou(moved(up_geom[p], sid), ogr.CreateGeometryFromWkb(wkb)), p, fid)
                 for p, parent in part_parent.items() if parent == o for fid, _, wkb in parts[sid]]
        part_of.update(greedy(pairs))

    # Which structures are written, and how
    action = {}
    for o, sid in outline_of.items():
        result = st[sid][2]
        action[sid] = "update" if result == "N" or args.held == "move" else "delete"
    added = [sid for sid, r in st.items() if r[2] == "N" and r[1] in args.add_blocks and sid not in action]
    for sid in added:
        action[sid] = "create"
    written = sorted(sid for sid, a in action.items() if a != "delete")

    rows = []
    for sid in written:
        _, _, _, _, ref, height, informal = st[sid][:7]
        tags = cf.outline_tags(sid, ref, height, informal)
        tags["_role"] = "o%d" % sid
        rows.append((tags, st[sid][9]))
        for fid, altura, wkb in parts[sid]:
            tags = cf.part_tags(sid, altura)
            tags["_role"] = "p%d" % fid
            rows.append((tags, wkb))
    translation = build(rows)
    osmnodes, osmways, osmrels = translation.output

    # Features of the run take the id of the uploaded feature matched to them
    target_of = {}
    for o, sid in outline_of.items():
        if action[sid] == "update":
            target_of[o] = translation.features["o%d" % sid]
    for p, fid in part_of.items():
        if action[outline_of[part_parent[p]]] == "update":
            target_of[p] = translation.features["p%d" % fid]
    for (t, i), obj in target_of.items():
        if (t == "w") != isinstance(obj, OsmWay):
            sys.exit("%s%d changes between a way and a relation; not handled" % (t, i))
        obj.id = i
    # Untagged member ways of a matched relation: the old member of the same role it overlaps best
    member_ways = {}
    for (t, i), obj in target_of.items():
        if t != "r":
            continue
        sid = outline_of.get((t, i)) or outline_of[part_parent[(t, i)]]
        old = [(ref, role) for mt, ref, role in rels[i][1] if mt == "way" and not ways[ref][2]]
        pairs = []
        for m, role in obj.members:
            if m.tags:
                continue
            mg = polygon([ring([(n.y, n.x) for n in m.nodes])])
            for ref, orole in old:
                if orole == role:
                    pairs.append((iou(moved(polygon([ring(coords(ways[ref][1]))]), sid), mg), ref, id(m)))
        for ref, mid in greedy(pairs).items():
            if ref not in member_ways.values():
                member_ways[mid] = ref
    for m in osmways:
        if id(m) in member_ways:
            m.id = member_ways[id(m)]

    # Nodes: a node of the run takes the id of the nearest moved old node within the tolerance
    lat_m, lon_m = 110950.0, 111320.0 * math.cos(math.radians(-34.6))
    old_vector = {}
    for (t, i), obj in target_of.items():
        sid = outline_of.get((t, i)) or outline_of[part_parent[(t, i)]]
        old_ways = [i] if t == "w" else [ref for mt, ref, _ in rels[i][1] if mt == "way"]
        for w in old_ways:
            for n in ways[w][1]:
                old_vector.setdefault(n, (st[sid][7], st[sid][8]))
    grid = defaultdict(list)
    cell = 1e-5
    for n, (dx, dy) in old_vector.items():
        x, y = nodes[n][2] + dx, nodes[n][1] + dy
        grid[(int(x // cell), int(y // cell))].append((n, x, y))
    pairs = []
    for k, node in enumerate(osmnodes):
        gx, gy = int(node.x // cell), int(node.y // cell)
        for ix in range(gx - 1, gx + 2):
            for iy in range(gy - 1, gy + 2):
                for n, x, y in grid[(ix, iy)]:
                    d = math.hypot((node.x - x) * lon_m, (node.y - y) * lat_m)
                    if d <= NODE_TOLERANCE_M:
                        pairs.append((-d, k, n))
    used = set()
    node_of = {}
    for d, k, n in sorted(pairs, key=lambda p: -p[0]):
        if k not in node_of and n not in used:
            node_of[k] = n
            used.add(n)
    for k, n in node_of.items():
        osmnodes[k].id = n

    # osmChange
    kept_ways = {w.id for w in osmways if w.id > 0}
    kept_rels = {r.id for r in osmrels if r.id > 0}
    kept_nodes = {n.id for n in osmnodes if n.id > 0}
    del_rels = sorted(ids["relation"] - kept_rels)
    del_ways = sorted(ids["way"] - kept_ways - foreign_ways)
    del_nodes = sorted(ids["node"] - kept_nodes - foreign_nodes)
    root = etree.Element("osmChange", version="0.6", generator="osm-bsas-building-import")
    create, modify, delete = (etree.SubElement(root, t) for t in ("create", "modify", "delete"))
    stats = defaultdict(int)
    for n in osmnodes:
        lat, lon = cf.coord(n.y), cf.coord(n.x)
        if n.id < 0:
            etree.SubElement(create, "node", id=str(n.id), lat=lat, lon=lon)
            stats["nodes created"] += 1
        elif (cf.coord(nodes[n.id][1]), cf.coord(nodes[n.id][2])) != (lat, lon):
            etree.SubElement(modify, "node", id=str(n.id), version=nodes[n.id][0][0], lat=lat, lon=lon)
            stats["nodes moved"] += 1
        else:
            stats["nodes unchanged"] += 1
    for w in osmways:
        tags = cf.flat(w.tags)
        if w.id < 0:
            cf.way_xml(create, w, None, tags)
            stats["ways created"] += 1
        elif ways[w.id][1] != [n.id for n in w.nodes] or ways[w.id][2] != tags:
            cf.way_xml(modify, w, ways[w.id][0][0], tags)
            stats["ways modified"] += 1
        else:
            stats["ways unchanged"] += 1
    for r in osmrels:
        tags = cf.flat(r.tags)
        if r.id < 0:
            cf.rel_xml(create, r, None, tags)
            stats["relations created"] += 1
        elif ([(ref, role) for _, ref, role in rels[r.id][1]] != [(m.id, role) for m, role in r.members]
              or rels[r.id][2] != tags):
            cf.rel_xml(modify, r, rels[r.id][0][0], tags)
            stats["relations modified"] += 1
        else:
            stats["relations unchanged"] += 1
    for r in del_rels:
        etree.SubElement(delete, "relation", id=str(r), version=rels[r][0][0])
    for w in del_ways:
        etree.SubElement(delete, "way", id=str(w), version=ways[w][0][0])
    for n in del_nodes:
        _, lat, lon, _ = nodes[n]
        etree.SubElement(delete, "node", id=str(n), version=nodes[n][0][0], lat=repr(lat), lon=repr(lon))
    stats["relations deleted"], stats["ways deleted"], stats["nodes deleted"] = map(len, (del_rels, del_ways, del_nodes))
    etree.ElementTree(root).write(args.out, encoding="UTF-8", xml_declaration=True, pretty_print=True)

    by_result = defaultdict(list)
    for o, sid in outline_of.items():
        by_result[(st[sid][2], tuple(st[sid][3] or ()), action[sid])].append("%s%d %s" % (o[0], o[1], st[sid][4] or "-"))
    print("Uploaded: %d outlines, %d parts; %d outlines matched, %d parts matched" % (
        sum(1 for v in up_kind.values() if v == "outline"), sum(1 for v in up_kind.values() if v == "part"),
        len(outline_of), len(part_of)))
    for (result, reasons, act), objs in sorted(by_result.items()):
        print("  %s %s -> %s: %d%s" % (result, "; ".join(reasons) or "", act, len(objs),
                                       "" if result == "N" else "  " + ", ".join(sorted(objs))))
    if unmatched_outlines:
        print("  matched to no structure, deleted: %s" % unmatched_outlines)
    unmatched_parts = [p for p in part_parent if p not in part_of]
    if unmatched_parts:
        print("  parts matched to no part: %d" % len(unmatched_parts))
    if added:
        print("  created, New in --add-blocks and not uploaded: %s" % ", ".join(
            "%d %s" % (sid, st[sid][4] or "-") for sid in added))
    if foreign_nodes or foreign_ways:
        print("  kept because something else uses them: %d nodes, %d ways" % (len(foreign_nodes), len(foreign_ways)))
    for k in sorted(stats):
        print("  %s: %d" % (k, stats[k]))
    print("Wrote %s; changeset tags: comment=#tejido-urbano-caba, source=%s" % (args.out, source_tag))


if __name__ == "__main__":
    main()
