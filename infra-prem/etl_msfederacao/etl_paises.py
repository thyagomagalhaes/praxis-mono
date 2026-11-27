#!/usr/bin/env python3
"""
ETL de países -> PostGIS (db_msfederacao.public.tb_pais)

Fontes:
  REST Countries v5     dados gerais (exige RESTCOUNTRIES_API_KEY; lista paginada)
  CountryStateCity      dados complementares (exige CSC_API_KEY; opcional)
  Overpass (OSM)        relação administrativa, tags, centro e (via QGIS) geometria
  Wikidata (SPARQL)     gentílico em PT (P1549) - nenhuma das 3 APIs fornece PT
  data/*.csv            overrides manuais de nacionalidade (prevalecem sobre tudo)

Uso:  etl_paises.py {init|load|geom|all} [--paises BR,PT] [--csc-states] [--refresh]
Conexão PostgreSQL via variáveis PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD.
"""
import argparse, csv, hashlib, json, logging, os, re, subprocess, sys, time
from os.path import commonprefix
from pathlib import Path

import psycopg
import requests
from psycopg.types.json import Jsonb

log = logging.getLogger("etl_paises")
BASE = Path(__file__).resolve().parent
CACHE = Path(os.getenv("ETL_CACHE_DIR", "/work/cache"))
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "msfederacao-etl/1.0 (carga de paises; contato: admin@suasflux.local)"}

# REST Countries v5 (as versões v1-v4 foram desativadas): exige chave de API (Authorization: Bearer)
RC_URL = "https://api.restcountries.com/countries/v5"
CSC_URL = "https://api.countrystatecity.in/v1"
OVERPASS = [u.strip() for u in os.getenv(
    "OVERPASS_URLS",
    "https://overpass-api.de/api/interpreter,https://overpass.kumi.systems/api/interpreter,"
    "https://overpass.private.coffee/api/interpreter").split(",") if u.strip()]
WIKIDATA = "https://query.wikidata.org/sparql"


# ----------------------------------------------------------------- utilidades
def http(method, url, retries=4, backoff=5, **kw):
    kw.setdefault("timeout", 120)
    kw["headers"] = {**UA, **kw.get("headers", {})}
    for i in range(retries):
        try:
            r = requests.request(method, url, **kw)
            if r.status_code in (408, 429, 500, 502, 503, 504):
                raise requests.HTTPError(str(r.status_code), response=r)
            if 400 <= r.status_code < 500:           # erro definitivo (chave inválida, 404...): não adianta repetir
                raise RuntimeError(f"HTTP {r.status_code} em {url[:90]}: {r.text[:300]}")
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            wait = backoff * 2 ** i
            log.warning("%s %s falhou (%s); nova tentativa em %ss", method, url[:70], e, wait)
            time.sleep(wait)
    raise RuntimeError(f"Falha definitiva: {url}")


def cached(name, fn, refresh=False):
    p = CACHE / name
    if p.exists() and not refresh:
        return json.loads(p.read_text())
    data = fn()
    p.write_text(json.dumps(data, ensure_ascii=False))
    return data


J = lambda x: Jsonb(x) if x not in (None, {}, []) else None


