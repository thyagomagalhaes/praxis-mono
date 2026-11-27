#!/usr/bin/env python3
"""
ETL de estados -> PostGIS (db_msfederacao.public.tb_estado), filhos de public.tb_pais.

Pré-requisito: tb_pais carregada (etl_paises.py all/load).
Fontes:
  CountryStateCity  lista de estados por país (+ detalhes com --csc-detalhes)
  Overpass (OSM)    relações com tag ISO3166-2: tags, centro e (via QGIS) geometria
  Wikidata          rótulo em PT quando o OSM não tem name:pt
Regra de linhas: se o país existe no CSC, as linhas vêm do CSC (enriquecidas pelo OSM
via código ISO 3166-2); sem CSC, usa-se o 1º nível ISO 3166-2 do OSM (menor admin_level).

Uso: etl_estados.py {init|load|geom|all} [--paises BR,AR] [--csc-detalhes] [--refresh]
"""
import argparse, csv, json, logging, os, re, subprocess, sys, time
from pathlib import Path

import psycopg

from etl_paises import (BASE, CACHE, CSC_URL, OVERPASS, CscCota, J, baixar_naturalearth, csc_get, gentilico_unico,
                        garantir_srid_4326, http, ogr_para_postgis, qid_de, wikidata_pt)

log = logging.getLogger("etl_estados")


# ----------------------------------------------------------------- extração
def paises_db(paises):
    with psycopg.connect() as conn:
        rows = conn.execute("SELECT cod_iso2, id FROM public.tb_pais").fetchall()
    d = {iso.strip(): pid for iso, pid in rows}
    return {k: v for k, v in sorted(d.items()) if not paises or k in paises}


def extract_csc_estados(iso2s, detalhes, refresh):
    key = os.getenv("CSC_API_KEY")
    if not key:
        log.warning("CSC_API_KEY ausente: usando apenas OSM")
        return {}
    h = {"X-CSCAPI-KEY": key}
    d = CACHE / "csc_estados"
    d.mkdir(exist_ok=True)
    out = {}
    for iso in iso2s:
        f = d / f"{iso}.json"
        if f.exists() and not refresh:
            out[iso] = json.loads(f.read_text())
            continue
        try:
            lst = csc_get(f"{CSC_URL}/countries/{iso}/states", h)
            if detalhes:
                for s in lst:
                    s.update(csc_get(f"{CSC_URL}/countries/{iso}/states/{s['iso2']}", h))
                    time.sleep(0.3)
            f.write_text(json.dumps(lst, ensure_ascii=False))
            out[iso] = lst
        except CscCota as e:
            log.error("CountryStateCity: %s -- etapa interrompida; o cache dos já obtidos foi preservado. Rode de novo mais tarde ou use --sem-csc.", e)
            break
        except RuntimeError as e:
            log.error("CSC %s: %s", iso, e)
        time.sleep(0.3)
    log.info("CSC: estados de %d países", len(out))
    return out


def overpass_post(q, timeout=400):
    for url in OVERPASS:
        try:
            return http("POST", url, data={"data": q}, retries=2, timeout=timeout).json()
        except RuntimeError:
            continue
    raise RuntimeError("Todos os endpoints Overpass falharam")


