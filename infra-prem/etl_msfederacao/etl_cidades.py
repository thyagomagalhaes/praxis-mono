#!/usr/bin/env python3
"""
ETL de cidades -> PostGIS (db_msfederacao.public.tb_cidade), filhas de public.tb_estado.

Pré-requisito: tb_pais carregada; tb_estado carregada (etl_estados.py). Países sem nenhum estado
real em tb_estado recebem um estado sintético "<ISO2>-00" para que a hierarquia seja mantida.

Fontes (combináveis; cada cidade guarda os IDs de todas as fontes em que foi encontrada):
  GeoNames          cobertura GLOBAL de cidades (dump cities500 por padrão; allCountries opcional)
  CountryStateCity  cidades por estado (1 chamada/estado; --sem-csc para pular)
  Overpass (OSM)    nós/vias place=city|town (|village): nome, população, wikidata (--sem-osm para pular)
  Wikidata          adjetivo pátrio PT (P1549) e rótulo PT, por QID do OSM ou por GeoNames ID (P1566)
  data/naturalidades_pt_override.csv   correções manuais (prevalecem sobre tudo)

Vínculo cidade -> estado (hierarquia, FK id_estado NOT NULL):
  CSC            hierarquia nativa (estado consultado)
  GeoNames       1) nome do admin1 (admin1CodesASCII) x nome do estado; 2) ponto em tb_estado.geom (0,25°);
                 3) estado mais próximo (até 3°); 4) centróide mais próximo; país sem estados -> sintético
  OSM            ponto em tb_estado.geom (0,25°)
  O método usado fica em tb_cidade.metodo_vinculo_estado. Fontes são casadas por nome normalizado
  dentro do mesmo estado.

Uso: etl_cidades.py {init|load|geom|all} [--paises BR] [--geonames cities500|...|allCountries|nenhum]
     A carga é feita por lotes de países (1 por vez no allCountries), com progresso em cache/progresso_cidades.json:
     se for interrompida, basta rodar de novo (--recomecar para refazer tudo).
     'all' = init + load. 'geom' (limites poligonais via QGIS) é opcional e exige --paises.
GeoNames: https://www.geonames.org (CC BY 4.0) - atribuição obrigatória (ver FONTES_E_LICENCAS.md).
"""
import argparse, csv, hashlib, json, logging, os, re, subprocess, sys, time, unicodedata, zipfile
from collections import defaultdict

import psycopg
import requests

from etl_paises import (BASE, CACHE, CSC_URL, UA, WIKIDATA, CscCota, J, QID, baixar, csc_get, garantir_srid_4326,
                        gentilico_unico, http, qid_de, wikidata_pt)
from etl_estados import num, overpass_post, paises_db

log = logging.getLogger("etl_cidades")
PLACES_OK = {"city", "town", "village", "municipality"}
GN_URL = "https://download.geonames.org/export/dump/"
GN_ARQUIVOS = ["cities500", "cities1000", "cities5000", "cities15000", "allCountries"]
GN_CODIGOS = "PPL,PPLA,PPLA2,PPLA3,PPLA4,PPLA5,PPLC,PPLG,PPLL,PPLS"   # exclui PPLX (bairros), PPLQ/PPLW/PPLH (extintas/históricas)
STOP_ESTADO = {"estado", "state", "provincia", "province", "departamento", "department",
               "region", "regiao", "de", "do", "da", "del", "of", "the"}


# ----------------------------------------------------------------- utilidades
def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def norm_estado(s):
    t = [w for w in norm(s).split() if w not in STOP_ESTADO]
    return " ".join(t) or norm(s)


def pop(tags):
    p = re.sub(r"[^0-9]", "", (tags.get("population") or "").split(";")[0])
    return int(p) if p else None


