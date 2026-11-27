-- territorializacao.tb_municipio definição
-- Drop table
-- DROP TABLE territorializacao.tb_municipio;

create table territorializacao.tb_municipio (
	id uuid default uuidv7() not null,
	id_estado uuid not null,
	codigo_municipio_ibge int4 not null,
	nome_municipio_ibge text not null,
	codigo_estado_ibge int2 not null,
	codigo_microrregiao_ibge int4 null,
	nome_microrregiao_ibge text null,
	codigo_mesorregiao_ibge int4 null,
	nome_mesorregiao_ibge text null,
	codigo_regiao_imediata_ibge int4 null,
	nome_regiao_imediata_ibge text null,
	codigo_regiao_intermediaria_ibge int4 null,
	nome_regiao_intermediaria_ibge text null,
	geometria_municipio territorializacao.geometry(multipolygon,4326) null,
	origem_geometria_municipio text null,
	data_carga_pipeline_etl_municipio timestamptz default now() not null,
	/*keys*/
	constraint ck_tb_municipio_codigo_estado_ibge check (((codigo_municipio_ibge / 100000) = codigo_estado_ibge)),
	constraint tb_municipio_co_municipio_not_null not null codigo_municipio_ibge,
	constraint tb_municipio_co_uf_not_null not null codigo_estado_ibge,
	constraint tb_municipio_dt_carga_not_null not null data_carga_pipeline_etl_municipio,
	constraint tb_municipio_id_estado_not_null not null id_estado,
	constraint tb_municipio_id_not_null not null id,
	constraint tb_municipio_no_municipio_not_null not null nome_municipio_ibge,
	constraint tb_municipio_pkey primary key (id),
	constraint uq_tb_municipio_codigo_municipio_ibge unique (codigo_municipio_ibge),
	constraint fk_tb_municipio_tb_estado foreign key (id_estado) references territorializacao.tb_estado(id) on
delete
    restrict on
    update
        cascade
);

/*indexes*/

create index ix_tb_municipio_codigo_estado_ibge on territorializacao.tb_municipio using btree (codigo_estado_ibge);
create index ix_tb_municipio_geometria_municipio on territorializacao.tb_municipio using gist (geometria_municipio);
create index ix_tb_municipio_id_estado on territorializacao.tb_municipio using btree (id_estado);