def extract_overpass_estados(iso2s, refresh=False, somente_cache=False):
    """Cache por país em cache/overpass_estados/<ISO2>.json -> {ISO3166-2: elemento}.
    Consulta por país (area), sem 'out center'. Falha de rede NÃO é gravada em cache (o país é refeito depois)."""
    d = CACHE / "overpass_estados"
    d.mkdir(exist_ok=True)
    falhas = []
    for iso in iso2s:
        f = d / f"{iso}.json"
        if (f.exists() and not refresh) or somente_cache or not re.fullmatch(r"[A-Z]{2}", iso or ""):
            continue
        q = (f'[out:json][timeout:180];area["ISO3166-1"="{iso}"]->.a;'
             'rel(area.a)["boundary"="administrative"]["ISO3166-2"];out tags;')
        try:
            els = overpass_post(q, timeout=240).get("elements", [])
        except RuntimeError:
            log.error("Overpass estados %s falhou (será refeito na próxima execução com --com-osm)", iso)
            falhas.append(iso)
            continue
        por = {}
        for el in els:
            t = el.get("tags", {})
            al = t.get("admin_level", "99")
            el["_lvl"] = int(al) if al.isdigit() else 99
            for code in (c.strip() for c in t.get("ISO3166-2", "").split(";")):
                if code[:2] != iso:
                    continue
                cur = por.get(code)
                if cur is None or (el["_lvl"], el["id"]) < (cur["_lvl"], cur["id"]):
                    por[code] = el                     # duplicidade: prefere menor admin_level
        f.write_text(json.dumps(por, ensure_ascii=False))
        log.info("Overpass estados %s: %d subdivisões", iso, len(por))
        time.sleep(3)
    if falhas:
        log.warning("Overpass: %d países sem consulta: %s", len(falhas), ",".join(falhas))
    return {c: e for iso in iso2s if (d / f"{iso}.json").exists()
            for c, e in json.loads((d / f"{iso}.json").read_text()).items()}


def ne_estados_atributos():
    """Natural Earth admin-1 (só atributos, via ogr2ogr -> CSV): {ISO3166-2: linha com chaves em minúsculas}.
    Traz código ISO 3166-2, nome, name_pt, wikidataid e coordenadas, sem depender de Overpass."""
    f = CACHE / "naturalearth" / "admin1_atributos.csv"
    try:
        if not f.exists():
            z = baixar_naturalearth("ne_10m_admin_1_states_provinces")
            subprocess.run(["ogr2ogr", "-f", "CSV", str(f), f"/vsizip/{z}/ne_10m_admin_1_states_provinces.shp"], check=True)
    except (RuntimeError, subprocess.CalledProcessError, OSError) as e:
        log.warning("Natural Earth admin-1 indisponível (%s): seguindo só com CSC/OSM", e)
        return {}
    out = {}
    with f.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            r = {(k or "").lower(): (v or "").strip() for k, v in r.items()}
            code = r.get("iso_3166_2", "").upper()
            if re.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,3}", code):
                out[code] = r
    log.info("Natural Earth admin-1: %d subdivisões com código ISO 3166-2", len(out))
    return out


# ----------------------------------------------------------------- transformação
def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def carregar_override_estados():
    f = BASE / "data" / "adjetivos_gentilicos_estados_pt_override.csv"
    out = {}
    if f.exists():
        with f.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                out[r["cod_iso3166_2"].upper()] = r["adjetivo_gentilico"]
    return out


def primeiro_nivel(por_codigo):
    minimo = {}
    for code, el in por_codigo.items():
        minimo[code[:2]] = min(minimo.get(code[:2], 99), el["_lvl"])
    return {c: e for c, e in por_codigo.items() if e["_lvl"] == minimo[c[:2]]}


