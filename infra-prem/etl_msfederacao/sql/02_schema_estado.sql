-- tb_estado: subdivisões de 1º nível (ISO 3166-2) vinculadas a tb_pais. Idempotente.
-- Requer 01_schema.sql (tb_pais) aplicado antes.
CREATE TABLE IF NOT EXISTS public.tb_estado (
    id                  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_pais             integer NOT NULL,                 -- hierarquia: país (1) -> estados (N)
    cod_estado          text    NOT NULL,                 -- parte local do ISO 3166-2 (ex.: PE)
    cod_iso3166_2       text    NOT NULL UNIQUE,          -- código completo (ex.: BR-PE)
    nome                text    NOT NULL,
    nome_pt             text,                             -- OSM name:pt -> rótulo pt do Wikidata
    nome_nativo         text,                             -- OSM name (idioma local)
    tipo                text,                             -- CSC: state, province, region...
    adjetivo_gentilico  text,                             -- gentílico do estado, valor único: pernambucano(a), paulista
    adjetivo_gentilico_fonte text,                        -- override | wikidata | pendente
    nivel_admin         smallint,                         -- OSM admin_level
    lat                 numeric(9,6),
    lon                 numeric(9,6),
    osm_lat             numeric(9,6),
    osm_lon             numeric(9,6),
    populacao           bigint,                           -- tag population do OSM (quando existe)
    area_km2_calc       numeric,                          -- calculada sobre a geometria
    csc_id              integer,
    csc_dados           jsonb,
    osm_relation_id     bigint,
    osm_wikidata        text,
    wikidata_qid        text,                             -- QID resolvido (tag OSM ou Natural Earth)
    osm_tags            jsonb,
    fonte_origem        text    NOT NULL,                 -- csc | osm | csc+osm
    geom                geometry(MultiPolygon, 4326),
    geom_centro         geometry(Point, 4326),
    dt_carga            timestamptz NOT NULL DEFAULT now(),
    dt_atualizacao      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_estado_pais    FOREIGN KEY (id_pais) REFERENCES public.tb_pais (id)
                                 ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT uq_estado_pais_cod UNIQUE (id_pais, cod_estado)
);

CREATE INDEX IF NOT EXISTS ix_tb_estado_id_pais     ON public.tb_estado (id_pais);
CREATE INDEX IF NOT EXISTS ix_tb_estado_geom        ON public.tb_estado USING gist (geom);
CREATE INDEX IF NOT EXISTS ix_tb_estado_geom_centro ON public.tb_estado USING gist (geom_centro);

COMMENT ON TABLE public.tb_estado IS 'Estados/províncias (1º nível ISO 3166-2) - CountryStateCity + Overpass/OSM + Wikidata';
COMMENT ON COLUMN public.tb_estado.adjetivo_gentilico IS 'Adjetivo gentílico do estado em PT, convenção masculino(terminação feminina): pernambucano(a). Fonte em adjetivo_gentilico_fonte';