# ----------------------------------------------------------------- extração
def preparar_geonames(arquivo, codigos):
    """Uma única passada em streaming (memória constante): divide o dump em
    cache/geonames/<arquivo>_<hash>/<ISO2>.jsonl, já filtrado (feature class P + códigos). Retorna o diretório."""
    sig = hashlib.md5(",".join(sorted(codigos)).encode()).hexdigest()[:8]
    d = CACHE / "geonames" / f"{arquivo}_{sig}"
    if (d / ".pronto").exists():
        return d
    z = baixar(f"{GN_URL}{arquivo}.zip", CACHE / "geonames" / f"{arquivo}.zip")
    d.mkdir(parents=True, exist_ok=True)
    for velho in d.glob("*.jsonl"):
        velho.unlink()
    handles, n = {}, 0
    try:
        with zipfile.ZipFile(z) as zf, zf.open(f"{arquivo}.txt") as fh:
            for linha in fh:
                c = linha.decode("utf-8").rstrip("\n").split("\t")
                if len(c) < 19 or c[6] != "P" or c[7] not in codigos or len(c[8]) != 2 or not c[8].isalpha():
                    continue
                out = handles.get(c[8]) or handles.setdefault(c[8], (d / f"{c[8]}.jsonl").open("w", encoding="utf-8"))
                out.write(json.dumps({"id": int(c[0]), "nome": c[1], "ascii": c[2], "lat": float(c[4]), "lon": float(c[5]),
                                      "fcode": c[7], "iso": c[8], "admin1": c[10], "pop": int(c[14] or 0), "tz": c[17]},
                                     ensure_ascii=False) + "\n")
                n += 1
    finally:
        for h in handles.values():
            h.close()
    (d / ".pronto").write_text(str(n))
    log.info("GeoNames %s: %d localidades em %d países (divididas em %s)", arquivo, n, len(handles), d)
    return d


def ler_geonames(d, isos):
    """{ISO2: [registro]} só dos países pedidos (lê apenas os arquivos necessários)."""
    out = {}
    for iso in isos:
        f = d / f"{iso}.jsonl"
        if f.exists():
            with f.open(encoding="utf-8") as fh:
                out[iso] = [json.loads(linha) for linha in fh]
    return out


def carregar_admin1():
    """{'BR.30': {nomes}} a partir de admin1CodesASCII.txt (code, name, asciiname, geonameid)."""
    p = baixar(GN_URL + "admin1CodesASCII.txt", CACHE / "geonames" / "admin1CodesASCII.txt")
    out = {}
    for linha in p.read_text(encoding="utf-8").splitlines():
        c = linha.split("\t")
        if len(c) >= 3:
            out[c[0]] = {c[1], c[2]}
    return out


def extract_csc_cidades(codes, refresh):
    key = os.getenv("CSC_API_KEY")
    if not key:
        log.warning("CSC_API_KEY ausente: CountryStateCity será ignorado")
        return {}
    h = {"X-CSCAPI-KEY": key}
    d = CACHE / "csc_cidades"
    d.mkdir(exist_ok=True)
    out = {}
    for n, code in enumerate(codes, 1):
        f = d / f"{code}.json"
        if f.exists() and not refresh:
            out[code] = json.loads(f.read_text())
            continue
        iso, st = code.split("-", 1)
        try:
            out[code] = csc_get(f"{CSC_URL}/countries/{iso}/states/{st}/cities", h)
            f.write_text(json.dumps(out[code], ensure_ascii=False))
        except CscCota as e:
            log.error("CountryStateCity: %s -- etapa interrompida; o cache dos já obtidos foi preservado. Rode de novo mais tarde ou use --sem-csc.", e)
            break
        except RuntimeError as e:
            log.error("CSC %s: %s", code, e)
        if n % 100 == 0:
            log.info("CSC: %d/%d estados", n, len(codes))
        time.sleep(0.3)
    return out


def extract_places(iso2s, places, refresh):
    """Cache por país/tipos em cache/overpass_cidades/<ISO2>.<tipos>.json."""
    d = CACHE / "overpass_cidades"
    d.mkdir(exist_ok=True)
    pat = "|".join(sorted(places))
    out = {}
    for iso in iso2s:
        f = d / f"{iso}.{'-'.join(sorted(places))}.json"
        if not f.exists() or refresh:
            q = (f'[out:json][timeout:600][maxsize:1073741824];area["ISO3166-1"="{iso}"]->.a;'
                 f'nwr["place"~"^({pat})$"]["name"](area.a);out tags center;')
            try:
                els = overpass_post(q, timeout=700).get("elements", [])
            except RuntimeError:
                log.error("Overpass falhou para %s", iso)
                continue
            lista = []
            for e in els:
                c = e if e["type"] == "node" else e.get("center") or {}
                if c.get("lat") is None:
                    continue
                lista.append({"tipo": e["type"][0], "id": e["id"], "lat": c["lat"], "lon": c["lon"],
                              "tags": e.get("tags", {})})
            f.write_text(json.dumps(lista, ensure_ascii=False))
            log.info("Overpass %s: %d lugares", iso, len(lista))
            time.sleep(5)
        out[iso] = json.loads(f.read_text())
    return out