def montar(id_pais, code, csc, el, ne, wd, nat_ov):
    """csc: item do CountryStateCity | el: relação OSM | ne: linha do Natural Earth admin-1 (qualquer um pode ser None)."""
    cod = code.split("-", 1)[1]
    t = (el or {}).get("tags") or {}
    c, n_ = csc or {}, ne or {}
    q = qid_de(t) or qid_de({"wikidata": n_.get("wikidataid", "")})
    w = wd.get(q) or {}
    g, fonte_g = nat_ov.get(code), "override"
    if not g and w.get("dem"):
        g, fonte_g = gentilico_unico(w["dem"]), "wikidata"
    if not g:
        g, fonte_g = None, "pendente"
    pop = t.get("population", "").replace(".", "").replace(",", "").strip()
    lvl = (el or {}).get("_lvl")
    return {
        "id_pais": id_pais, "cod_estado": cod, "cod_iso3166_2": code,
        "nome": c.get("name") or t.get("name:en") or n_.get("name") or t.get("name") or code,
        "nome_pt": t.get("name:pt") or n_.get("name_pt") or w.get("lab"),
        "nome_nativo": t.get("name") or n_.get("name_local") or None,
        "adjetivo_gentilico": g, "adjetivo_gentilico_fonte": fonte_g,
        "tipo": c.get("type") or n_.get("type_en") or n_.get("type") or None,
        "nivel_admin": lvl if lvl not in (None, 99) else None,
        "lat": num(c.get("latitude")) if c.get("latitude") else num(n_.get("latitude")),
        "lon": num(c.get("longitude")) if c.get("longitude") else num(n_.get("longitude")),
        "osm_lat": None, "osm_lon": None,
        "populacao": int(pop) if pop.isdigit() else None,
        "csc_id": c.get("id"), "csc_dados": J(c),
        "osm_relation_id": (el or {}).get("id"), "osm_wikidata": qid_de(t), "wikidata_qid": q, "osm_tags": J(t),
        "fonte_origem": "+".join(nm for nm, x in (("csc", csc), ("osm", el), ("naturalearth", ne)) if x),
    }


def linhas_estados(iso2s, mapa, csc, osm, ne, wd, nat_ov):
    """Por país: CSC (se houver) > Natural Earth admin-1 > 1º nível ISO 3166-2 do OSM. Os demais enriquecem."""
    osm1 = primeiro_nivel(osm)
    rows = []
    for iso in iso2s:
        if csc.get(iso):
            for s_ in csc[iso]:
                if not s_.get("iso2"):
                    log.warning("CSC %s: estado sem iso2 ignorado (%s)", iso, s_.get("name"))
                    continue
                code = f"{iso}-{s_['iso2']}"
                rows.append(montar(mapa[iso], code, s_, osm.get(code), ne.get(code), wd, nat_ov))
            continue
        codes_ne = sorted(c for c in ne if c.startswith(iso + "-"))
        if codes_ne:
            rows += [montar(mapa[iso], c, None, osm.get(c), ne[c], wd, nat_ov) for c in codes_ne]
        else:
            rows += [montar(mapa[iso], c, None, e, None, wd, nat_ov) for c, e in osm1.items() if c.startswith(iso + "-")]
    return rows


# ----------------------------------------------------------------- carga
def cmd_init(_):
    with psycopg.connect() as conn:
        for s in ("00_migracoes.sql", "01_schema.sql", "02_schema_estado.sql"):
            conn.execute((BASE / "sql" / s).read_text(encoding="utf-8"))
    log.info("Schemas tb_pais e tb_estado aplicados.")


