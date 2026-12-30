"""Turn a JOSM .osm of new objects (negative ids, as 500 writes New and Conflicts) into an
osmChange that creates all of them. Usage: .venv/bin/python bin/osm2osc.py IN.osm [IN.osm ...] (writes IN.osc)."""
import sys
from lxml import etree

for path in sys.argv[1:]:
    src = etree.parse(path).getroot()
    root = etree.Element("osmChange", version="0.6", generator="osm-bsas-building-import")
    create = etree.SubElement(root, "create")
    for tag in ("node", "way", "relation"):
        for el in src.iterfind(tag):
            if int(el.get("id")) >= 0:
                sys.exit("%s: %s %s is not new" % (path, tag, el.get("id")))
            for attr in ("visible", "action"):
                el.attrib.pop(attr, None)
            create.append(el)
    out = path[:-4] + ".osc"
    etree.ElementTree(root).write(out, encoding="UTF-8", xml_declaration=True, pretty_print=True)
    print(out, len(create))