def wikidata_geonames(gn_ids, cache_name="wikidata_geonames_pt.json"):
    """{geonameid(str): {"qid", "dem": [pt], "lab": rótulo pt}} via P1566 - cache incremental e retomável."""
    f = CACHE / cache_name
    cache = json.loads(f.read_text()) if f.exists() else {}
    faltam = sorted({str(i) for i in gn_ids if str(i).isdigit() and str(i) not in cache}, key=int)
    for i in range(0, len(faltam), 300):
        lote = faltam[i:i + 300]
        vals = " ".join(f'"{g}"' for g in lote)           # ids validados (apenas dígitos)
        q = ("SELECT ?gn ?q ?dem ?lab WHERE { VALUES ?gn { " + vals + " } ?q wdt:P1566 ?gn . "
             'OPTIONAL { ?q wdt:P1549 ?dem . FILTER(LANGMATCHES(LANG(?dem),"pt")) } '
             'OPTIONAL { ?q rdfs:label ?lab . FILTER(LANG(?lab)="pt") } }')
        r = http("POST", WIKIDATA, data={"query": q, "format": "json"}).json()
        tmp = {g: {"qid": None, "dem": [], "lab": None} for g in lote}
        for b in r["results"]["bindings"]:
            g = b["gn"]["value"]
            if g not in tmp:
                continue
            qid = b["q"]["value"].rsplit("/", 1)[-1]
            if tmp[g]["qid"] is None:
                tmp[g]["qid"] = qid
            if qid != tmp[g]["qid"]:
                continue
            if "dem" in b and b["dem"]["value"] not in tmp[g]["dem"]:
                tmp[g]["dem"].append(b["dem"]["value"])
            if "lab" in b:
                tmp[g]["lab"] = b["lab"]["value"]
        cache.update(tmp)
        f.write_text(json.dumps(cache, ensure_ascii=False))
        log.info("Wikidata/GeoNames: %d/%d ids", min(i + 300, len(faltam)), len(faltam))
        time.sleep(2)
    return cache


def carregar_override():
    f = BASE / "data" / "naturalidades_pt_override.csv"
    out = {}
    if f.exists():
        with f.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                out[(r["cod_iso3166_2"].upper(), norm(r["nome"]))] = r["naturalidade_pt"]
    return out


# ----------------------------------------------------------------- vínculo ao estado
def atribuir_espacial(itens, cap=None, campo="geom"):
    """itens: [(chave, id_pais, lat, lon)] -> {chave: id_estado} (estado real mais próximo do mesmo país).
    cap = distância máxima em graus (None = sem limite); campo = 'geom' (polígono) ou 'geom_centro'."""
    if not itens:
        return {}
    assert campo in ("geom", "geom_centro")
    cond = f"AND ST_DWithin(e.{campo}, t.geom, {float(cap)})" if cap else ""
    with psycopg.connect() as conn, conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE tmp_pt (chave text, id_pais int, geom geometry(Point,4326)) ON COMMIT DROP")
        with cur.copy("COPY tmp_pt (chave, id_pais, geom) FROM STDIN") as cp:
            for chave, idp, lat, lon in itens:
                cp.write_row((chave, idp, f"SRID=4326;POINT({lon} {lat})"))
        cur.execute(f"""
            SELECT t.chave, x.id FROM tmp_pt t
              JOIN LATERAL (SELECT e.id FROM public.tb_estado e
                             WHERE e.id_pais = t.id_pais AND e.{campo} IS NOT NULL
                               AND e.fonte_origem <> 'sintetico' {cond}
                             ORDER BY e.{campo} <-> t.geom LIMIT 1) x ON true""")
        return dict(cur.fetchall())


def atribuir_estados(osm_by_iso, mapa):
    """Lugares OSM -> estado por join espacial: {(tipo, id): id_estado}."""
    itens = [(f"{e['tipo']}:{e['id']}", mapa[iso], e["lat"], e["lon"]) for iso, els in osm_by_iso.items() for e in els]
    r = atribuir_espacial(itens, 0.25)
    log.info("OSM: %d/%d lugares vinculados a um estado", len(r), len(itens))
    return {(k.split(":")[0], int(k.split(":")[1])): ide for k, ide in r.items()}