# ----------------------------------------------------------------- extração
def extract_restcountries():
    """Lista paginada da API v5 -> {alpha3: objeto bruto v5}. Free plan: limit máx. 100; limite de 20 req/10 s."""
    key = os.getenv("RESTCOUNTRIES_API_KEY")
    if not key:
        raise RuntimeError("RESTCOUNTRIES_API_KEY ausente: a REST Countries v5 exige chave de API "
                           "(gratuita em https://restcountries.com/sign-up). Defina-a no .env.")
    h = {"Authorization": f"Bearer {key}"}
    limit = int(os.getenv("RESTCOUNTRIES_PAGE_LIMIT", "100"))       # planos pagos aceitam até 500
    objetos, offset = [], 0
    while True:
        js = http("GET", RC_URL, headers=h,
                  params={"limit": limit, "offset": offset, "response_fields_omit": "leaders"}).json()
        d = js.get("data") if isinstance(js, dict) else None
        if not isinstance(d, dict) or not isinstance(d.get("objects"), list):
            raise RuntimeError(f"Resposta inesperada da REST Countries v5: {str(js)[:300]}")
        objs, meta = d["objects"], d.get("meta") or {}
        objetos += objs
        log.info("REST Countries v5: %d/%s países", len(objetos), meta.get("total", "?"))
        if not objs or not meta.get("more"):
            break
        offset += len(objs)
        time.sleep(1)
    out = {}
    for o in objetos:
        cod = (o.get("codes") or {}) if isinstance(o, dict) else {}
        if cod.get("alpha_3") and cod.get("alpha_2"):
            out[cod["alpha_3"]] = o
        else:
            log.warning("Ignorado (sem código ISO alpha-2/3): %s", ((o.get("names") or {}).get("common") if isinstance(o, dict) else o))
    if not out:
        raise RuntimeError("REST Countries v5 não devolveu nenhum país utilizável")
    log.info("REST Countries v5: %d países utilizáveis", len(out))
    return out


