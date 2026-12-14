#!/bin/bash
# Converts the downloaded shapefiles of the spatial units to GeoJSON and CSV.
#
# Usage: convert.sh TMP_FOLDER DATA_FOLDER geojson|split
#   geojson  the units that cover the country once: municipalities, settlements, streets...,
#            and the national border
#   split    the units the source used to publish mixed in one layer (ODO, VDV, VLV)
set -euo pipefail

TMP="${1}"
DATA="${2}"
WHAT="${3}"

# convert [--point X_FIELD,Y_FIELD] SOURCE OUTPUT DESCRIPTION [SHORT=FULL...]
#   --point      the geometry is a point made of these two fields of the source (coordinates in
#                the source's reference system) in place of the unit's own geometry, and the CSV
#                gets it as its first two columns, X and Y (longitude, latitude; as in NASLOVI_HS.csv).
#                A unit without the coordinates is kept, without a geometry
#   SOURCE       the zip ${TMP}RPE_*/RPE_SLO_<SOURCE>_<date>.zip, read in place; or the path
#                below TMP_FOLDER of a shapefile that does not come in such a zip
#   OUTPUT       path below DATA_FOLDER without extension; its last part names the GeoJSON layer
#   DESCRIPTION  description of the GeoJSON collection
#   SHORT=FULL   fields to rename: a shapefile cuts field names to 10 characters. The full names
#                are those of GURS's description of the register, docs/Struktura_RPE.xlsx
#                (column IME of the layer SI.GURS.RPE:<LAYER>); the EID_* ones are the same
#                as in the source of the addresses (NASLOVI_HS.csv)
#
# Every field but FEATUREID (the ID again, with a prefix) is kept, in the source's order. The
# output is sorted by them, the first one first, because the source's order of rows changes
# between publications: the first field of a spatial unit is its unique ID. A zip may hold more
# than one layer (the streets without geometry are a layer of their own): all of them go to the
# same output.
function convert() {
	local pointX="" pointY=""
	if [ "$1" = "--point" ]; then
		pointX="${2%%,*}"
		pointY="${2#*,}"
		shift 2
	fi
	local source="$1" output="$2" description="$3"
	shift 3

	local zips=("${TMP}"RPE_*/RPE_SLO_"${source}"_????????.zip)
	local dataset
	if [ -f "${TMP}${source}" ]; then
		zips=("${TMP}${source}")
		dataset="${zips[0]}"
	elif [ "${#zips[@]}" -eq 1 ] && [ -f "${zips[0]}" ]; then
		dataset="/vsizip/${zips[0]}"
	else
		echo "${source}: expected exactly one zip, or that file, in ${TMP}; got: ${zips[*]}" >&2
		exit 1
	fi

	local info
	info=$(ogrinfo -json -so "${dataset}")
	if [ "$(jq '[.layers[] | [.fields[] | [.name, .type]]] | unique | length' <<<"${info}")" -ne 1 ]; then
		echo "${source}: the layers of ${zips[0]} do not have the same fields" >&2
		exit 1
	fi

	local fields="" order="" renamed=0
	local name type full rename
	while read -r name type; do
		[ "${name}" = "FEATUREID" ] && continue
		full="${name}"
		for rename in "$@"; do
			if [ "${rename%%=*}" = "${name}" ]; then
				full="${rename#*=}"
				renamed=$((renamed + 1))
			fi
		done
		order+=", \"${full}\""
		if [ "${type}" = "Date" ]; then
			# as text both formats get the same ISO date; CSV would write 2026/12/31 otherwise
			fields+=", CAST(\"${name}\" AS TEXT) AS \"${full}\""
		else
			fields+=", \"${name}\" AS \"${full}\""
		fi
	done < <(jq -r '.layers[0].fields[] | "\(.name) \(.type)"' <<<"${info}")
	fields="${fields#, }"
	order="${order#, }"
	if [ "${renamed}" -ne "$#" ]; then
		echo "${source}: not all of the fields to rename ($*) are in ${zips[0]}" >&2
		exit 1
	fi

	local geometry="geometry" sourceSrs=()
	if [ -n "${pointX}" ]; then
		local numeric srs
		numeric=$(jq --arg x "${pointX}" --arg y "${pointY}" \
			'[.layers[0].fields[] | select((.name == $x or .name == $y) and (.type == "Real" or .type == "Integer"))] | length' <<<"${info}")
		if [ "${pointX}" = "${pointY}" ] || [ "${numeric}" -ne 2 ]; then
			echo "${source}: no numeric fields ${pointX} and ${pointY} to make the points of in ${zips[0]}" >&2
			exit 1
		fi
		# A point made in SQL carries no reference system: it is the layer's. Its definition is
		# passed on whole, as not every GDAL finds the EPSG code for it
		srs=$(jq -r '.layers[0].geometryFields[0].coordinateSystem.wkt // empty' <<<"${info}")
		if [ -z "${srs}" ]; then
			echo "${source}: ${zips[0]} has no reference system for the points to be in" >&2
			exit 1
		fi
		geometry="MakePoint(\"${pointX}\", \"${pointY}\") AS geometry"
		sourceSrs=(-s_srs "${srs}")
	fi

	local sqlGeometry="" sqlPlain="" layer
	while read -r layer; do
		sqlGeometry+="${sqlGeometry:+ UNION ALL }SELECT ${geometry}, ${fields} FROM \"${layer}\""
		sqlPlain+="${sqlPlain:+ UNION ALL }SELECT ${fields} FROM \"${layer}\""
	done < <(jq -r '.layers[].name' <<<"${info}")
	sqlGeometry+=" ORDER BY ${order}"
	sqlPlain+=" ORDER BY ${order}"

	local target="${DATA}${output}"
	echo "${description}: ${source} -> ${target}.geojson, .csv"
	mkdir -p "$(dirname "${target}")"
	rm -f "${target}.geojson" "${target}.csv"

	ogr2ogr -f "GeoJSON" "${target}.geojson" "${dataset}" \
		-dialect sqlite -sql "${sqlGeometry}" \
		${sourceSrs[@]+"${sourceSrs[@]}"} -t_srs "EPSG:4326" -nln "$(basename "${output}")" \
		-lco RFC7946=YES -lco WRITE_BBOX=YES -lco DESCRIPTION="${description}"

	if [ -n "${pointX}" ]; then
		# 9 significant digits are the 7 decimals of the GeoJSON
		OGR_WKT_PRECISION=9 ogr2ogr -f "CSV" "${target}.csv" "${dataset}" \
			-dialect sqlite -sql "${sqlGeometry}" \
			"${sourceSrs[@]}" -t_srs "EPSG:4326" \
			-lco GEOMETRY=AS_XY -lco WRITE_BOM=YES -lco STRING_QUOTING=IF_NEEDED
	else
		ogr2ogr -f "CSV" "${target}.csv" "${dataset}" \
			-dialect sqlite -sql "${sqlPlain}" \
			-lco WRITE_BOM=YES -lco STRING_QUOTING=IF_NEEDED
	fi
}

