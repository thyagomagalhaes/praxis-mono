#!/usr/bin/env python3
"""
PyQGIS headless: geometrias a partir do Natural Earth (domínio público; um único ZIP de poucos MB).
Funde as feições pela 1ª chave, repara geometrias, simplifica (opcional) e grava um GeoPackage.

Env: NE_ZIP (caminho do .zip), NE_SHP (nome do .shp dentro do zip),
     NE_CAMPOS ("campo_ne:campo_saida,..." - o 1º é a chave de agrupamento; ex.: ISO_A3_EH:cod_iso3,ISO_A2_EH:cod_iso2),
     OUT_GPKG, OUT_LAYER, SIMPLIFY_TOL, ETL_CACHE_DIR
"""
import os, sys
from pathlib import Path

from qgis.core import (NULL, QgsApplication, QgsCoordinateTransformContext, QgsFeature,
                       QgsVectorFileWriter, QgsVectorLayer)

CACHE = Path(os.getenv("ETL_CACHE_DIR", "/work/cache"))
ZIP, SHP = os.environ["NE_ZIP"], os.environ["NE_SHP"]
CAMPOS = [tuple(x.split(":")) for x in os.environ["NE_CAMPOS"].split(",")]
OUT_GPKG, OUT_LAYER = os.environ["OUT_GPKG"], os.environ["OUT_LAYER"]
TOL = float(os.getenv("SIMPLIFY_TOL", "0.0005"))

QgsApplication.setPrefixPath("/usr", True)
qgs = QgsApplication([], False)
qgs.initQgis()
sys.path.append("/usr/share/qgis/python/plugins")
import processing  # noqa: E402
from processing.core.Processing import Processing  # noqa: E402
Processing.initialize()


def valor(v):
    return None if v is None or v == NULL or str(v) in ("", "-99") else str(v)


def main():
    src = QgsVectorLayer(f"/vsizip/{ZIP}/{SHP}", "ne", "ogr")
    if not src.isValid():
        sys.exit(f"Não foi possível abrir {SHP} dentro de {ZIP}")
    nomes = {f.name().lower(): f.name() for f in src.fields()}
    faltam = [c for c, _ in CAMPOS if c.lower() not in nomes]
    if faltam:
        sys.exit(f"Campos ausentes no shapefile: {faltam}. Disponíveis: {sorted(nomes)[:40]}")
    reais = [nomes[c.lower()] for c, _ in CAMPOS]
    chave = reais[0]
    lyr = processing.run("native:extractbyexpression", {
        "INPUT": src, "OUTPUT": "memory:",
        "EXPRESSION": f"\"{chave}\" IS NOT NULL AND \"{chave}\" NOT IN ('-99', '')"})["OUTPUT"]
    lyr = processing.run("native:fixgeometries", {"INPUT": lyr, "METHOD": 1, "OUTPUT": "memory:"})["OUTPUT"]
    lyr = processing.run("native:dissolve", {"INPUT": lyr, "FIELD": [chave], "OUTPUT": "memory:"})["OUTPUT"]
    if TOL > 0:
        lyr = processing.run("native:simplifygeometries", {
            "INPUT": lyr, "METHOD": 0, "TOLERANCE": TOL, "OUTPUT": "memory:"})["OUTPUT"]

    out = QgsVectorLayer("MultiPolygon?crs=EPSG:4326" + "".join(f"&field={o}:string(15)" for _, o in CAMPOS),
                         OUT_LAYER, "memory")
    prov = out.dataProvider()
    n = 0
    for ft in lyr.getFeatures():
        g = ft.geometry()
        if g.isNull() or g.isEmpty():
            continue
        g.convertToMultiType()
        nf = QgsFeature(out.fields())
        nf.setGeometry(g)
        nf.setAttributes([valor(ft[r]) for r in reais])
        prov.addFeature(nf)
        n += 1

    gpkg = CACHE / OUT_GPKG
    if gpkg.exists():
        gpkg.unlink()
    opt = QgsVectorFileWriter.SaveVectorOptions()
    opt.driverName, opt.layerName = "GPKG", OUT_LAYER
    res = QgsVectorFileWriter.writeAsVectorFormatV3(out, str(gpkg), QgsCoordinateTransformContext(), opt)
    if res[0] != QgsVectorFileWriter.NoError:
        sys.exit(f"Erro ao gravar GPKG: {res}")
    print(f"GPKG gerado com {n} feições ({gpkg})")
    qgs.exitQgis()


main()
