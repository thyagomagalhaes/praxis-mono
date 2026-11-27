-- territorializacao.tb_estado definição
-- Drop table
-- DROP TABLE territorializacao.tb_estado;

create table territorializacao.tb_estado (
	id uuid default uuidv7() not null,
	id_pais uuid not null,
	codigo_estado_ibge int2 not null,
	sigla_estado bpchar(2) not null,
	nome_estado text not null,
	codigo_pais_onu int2 default 76 not null,
	codigo_regiao_ibge int2 not null,
	sigla_regiao varchar(2) null,
	nome_regiao text not null,
	geometria_estado territorializacao.geometry(multipolygon,4326) null,
	origem_geometria_estado text null,
	data_carga_pipeline_etl_estado timestamptz default now() not null,
	/*keys*/
	constraint tb_estado_co_pais_m49_not_null not null codigo_pais_onu,
	constraint tb_estado_co_regiao_not_null not null codigo_regiao_ibge,
	constraint tb_estado_co_uf_not_null not null codigo_estado_ibge,
	constraint tb_estado_dt_carga_not_null not null data_carga_pipeline_etl_estado,
	constraint tb_estado_id_not_null not null id,
	constraint tb_estado_id_pais_not_null not null id_pais,
	constraint tb_estado_no_estado_not_null not null nome_estado,
	constraint tb_estado_no_regiao_not_null not null nome_regiao,
	constraint tb_estado_pkey primary key (id),
	constraint tb_estado_sg_uf_not_null not null sigla_estado,
	constraint uq_tb_estado_codigo_estado_ibge unique (codigo_estado_ibge),
	constraint uq_tb_estado_sigla_estado unique (sigla_estado),
	constraint fk_tb_estado_tb_pais foreign key (id_pais) references territorializacao.tb_pais(id) on
delete
    restrict on
    update
        cascade
);


/*Indexes*/
create index ix_tb_estado_codigo_pais_onu on territorializacao.tb_estado using btree (codigo_pais_onu);
create index ix_tb_estado_codigo_regiao_ibge on territorializacao.tb_estado using btree (codigo_regiao_ibge);
create index ix_tb_estado_geometria_estado on territorializacao.tb_estado using gist (geometria_estado);
create index ix_tb_estado_id_pais on territorializacao.tb_estado using btree (id_pais);