case "${WHAT}" in
geojson)
	convert PROSTORSKE_ENOTE_obcine OBCINE "Občine" \
		OZNAKA_MES=OZNAKA_MESTNE_OBCINE
	convert PROSTORSKE_ENOTE_naselja NASELJA "Naselja" \
		EID_NASELJ=EID_NASELJE NAZIV_KRAT=NAZIV_KRATKO EID_UPRAVN=EID_UPRAVNA_ENOTA \
		ULICNI_SIS=ULICNI_SISTEM SESTAVLJEN=SESTAVLJENA_SIFRA
	convert PROSTORSKE_ENOTE_upravne_enote UPRAVNE_ENOTE "Upravne enote" \
		EID_UPRAVN=EID_UPRAVNA_ENOTA
	convert PROSTORSKE_ENOTE_statisticne_regije STATISTICNE_REGIJE "Statistične regije" \
		EID_STATIS=EID_STATISTICNA_REGIJA EID_KOHEZI=EID_KOHEZIJSKA_REGIJA
	convert PROSTORSKE_ENOTE_kohezijske_regije KOHEZIJSKE_REGIJE "Kohezijske regije" \
		EID_KOHEZI=EID_KOHEZIJSKA_REGIJA
	convert PROSTORSKE_ENOTE_postni_okolisi POSTNI_OKOLISI "Poštni okoliši" \
		EID_POSTNI=EID_POSTNI_OKOLIS
	convert PROSTORSKE_ENOTE_solski_okolisi SOLSKI_OKOLISI "Šolski okoliši" \
		EID_SOLSKI=EID_SOLSKI_OKOLIS SESTAVLJEN=SESTAVLJENA_SIFRA
	convert ULICE_ulice ULICE "Ulice" \
		NAZIV_KRAT=NAZIV_KRATKO EID_NASELJ=EID_NASELJE SESTAVLJEN=SESTAVLJENA_SIFRA

	# "Evidenca državne meje", not a part of the register of spatial units: a line for each stretch
	# of the border, with the neighbouring country (SOSED) and its length in metres (L[m])
	convert DRZAVNA_MEJA/EDM-mejna_crta.shp DRZAVNA_MEJA "Državna meja"
	;;
