-- Migrações idempotentes (aplicadas antes dos schemas por todos os comandos init):
--  1) renomeia as PKs id_pais / id_estado / id_cidade para "id" (só se existirem com o nome antigo);
--  2) nacionalidade/naturalidade em campo único (remove colunas de gênero);
--  3) tb_estado: coluna do gentílico do estado = adjetivo_gentilico (renomeia naturalidade_pt, se existir);
--  4) tb_cidade: colunas GeoNames/Wikidata/vínculo de estado (bancos criados antes do GeoNames).
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES ('tb_pais','id_pais'), ('tb_estado','id_estado'), ('tb_cidade','id_cidade')) v(t, c) LOOP
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = r.t AND column_name = r.c)
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = r.t AND column_name = 'id') THEN
      EXECUTE format('ALTER TABLE public.%I RENAME COLUMN %I TO id', r.t, r.c);
    END IF;
  END LOOP;
END $$;

-- Nacionalidade/naturalidade em campo único, sem distinção de gênero:
-- remove colunas de feminino e de nacionalidade EN/FR (idempotente).
-- A view depende de naturalidade_pt_fem; é recriada em 03_schema_cidade.sql.
DROP VIEW IF EXISTS public.vw_localidade_hierarquia;
ALTER TABLE IF EXISTS public.tb_pais
    DROP COLUMN IF EXISTS nacionalidade_pt_fem,
    DROP COLUMN IF EXISTS nacionalidade_en,
    DROP COLUMN IF EXISTS nacionalidade_fr;
ALTER TABLE IF EXISTS public.tb_cidade
    DROP COLUMN IF EXISTS naturalidade_pt_fem;

-- tb_estado: naturalidade_pt -> adjetivo_gentilico (rename idempotente) e criação para bancos antigos
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES ('naturalidade_pt','adjetivo_gentilico'),
                                 ('naturalidade_pt_fonte','adjetivo_gentilico_fonte')) v(velho, novo) LOOP
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'tb_estado' AND column_name = r.velho)
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = 'tb_estado' AND column_name = r.novo) THEN
      EXECUTE format('ALTER TABLE public.tb_estado RENAME COLUMN %I TO %I', r.velho, r.novo);
    END IF;
  END LOOP;
END $$;
ALTER TABLE IF EXISTS public.tb_estado
    ADD COLUMN IF NOT EXISTS adjetivo_gentilico       text,
    ADD COLUMN IF NOT EXISTS adjetivo_gentilico_fonte text;

-- tb_cidade: colunas da fonte GeoNames (para bancos criados antes dela)
ALTER TABLE IF EXISTS public.tb_cidade
    ADD COLUMN IF NOT EXISTS wikidata_qid            text,
    ADD COLUMN IF NOT EXISTS geonames_id             bigint,
    ADD COLUMN IF NOT EXISTS geonames_codigo_feature text,
    ADD COLUMN IF NOT EXISTS geonames_lat            numeric(9,6),
    ADD COLUMN IF NOT EXISTS geonames_lon            numeric(9,6),
    ADD COLUMN IF NOT EXISTS fuso_horario            text,
    ADD COLUMN IF NOT EXISTS metodo_vinculo_estado   text NOT NULL DEFAULT 'csc';

-- tb_pais: migração para a REST Countries v5 (sem brasão; com dependência e payload completo)
ALTER TABLE IF EXISTS public.tb_pais
    DROP COLUMN IF EXISTS brasao_png,
    DROP COLUMN IF EXISTS brasao_svg,
    ADD COLUMN IF NOT EXISTS dependente          boolean,
    ADD COLUMN IF NOT EXISTS tipo_dependencia    text,
    ADD COLUMN IF NOT EXISTS pais_soberano_iso2  char(2),
    ADD COLUMN IF NOT EXISTS restcountries_dados jsonb;

-- tb_estado: QID do Wikidata resolvido (OSM ou Natural Earth)
ALTER TABLE IF EXISTS public.tb_estado ADD COLUMN IF NOT EXISTS wikidata_qid text;