def cmd_load(a):
    paises = set(a.paises.upper().split(",")) if a.paises else None
    mapa = paises_db(paises)
    if not mapa:
        sys.exit("tb_pais vazia (ou filtro sem correspondência): rode antes 'etl_paises.py all'.")
    iso2s = list(mapa)
    csc = {} if a.sem_csc else extract_csc_estados(iso2s, a.csc_detalhes, a.refresh)
    ne = {} if a.sem_ne else ne_estados_atributos()
    osm = {} if a.sem_osm else extract_overpass_estados(iso2s, a.refresh, somente_cache=not a.com_osm)
    qids = {qid_de(e.get("tags", {})) for e in osm.values()}
    qids |= {qid_de({"wikidata": r.get("wikidataid", "")}) for c, r in ne.items() if c[:2] in mapa}
    wd = wikidata_pt(qids, "wikidata_estados_pt.json")
    nat_ov = carregar_override_estados()
    rows = linhas_estados(iso2s, mapa, csc, osm, ne, wd, nat_ov)
    log.info("Estados a gravar: %d em %d países", len(rows), len({r["id_pais"] for r in rows}))

    with psycopg.connect() as conn, conn.cursor() as cur:
        for r in rows:
            cols = list(r)
            cur.execute(
                f"INSERT INTO public.tb_estado ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))}) "
                "ON CONFLICT (cod_iso3166_2) DO UPDATE SET "
                + ",".join(f"{c}=EXCLUDED.{c}" for c in cols if c != "cod_iso3166_2")
                + ", dt_atualizacao=now()", list(r.values()))
        cur.execute("""UPDATE public.tb_estado SET geom_centro =
                       ST_SetSRID(ST_MakePoint(COALESCE(osm_lon,lon), COALESCE(osm_lat,lat)),4326)
                       WHERE COALESCE(osm_lon,lon) IS NOT NULL""")
        cur.execute("""UPDATE public.tb_pais p SET qtd_estados = e.qtd
                         FROM (SELECT id_pais, count(*) qtd FROM public.tb_estado
                                WHERE fonte_origem <> 'sintetico' GROUP BY id_pais) e
                        WHERE e.id_pais = p.id""")
    pend = [r["cod_iso3166_2"] for r in rows if r["adjetivo_gentilico_fonte"] == "pendente"]
    (CACHE / "pendencias_adjetivo_gentilico_estados.csv").write_text("cod_iso3166_2\n" + "\n".join(pend))
    sem_pais = [i for i in iso2s if mapa[i] not in {r["id_pais"] for r in rows}]
    (CACHE / "paises_sem_estados.csv").write_text("iso2\n" + "\n".join(sem_pais))
    por = {}
    for r in rows:
        por[r["fonte_origem"]] = por.get(r["fonte_origem"], 0) + 1
    log.info("Carga: %d estados por fonte %s; %d países sem estados (cache/paises_sem_estados.csv); %d sem gentílico",
             len(rows), por, len(sem_pais), len(pend))


def _geom_osm(a):
    paises = sorted(set(a.paises.upper().split(","))) if a.paises else None
    with psycopg.connect() as conn:
        sql = "SELECT cod_iso3166_2, osm_relation_id FROM public.tb_estado WHERE osm_relation_id IS NOT NULL"
        rel = dict(conn.execute(sql + (" AND left(cod_iso3166_2,2) = ANY(%s)" if paises else ""),
                                (paises,) if paises else None).fetchall())
    (CACHE / "osm_relations_estados.json").write_text(json.dumps(rel))
    log.info("Baixando/processando %d geometrias (retomável: usa cache/osm_xml_estados)", len(rel))
    env = {**os.environ, "REL_FILE": "osm_relations_estados.json", "XML_DIR": "osm_xml_estados",
           "OUT_GPKG": "estados_osm.gpkg", "OUT_LAYER": "estados", "KEY_FIELD": "cod_iso3166_2",
           "SIMPLIFY_TOL": str(a.simplify) if a.simplify is not None else os.getenv("SIMPLIFY_TOL", "0.0005")}
    subprocess.run([sys.executable, str(BASE / "qgis" / "osm_geometrias.py")], check=True, env=env)

    pg = (f"PG:host={os.getenv('PGHOST','localhost')} port={os.getenv('PGPORT','5432')} "
          f"dbname={os.getenv('PGDATABASE','db_msfederacao')} user={os.getenv('PGUSER','postgres')}")
    subprocess.run(["ogr2ogr", "-f", "PostgreSQL", pg, str(CACHE / "estados_osm.gpkg"), "estados",
                    "-nln", "public.stg_estado_geom", "-overwrite", "-nlt", "MULTIPOLYGON",
                    "-lco", "GEOMETRY_NAME=geom", "-a_srs", "EPSG:4326"], check=True, env=os.environ)
    with psycopg.connect() as conn:
        conn.execute("""
            UPDATE public.tb_estado e
               SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(s.geom, 4326)), 3))::geometry(MultiPolygon,4326),
                   area_km2_calc = ST_Area(ST_SetSRID(s.geom, 4326)::geography) / 1e6,
                   dt_atualizacao = now()
              FROM public.stg_estado_geom s WHERE s.cod_iso3166_2 = e.cod_iso3166_2""")
        conn.execute("DROP TABLE IF EXISTS public.stg_estado_geom")
        conn.execute("ANALYZE public.tb_estado")
        n = conn.execute("""SELECT count(*) FROM public.tb_estado e JOIN public.tb_pais p ON p.id = e.id_pais
                             WHERE e.geom IS NOT NULL AND p.geom IS NOT NULL
                               AND NOT ST_Intersects(p.geom, ST_PointOnSurface(e.geom))""").fetchone()[0]
    log.info("Geometrias carregadas. Estados com ponto fora da geometria do país (revisar): %d", n)


