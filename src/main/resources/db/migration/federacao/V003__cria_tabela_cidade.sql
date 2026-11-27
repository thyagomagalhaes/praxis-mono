-- federacao.tb_cidade definição
-- Drop table
-- DROP TABLE federacao.tb_cidade;

create table federacao.tb_cidade (
	id uuid default uuidv7() not null,
	id_estado uuid not null,
	chave_origem text not null,
	nome text not null,
	nome_pt text null,
	tipo_localidade text null,
	naturalidade_pt text null,
-- Naturalidade em PT, convenção masculino(terminação feminina): soteropolitano(a). Fonte em naturalidade_pt_fonte
naturalidade_pt_fonte text null,
	lat numeric(9, 6) null,
	lon numeric(9, 6) null,
	osm_lat numeric(9, 6) null,
	osm_lon numeric(9, 6) null,
	populacao int8 null,
	area_km2_calc numeric null,
	csc_id int4 null,
	csc_dados jsonb null,
	osm_tipo text null,
	osm_id int8 null,
	osm_wikidata text null,
	osm_tags jsonb null,
	osm_relation_id int8 null,
	wikidata_qid text null,
	geonames_id int8 null,
	geonames_codigo_feature text null,
	geonames_lat numeric(9, 6) null,
	geonames_lon numeric(9, 6) null,
	fuso_horario text null,
	metodo_vinculo_estado text default 'csc'::text not null,
-- Como a cidade foi vinculada ao estado: csc (hierarquia nativa), nome (admin1 GeoNames), espacial, proximidade, centroide ou sintetico (país sem estados)
fonte_origem text not null,
	geom_centro federacao.geometry(point,
4326) null,
	geom_limite federacao.geometry(multipolygon,
4326) null,
	dt_carga timestamptz default now() not null,
	dt_atualizacao timestamptz default now() not null,
	/* keys */
	constraint tb_cidade_chave_origem_key unique (chave_origem),
	constraint tb_cidade_chave_origem_not_null not null chave_origem,
	constraint tb_cidade_dt_atualizacao_not_null not null dt_atualizacao,
	constraint tb_cidade_dt_carga_not_null not null dt_carga,
	constraint tb_cidade_fonte_origem_not_null not null fonte_origem,
	constraint tb_cidade_id_estado_not_null not null id_estado,
	constraint tb_cidade_id_uuid_not_null not null id,
	constraint tb_cidade_metodo_vinculo_estado_not_null not null metodo_vinculo_estado,
	constraint tb_cidade_nome_not_null not null nome,
	constraint tb_cidade_pkey primary key (id),
	constraint fk_cidade_estado foreign key (id_estado) references federacao.tb_estado(id) on
delete
    restrict on
    update
        cascade
);


comment on
table federacao.tb_cidade is 'Cidades (GeoNames + CountryStateCity + Overpass/OSM + Wikidata)';

comment on
column federacao.tb_cidade.naturalidade_pt is 'Naturalidade em PT, convenção masculino(terminação feminina): soteropolitano(a). Fonte em naturalidade_pt_fonte';

comment on
column federacao.tb_cidade.metodo_vinculo_estado is 'Como a cidade foi vinculada ao estado: csc (hierarquia nativa), nome (admin1 GeoNames), espacial, proximidade, centroide ou sintetico (país sem estados)';


/*Indexes*/

create index ix_tb_cidade_geom_centro on federacao.tb_cidade using gist (geom_centro);
create index ix_tb_cidade_geom_limite on federacao.tb_cidade using gist (geom_limite);
create index ix_tb_cidade_geonames_id on federacao.tb_cidade using btree (geonames_id);
create index ix_tb_cidade_id_estado on federacao.tb_cidade using btree (id_estado);
create index ix_tb_cidade_nome on federacao.tb_cidade using btree (lower(nome));
create index ix_tb_cidade_wikidata on federacao.tb_cidade using btree (osm_wikidata);
create index ix_tb_cidade_wikidata_qid on federacao.tb_cidade using btree (wikidata_qid);