def atribuir_geonames(gn_by_iso, mapa, reais, sint, admin1):
    """{geonameid: (id_estado, metodo)}. reais: [(id_estado, id_pais, nome, nome_pt, nome_nativo)];
    sint: {id_pais: id_estado_sintetico} para países sem estados reais."""
    idx, amb = defaultdict(dict), defaultdict(set)
    for ide, idp, *nomes in reais:
        for n in nomes:
            k = norm_estado(n)
            if not k:
                continue
            if idx[idp].get(k, ide) != ide:
                amb[idp].add(k)
            else:
                idx[idp][k] = ide
    for idp, ks in amb.items():                 # nomes ambíguos no mesmo país não servem para casar
        for k in ks:
            idx[idp].pop(k, None)
    out, pend = {}, []
    for iso, lista in gn_by_iso.items():
        idp = mapa[iso]
        for g in lista:
            if idp in sint:
                out[g["id"]] = (sint[idp], "sintetico")
                continue
            ide = next((idx[idp][norm_estado(n)] for n in admin1.get(f"{iso}.{g['admin1']}", ())
                        if norm_estado(n) in idx[idp]), None)
            if ide:
                out[g["id"]] = (ide, "nome")
            else:
                pend.append(g)
    for metodo, cap, campo in (("espacial", 0.25, "geom"), ("proximidade", 3.0, "geom"), ("centroide", None, "geom_centro")):
        if not pend:
            break
        r = atribuir_espacial([(str(g["id"]), mapa[g["iso"]], g["lat"], g["lon"]) for g in pend], cap, campo)
        for k, ide in r.items():
            out[int(k)] = (ide, metodo)
        pend = [g for g in pend if g["id"] not in out]
    total = sum(len(v) for v in gn_by_iso.values())
    por = defaultdict(int)
    for _, m in out.values():
        por[m] += 1
    log.info("GeoNames: %d/%d vinculadas a estado %s; %d sem vínculo (descartadas)", len(out), total, dict(por), len(pend))
    return out


def garantir_estados_sinteticos(isos, mapa):
    """Cria (se faltar) o estado sintético '<ISO2>-00' de países sem estados reais. -> {id_pais: id_estado}."""
    out = {}
    if not isos:
        return out
    with psycopg.connect() as conn:
        for iso in isos:
            conn.execute("""
                INSERT INTO public.tb_estado (id_pais, cod_estado, cod_iso3166_2, nome, tipo, fonte_origem)
                SELECT p.id, '00', %s || '-00', COALESCE(p.nome_pt, p.nome_comum), 'sem_divisao', 'sintetico'
                  FROM public.tb_pais p WHERE p.id = %s
                ON CONFLICT (cod_iso3166_2) DO NOTHING""", (iso, mapa[iso]))
            out[mapa[iso]] = conn.execute("SELECT id FROM public.tb_estado WHERE cod_iso3166_2 = %s",
                                          (f"{iso}-00",)).fetchone()[0]
    log.info("Estados sintéticos (países sem divisão): %d", len(out))
    return out


# ----------------------------------------------------------------- casamento entre fontes
OSM_NOMES = lambda e: [e["tags"].get(k) for k in ("name", "name:pt", "name:en", "int_name")]
GN_NOMES = lambda g: [g["nome"], g["ascii"]]


def _indice(itens, nomes_de):
    idx = defaultdict(list)
    for it in itens:
        for n in nomes_de(it):
            k = norm(n)
            if k:
                idx[k].append(it)
    return idx


def _achar(idx, nomes, usados, chave):
    for n in nomes:
        for it in idx.get(norm(n), []):
            if chave(it) not in usados:
                return it
    return None


