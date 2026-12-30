#!/usr/bin/env python3
"""Arma la planilla de revisión post-subida (una hoja por sección) para subir a Google Sheets.

Uso:
    python3 generar_planilla.py manzanas_seccion1.csv [manzanas_seccion2.csv ...] SALIDA.xlsx

Cada CSV es la salida de consulta_manzanas.sql (con o sin la columna changeset completada) y
da una hoja "Sección N". Para sumar una sección, volvé a correrlo con todos los CSV
(python3 generar_planilla.py manzanas_seccion*.csv "Planilla revision edificios CABA.xlsx").
Hojas: Instrucciones, Resumen (fórmulas sobre las hojas de sección) y una por sección, con
links a iD y a JOSM (control remoto), Estado con lista desplegable y colores, y las columnas
técnicas del recuadro ocultas. Requiere openpyxl (pip install openpyxl).
La Fecha automática no viaja en el XLSX: es el Apps Script planilla_revision.gs, que se pega en
la planilla de Google Sheets una vez importada.

Los links llevan las coordenadas ya escritas con punto decimal: armarlos con una fórmula a
partir de las columnas ocultas dependería de la configuración regional de la planilla (con
es-AR, Sheets pasaría -58.37 a "-58,37" y el link quedaría roto).
"""

import csv
import math
import os
import re
import sys

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

WIKI = "https://wiki.openstreetmap.org/wiki/ES:Import/Catalogue/Argentina_CABA_Buildings_Import"
ESTADOS = ["Pendiente", "En revisión", "OK", "Desaprobado"]
COLORES = {"En revisión": "FFF2CC", "OK": "D9EAD3", "Desaprobado": "F4CCCC"}
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
LINK_FONT = Font(color="0563C1", underline="single")

# Columna, encabezado, ancho. C y D son los links; J a N, el recuadro y los ids (ocultas).
COLUMNAS = [
    ("A", "Manzana", 11), ("B", "Nuevo", 8), ("C", "iD", 13), ("D", "JOSM", 15),
    ("E", "Estado", 14), ("F", "Revisor/a", 18), ("G", "Fecha", 12), ("H", "Comentarios", 50),
    ("I", "Changeset", 22),
    ("J", "oeste", 13), ("K", "este", 13), ("L", "sur", 13), ("M", "norte", 13), ("N", "ids_osm", 30),
]
OCULTAS = "JKLMN"
# Margen alrededor del recuadro en JOSM (~15 m), para ver el entorno de una manzana de un solo edificio
MARGEN = 0.00015


def coord(x):
    return "%.7f" % x


def zoom(oeste, este, sur, norte):
    """Zoom de iD que muestra el recuadro entero en una pantalla de ~1200x700 px."""
    lat = math.radians((sur + norte) / 2)
    ancho = max(este - oeste, 1e-6)
    alto = max((norte - sur) / math.cos(lat), 1e-6)
    z = min(math.log2(1200 * 360 / (256 * ancho)), math.log2(700 * 360 / (256 * alto)))
    return max(15, min(19, int(z)))


def link_id(oeste, este, sur, norte, ids):
    """Con ids, abre iD en /id (no /edit, que no pasa una selección múltiple) con esos edificios
    seleccionados; el mapa queda centrado en el recuadro."""
    lat, lon = (sur + norte) / 2, (oeste + este) / 2
    mapa = "map=%d/%s/%s" % (zoom(oeste, este, sur, norte), coord(lat), coord(lon))
    if ids:
        return "https://www.openstreetmap.org/id#id=%s&%s" % (",".join(ids), mapa)
    return "https://www.openstreetmap.org/edit?editor=id#" + mapa


def link_josm(oeste, este, sur, norte, ids):
    url = "http://127.0.0.1:8111/load_and_zoom?left=%s&right=%s&top=%s&bottom=%s" % (
        coord(oeste - MARGEN), coord(este + MARGEN), coord(norte + MARGEN), coord(sur - MARGEN))
    if ids:
        tipos = {"n": "node", "w": "way", "r": "relation"}
        url += "&select=" + ",".join(tipos[i[0]] + i[1:] for i in ids)
    return url


def link(celda, url, texto):
    """Fórmula HYPERLINK, con la URL en tramos de hasta 250 caracteres unidos con & (un texto
    literal en una fórmula no puede pasar de 255, y la lista de ids lo pasa). No se usa el link
    de celda: LibreOffice le corta el #... a la URL de iD y la trunca a 255 caracteres."""
    tramos = "&".join('"%s"' % url[i:i + 250] for i in range(0, len(url), 250))
    celda.value, celda.font = '=HYPERLINK(%s,"%s")' % (tramos, texto), LINK_FONT


