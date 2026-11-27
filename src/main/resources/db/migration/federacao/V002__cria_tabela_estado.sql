-- federacao.tb_estado definição
-- Drop table
-- DROP TABLE federacao.tb_estado;

create table federacao.tb_estado (
	id uuid default uuidv7() not null,
	id_pais uuid not null,
	cod_estado text not null,
	cod_iso3166_2 text not null,
	nome text not null,
	nome_pt text null,
	nome_nativo text null,
	tipo text null,
	adjetivo_gentilico text null,
-- Adjetivo gentílico do estado em PT, convenção masculino(terminação feminina): pernambucano(a). Fonte em adjetivo_gentilico_fonte
adjetivo_gentilico_fonte text null,
	nivel_admin int2 null,
	lat numeric(9, 6) null,
	lon numeric(9, 6) null,
	osm_lat numeric(9, 6) null,
	osm_lon numeric(9, 6) null,
	populacao int8 null,
	area_km2_calc numeric null,
	csc_id int4 null,
	csc_dados jsonb null,
	osm_relation_id int8 null,
	osm_wikidata text null,
	osm_tags jsonb null,
	fonte_origem text not null,
	geom federacao.geometry(multipolygon,
4326) null,
	geom_centro federacao.geometry(point,
4326) null,
	dt_carga timestamptz default now() not null,
	dt_atualizacao timestamptz default now() not null,
	wikidata_qid text null,
	/* keys */
	constraint tb_estado_cod_estado_not_null not null cod_estado,
	constraint tb_estado_cod_iso3166_2_key unique (cod_iso3166_2),
	constraint tb_estado_cod_iso3166_2_not_null not null cod_iso3166_2,
	constraint tb_estado_dt_atualizacao_not_null not null dt_atualizacao,
	constraint tb_estado_dt_carga_not_null not null dt_carga,
	constraint tb_estado_fonte_origem_not_null not null fonte_origem,
	constraint tb_estado_id_pais_not_null not null id_pais,
	constraint tb_estado_id_uuid_not_null not null id,
	constraint tb_estado_nome_not_null not null nome,
	constraint tb_estado_pkey primary key (id),
	constraint uq_estado_pais_cod unique (id_pais, cod_estado),
	constraint fk_estado_pais foreign key (id_pais) references federacao.tb_pais(id) on
delete
    restrict on
    update
        cascade
);


comment on
table federacao.tb_estado is 'Estados/províncias (1º nível ISO 3166-2) - CountryStateCity + Overpass/OSM + Wikidata';
-- Column comments

comment on
column federacao.tb_estado.adjetivo_gentilico is 'Adjetivo gentílico do estado em PT, convenção masculino(terminação feminina): pernambucano(a). Fonte em adjetivo_gentilico_fonte';



/*Indexes*/

create index ix_tb_estado_geom on federacao.tb_estado using gist (geom);
create index ix_tb_estado_geom_centro on federacao.tb_estado using gist (geom_centro);
create index ix_tb_estado_id_pais on federacao.tb_estado using btree (id_pais);

