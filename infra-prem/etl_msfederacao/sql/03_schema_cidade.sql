-- tb_cidade: localidades (cidades/vilas) vinculadas a tb_estado (que se vincula a tb_pais). Idempotente.
-- Requer 01_schema.sql e 02_schema_estado.sql aplicados antes.
-- Fontes: GeoNames (cobertura global), CountryStateCity, Overpass/OSM, Wikidata.
CREATE TABLE IF NOT EXISTS public.tb_cidade (
    id                      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_estado               integer NOT NULL,              -- hierarquia: país -> estado -> cidade
    chave_origem            text    NOT NULL UNIQUE,       -- csc:<id> | gn:<geonameid> | osm:<n|w|r><id> (idempotência da carga)
    nome                    text    NOT NULL,
    nome_pt                 text,
    tipo_localidade         text,                          -- OSM place: city | town | village | municipality
    -- Naturalidade (adjetivo de quem nasceu na cidade; valor único p/ ambos os gêneros)
    naturalidade_pt         text,                          -- ex.: soteropolitano(a), recifense, carioca
    naturalidade_pt_fonte   text,                          -- override | wikidata | pendente
    lat                     numeric(9,6),
    lon                     numeric(9,6),
    osm_lat                 numeric(9,6),
    osm_lon                 numeric(9,6),
    populacao               bigint,
    area_km2_calc           numeric,                       -- só quando há limite poligonal
    csc_id                  integer,
    csc_dados               jsonb,
    osm_tipo                text,                          -- n | w | r (elemento place)
    osm_id                  bigint,
    osm_wikidata            text,
    osm_tags                jsonb,
    osm_relation_id         bigint,                        -- relação de limite administrativo (opcional)
    wikidata_qid            text,                          -- QID resolvido (tag OSM ou GeoNames -> Wikidata P1566)
    geonames_id             bigint,
    geonames_codigo_feature text,                          -- PPL | PPLA.. | PPLC (capital do país) | PPLG ...
    geonames_lat            numeric(9,6),
    geonames_lon            numeric(9,6),
    fuso_horario            text,                          -- IANA (GeoNames), ex.: America/Recife
    metodo_vinculo_estado   text    NOT NULL DEFAULT 'csc', -- csc | nome | espacial | proximidade | centroide | sintetico
    fonte_origem            text    NOT NULL,              -- combinação de csc | osm | geonames (ex.: csc+geonames)
    geom_centro             geometry(Point, 4326),
    geom_limite             geometry(MultiPolygon, 4326),  -- opcional (etapa geom)
    dt_carga                timestamptz NOT NULL DEFAULT now(),
    dt_atualizacao          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_cidade_estado FOREIGN KEY (id_estado) REFERENCES public.tb_estado (id)
                                ON UPDATE CASCADE ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_tb_cidade_id_estado   ON public.tb_cidade (id_estado);
CREATE INDEX IF NOT EXISTS ix_tb_cidade_nome        ON public.tb_cidade (lower(nome));
CREATE INDEX IF NOT EXISTS ix_tb_cidade_wikidata    ON public.tb_cidade (osm_wikidata);
CREATE INDEX IF NOT EXISTS ix_tb_cidade_wikidata_qid ON public.tb_cidade (wikidata_qid);
CREATE INDEX IF NOT EXISTS ix_tb_cidade_geonames_id ON public.tb_cidade (geonames_id);
CREATE INDEX IF NOT EXISTS ix_tb_cidade_geom_centro ON public.tb_cidade USING gist (geom_centro);
CREATE INDEX IF NOT EXISTS ix_tb_cidade_geom_limite ON public.tb_cidade USING gist (geom_limite);

COMMENT ON TABLE  public.tb_cidade IS 'Cidades (GeoNames + CountryStateCity + Overpass/OSM + Wikidata)';
COMMENT ON COLUMN public.tb_cidade.metodo_vinculo_estado IS 'Como a cidade foi vinculada ao estado: csc (hierarquia nativa), nome (admin1 GeoNames), espacial, proximidade, centroide ou sintetico (país sem estados)';
COMMENT ON COLUMN public.tb_cidade.naturalidade_pt IS 'Naturalidade em PT, convenção masculino(terminação feminina): soteropolitano(a). Fonte em naturalidade_pt_fonte';

CREATE OR REPLACE VIEW public.vw_localidade_hierarquia AS
SELECT p.id AS id_pais, p.cod_iso2, COALESCE(p.nome_pt, p.nome_comum) AS pais, p.nacionalidade_pt AS nacionalidade_pais,
       e.id AS id_estado, e.cod_iso3166_2, COALESCE(e.nome_pt, e.nome) AS estado, e.adjetivo_gentilico AS adjetivo_gentilico_estado,
       c.id AS id_cidade, COALESCE(c.nome_pt, c.nome) AS cidade, c.naturalidade_pt AS naturalidade_cidade,
       c.populacao, c.geom_centro
  FROM public.tb_cidade c
  JOIN public.tb_estado e ON e.id = c.id_estado
  JOIN public.tb_pais   p ON p.id = e.id_pais;
