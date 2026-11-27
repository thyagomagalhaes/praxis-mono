-- federacao.tb_pais definição
-- Drop table
-- DROP TABLE federacao.tb_pais;

create table federacao.tb_pais (
	id uuid default uuidv7() not null,
	cod_iso2 bpchar(2) not null,
	cod_iso3 bpchar(3) not null,
	cod_iso_numerico bpchar(3) null,
	cod_ioc bpchar(3) null,
	cod_fifa bpchar(3) null,
	nome_comum text not null,
	nome_oficial text null,
	nome_pt text null,
	nome_oficial_pt text null,
	nomes_nativos jsonb null,
	nomes_alternativos _text null,
	traducoes jsonb null,
	nacionalidade_pt text null,
-- Nacionalidade em PT, convenção masculino(terminação feminina): brasileiro(a). Fonte em nacionalidade_pt_fonte
nacionalidade_pt_fonte text null,
	independente bool null,
	membro_onu bool null,
	status_oficial text null,
	regiao text null,
	sub_regiao text null,
	continentes _text null,
	capital _text null,
	capital_lat numeric(9, 6) null,
	capital_lon numeric(9, 6) null,
	lat numeric(9, 6) null,
	lon numeric(9, 6) null,
	osm_lat numeric(9, 6) null,
	osm_lon numeric(9, 6) null,
	sem_litoral bool null,
	fronteiras _text null,
	area_km2 numeric null,
	area_km2_calc numeric null,
	populacao int8 null,
	gini jsonb null,
	tld _text null,
	ddi text null,
	ddi_csc text null,
	moedas jsonb null,
	idiomas jsonb null,
	fusos_horarios _text null,
	lado_transito text null,
	sinais_veiculo _text null,
	inicio_semana text null,
	formato_cep text null,
	regex_cep text null,
	bandeira_emoji text null,
	bandeira_png text null,
	bandeira_svg text null,
	bandeira_descricao text null,
	url_google_maps text null,
	url_openstreetmap text null,
	csc_id int4 null,
	csc_dados jsonb null,
	qtd_estados int4 null,
	osm_relation_id int8 null,
	osm_wikidata text null,
	osm_tags jsonb null,
	geom federacao.geometry(multipolygon,
4326) null,
	geom_centro federacao.geometry(point,
4326) null,
	dt_carga timestamptz default now() not null,
	dt_atualizacao timestamptz default now() not null,
	dependente bool null,
	tipo_dependencia text null,
	pais_soberano_iso2 bpchar(2) null,
	restcountries_dados jsonb null,
	/*Keys*/
	constraint tb_pais_cod_iso2_key unique (cod_iso2),
	constraint tb_pais_cod_iso2_not_null not null cod_iso2,
	constraint tb_pais_cod_iso3_key unique (cod_iso3),
	constraint tb_pais_cod_iso3_not_null not null cod_iso3,
	constraint tb_pais_dt_atualizacao_not_null not null dt_atualizacao,
	constraint tb_pais_dt_carga_not_null not null dt_carga,
	constraint tb_pais_id_uuid_not_null not null id,
	constraint tb_pais_nome_comum_not_null not null nome_comum,
	constraint tb_pais_pkey primary key (id)
);


comment on
table federacao.tb_pais is 'Países do mundo (REST Countries v5 + CountryStateCity + Overpass/OSM + Wikidata)';
-- Column comments

comment on
column federacao.tb_pais.nacionalidade_pt is 'Nacionalidade em PT, convenção masculino(terminação feminina): brasileiro(a). Fonte em nacionalidade_pt_fonte';


--
-- Criando INDEX da tabela
-- 

create index ix_tb_pais_geom on federacao.tb_pais using gist (geom);
create index ix_tb_pais_geom_centro on federacao.tb_pais using gist (geom_centro);
create index ix_tb_pais_regiao on federacao.tb_pais using btree (regiao,sub_regiao);

