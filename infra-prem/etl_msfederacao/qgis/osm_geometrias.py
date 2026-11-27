#!/usr/bin/env python3
"""
PyQGIS headless: baixa a relação OSM de cada país (Overpass, XML), monta o multipolígono
(driver GDAL/OSM), corrige geometria, dissolve, simplifica (opcional) e grava GeoPackage.
Entrada : $ETL_CACHE_DIR/$REL_FILE  {chave: relation_id}  (chave = ISO2 de país ou ISO 3166-2 de estado)
Saída   : $ETL_CACHE_DIR/$OUT_GPKG  (camada $OUT_LAYER: $KEY_FIELD, osm_relation_id)
Parametrizado por env; os padrões atendem à carga de países.
"""
import gc, json, os, sys, time
from pathlib import Path
import requests

from qgis.core import (QgsApplication, QgsCoordinateTransformContext, QgsFeature,
                       QgsVectorFileWriter, QgsVectorLayer)

CACHE = Path(os.getenv("ETL_CACHE_DIR", "/work/cache"))
TOL = float(os.getenv("SIMPLIFY_TOL", "0.0005"))
ENDPOINTS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
UA = {"User-Agent": "msfederacao-etl/1.0 (carga de paises)"}
REL_FILE = os.getenv("REL_FILE", "osm_relations.json")
XML_DIR = os.getenv("XML_DIR", "osm_xml")
OUT_GPKG = os.getenv("OUT_GPKG", "paises_osm.gpkg")
OUT_LAYER = os.getenv("OUT_LAYER", "paises")
KEY_FIELD = os.getenv("KEY_FIELD", "cod_iso2")
MAX_MB = float(os.getenv("OSM_MAX_MB", "150"))   # XML maior que isso é pulado (evita SIGKILL por falta de memória)

QgsApplication.setPrefixPath("/usr", True)
qgs = QgsApplication([], False)
qgs.initQgis()
sys.path.append("/usr/share/qgis/python/plugins")
import processing  # noqa: E402
from processing.core.Processing import Processing  # noqa: E402
Processing.initialize()


def baixar(iso, rel_id):
    f = CACHE / XML_DIR / f"{iso}.osm"
    if f.exists() and f.stat().st_size > 0:
        return f
    f.parent.mkdir(exist_ok=True)
    q = f"[out:xml][timeout:300];rel({rel_id});(._;>;);out;"
    for url in ENDPOINTS:
        try:
            r = requests.post(url, data={"data": q}, headers=UA, timeout=600)
            r.raise_for_status()
            f.write_bytes(r.content)
            time.sleep(3)  # cortesia com o Overpass
            return f
        except requests.RequestException as e:
            print(f"[{iso}] {url}: {e}", file=sys.stderr)
    return None


def main():
    rels = json.loads((CACHE / REL_FILE).read_text())
    out = QgsVectorLayer(f"MultiPolygon?crs=EPSG:4326&field={KEY_FIELD}:string(15)&field=osm_relation_id:long",
                         OUT_LAYER, "memory")
    prov = out.dataProvider()
    for iso, rel_id in sorted(rels.items()):
        try:
            osm = baixar(iso, rel_id)
            if not osm:
                print(f"[{iso}] download falhou"); continue
            if osm.stat().st_size > MAX_MB * 1_000_000:
                print(f"[{iso}] pulado: XML de {osm.stat().st_size / 1e6:.0f} MB > OSM_MAX_MB={MAX_MB:.0f} (use a fonte naturalearth)")
                continue
            src = QgsVectorLayer(f"{osm}|layername=multipolygons", iso, "ogr")
            if not src.isValid():
                print(f"[{iso}] camada inválida"); continue
            # mantém apenas o multipolígono da relação (descarta ways soltas)
            lyr = processing.run("native:extractbyexpression", {
                "INPUT": src, "EXPRESSION": f"\"osm_id\" = '{rel_id}'", "OUTPUT": "memory:"})["OUTPUT"]
            if lyr.featureCount() == 0:
                print(f"[{iso}] relação {rel_id} sem polígono"); continue
            lyr = processing.run("native:fixgeometries", {"INPUT": lyr, "METHOD": 1, "OUTPUT": "memory:"})["OUTPUT"]
            lyr = processing.run("native:dissolve", {"INPUT": lyr, "OUTPUT": "memory:"})["OUTPUT"]
            if TOL > 0:
                lyr = processing.run("native:simplifygeometries", {
                    "INPUT": lyr, "METHOD": 0, "TOLERANCE": TOL, "OUTPUT": "memory:"})["OUTPUT"]
            g = next(lyr.getFeatures()).geometry()
            g.convertToMultiType()
            ft = QgsFeature(out.fields())
            ft.setGeometry(g)
            ft.setAttributes([iso, int(rel_id)])
            prov.addFeature(ft)
            print(f"[{iso}] ok")
        except Exception as e:  # um país com problema não derruba o lote
            print(f"[{iso}] ERRO: {e}", file=sys.stderr)
        gc.collect()

    gpkg = CACHE / OUT_GPKG
    if gpkg.exists():
        gpkg.unlink()
    opt = QgsVectorFileWriter.SaveVectorOptions()
    opt.driverName, opt.layerName = "GPKG", OUT_LAYER
    res = QgsVectorFileWriter.writeAsVectorFormatV3(out, str(gpkg), QgsCoordinateTransformContext(), opt)
    if res[0] != QgsVectorFileWriter.NoError:
        sys.exit(f"Erro ao gravar GPKG: {res}")
    print(f"GPKG gerado com {out.featureCount()} países")
    qgs.exitQgis()


main()