def leer(path):
    with open(path, newline="", encoding="utf-8") as f:
        filas = list(csv.DictReader(f))
    if not filas:
        sys.exit("%s no tiene filas" % path)
    secciones = {f["manzana"].split("-")[0] for f in filas}
    if len(secciones) != 1:
        sys.exit("%s mezcla secciones: %s" % (path, ", ".join(sorted(secciones))))
    manzanas = [f["manzana"] for f in filas]
    if len(set(manzanas)) != len(manzanas):
        sys.exit("%s tiene manzanas repetidas" % path)
    return secciones.pop(), filas


def encabezado(ws, fila, textos):
    for col, texto in enumerate(textos, 1):
        c = ws.cell(fila, col, texto)
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(vertical="center", wrap_text=True)


def hoja_seccion(wb, seccion, filas):
    ws = wb.create_sheet("Sección %s" % seccion)
    encabezado(ws, 1, [c[1] for c in COLUMNAS])
    for letra, _, ancho in COLUMNAS:
        ws.column_dimensions[letra].width = ancho
    for i, f in enumerate(filas, 2):
        o, e, s, n = (float(f[k]) for k in ("oeste", "este", "sur", "norte"))
        ws.cell(i, 1, f["manzana"])
        ws.cell(i, 2, int(f["nuevo"]))
        ids = [x for x in (f.get("ids_osm") or "").split(";") if re.fullmatch(r"[nwr]\d+", x)]
        link(ws.cell(i, 3), link_id(o, e, s, n, ids), "Abrir en iD")
        link(ws.cell(i, 4), link_josm(o, e, s, n, ids), "Abrir en JOSM")
        ws.cell(i, 14, ";".join(ids))
        ws.cell(i, 5, "Pendiente")
        cs = (f.get("changeset") or "").strip()
        if re.fullmatch(r"\d+", cs):
            link(ws.cell(i, 9), "https://www.openstreetmap.org/changeset/" + cs, cs)
        elif cs:
            ws.cell(i, 9, cs)
        for col, v in zip(range(10, 14), (o, e, s, n)):
            ws.cell(i, col, v).number_format = "0.0000000"
        ws.cell(i, 7).number_format = "yyyy-mm-dd"
    ultima = len(filas) + 1

    dv = DataValidation(type="list", formula1='"%s"' % ",".join(ESTADOS), allow_blank=False,
                        showErrorMessage=True, errorTitle="Estado",
                        error="Elegí un estado de la lista: " + ", ".join(ESTADOS))
    dv.add("E2:E%d" % ultima)
    ws.add_data_validation(dv)
    for estado, color in COLORES.items():
        ws.conditional_formatting.add(
            "A2:I%d" % ultima,
            FormulaRule(formula=['$E2="%s"' % estado], fill=PatternFill("solid", fgColor=color)))
    for letra in OCULTAS:
        ws.column_dimensions[letra].hidden = True
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = "A1:I%d" % ultima
    return ws.title, ultima


