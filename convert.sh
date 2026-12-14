#!/bin/bash
# Converts the downloaded shapefiles of the spatial units to GeoJSON and CSV.
#
# Usage: convert.sh TMP_FOLDER DATA_FOLDER geojson|split
#   geojson  the units that cover the country once: municipalities, settlements, streets...
#   split    the units the source used to publish mixed in one layer (ODO, VDV, VLV)
set -euo pipefail

TMP="${1}"
DATA="${2}"
WHAT="${3}"

# convert SOURCE OUTPUT DESCRIPTION [SHORT=FULL...]
#   SOURCE       the zip ${TMP}RPE_*/RPE_SLO_<SOURCE>_<date>.zip, read in place
#   OUTPUT       path below DATA_FOLDER without extension; its last part names the GeoJSON layer
#   DESCRIPTION  description of the GeoJSON collection
#   SHORT=FULL   fields to rename: a shapefile cuts field names to 10 characters, and for the
#                EID_* ones the full name is known from the source of the addresses (HS.csv)
#
# Every field but FEATUREID (the ID again, with a prefix) is kept, in the source's order. The
# first of them is the unit's unique ID: the output is sorted by it, because the source's order
# of rows changes between publications. A zip may hold more than one layer (the streets without
# geometry are a layer of their own): all of them go to the same output.
function convert() {
	local source="$1" output="$2" description="$3"
	shift 3

	local zips=("${TMP}"RPE_*/RPE_SLO_"${source}"_????????.zip)
	if [ "${#zips[@]}" -ne 1 ] || [ ! -f "${zips[0]}" ]; then
		echo "${source}: expected exactly one zip in ${TMP}, got: ${zips[*]}" >&2
		exit 1
	fi
	local dataset="/vsizip/${zips[0]}"

	local info
	info=$(ogrinfo -json -so "${dataset}")
	if [ "$(jq '[.layers[] | [.fields[] | [.name, .type]]] | unique | length' <<<"${info}")" -ne 1 ]; then
		echo "${source}: the layers of ${zips[0]} do not have the same fields" >&2
		exit 1
	fi

	local fields="" key="" renamed=0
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
		[ -z "${key}" ] && key="${full}"
		if [ "${type}" = "Date" ]; then
			# as text both formats get the same ISO date; CSV would write 2026/12/31 otherwise
			fields+=", CAST(\"${name}\" AS TEXT) AS \"${full}\""
		else
			fields+=", \"${name}\" AS \"${full}\""
		fi
	done < <(jq -r '.layers[0].fields[] | "\(.name) \(.type)"' <<<"${info}")
	fields="${fields#, }"
	if [ "${renamed}" -ne "$#" ]; then
		echo "${source}: not all of the fields to rename ($*) are in ${zips[0]}" >&2
		exit 1
	fi

	local sqlGeometry="" sqlPlain="" layer
	while read -r layer; do
		sqlGeometry+="${sqlGeometry:+ UNION ALL }SELECT geometry, ${fields} FROM \"${layer}\""
		sqlPlain+="${sqlPlain:+ UNION ALL }SELECT ${fields} FROM \"${layer}\""
	done < <(jq -r '.layers[].name' <<<"${info}")
	sqlGeometry+=" ORDER BY \"${key}\""
	sqlPlain+=" ORDER BY \"${key}\""

	local target="${DATA}${output}"
	echo "${description}: ${source} -> ${target}.geojson, .csv"
	mkdir -p "$(dirname "${target}")"
	rm -f "${target}.geojson" "${target}.csv"

	ogr2ogr -f "GeoJSON" "${target}.geojson" "${dataset}" \
		-dialect sqlite -sql "${sqlGeometry}" \
		-t_srs "EPSG:4326" -nln "$(basename "${output}")" \
		-lco RFC7946=YES -lco WRITE_BBOX=YES -lco DESCRIPTION="${description}"

	ogr2ogr -f "CSV" "${target}.csv" "${dataset}" \
		-dialect sqlite -sql "${sqlPlain}" \
		-lco WRITE_BOM=YES -lco STRING_QUOTING=IF_NEEDED
}

case "${WHAT}" in
geojson)
	convert PROSTORSKE_ENOTE_obcine OB "Občine"
	convert PROSTORSKE_ENOTE_naselja NA "Naselja" \
		EID_NASELJ=EID_NASELJE EID_UPRAVN=EID_UPRAVNA_ENOTA
	convert PROSTORSKE_ENOTE_upravne_enote UE "Upravne enote" \
		EID_UPRAVN=EID_UPRAVNA_ENOTA
	convert PROSTORSKE_ENOTE_statisticne_regije SR "Statistične regije" \
		EID_STATIS=EID_STATISTICNA_REGIJA EID_KOHEZI=EID_KOHEZIJSKA_REGIJA
	convert PROSTORSKE_ENOTE_kohezijske_regije KR "Kohezijske regije" \
		EID_KOHEZI=EID_KOHEZIJSKA_REGIJA
	convert PROSTORSKE_ENOTE_postni_okolisi PT "Poštni okoliši" \
		EID_POSTNI=EID_POSTNI_OKOLIS
	convert PROSTORSKE_ENOTE_solski_okolisi SL "Šolski okoliši" \
		EID_SOLSKI=EID_SOLSKI_OKOLIS
	convert ULICE_ulice UL "Ulice" \
		EID_NASELJ=EID_NASELJE
	;;
split)
	convert PROSTORSKE_ENOTE_cetrtne_skupnosti ODO/ODO_CM "Četrtne skupnosti" \
		EID_CETRTN=EID_CETRTNA_SKUPNOST
	convert PROSTORSKE_ENOTE_krajevne_skupnosti ODO/ODO_CK "Krajevne skupnosti" \
		EID_KRAJEV=EID_KRAJEVNA_SKUPNOST
	convert PROSTORSKE_ENOTE_vaske_skupnosti ODO/ODO_CV "Vaške skupnosti" \
		EID_VASKA_=EID_VASKA_SKUPNOST

	convert PROSTORSKE_ENOTE_volilne_enote_dz VDV/VDV_VE "Državnozborske volilne enote" \
		EID_VOLILN=EID_VOLILNA_ENOTA_DZ
	convert PROSTORSKE_ENOTE_volilni_okraji VDV/VDV_VO "Državnozborski volilni okraji" \
		EID_VOLILN=EID_VOLILNI_OKRAJ EID_VOLIL0=EID_VOLILNA_ENOTA_DZ
	convert PROSTORSKE_ENOTE_dz_volisca VDV/VDV_VD "Državnozborska volišča" \
		EID_DZ_VOL=EID_DZ_VOLISCE EID_VOLILN=EID_VOLILNA_ENOTA_DZ EID_VOLIL0=EID_VOLILNI_OKRAJ

	convert PROSTORSKE_ENOTE_lokalne_volilne_enote VLV/VLV_LE "Lokalne volilne enote" \
		EID_LOKALN=EID_LOKALNA_VOLILNA_ENOTA
	convert PROSTORSKE_ENOTE_lokalna_volisca VLV/VLV_LV "Lokalna volišča" \
		EID_LOKALN=EID_LOKALNO_VOLISCE
	;;
*)
	echo "Usage: $0 TMP_FOLDER DATA_FOLDER geojson|split" >&2
	exit 1
	;;
esac
