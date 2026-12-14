SHELL:=/bin/bash
DATAFOLDER = data/
DLFOLDER = $(DATAFOLDER)downloaded/
TMP = $(DATAFOLDER)temp/
DOCFOLDER = docs/
TS = $$(cat $(TMP)timestamp.txt)
TSYYYY = $$(cat $(TMP)timestamp.txt | cut -b 1-4)

all: download hscsv geojson split

.PHONY: download
download:
	mkdir -p $(TMP) || true
	./getSource.sh $(DLFOLDER) $(TMP) $(DOCFOLDER)

.PHONY: hscsv
hscsv:
	rm -rf "$(DATAFOLDER)NASLOVI_HS.csv" || true
	mkdir -p $(DATAFOLDER)

	# https://gdal.org/drivers/vector/csv.html

	OGR_WKT_PRECISION=9 ogr2ogr \
		-s_srs "EPSG:3794" -f "CSV" -oo X_POSSIBLE_NAMES=E -oo Y_POSSIBLE_NAMES=N \
		-t_srs "EPSG:4326" -lco STRING_QUOTING=IF_NEEDED -lco GEOMETRY=AS_XY \
		"$(TMP)HS-full.csv" \
		"$(wildcard $(TMP)RPE_HS/KN_SLO_NASLOVI_HS_naslovi_hs_????????.csv)"

	csvcut -c X,Y,EID_HISNA_STEVILKA,HS_STEVILKA,HS_DODATEK,EID_NASELJE,EID_ULICA,EID_POSTNI_OKOLIS,EID_CETRTNA_SKUPNOST,EID_KRAJEVNA_SKUPNOST,EID_VASKA_SKUPNOST,EID_STAVBA,DATUM_SYS "$(TMP)HS-full.csv" > "$(TMP)HS-cut.csv"

	# The source's row order changes between publications: sort by the unique ID,
	# so that the diff shows the real changes only. Without --no-inference the sort
	# takes minutes, without --blanks values such as "NA" would be emptied.
	csvsort --no-inference --blanks -c EID_HISNA_STEVILKA "$(TMP)HS-cut.csv" > "$(DATAFOLDER)NASLOVI_HS.csv"

	ls -la "$(DATAFOLDER)NASLOVI_HS.csv"

.PHONY: geojson
geojson:
	./convert.sh $(TMP) $(DATAFOLDER) geojson

.PHONY: split
split:
	./convert.sh $(TMP) $(DATAFOLDER) split

.PHONY: clean
clean:
	rm -rf $(TMP)
	rm -rf $(DLFOLDER)

