-- territorializacao.tb_bairro definição
-- Drop table
-- DROP TABLE territorializacao.tb_bairro;

create table territorializacao.tb_bairro (
	id uuid default uuidv7() not null,
	id_municipio uuid not null,
	codigo_bairro_ibge int8 not null,
	nome_bairro_ibge text not null,
	codigo_municipio_ibge int4 not null,
	codigo_distrito_ibge int8 null,
	nome_distrito_ibge text null,
	codigo_subdistrito_ibge int8 null,
	nome_subdistrito_ibge text null,
	codigo_concentracao_urbana_ibge text null,
	nome_concentracao_urbana_ibge text null,
	area_km2_ibge numeric(14, 4) null,
	geometria_bairro territorializacao.geometry(multipolygon,4326) null,
	origem_geometria_bairro text null,
	data_carga_pipeline_etl_bairro timestamptz default now() not null,
	/*keys*/
	constraint ck_tb_bairro_codigo_municipio_ibge check (((codigo_bairro_ibge / 1000) = codigo_municipio_ibge)),
	constraint tb_bairro_co_bairro_not_null not null codigo_bairro_ibge,
	constraint tb_bairro_co_municipio_not_null not null codigo_municipio_ibge,
	constraint tb_bairro_dt_carga_not_null not null data_carga_pipeline_etl_bairro,
	constraint tb_bairro_id_municipio_not_null not null id_municipio,
	constraint tb_bairro_id_not_null not null id,
	constraint tb_bairro_no_bairro_not_null not null nome_bairro_ibge,
	constraint tb_bairro_pkey primary key (id),
	constraint uq_tb_bairro_codigo_bairro_ibge unique (codigo_bairro_ibge),
	constraint fk_tb_bairro_tb_municipio foreign key (id_municipio) references territorializacao.tb_municipio(id) on
delete
    restrict on
    update
        cascade
);

/*indexes*/
create index ix_tb_bairro_codigo_municipio_ibge on territorializacao.tb_bairro using btree (codigo_municipio_ibge);
create index ix_tb_bairro_geometria_bairro on territorializacao.tb_bairro using gist (geometria_bairro);
create index ix_tb_bairro_id_municipio on territorializacao.tb_bairro using btree (id_municipio);