def construir_pares(est_por_cod, csc, osm_by_iso, atrib_osm, gn_by_iso, atrib_gn, osm_extras):
    """-> [(id_estado, cod_estado, csc|None, osm|None, geonames|None, metodo_vinculo)]."""
    osm_estado, gn_estado = defaultdict(list), defaultdict(list)
    for els in osm_by_iso.values():
        for e in els:
            ide = atrib_osm.get((e["tipo"], e["id"]))
            if ide:
                osm_estado[ide].append(e)
    for lst in gn_by_iso.values():
        for g in lst:
            a = atrib_gn.get(g["id"])
            if a:
                gn_estado[a[0]].append((g, a[1]))
    for l in osm_estado.values():
        l.sort(key=lambda e: pop(e["tags"]) or 0, reverse=True)       # homônimos: o mais populoso casa primeiro
    for l in gn_estado.values():
        l.sort(key=lambda x: x[0]["pop"], reverse=True)
    kosm, kgn = (lambda e: (e["tipo"], e["id"])), (lambda g: g["id"])
    pares, uso_osm, uso_gn = [], set(), set()
    for code, ide in est_por_cod.items():
        osm_l, gn_l = osm_estado.get(ide, []), gn_estado.get(ide, [])
        idx_osm, idx_gn = _indice(osm_l, OSM_NOMES), _indice([g for g, _ in gn_l], GN_NOMES)
        lista = [c for c in (csc.get(code) or []) if c.get("id") is not None]
        for c in lista:
            m = _achar(idx_osm, [c.get("name")], uso_osm, kosm)
            g = _achar(idx_gn, [c.get("name")], uso_gn, kgn)
            if m:
                uso_osm.add(kosm(m))
            if g:
                uso_gn.add(kgn(g))
            pares.append((ide, code, c, m, g, "csc"))
        if osm_extras or not lista:
            for e in osm_l:
                if kosm(e) in uso_osm:
                    continue
                uso_osm.add(kosm(e))
                g = _achar(idx_gn, OSM_NOMES(e), uso_gn, kgn)
                if g:
                    uso_gn.add(kgn(g))
                pares.append((ide, code, None, e, g, "espacial"))
        for g, metodo in gn_l:                                         # GeoNames sem par nas outras fontes
            if kgn(g) not in uso_gn:
                uso_gn.add(kgn(g))
                pares.append((ide, code, None, None, g, metodo))
    return pares


def montar(ide, code, c, e, g, metodo, wd, wdgn, nat_ov):
    t = (e or {}).get("tags") or {}
    cc, gg = c or {}, g or {}
    q_osm = qid_de(t)
    w = wd.get(q_osm) or {}
    gw = wdgn.get(str(gg["id"])) or {} if g else {}
    dem = w.get("dem") or gw.get("dem")
    q = q_osm or gw.get("qid")
    nome = cc.get("name") or t.get("name") or gg.get("nome")
    m, fonte = None, "pendente"
    if (code, norm(nome)) in nat_ov:
        m, fonte = nat_ov[(code, norm(nome))], "override"
    elif dem:
        m = gentilico_unico(dem)
        fonte = "wikidata" if m else "pendente"
    x = next((v for v in ((e or {}).get("lon"), gg.get("lon"), num(cc.get("longitude"))) if v is not None), None)
    y = next((v for v in ((e or {}).get("lat"), gg.get("lat"), num(cc.get("latitude"))) if v is not None), None)
    chave = f"csc:{cc['id']}" if c else (f"gn:{gg['id']}" if g else f"osm:{e['tipo']}{e['id']}")
    return {
        "id_estado": ide, "chave_origem": chave,
        "nome": nome, "nome_pt": t.get("name:pt") or w.get("lab") or gw.get("lab"),
        "tipo_localidade": t.get("place"),
        "naturalidade_pt": m, "naturalidade_pt_fonte": fonte,
        "lat": num(cc.get("latitude")), "lon": num(cc.get("longitude")),
        "osm_lat": e["lat"] if e else None, "osm_lon": e["lon"] if e else None,
        "populacao": pop(t) or gg.get("pop") or None,
        "csc_id": cc.get("id"), "csc_dados": J(cc),
        "osm_tipo": e["tipo"] if e else None, "osm_id": e["id"] if e else None,
        "osm_wikidata": q_osm, "osm_tags": J(t) if e else None,
        "wikidata_qid": q,
        "geonames_id": gg.get("id"), "geonames_codigo_feature": gg.get("fcode"),
        "geonames_lat": gg.get("lat"), "geonames_lon": gg.get("lon"), "fuso_horario": gg.get("tz") or None,
        "metodo_vinculo_estado": metodo,
        "geom_centro": (f"SRID=4326;POINT({x} {y})" if x is not None and y is not None else None),
        "fonte_origem": "+".join(n for n, x in (("csc", c), ("osm", e), ("geonames", g)) if x),
    }


# ----------------------------------------------------------------- comandos
def cmd_init(_):
    with psycopg.connect() as conn:
        for s in ("00_migracoes.sql", "01_schema.sql", "02_schema_estado.sql", "03_schema_cidade.sql"):
            conn.execute((BASE / "sql" / s).read_text(encoding="utf-8"))
    log.info("Schemas tb_pais, tb_estado e tb_cidade aplicados.")