split)
	convert PROSTORSKE_ENOTE_cetrtne_skupnosti CETRTNE_SKUPNOSTI "Četrtne skupnosti" \
		EID_CETRTN=EID_CETRTNA_SKUPNOST SESTAVLJEN=SESTAVLJENA_SIFRA
	convert PROSTORSKE_ENOTE_krajevne_skupnosti KRAJEVNE_SKUPNOSTI "Krajevne skupnosti" \
		EID_KRAJEV=EID_KRAJEVNA_SKUPNOST SESTAVLJEN=SESTAVLJENA_SIFRA
	convert PROSTORSKE_ENOTE_vaske_skupnosti VASKE_SKUPNOSTI "Vaške skupnosti" \
		EID_VASKA_=EID_VASKA_SKUPNOST SESTAVLJEN=SESTAVLJENA_SIFRA

	convert PROSTORSKE_ENOTE_volilne_enote_dz VOLILNE_ENOTE_DZ "Državnozborske volilne enote" \
		EID_VOLILN=EID_VOLILNA_ENOTA_DZ
	convert PROSTORSKE_ENOTE_volilni_okraji VOLILNI_OKRAJI "Državnozborski volilni okraji" \
		EID_VOLILN=EID_VOLILNI_OKRAJ EID_VOLIL0=EID_VOLILNA_ENOTA_DZ SESTAVLJEN=SESTAVLJENA_SIFRA
	# the polling stations twice: the area each one serves, and the place where it is
	# (E_VOLISCA, N_VOLISCA) as a point, with the same fields
	dzVolisca=(EID_DZ_VOL=EID_DZ_VOLISCE EID_VOLILN=EID_VOLILNA_ENOTA_DZ EID_VOLIL0=EID_VOLILNI_OKRAJ
		LOKACIJA_V=LOKACIJA_VOLISCA SESTAVLJEN=SESTAVLJENA_SIFRA)
	convert PROSTORSKE_ENOTE_dz_volisca DZ_VOLISCA "Državnozborska volišča" "${dzVolisca[@]}"
	convert --point E_VOLISCA,N_VOLISCA \
		PROSTORSKE_ENOTE_dz_volisca DZ_VOLISCA_lokacije "Lokacije državnozborskih volišč" "${dzVolisca[@]}"

	convert PROSTORSKE_ENOTE_lokalne_volilne_enote LOKALNE_VOLILNE_ENOTE "Lokalne volilne enote" \
		EID_LOKALN=EID_LOKALNA_VOLILNA_ENOTA SESTAVLJEN=SESTAVLJENA_SIFRA
	lokalnaVolisca=(EID_LOKALN=EID_LOKALNO_VOLISCE LOKACIJA_V=LOKACIJA_VOLISCA SESTAVLJEN=SESTAVLJENA_SIFRA)
	convert PROSTORSKE_ENOTE_lokalna_volisca LOKALNA_VOLISCA "Lokalna volišča" "${lokalnaVolisca[@]}"
	convert --point E_VOLISCA,N_VOLISCA \
		PROSTORSKE_ENOTE_lokalna_volisca LOKALNA_VOLISCA_lokacije "Lokacije lokalnih volišč" "${lokalnaVolisca[@]}"
	;;
*)
	echo "Usage: $0 TMP_FOLDER DATA_FOLDER geojson|split" >&2
	exit 1
	;;
esac
