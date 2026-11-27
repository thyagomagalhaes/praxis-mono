-- territorializacao.tb_pais definição
-- Drop table
-- DROP TABLE territorializacao.tb_pais;

create table territorializacao.tb_pais (
	id uuid default uuidv7() not null,
	codigo_pais_onu int2 not null,
	sigla_pais_alfa2 bpchar(2) null,
	sigla_pais_alfa3 bpchar(3) null,
	nome_pais_pt text not null,
	codigo_regiao_onu int2 null,
	nome_regiao_onu text null,
	codigo_subregiao_onu int2 null,
	nome_subregiao_onu text null,
	codigo_regiao_intermediaria_onu int2 null,
	nome_regiao_intermediaria_onu text null,
	geometria_pais territorializacao.geometry(multipolygon,4326) null,
	origem_geometria_pais text null,
	data_carga_pipeline_etl_pais timestamptz default now() not null,
	/*keys*/
	constraint tb_pais_co_m49_not_null not null codigo_pais_onu,
	constraint tb_pais_dt_carga_not_null not null data_carga_pipeline_etl_pais,
	constraint tb_pais_id_not_null not null id,
	constraint tb_pais_no_pais_not_null not null nome_pais_pt,
	constraint tb_pais_pkey primary key (id),
	constraint uq_tb_pais_codigo_pais_onu unique (codigo_pais_onu)
);

/*Indexes*/
create index ix_tb_pais_geometria_pais on territorializacao.tb_pais using gist (geometria_pais);
create unique index ux_tb_pais_sigla_pais_alfa2 on territorializacao.tb_pais using btree (sigla_pais_alfa2) where (sigla_pais_alfa2 is not null);