def _carregar_lote(mapa, a, gn_dir, admin1, nat_ov):
    """Processa um subconjunto de países de ponta a ponta (memória limitada ao maior país do lote)."""
    places = set(a.places.split(","))
    with psycopg.connect() as conn:
        est = conn.execute("SELECT id, id_pais, cod_iso3166_2, fonte_origem, nome, nome_pt, nome_nativo "
                           "FROM public.tb_estado WHERE id_pais = ANY(%s) ORDER BY cod_iso3166_2",
                           (list(mapa.values()),)).fetchall()
    reais = [(i, idp, n, npt, nn) for i, idp, _, fo, n, npt, nn in est if fo != "sintetico"]
    est_por_cod = {cod: i for i, _, cod, _, _, _, _ in est}
    cods_csc = [cod for _, _, cod, fo, *_ in est if fo != "sintetico"]
    paises_com_estado = {idp for _, idp, *_ in reais}

    gn, atrib_gn = {}, {}
    if gn_dir:
        gn = ler_geonames(gn_dir, set(mapa))
        sem_estado = [iso for iso in gn if mapa[iso] not in paises_com_estado]
        sint = garantir_estados_sinteticos(sem_estado, mapa)
        for iso in sem_estado:
            est_por_cod[f"{iso}-00"] = sint[mapa[iso]]
        atrib_gn = atribuir_geonames(gn, mapa, reais, sint, admin1)
    if not est_por_cod:
        log.warning("Sem estados nem GeoNames para %s: ignorado", ",".join(mapa))
        return 0, {}, 0

    csc = {} if a.sem_csc else extract_csc_cidades(cods_csc, a.refresh)
    osm, atrib_osm = {}, {}
    if not a.sem_osm and cods_csc:
        osm = extract_places(sorted({c[:2] for c in cods_csc}), places, a.refresh)
        atrib_osm = atribuir_estados(osm, mapa)
    pares = construir_pares(est_por_cod, csc, osm, atrib_osm, gn, atrib_gn, a.osm_extras)

    qids = {qid_de((e or {}).get("tags") or {}) for _, _, _, e, _, _ in pares if e}
    wd = wikidata_pt(qids, "wikidata_cidades_pt.json")
    wdgn = {}
    if gn and not a.sem_wikidata_gn:     # só localidades relevantes: evita milhões de consultas ao Wikidata
        wdgn = wikidata_geonames({g["id"] for _, _, _, e, g, _ in pares
                                  if g and not qid_de((e or {}).get("tags") or {})
                                  and (g["pop"] >= a.wikidata_gn_pop_min or g["fcode"] in ("PPLC", "PPLA", "PPLA2"))})
    rows = [montar(*p, wd, wdgn, nat_ov) for p in pares]
    pend = [f"{p[1]},{r['nome']}" for p, r in zip(pares, rows) if r["naturalidade_pt_fonte"] == "pendente"]
    if pend:
        with (CACHE / "pendencias_naturalidade.csv").open("a", encoding="utf-8") as fh:
            fh.write("\n".join(pend) + "\n")

    stale = []        # linhas antigas (osm:/gn:) absorvidas por uma linha de fonte prioritária
    for r in rows:
        if r["osm_id"] is not None and not r["chave_origem"].startswith("osm:"):
            stale.append((f"osm:{r['osm_tipo']}{r['osm_id']}",))
        if r["geonames_id"] is not None and not r["chave_origem"].startswith("gn:"):
            stale.append((f"gn:{r['geonames_id']}",))
    cols = list(rows[0]) if rows else []
    sql = (f"INSERT INTO public.tb_cidade ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))}) "
           "ON CONFLICT (chave_origem) DO UPDATE SET "
           + ",".join(f"{c}=EXCLUDED.{c}" for c in cols if c != "chave_origem") + ", dt_atualizacao=now()")
    with psycopg.connect() as conn, conn.cursor() as cur:
        cur.execute("SET synchronous_commit = off")      # carga idempotente: ganho de velocidade sem risco real
        cur.executemany("DELETE FROM public.tb_cidade WHERE chave_origem = %s", stale)
        conn.commit()
        for i in range(0, len(rows), 1000):
            cur.executemany(sql, [list(r.values()) for r in rows[i:i + 1000]])
            conn.commit()
        cur.execute("""DELETE FROM public.tb_estado s            -- sintético que ficou vazio (país ganhou estados reais)
                        WHERE s.fonte_origem = 'sintetico'
                          AND NOT EXISTS (SELECT 1 FROM public.tb_cidade c WHERE c.id_estado = s.id)
                          AND EXISTS (SELECT 1 FROM public.tb_estado r
                                       WHERE r.id_pais = s.id_pais AND r.fonte_origem <> 'sintetico')""")
        conn.commit()
    por = defaultdict(int)
    for r in rows:
        por[r["fonte_origem"]] += 1
    return len(rows), dict(por), len(pend)


