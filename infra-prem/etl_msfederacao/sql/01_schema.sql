-- Schema da tabela tb_pais (db_msfederacao) - idempotente
CREATE EXTENSION IF NOT EXISTS postgis;

-- Garante o SRID 4326 em spatial_ref_sys (necessário p/ ogr2ogr e p/ cast geography; alguns bancos vêm sem ele)
INSERT INTO public.spatial_ref_sys (srid, auth_name, auth_srid, srtext, proj4text)
SELECT 4326, 'EPSG', 4326,
       'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],PRIMEM["Greenwich",0,AUTHORITY["EPSG","8901"]],UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]],AUTHORITY["EPSG","4326"]]',
       '+proj=longlat +datum=WGS84 +no_defs'
 WHERE NOT EXISTS (SELECT 1 FROM public.spatial_ref_sys WHERE srid = 4326);

CREATE TABLE IF NOT EXISTS public.tb_pais (
    id                      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Códigos
    cod_iso2                char(2)  NOT NULL UNIQUE,
    cod_iso3                char(3)  NOT NULL UNIQUE,
    cod_iso_numerico        char(3),
    cod_ioc                 char(3),
    cod_fifa                char(3),
    -- Nomes
    nome_comum              text     NOT NULL,
    nome_oficial            text,
    nome_pt                 text,
    nome_oficial_pt         text,
    nomes_nativos           jsonb,
    nomes_alternativos      text[],
    traducoes               jsonb,
    -- Nacionalidade (gentílico)
    nacionalidade_pt        text,            -- valor único p/ ambos os gêneros (ex.: brasileiro(a), português(esa), canadense)
    nacionalidade_pt_fonte  text,            -- override | restcountries | wikidata | pendente
    -- Situação política / classificação
    independente            boolean,
    membro_onu              boolean,
    status_oficial          text,                  -- ISO 3166-1: official | user_assigned
    dependente              boolean,               -- território dependente de outro país
    tipo_dependencia        text,                  -- ex.: overseas_territory, crown_dependency
    pais_soberano_iso2      char(2),               -- país soberano do qual depende (quando dependente)
    regiao                  text,
    sub_regiao              text,
    continentes             text[],
    -- Localização / dados gerais
    capital                 text[],
    capital_lat             numeric(9,6),
    capital_lon             numeric(9,6),
    lat                     numeric(9,6),
    lon                     numeric(9,6),
    osm_lat                 numeric(9,6),
    osm_lon                 numeric(9,6),
    sem_litoral             boolean,
    fronteiras              text[],
    area_km2                numeric,
    area_km2_calc           numeric,         -- calculada sobre a geometria OSM
    populacao               bigint,
    gini                    jsonb,
    tld                     text[],
    ddi                     text,
    ddi_csc                 text,
    moedas                  jsonb,
    idiomas                 jsonb,
    fusos_horarios          text[],
    lado_transito           text,
    sinais_veiculo          text[],
    inicio_semana           text,
    formato_cep             text,
    regex_cep               text,
    -- Mídia
    bandeira_emoji          text,
    bandeira_png            text,
    bandeira_svg            text,
    bandeira_descricao      text,
    url_google_maps         text,
    url_openstreetmap       text,
    -- CountryStateCity
    csc_id                  integer,
    csc_dados               jsonb,
    qtd_estados             integer,
    -- Overpass / OSM
    osm_relation_id         bigint,
    osm_wikidata            text,
    osm_tags                jsonb,
    -- Payload completo da REST Countries v5 (todos os campos, exceto traduções que ficam em traducoes)
    restcountries_dados     jsonb,
    -- Geometrias
    geom                    geometry(MultiPolygon, 4326),
    geom_centro             geometry(Point, 4326),
    -- Auditoria
    dt_carga                timestamptz NOT NULL DEFAULT now(),
    dt_atualizacao          timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_tb_pais_geom        ON public.tb_pais USING gist (geom);
CREATE INDEX IF NOT EXISTS ix_tb_pais_geom_centro ON public.tb_pais USING gist (geom_centro);
CREATE INDEX IF NOT EXISTS ix_tb_pais_regiao      ON public.tb_pais (regiao, sub_regiao);

COMMENT ON TABLE  public.tb_pais IS 'Países do mundo (REST Countries v5 + CountryStateCity + Overpass/OSM + Wikidata)';
COMMENT ON COLUMN public.tb_pais.nacionalidade_pt IS 'Nacionalidade em PT, convenção masculino(terminação feminina): brasileiro(a). Fonte em nacionalidade_pt_fonte';