def hoja_resumen(wb, hojas):
    ws = wb.create_sheet("Resumen", 1)
    cols = ["Sección", "Manzanas", "Nuevo"] + ESTADOS + ["% terminado"]
    encabezado(ws, 1, cols)
    for i, ancho in enumerate([16, 11, 10, 11, 13, 9, 13, 13], 1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    for i, (titulo, ultima) in enumerate(hojas, 2):
        ref = "'%s'!" % titulo
        ws.cell(i, 1, titulo)
        ws.cell(i, 2, "=COUNTA(%sA2:A%d)" % (ref, ultima))
        ws.cell(i, 3, "=SUM(%sB2:B%d)" % (ref, ultima))
        for j, estado in enumerate(ESTADOS, 4):
            ws.cell(i, j, '=COUNTIF(%sE2:E%d,"%s")' % (ref, ultima, estado))
        ws.cell(i, 8, "=IF(B{0}=0,0,(F{0}+G{0})/B{0})".format(i)).number_format = "0%"
    total = len(hojas) + 2
    ws.cell(total, 1, "Total").font = Font(bold=True)
    for j in range(2, 8):
        letra = get_column_letter(j)
        c = ws.cell(total, j, "=SUM(%s2:%s%d)" % (letra, letra, total - 1))
        c.font = Font(bold=True)
    c = ws.cell(total, 8, "=IF(B{0}=0,0,(F{0}+G{0})/B{0})".format(total))
    c.number_format, c.font = "0%", Font(bold=True)
    ws.cell(total + 2, 1, "% terminado = (OK + Desaprobado) / Manzanas.").font = Font(italic=True)
    ws.freeze_panes = "A2"


INSTRUCCIONES = [
    ("Revisión de edificios importados (Tejido Urbano CABA)", "titulo"),
    ("Esta planilla es solo para los edificios nuevos que el import ya subió a OpenStreetMap. "
     "Reparte su revisión por manzana: una fila por manzana con edificios nuevos, una hoja por "
     "sección catastral.", None),
    ("Página del import: " + WIKI, None),
    ("", None),
    ("Cómo tomar una manzana", "sub"),
    ("1. Elegí una fila con Estado \"Pendiente\", poné tu nombre o usuario de OSM en Revisor/a "
     "y cambiá el Estado a \"En revisión\". No tomes filas que ya tienen otra persona.", None),
    ("2. Abrila con \"Abrir en iD\" (editor web, en el navegador; tenés que haber iniciado sesión "
     "en openstreetmap.org) o \"Abrir en JOSM\" (JOSM tiene que estar abierto con el control remoto "
     "activado: Preferencias > Control remoto). Los dos abren con los edificios nuevos de la manzana "
     "ya seleccionados (resaltados).", None),
    ("3. Revisá los edificios de la manzana (ver abajo).", None),
    ("4. Al terminar, cambiá el Estado a \"OK\" o \"Desaprobado\" (la Fecha se completa sola) y, "
     "si encontraste algo, describilo en Comentarios (qué edificio, ref:cadastre si lo tenés, y "
     "qué pasa).", None),
    ("", None),
    ("Qué mirar", "sub"),
    ("• Que las huellas coincidan con las imágenes (sin desplazamiento evidente).", None),
    ("• Que no se superpongan con edificios que ya estaban en OSM ni queden duplicados.", None),
    ("• Que no haya huellas donde ya no hay edificio, o formas claramente erróneas.", None),
    ("• Que building=yes lleve ref:cadastre y que las partes (building:part) tengan una altura (height) razonable.", None),
    ("", None),
    ("Columnas", "sub"),
    ("Manzana: sección-manzana del SMP (ej. 1-006A).", None),
    ("Nuevo: edificios subidos en esa manzana, los que hay que revisar. Los links abren el "
     "recuadro que los contiene; los demás edificios de la manzana no son parte de esta revisión.", None),
    ("Changeset: el changeset de OSM con el que se subió la manzana (si se conoce).", None),
    ("Estado: Pendiente / En revisión / OK / Desaprobado (elegilo de la lista desplegable).", None),
    ("Fecha: se completa sola cuando el Estado pasa a OK o Desaprobado, y se borra si vuelve a "
     "Pendiente o En revisión. No hace falta escribirla.", None),
    ("La hoja Resumen cuenta las manzanas por estado; se actualiza sola.", None),
]


def hoja_instrucciones(wb):
    ws = wb.active
    ws.title = "Instrucciones"
    ws.column_dimensions["A"].width = 110
    for i, (texto, estilo) in enumerate(INSTRUCCIONES, 1):
        c = ws.cell(i, 1, texto)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if estilo == "titulo":
            c.font = Font(bold=True, size=14, color="1F4E78")
        elif estilo == "sub":
            c.font = Font(bold=True, size=12, color="1F4E78")
        if texto.startswith("Página del import"):
            c.hyperlink, c.font = WIKI, LINK_FONT


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    entradas, salida = sys.argv[1:-1], sys.argv[-1]
    if not salida.lower().endswith(".xlsx"):
        sys.exit("El último argumento tiene que ser el .xlsx de salida")
    secciones = {}
    for path in entradas:
        seccion, filas = leer(path)
        if seccion in secciones:
            sys.exit("La sección %s aparece en más de un CSV" % seccion)
        secciones[seccion] = filas

    wb = Workbook()
    hoja_instrucciones(wb)
    hojas = [hoja_seccion(wb, s, secciones[s])
             for s in sorted(secciones, key=lambda s: (int(s) if s.isdigit() else math.inf, s))]
    hoja_resumen(wb, hojas)
    wb.save(salida)
    for (titulo, ultima) in hojas:
        print("%s: %d manzanas" % (titulo, ultima - 1))
    print("Escrito", os.path.abspath(salida))


if __name__ == "__main__":
    main()