def cmd_load(a):
    paises = set(a.paises.upper().split(",")) if a.paises else None
    places = set(a.places.split(","))
    if not places <= PLACES_OK:
        sys.exit(f"--places aceita apenas: {sorted(PLACES_OK)}")
    total = paises_db(paises)
    if not total:
        sys.exit("tb_pais vazia (ou filtro sem correspondência): rode antes 'etl_paises.py all'.")

    # progresso retomável: países já concluídos (mesma combinação de opções) são pulados
    chave_prog = (f"{a.geonames}|{a.geonames_codigos}|{a.places}|csc={not a.sem_csc}|osm={not a.sem_osm}"
                  f"|wdgn={not a.sem_wikidata_gn}")
    pf = CACHE / "progresso_cidades.json"
    prog = json.loads(pf.read_text()) if pf.exists() else {}
    feitos = set() if a.recomecar else set(prog.get(chave_prog, []))
    isos = [i for i in sorted(total) if i not in feitos]
    if feitos:
        log.info("Retomando: %d países já concluídos, %d restantes (--recomecar para refazer)", len(feitos), len(isos))
    if not feitos:
        (CACHE / "pendencias_naturalidade.csv").write_text("cod_iso3166_2,nome\n", encoding="utf-8")

    gn_dir = None if a.geonames == "nenhum" else preparar_geonames(a.geonames, set(a.geonames_codigos.split(",")))
    admin1 = carregar_admin1() if gn_dir else {}
    nat_ov = carregar_override()
    lote = a.lote_paises or (1 if a.geonames == "allCountries" else 25)
    soma, por_total, t0 = 0, defaultdict(int), time.time()
    for i in range(0, len(isos), lote):
        sub = isos[i:i + lote]
        n, por, npend = _carregar_lote({iso: total[iso] for iso in sub}, a, gn_dir, admin1, nat_ov)
        soma += n
        for k, v in por.items():
            por_total[k] += v
        feitos.update(sub)
        prog[chave_prog] = sorted(feitos)
        pf.write_text(json.dumps(prog))
        log.info("[%d/%d] %s: %d cidades (%d pendentes de naturalidade) | acumulado %d | %.0f min",
                 min(i + lote, len(isos)), len(isos), ",".join(sub), n, npend, soma, (time.time() - t0) / 60)
    log.info("Carga concluída: %d cidades por fonte %s", soma, dict(por_total))