def baixar(url, destino):
    """Download em streaming, com cache e retomada (Range)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists() and destino.stat().st_size > 0:
        return destino
    tmp = destino.with_suffix(destino.suffix + ".part")
    for i in range(5):
        try:
            ini = tmp.stat().st_size if tmp.exists() else 0
            h = {**UA, **({"Range": f"bytes={ini}-"} if ini else {})}
            with requests.get(url, stream=True, headers=h, timeout=(30, 600)) as r:
                if r.status_code == 416:                       # .part já estava completo
                    tmp.rename(destino)
                    return destino
                r.raise_for_status()
                with tmp.open("ab" if ini and r.status_code == 206 else "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            tmp.rename(destino)
            return destino
        except requests.RequestException as e:
            log.warning("Download %s falhou (%s); retomando", url, e)
            time.sleep(min(60, 5 * 2 ** i))
    raise RuntimeError(f"Falha ao baixar {url}")


NE_URLS = ["https://naciscdn.org/naturalearth/10m/cultural/{}.zip",
           "https://naturalearth.s3.amazonaws.com/10m_cultural/{}.zip"]


def baixar_naturalearth(nome):
    """Natural Earth 1:10m (domínio público). Ex.: ne_10m_admin_0_countries, ne_10m_admin_1_states_provinces."""
    for u in NE_URLS:
        try:
            return baixar(u.format(nome), CACHE / "naturalearth" / f"{nome}.zip")
        except RuntimeError:
            log.warning("Natural Earth: %s indisponível, tentando espelho", u.format(nome))
    raise RuntimeError(f"Não foi possível baixar {nome} do Natural Earth")


SQL_SRID_4326 = """INSERT INTO public.spatial_ref_sys (srid, auth_name, auth_srid, srtext, proj4text)
SELECT 4326, 'EPSG', 4326,
       'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],PRIMEM["Greenwich",0,AUTHORITY["EPSG","8901"]],UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]],AUTHORITY["EPSG","4326"]]',
       '+proj=longlat +datum=WGS84 +no_defs'
 WHERE NOT EXISTS (SELECT 1 FROM public.spatial_ref_sys WHERE srid = 4326)"""


def garantir_srid_4326():
    """spatial_ref_sys precisa conter o SRID 4326; sem ele o ogr2ogr inventa um SRID (ex.: 1) e o cast para geography falha."""
    with psycopg.connect() as conn:
        if conn.execute(SQL_SRID_4326).rowcount:
            log.warning("spatial_ref_sys não continha o SRID 4326: inserido")


def ogr_para_postgis(gpkg, camada, tabela):
    garantir_srid_4326()
    pg = (f"PG:host={os.getenv('PGHOST','localhost')} port={os.getenv('PGPORT','5432')} "
          f"dbname={os.getenv('PGDATABASE','db_msfederacao')} user={os.getenv('PGUSER','postgres')}")
    subprocess.run(["ogr2ogr", "-f", "PostgreSQL", pg, str(gpkg), camada, "-nln", tabela, "-overwrite",
                    "-nlt", "MULTIPOLYGON", "-lco", "GEOMETRY_NAME=geom", "-a_srs", "EPSG:4326"], check=True, env=os.environ)  # senha via PGPASSWORD


class CscCota(RuntimeError):
    """CountryStateCity respondeu 429 de forma persistente: cota/limite esgotado (repetir não adianta)."""


def csc_get(url, h):
    """GET no CountryStateCity. 429: espera uma vez (Retry-After ou 30 s); se persistir, sinaliza cota esgotada."""
    for i in range(3):
        r = requests.get(url, headers={**UA, **h}, timeout=60)
        if r.status_code == 429:
            ra = r.headers.get("Retry-After", "")
            if i == 0:
                espera = min(int(ra), 120) if ra.isdigit() and int(ra) > 0 else 30
                log.warning("CSC 429 em %s; aguardando %ss antes de tentar de novo", url[-40:], espera)
                time.sleep(espera)
                continue
            raise CscCota(f"429 persistente (limite/cota da API): {r.text[:200]}")
        if r.status_code >= 500:
            time.sleep(5 * 2 ** i)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} em {url[-60:]}: {r.text[:200]}")
        return r.json()
    raise RuntimeError(f"Falha definitiva: {url}")


def extract_csc(iso2s, with_states, refresh):
    key = os.getenv("CSC_API_KEY")
    if not key:
        log.warning("CSC_API_KEY ausente: CountryStateCity será ignorado")
        return {}
    h = {"X-CSCAPI-KEY": key}
    cdir = CACHE / "csc"
    cdir.mkdir(exist_ok=True)
    out = {}
    for iso in iso2s:
        f = cdir / f"{iso}.json"
        if f.exists() and not refresh:
            out[iso] = json.loads(f.read_text())
            continue
        try:
            d = csc_get(f"{CSC_URL}/countries/{iso}", h)
            if with_states:
                d["_qtd_estados"] = len(csc_get(f"{CSC_URL}/countries/{iso}/states", h))
            f.write_text(json.dumps(d, ensure_ascii=False))
            out[iso] = d
        except CscCota as e:
            log.error("CountryStateCity: %s -- etapa interrompida; o cache dos já obtidos foi preservado. Rode de novo mais tarde ou use --sem-csc.", e)
            break
        except RuntimeError as e:
            log.error("CSC %s: %s", iso, e)
        time.sleep(0.3)
    log.info("CountryStateCity: %d países", len(out))
    return out


def extract_overpass(iso2s, refresh=False, somente_cache=False):
    """Relação administrativa de cada país (tags e id), em lotes pequenos com cache por lote.
    - busca por valor exato da tag (usa o índice do Overpass; regex varre tudo e estoura timeout);
    - sem 'out center' (calcular centro de relações de países é muito caro; o centro vem da REST Countries);
    - falha de um lote NÃO derruba a carga: o lote é pulado e refeito na próxima execução (os demais ficam em cache)."""
    d = CACHE / "overpass_paises"
    d.mkdir(exist_ok=True)
    tam = int(os.getenv("OVERPASS_LOTE_PAISES", "20"))
    validos = [i for i in iso2s if re.fullmatch(r"[A-Z]{2}", i or "")]
    best, falhas = {}, []
    for k in range(0, len(validos), tam):
        lote = validos[k:k + tam]
        f = d / (hashlib.md5(",".join(lote).encode()).hexdigest()[:12] + ".json")
        if f.exists() and not refresh:
            elementos = json.loads(f.read_text())
        elif somente_cache:
            continue                       # sem rede: usa só o que já está em cache
        else:
            uniao = "".join(f'rel["boundary"="administrative"]["ISO3166-1:alpha2"="{iso}"];' for iso in lote)
            q = f"[out:json][timeout:180];({uniao});out tags;"
            js = None
            for url in OVERPASS:
                try:
                    js = http("POST", url, data={"data": q}, retries=2, timeout=240).json()
                    break
                except RuntimeError:
                    continue
            if js is None:
                log.error("Overpass: lote %s..%s falhou em todos os endpoints (será refeito na próxima execução)",
                          lote[0], lote[-1])
                falhas += lote
                continue
            elementos = js.get("elements", [])
            f.write_text(json.dumps(elementos, ensure_ascii=False))
            log.info("Overpass: lote %s..%s ok (%d relações)", lote[0], lote[-1], len(elementos))
            time.sleep(5)
        for el in elementos:
            t = el.get("tags", {})
            iso = t.get("ISO3166-1:alpha2")
            if not iso:
                continue
            al = t.get("admin_level", "99")
            kk = (int(al) if al.isdigit() else 99, el["id"])     # prefere o menor admin_level
            if iso not in best or kk < best[iso][0]:
                best[iso] = (kk, el)
    out = {iso: el for iso, (_, el) in best.items()}
    log.info("Overpass: %d relações encontradas%s", len(out),
             f"; {len(falhas)} países sem consulta (rode novamente para completar)" if falhas else "")
    return out


def extract_wikidata_demonyms():
    q = ('SELECT ?iso2 ?dem WHERE { ?c wdt:P297 ?iso2 ; wdt:P1549 ?dem . '
         'FILTER(LANGMATCHES(LANG(?dem),"pt")) }')
    r = http("GET", WIKIDATA, params={"query": q, "format": "json"}).json()
    out = {}
    for b in r["results"]["bindings"]:
        out.setdefault(b["iso2"]["value"], []).append(b["dem"]["value"])
    return out


# ----------------------------------------------------------------- transformação
QID = re.compile(r"^Q[0-9]+$")


def qid_de(tags):
    """Primeiro QID válido da tag wikidata do OSM (valida o formato antes de qualquer uso em SPARQL)."""
    for q in (tags.get("wikidata") or "").split(";"):
        if QID.match(q.strip()):
            return q.strip()
    return None


def wikidata_pt(qids, cache_name):
    """{QID: {"dem": [gentílicos pt], "lab": rótulo pt}} - cache incremental e retomável."""
    f = CACHE / cache_name
    cache = json.loads(f.read_text()) if f.exists() else {}
    faltam = sorted({q for q in qids if q and QID.match(q) and q not in cache})
    for i in range(0, len(faltam), 300):
        lote = faltam[i:i + 300]
        vals = " ".join(f"wd:{q}" for q in lote)
        q = ("SELECT ?q ?dem ?lab WHERE { VALUES ?q { " + vals + " } "
             'OPTIONAL { ?q wdt:P1549 ?dem . FILTER(LANGMATCHES(LANG(?dem),"pt")) } '
             'OPTIONAL { ?q rdfs:label ?lab . FILTER(LANG(?lab)="pt") } }')
        r = http("POST", WIKIDATA, data={"query": q, "format": "json"}).json()
        tmp = {x: {"dem": [], "lab": None} for x in lote}
        for b in r["results"]["bindings"]:
            qid = b["q"]["value"].rsplit("/", 1)[-1]
            if "dem" in b and b["dem"]["value"] not in tmp[qid]["dem"]:
                tmp[qid]["dem"].append(b["dem"]["value"])
            if "lab" in b:
                tmp[qid]["lab"] = b["lab"]["value"]
        cache.update(tmp)
        f.write_text(json.dumps(cache, ensure_ascii=False))
        log.info("Wikidata (%s): %d/%d QIDs", cache_name, min(i + 300, len(faltam)), len(faltam))
        time.sleep(2)
    return cache


def _plural_de_outro(x, cands):
    """True se x é plural de outra forma do conjunto (brasileiros<-brasileiro, alemães<-alemão, portugueses<-português)."""
    for y in cands:
        if y == x:
            continue
        if (x in (y + "s", y + "es")
                or (y.endswith("ão") and x in (y[:-2] + "ões", y[:-2] + "ães"))
                or (y.endswith("ês") and x == y[:-2] + "eses")
                or (y.endswith("l") and x == y[:-1] + "is")):
            return True
    return False


def _sufixo_feminino(masc):
    """Terminação feminina regular quando o Wikidata só traz o masculino."""
    if masc.endswith("ão"):          # antes de "o": alemão(ã)
        return "(ã)"
    if masc.endswith(("o", "ol")):
        return "(a)"
    if masc.endswith("ês"):
        return "(esa)"
    return ""          # invariável (-ense, -ita, -ista, -e, ...): sem sufixo


def gentilico_unico(cands):
    """Valor único para ambos os gêneros na convenção 'masculino(terminação feminina)':
    brasileiro(a), soteropolitano(a), português(esa), alemão(ã); invariáveis ficam puros
    (recifense, carioca, canadense, croata)."""
    c = sorted({x.strip().lower() for x in cands if x and x.strip()}, key=len)
    sing = [x for x in c if not _plural_de_outro(x, c)] or c
    if not sing:
        return None
    masc = next((x for x in sing if x[-1] not in "aã"), sing[0])
    fem = next((x for x in sing if x != masc and x[-1] in "aã"
                and len(commonprefix([x, masc])) >= max(3, len(masc) - 4)), None)
    if fem:
        suf = fem[len(commonprefix([masc, fem])):]
        if not suf and masc.endswith("ão") and masc[:-1] == fem:   # alemão / alemã
            return f"{masc}(ã)"
        return f"{masc}({suf})" if suf else masc
    return masc + _sufixo_feminino(masc)


def carregar_nacionalidades(refresh):
    wd = cached("wikidata_demonyms_pt.json", extract_wikidata_demonyms, refresh)
    res = {iso: (gentilico_unico(v), "wikidata") for iso, v in wd.items() if gentilico_unico(v)}
    base = BASE / "data" / "nacionalidades_pt_base.csv"          # lista curada (revisar): vale mais que o Wikidata
    if base.exists():
        with base.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                res[r["iso2"].upper()] = (r["nacionalidade_pt"], "curada")
    ov = BASE / "data" / "nacionalidades_pt_override.csv"
    if ov.exists():
        with ov.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                res[r["iso2"].upper()] = (r["nacionalidade_pt"], "override")
    return res


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _coord(x):
    """Tolerante ao formato: {"lat":..,"lng"|"lon":..} ou [lat, lon]."""
    if isinstance(x, dict):
        return _num(x.get("lat")), _num(x.get("lng", x.get("lon")))
    if isinstance(x, (list, tuple)) and len(x) >= 2:
        return _num(x[0]), _num(x[1])
    return None, None


def _lista(x):
    return [str(i) for i in x] if isinstance(x, list) else None


def iso2_de(v):
    return (v.get("codes") or {}).get("alpha_2")


def escolher_nac(rc, nac):
    """override (CSV) > base curada (CSV) > demonyms.por da REST Countries v5 > Wikidata."""
    n = nac.get(iso2_de(rc))
    if n and n[1] in ("override", "curada"):
        return n
    por = (rc.get("demonyms") or {}).get("por") or {}
    cands = [x for x in (por.get("m"), por.get("f")) if x]
    if cands:
        v = gentilico_unico(cands)
        if v:
            return v, "restcountries"
    return n


def montar_linha(rc, csc, osm, nac):
    """rc = objeto bruto da REST Countries v5."""
    cd, nm = rc.get("codes") or {}, rc.get("names") or {}
    tr = (nm.get("translations") or {}).get("por") or {}
    cls, fl, lk = rc.get("classification") or {}, rc.get("flag") or {}, rc.get("links") or {}
    cars, cep = rc.get("cars") or {}, rc.get("postal_code") or {}
    caps = [c for c in (rc.get("capitals") or []) if isinstance(c, dict)]
    prim = next((c for c in caps if (c.get("attributes") or {}).get("primary")), None) or (caps[0] if caps else {})
    cap_lat, cap_lon = _coord(prim.get("coordinates"))
    co = rc.get("coordinates") or {}
    ddis = [str(x).lstrip("+") for x in (rc.get("calling_codes") or [])]
    o = osm or {}
    ot = o.get("tags") or {}
    oc = o.get("center") or {}
    c = csc or {}
    m, fonte = nac if nac else (None, "pendente")
    pop = rc.get("population")
    bruto = {**rc, "names": {k: v for k, v in nm.items() if k != "translations"}}   # traduções já ficam em "traducoes"
    return {
        "cod_iso2": cd["alpha_2"], "cod_iso3": cd["alpha_3"], "cod_iso_numerico": cd.get("ccn3"),
        "cod_ioc": cd.get("cioc"), "cod_fifa": cd.get("fifa"),
        "nome_comum": nm.get("common"), "nome_oficial": nm.get("official"),
        "nome_pt": tr.get("common") or ot.get("name:pt"), "nome_oficial_pt": tr.get("official"),
        "nomes_nativos": J(nm.get("native")), "nomes_alternativos": _lista(nm.get("alternates")),
        "traducoes": J(nm.get("translations")),
        "nacionalidade_pt": m, "nacionalidade_pt_fonte": fonte,
        "independente": cls.get("sovereign"),
        "membro_onu": cls.get("un_member") if cls.get("un_member") is not None else (rc.get("memberships") or {}).get("un"),
        "status_oficial": cls.get("iso_status"),
        "dependente": cls.get("dependency"), "tipo_dependencia": cls.get("dependency_type"),
        "pais_soberano_iso2": (rc.get("parent") or {}).get("alpha_2"),
        "regiao": rc.get("region"), "sub_regiao": rc.get("subregion"), "continentes": _lista(rc.get("continents")),
        "capital": [c["name"] for c in caps if c.get("name")] or None, "capital_lat": cap_lat, "capital_lon": cap_lon,
        "lat": _num(co.get("lat")), "lon": _num(co.get("lng", co.get("lon"))),
        "osm_lat": oc.get("lat"), "osm_lon": oc.get("lon"),
        "sem_litoral": rc.get("landlocked"), "fronteiras": _lista(rc.get("borders")),
        "area_km2": (rc.get("area") or {}).get("kilometers"),
        "populacao": int(pop) if isinstance(pop, (int, float)) else None,
        "gini": J((rc.get("economy") or {}).get("gini_coefficient")),
        "tld": _lista(rc.get("tlds")), "ddi": ", ".join("+" + x for x in ddis) or None, "ddi_csc": c.get("phonecode"),
        "moedas": J(rc.get("currencies")), "idiomas": J(rc.get("languages")),
        "fusos_horarios": _lista(rc.get("timezones")),
        "lado_transito": cars.get("driving_side"), "sinais_veiculo": _lista(cars.get("signs")),
        "inicio_semana": (rc.get("date") or {}).get("start_of_week"),
        "formato_cep": cep.get("format"), "regex_cep": cep.get("regex"),
        "bandeira_emoji": fl.get("emoji"), "bandeira_png": fl.get("url_png"), "bandeira_svg": fl.get("url_svg"),
        "bandeira_descricao": fl.get("description"),
        "url_google_maps": lk.get("google_maps"), "url_openstreetmap": lk.get("open_street_maps"),
        "csc_id": c.get("id"), "csc_dados": J(c), "qtd_estados": c.get("_qtd_estados"),
        "osm_relation_id": o.get("id"), "osm_wikidata": ot.get("wikidata"), "osm_tags": J(ot),
        "restcountries_dados": J(bruto),
    }


# ----------------------------------------------------------------- carga
def cmd_init(_):
    with psycopg.connect() as conn:
        for s in ("00_migracoes.sql", "01_schema.sql"):
            conn.execute((BASE / "sql" / s).read_text(encoding="utf-8"))
    log.info("Schema aplicado.")


def filtrar(d, paises, key_iso2=lambda k, v: k):
    return d if not paises else {k: v for k, v in d.items() if key_iso2(k, v) in paises}


def cmd_load(a):
    paises = set(a.paises.upper().split(",")) if a.paises else None
    rc = cached("restcountries_v5.json", extract_restcountries, a.refresh)
    todos_iso2 = sorted(i for i in (iso2_de(v) for v in rc.values()) if i)
    rc = filtrar(rc, paises, lambda k, v: iso2_de(v))
    iso2s = sorted(i for i in (iso2_de(v) for v in rc.values()) if i)
    csc = {} if a.sem_csc else extract_csc(iso2s, a.csc_states, a.refresh)
    osm = {} if a.sem_osm else extract_overpass(todos_iso2, a.refresh, somente_cache=not a.com_osm)
    nac = carregar_nacionalidades(a.refresh)

    rows = [montar_linha(v, csc.get(iso2_de(v)), osm.get(iso2_de(v)), escolher_nac(v, nac))
            for v in rc.values() if iso2_de(v)]
    with psycopg.connect() as conn, conn.cursor() as cur:
        for r in rows:
            cols = list(r)
            cur.execute(
                f"INSERT INTO public.tb_pais ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))}) "
                f"ON CONFLICT (cod_iso3) DO UPDATE SET "
                + ",".join(f"{c}=EXCLUDED.{c}" for c in cols if c != "cod_iso3")
                + ", dt_atualizacao=now()", list(r.values()))
        cur.execute("""UPDATE public.tb_pais SET geom_centro =
                       ST_SetSRID(ST_MakePoint(COALESCE(osm_lon,lon), COALESCE(osm_lat,lat)),4326)
                       WHERE COALESCE(osm_lon,lon) IS NOT NULL""")
    pend = [r["cod_iso2"] for r in rows if r["nacionalidade_pt_fonte"] == "pendente"]
    (CACHE / "pendencias_nacionalidade.csv").write_text("iso2\n" + "\n".join(pend))
    por = {}
    for r in rows:
        por[r["nacionalidade_pt_fonte"]] = por.get(r["nacionalidade_pt_fonte"], 0) + 1
    log.info("Carga: %d países; nacionalidade por fonte %s (pendências em cache/pendencias_nacionalidade.csv)", len(rows), por)


def _geom_osm(a):
    paises = set(a.paises.upper().split(",")) if a.paises else None
    with psycopg.connect() as conn:
        rel = {i: r for i, r in conn.execute(
            "SELECT cod_iso2, osm_relation_id FROM public.tb_pais WHERE osm_relation_id IS NOT NULL")}
        if paises:
            rel = {k: v for k, v in rel.items() if k in paises}
    if not rel:
        log.warning("Nenhum país com osm_relation_id: rode o load com o Overpass disponível antes do geom.")
        return
    (CACHE / "osm_relations.json").write_text(json.dumps(rel))
    env = {**os.environ, "SIMPLIFY_TOL": str(a.simplify) if a.simplify is not None else os.getenv("SIMPLIFY_TOL", "0.0005")}
    subprocess.run([sys.executable, str(BASE / "qgis" / "osm_geometrias.py")], check=True, env=env)

    gpkg = CACHE / "paises_osm.gpkg"
    pg = (f"PG:host={os.getenv('PGHOST','localhost')} port={os.getenv('PGPORT','5432')} "
          f"dbname={os.getenv('PGDATABASE','db_msfederacao')} user={os.getenv('PGUSER','postgres')}")
    subprocess.run(["ogr2ogr", "-f", "PostgreSQL", pg, str(gpkg), "paises", "-nln", "public.stg_pais_geom",
                    "-overwrite", "-nlt", "MULTIPOLYGON", "-lco", "GEOMETRY_NAME=geom", "-a_srs", "EPSG:4326"],
                   check=True, env=os.environ)  # senha via PGPASSWORD
    with psycopg.connect() as conn:
        conn.execute("""
            UPDATE public.tb_pais p
               SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(s.geom, 4326)), 3))::geometry(MultiPolygon,4326),
                   area_km2_calc = ST_Area(ST_SetSRID(s.geom, 4326)::geography) / 1e6,
                   dt_atualizacao = now()
              FROM public.stg_pais_geom s WHERE s.cod_iso2 = p.cod_iso2""")
        conn.execute("DROP TABLE IF EXISTS public.stg_pais_geom")
        conn.execute("ANALYZE public.tb_pais")
    log.info("Geometrias carregadas.")


def _geom_ne(a):
    """Geometria dos países pelo Natural Earth 1:10m (um ZIP de ~5 MB; sem Overpass)."""
    z = baixar_naturalearth("ne_10m_admin_0_countries")
    env = {**os.environ, "NE_ZIP": str(z), "NE_SHP": "ne_10m_admin_0_countries.shp",
           "NE_CAMPOS": "ISO_A3_EH:cod_iso3,ISO_A2_EH:cod_iso2",
           "OUT_GPKG": "paises_ne.gpkg", "OUT_LAYER": "paises",
           "SIMPLIFY_TOL": str(a.simplify) if a.simplify is not None else os.getenv("SIMPLIFY_TOL", "0.0005")}
    subprocess.run([sys.executable, str(BASE / "qgis" / "naturalearth_geometrias.py")], check=True, env=env)
    ogr_para_postgis(CACHE / "paises_ne.gpkg", "paises", "public.stg_pais_geom")
    filtro = " AND p.cod_iso2 = ANY(%s)" if a.paises else ""
    par = (sorted(set(a.paises.upper().split(","))),) if a.paises else None
    corpo = """SET geom = ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(s.geom, 4326)), 3))::geometry(MultiPolygon,4326),
                       area_km2_calc = ST_Area(ST_SetSRID(s.geom, 4326)::geography) / 1e6, dt_atualizacao = now()"""
    with psycopg.connect() as conn:
        conn.execute(f"UPDATE public.tb_pais p {corpo} FROM public.stg_pais_geom s WHERE s.cod_iso3 = p.cod_iso3{filtro}", par)
        conn.execute(f"UPDATE public.tb_pais p {corpo} FROM public.stg_pais_geom s "
                     f"WHERE p.geom IS NULL AND s.cod_iso2 = p.cod_iso2{filtro}", par)      # alpha-2 como reserva
        conn.execute("DROP TABLE IF EXISTS public.stg_pais_geom")
        conn.execute("ANALYZE public.tb_pais")
        n, tot = conn.execute("SELECT count(geom), count(*) FROM public.tb_pais").fetchone()
        sem = [r[0] for r in conn.execute("SELECT cod_iso2 FROM public.tb_pais WHERE geom IS NULL ORDER BY 1")]
    log.info("Geometrias (Natural Earth): %d/%d países com geometria. Sem geometria: %s", n, tot, ",".join(sem) or "-")


def cmd_geom(a):
    garantir_srid_4326()
    (_geom_osm if a.fonte_geom == "osm" else _geom_ne)(a)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("comando", choices=["init", "load", "geom", "all"])
    ap.add_argument("--paises", help="lista ISO2 separada por vírgula (teste), ex.: BR,PT,JP")
    ap.add_argument("--csc-states", action="store_true", help="conta estados por país no CSC (+1 chamada/país)")
    ap.add_argument("--refresh", action="store_true", help="ignora o cache local")
    ap.add_argument("--sem-csc", action="store_true", help="não consulta o CountryStateCity")
    ap.add_argument("--com-osm", action="store_true", help="consulta o Overpass no load (padrão: só usa o cache já existente)")
    ap.add_argument("--fonte-geom", choices=["naturalearth", "osm"], default="naturalearth",
                    help="origem das geometrias: naturalearth (padrão, leve e estável) ou osm (Overpass; pesado)")
    ap.add_argument("--sem-osm", action="store_true", help="não consulta o Overpass no load (países ficam sem relação OSM/geometria)")
    ap.add_argument("--simplify", type=float, help="tolerância em graus (0 = sem simplificar)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.comando in ("init", "all"): cmd_init(a)
    if a.comando in ("load", "all"): cmd_load(a)
    if a.comando in ("geom", "all"): cmd_geom(a)


if __name__ == "__main__":
    main()
