#!/usr/bin/env python3
"""Completa la columna changeset de un CSV de consulta_manzanas.sql.

Uso:
    python3 completar_changesets.py manzanas_seccionN.csv SUBIDA.osm [SUBIDA2.osm ...]

SUBIDA.osm es cualquier archivo OSM u osmChange que traiga los edificios ya subidos con su
atributo changeset: la capa que JOSM guarda al cerrar la capa subida
(~/.local/share/JOSM/autosave/deleted_layers/<archivo>.osc_<fecha>.osm) o la descarga del
changeset (https://api.openstreetmap.org/api/0.6/changeset/ID/download).

Toma cada way o relation con building y ref:cadastre, y le asigna a su manzana el changeset
del objeto (si quedó en más de uno, separados por ';') y su id en la columna ids_osm
(w123;r456), que generar_planilla.py usa para dejar seleccionados esos edificios en iD y JOSM.
Avisa (y no completa) las manzanas cuya cantidad de edificios subidos no coincide con la
columna nuevo. Reescribe el CSV en el lugar.
"""

import csv
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict


def manzana(ref):
    parts = ref.split("-")
    return parts[0].lstrip("0") + "-" + parts[1]


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, uploads = sys.argv[1], sys.argv[2:]
    changesets, uploaded, ids = defaultdict(set), Counter(), defaultdict(list)
    for upload in uploads:
        for _, el in ET.iterparse(upload, events=("end",)):
            if el.tag in ("way", "relation"):
                tags = {t.get("k"): t.get("v") for t in el.iter("tag")}
                ref, cs = tags.get("ref:cadastre"), el.get("changeset")
                if "building" in tags and ref and cs and int(el.get("id")) > 0:
                    changesets[manzana(ref)].add(cs)
                    uploaded[manzana(ref)] += 1
                    ids[manzana(ref)].append(el.tag[0] + el.get("id"))
            if el.tag in ("node", "way", "relation"):
                el.clear()

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    if "ids_osm" not in fields:
        fields = fields + ["ids_osm"]
    filled, problems = 0, []
    for row in rows:
        m, nuevo = row["manzana"], int(row["nuevo"])
        if uploaded[m] != nuevo:
            problems.append("%s: nuevo %d, subidos %d" % (m, nuevo, uploaded[m]))
            continue
        if changesets[m]:
            row["changeset"] = ";".join(sorted(changesets[m], key=int))
            row["ids_osm"] = ";".join(sorted(ids[m], key=lambda i: (i[0], int(i[1:]))))
            filled += 1
    extra = sorted(set(uploaded) - {r["manzana"] for r in rows})
    if extra:
        problems.append("manzanas subidas que no están en el CSV: " + ", ".join(extra))
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("%d manzanas con changeset, %d edificios subidos, changesets: %s"
          % (filled, sum(uploaded.values()),
             ", ".join(sorted(set().union(*changesets.values()), key=int)) if changesets else "-"))
    for p in problems:
        print("AVISO:", p, file=sys.stderr)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