def cmd_geom(a):
    """Opcional: limites poligonais municipais (relações OSM achadas pelo QID) via QGIS."""
    if not a.paises:
        sys.exit("A etapa geom exige --paises (milhares de downloads Overpass).")
    garantir_srid_4326()
    paises = sorted(set(a.paises.upper().split(",")))
    esc = ("FROM public.tb_cidade c JOIN public.tb_estado e ON e.id = c.id_estado "
           "WHERE left(e.cod_iso3166_2,2) = ANY(%s)")
    with psycopg.connect() as conn:
        qids = sorted({q for (q,) in conn.execute(
            "SELECT DISTINCT c.wikidata_qid " + esc + " AND c.wikidata_qid IS NOT NULL "
            "AND c.osm_relation_id IS NULL", (paises,)) if QID.match(q or "")})
    achados = {}
    for i in range(0, len(qids), 150):
        pat = "^(" + "|".join(qids[i:i + 150]) + ")$"
        q = f'[out:json][timeout:300];rel["boundary"="administrative"]["wikidata"~"{pat}"];out tags;'
        for el in overpass_post(q).get("elements", []):
            w = el.get("tags", {}).get("wikidata")
            if w and (w not in achados or el["id"] < achados[w]):
                achados[w] = el["id"]
        time.sleep(5)
    log.info("Relações de limite encontradas para %d/%d cidades com QID", len(achados), len(qids))
    with psycopg.connect() as conn, conn.cursor() as cur:
        cur.executemany("UPDATE public.tb_cidade SET osm_relation_id = %s "
                        "WHERE wikidata_qid = %s AND osm_relation_id IS NULL",
                        [(rid, w) for w, rid in achados.items()])
        rel = {str(i): r for i, r in conn.execute(
            "SELECT c.id, c.osm_relation_id " + esc + " AND c.osm_relation_id IS NOT NULL", (paises,))}
    (CACHE / "osm_relations_cidades.json").write_text(json.dumps(rel))
    log.info("Processando %d limites (retomável: cache/osm_xml_cidades)", len(rel))
    env = {**os.environ, "REL_FILE": "osm_relations_cidades.json", "XML_DIR": "osm_xml_cidades",
           "OUT_GPKG": "cidades_osm.gpkg", "OUT_LAYER": "cidades", "KEY_FIELD": "id_cidade",
           "SIMPLIFY_TOL": str(a.simplify) if a.simplify is not None else os.getenv("SIMPLIFY_TOL", "0.0005")}
    subprocess.run([sys.executable, str(BASE / "qgis" / "osm_geometrias.py")], check=True, env=env)

    pg = (f"PG:host={os.getenv('PGHOST','localhost')} port={os.getenv('PGPORT','5432')} "
          f"dbname={os.getenv('PGDATABASE','db_msfederacao')} user={os.getenv('PGUSER','postgres')}")
    subprocess.run(["ogr2ogr", "-f", "PostgreSQL", pg, str(CACHE / "cidades_osm.gpkg"), "cidades",
                    "-nln", "public.stg_cidade_geom", "-overwrite", "-nlt", "MULTIPOLYGON",
                    "-lco", "GEOMETRY_NAME=geom", "-a_srs", "EPSG:4326"], check=True, env=os.environ)
    with psycopg.connect() as conn:
        conn.execute("""
            UPDATE public.tb_cidade c
               SET geom_limite = ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(s.geom, 4326)), 3))::geometry(MultiPolygon,4326),
                   area_km2_calc = ST_Area(ST_SetSRID(s.geom, 4326)::geography) / 1e6, dt_atualizacao = now()
              FROM public.stg_cidade_geom s WHERE s.id_cidade = c.id::text""")
        conn.execute("DROP TABLE IF EXISTS public.stg_cidade_geom")
        conn.execute("ANALYZE public.tb_cidade")
    log.info("Limites carregados.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("comando", choices=["init", "load", "geom", "all"])
    ap.add_argument("--paises", help="ISO2 separados por vírgula, ex.: BR,PT")
    ap.add_argument("--geonames", default="cities500", choices=GN_ARQUIVOS + ["nenhum"],
                    help="dump do GeoNames (cities500 ≈ pop ≥ 500; allCountries = todos os povoados, ~1,5 GB)")
    ap.add_argument("--geonames-codigos", default=GN_CODIGOS, help="feature codes P aceitos")
    ap.add_argument("--sem-wikidata-gn", action="store_true", help="não consulta Wikidata por GeoNames ID (mais rápido)")
    ap.add_argument("--wikidata-gn-pop-min", type=int, default=500,
                    help="só consulta o Wikidata p/ localidades GeoNames com população >= N (ou capitais/sedes)")
    ap.add_argument("--lote-paises", type=int, help="países por lote (padrão: 1 no allCountries, 25 nos demais)")
    ap.add_argument("--recomecar", action="store_true", help="ignora o progresso salvo e refaz todos os países")
    ap.add_argument("--sem-csc", action="store_true", help="não consulta o CountryStateCity")
    ap.add_argument("--sem-osm", action="store_true", help="não consulta o Overpass")
    ap.add_argument("--places", default="city,town", help="tipos OSM place (city,town,village,municipality)")
    ap.add_argument("--osm-extras", action="store_true",
                    help="inclui lugares do OSM sem par no CSC mesmo em estados que têm lista CSC")
    ap.add_argument("--refresh", action="store_true", help="ignora o cache local (exceto downloads GeoNames)")
    ap.add_argument("--simplify", type=float, help="tolerância em graus p/ limites (0 = sem simplificar)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.comando in ("init", "all"): cmd_init(a)
    if a.comando in ("load", "all"): cmd_load(a)
    if a.comando == "geom": cmd_geom(a)


if __name__ == "__main__":
    main()