def _geom_ne(a):
    """Geometria dos estados pelo Natural Earth 1:10m admin-1 (casa por iso_3166_2); sem Overpass."""
    z = baixar_naturalearth("ne_10m_admin_1_states_provinces")
    env = {**os.environ, "NE_ZIP": str(z), "NE_SHP": "ne_10m_admin_1_states_provinces.shp",
           "NE_CAMPOS": "iso_3166_2:cod_iso3166_2", "OUT_GPKG": "estados_ne.gpkg", "OUT_LAYER": "estados",
           "SIMPLIFY_TOL": str(a.simplify) if a.simplify is not None else os.getenv("SIMPLIFY_TOL", "0.0005")}
    subprocess.run([sys.executable, str(BASE / "qgis" / "naturalearth_geometrias.py")], check=True, env=env)
    ogr_para_postgis(CACHE / "estados_ne.gpkg", "estados", "public.stg_estado_geom")
    paises = sorted(set(a.paises.upper().split(","))) if a.paises else None
    filtro = " AND left(e.cod_iso3166_2,2) = ANY(%s)" if paises else ""
    with psycopg.connect() as conn:
        conn.execute("""
            UPDATE public.tb_estado e
               SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(s.geom, 4326)), 3))::geometry(MultiPolygon,4326),
                   area_km2_calc = ST_Area(ST_SetSRID(s.geom, 4326)::geography) / 1e6, dt_atualizacao = now()
              FROM public.stg_estado_geom s WHERE s.cod_iso3166_2 = e.cod_iso3166_2""" + filtro,
                     (paises,) if paises else None)
        conn.execute("DROP TABLE IF EXISTS public.stg_estado_geom")
        conn.execute("ANALYZE public.tb_estado")
        n, tot = conn.execute("SELECT count(geom), count(*) FROM public.tb_estado "
                              "WHERE fonte_origem <> 'sintetico'").fetchone()
    log.info("Geometrias (Natural Earth admin-1): %d/%d estados com geometria. Os demais ficam sem polígono "
             "(use --fonte-geom osm --paises XX para casos pontuais).", n, tot)


def cmd_geom(a):
    garantir_srid_4326()
    (_geom_osm if a.fonte_geom == "osm" else _geom_ne)(a)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("comando", choices=["init", "load", "geom", "all"])
    ap.add_argument("--paises", help="ISO2 separados por vírgula, ex.: BR,AR,PT")
    ap.add_argument("--csc-detalhes", action="store_true", help="1 chamada extra por estado (tipo, lat/lon)")
    ap.add_argument("--sem-csc", action="store_true", help="não consulta o CountryStateCity")
    ap.add_argument("--sem-ne", action="store_true", help="não usa o Natural Earth admin-1 como fonte de estados")
    ap.add_argument("--sem-osm", action="store_true", help="não usa o Overpass/OSM")
    ap.add_argument("--com-osm", action="store_true", help="consulta o Overpass no load (padrão: só o cache já existente)")
    ap.add_argument("--fonte-geom", choices=["naturalearth", "osm"], default="naturalearth",
                    help="origem das geometrias: naturalearth (padrão) ou osm (Overpass; milhares de downloads)")
    ap.add_argument("--refresh", action="store_true", help="ignora o cache local")
    ap.add_argument("--simplify", type=float, help="tolerância em graus (0 = sem simplificar)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.comando in ("init", "all"): cmd_init(a)
    if a.comando in ("load", "all"): cmd_load(a)
    if a.comando in ("geom", "all"): cmd_geom(a)


if __name__ == "__main__":
    main()
