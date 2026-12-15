#!/bin/bash
set -e
DownloadDest="${1}"
TempDest="${2}"
DocsDest="${3:-}"
# minutes: a download is reused for a day
maxAge=1440

SEDCMD="sed"
STATCMD="stat"
unameOut="$(uname -s)"
case "${unameOut}" in
Linux*) machine=Linux ;;
Darwin*)
	machine="Mac"
	SEDCMD="gsed"
	STATCMD="gstat"
	;;
CYGWIN*) machine=Cygwin ;;
MINGW*) machine=MinGw ;;
*) machine="UNKNOWN:${unameOut};" ;;
esac
echo Running on: "${machine}", using $SEDCMD and $STATCMD commands

# The official JGP service. It answers 407 to curl's default User-Agent, and
# since November 2026 it answers Slovenian IP addresses only.
ServiceOrigin="https://ipi.eprostor.gov.si"
UserAgent="gurs-rpe"

# Optional reverse proxy on a Slovenian address that stands in for the service,
# for running anywhere else (e.g. on GitHub's runners). Environment only, so
# that the password never appears on a command line:
#   EPROSTOR_PROXY_URL       the proxy's origin, e.g. https://proxy.example.org
#   EPROSTOR_PROXY_USER      \ HTTP basic-auth login for the proxy,
#   EPROSTOR_PROXY_PASSWORD  / sent to the proxy and to nothing else
# Unset: the service is asked directly and no credentials are sent.
ProxyOrigin="$(printf '%s' "${EPROSTOR_PROXY_URL:-}" | tr -d '[:space:]')"
ProxyOrigin="${ProxyOrigin%/}"
if [ -n "${ProxyOrigin}" ]; then
	proxyOriginRe='^https?://[^/?#@]+$'
	if ! [[ "${ProxyOrigin}" =~ ${proxyOriginRe} ]]; then
		# the value is not echoed: it usually comes from a secret
		echo "EPROSTOR_PROXY_URL: want an origin such as https://proxy.example.org, without path, query or credentials" >&2
		exit 1
	fi
	echo "Using the reverse proxy from EPROSTOR_PROXY_URL in place of ${ServiceOrigin}"
fi

# curl config holding the proxy's login, for curl to read from stdin
function proxyAuthConfig() {
	printf 'user = "'
	printf '%s' "${EPROSTOR_PROXY_USER:-}:${EPROSTOR_PROXY_PASSWORD:-}" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
	printf '"\n'
}

# curl for the JGP service: jgpCurl URL [curl options...]
# With a proxy configured, a URL on the service's host is requested from the
# proxy instead, with the proxy's login. That covers the download URL the
# service hands out too, which names the service's own host (with ":443").
# Any other URL is requested as it is and never sees that login.
function jgpCurl() {
	local url="$1"
	shift
	local proxied=""
	local rest
	if [ -n "${ProxyOrigin}" ]; then
		case "${url}" in
		"${ServiceOrigin}:443/"*)
			rest=${url#"${ServiceOrigin}:443"}
			url="${ProxyOrigin}${rest}"
			proxied=1
			;;
		"${ServiceOrigin}/"*)
			rest=${url#"${ServiceOrigin}"}
			url="${ProxyOrigin}${rest}"
			proxied=1
			;;
		esac
	fi

	if [ -n "${proxied}" ] && [ -n "${EPROSTOR_PROXY_USER:-}${EPROSTOR_PROXY_PASSWORD:-}" ]; then
		proxyAuthConfig | curl --config - --user-agent "${UserAgent}" "$@" "${url}"
	else
		curl --user-agent "${UserAgent}" "$@" "${url}"
	fi
}

# The service's API, below a group of its data: the answer names the URL to download from.
# Pass the group's numeric id, the path below the group and the name to save as.
function downloadFromGroup() {
	mkdir -p "${DownloadDest}"
	echo "Downloading ${DownloadDest}$3..."
	local response urlWithToken
	response=$(jgpCurl \
		"${ServiceOrigin}/jgp-service-api/display-views/groups/$1/$2" \
		--compressed \
		--fail \
		--progress-bar) || {
		echo "Failed to get the download URL of $3" >&2
		echo "  (401: check EPROSTOR_PROXY_USER / EPROSTOR_PROXY_PASSWORD; 403: the service answers Slovenian IP addresses only, set EPROSTOR_PROXY_URL)" >&2
		exit 1
	}
	urlWithToken=$(jq -r '.url // empty' <<<"${response}")
	if [ -z "${urlWithToken}" ]; then
		echo "No download URL for $3 in the service's answer" >&2
		exit 1
	fi

	echo "urlWithToken: $urlWithToken"
	jgpCurl "$urlWithToken" \
		--compressed \
		--output "${DownloadDest}$3" \
		--fail \
		--progress-bar || (echo "Failed to download $3" && exit 1)
}

# a product the service puts together for the whole country:
# pass numeric group and product ids and name as parameter
function downloadFile() {
	downloadFromGroup "$1" "composite-products/$2/file?filterParam=DRZAVA&filterValue=1" "$3"
}

# a file the service offers as it is: pass numeric group and file ids and name as parameter
function downloadStaticFile() {
	downloadFromGroup "$1" "files/$2" "$3"
}

# The documents GURS publishes next to the data. They are kept in git, so that a change of
# any of them shows up in the update just like a change of the data.
#   RPE/Struktura_RPE.xlsx        the fields of every layer: convert.sh takes the full names from it
#   KN/Struktura_naslovi_HS.xlsx  the fields of the addresses, which NASLOVI_HS.csv is cut from
#   DRZ_MEJA/Drzavna_meja_obrazlozitev_zarisa_meje.docx  how the national border was drawn
#   Preberi_me.docx               the general terms of use
#
# They come from another host than the data, and it turns requests away at times (429 to a
# runner of GitHub's). A document is not worth losing the update of the data for: one that
# cannot be had after a few tries keeps its copy in git as it is, and the run goes on with a
# warning.
DocsOrigin="https://www.e-prostor.gov.si/fileadmin/struktura"

# a problem that does not stop the run; GitHub Actions shows it with the run
function warn() {
	echo "Warning: $*" >&2
	if [ -n "${GITHUB_ACTIONS:-}" ]; then
		echo "::warning::$*"
	fi
}

# pass the document's path below DocsOrigin
function downloadDoc() {
	local name
	name=$(basename "$1")
	mkdir -p "${DownloadDest}" "${DocsDest}"
	echo "Downloading ${DocsDest}${name}..."
	# --retry: again after a timeout, a 429 or a 5xx, at most a minute and a half in all
	if ! jgpCurl "${DocsOrigin}/$1" \
		--compressed \
		--output "${DownloadDest}${name}" \
		--fail \
		--retry 4 --retry-delay 15 --retry-max-time 90 \
		--progress-bar; then
		warn "${name}: download failed, the copy in ${DocsDest} stays as it is"
		return 0
	fi
	# all of them are zip containers: an error page served in their place must not get into git
	if ! unzip -tq "${DownloadDest}${name}" >/dev/null; then
		warn "${name}: what was downloaded is not a document, the copy in ${DocsDest} stays as it is"
		return 0
	fi
	cp "${DownloadDest}${name}" "${DocsDest}${name}"
}

function extractDownloaded() {
	rm -rf "${TempDest}" || true
	mkdir -p "${TempDest}"

	#----- extract: -------
	for file in "${Downloads[@]}"; do
		extdir=$(basename "$file" .ZIP)
		echo "$extdir"
		unzip -o -d "${TempDest}$extdir" "${DownloadDest}$file"
	done
	# for file in "${TempDest}"RPE_*/*.zip; do unzip -o -d "${TempDest}" "$file"; done

	# $STATCMD -c '%y' ${TempDest}RPE_HS/KN_SLO_NASLOVI_HS_naslovi_hs_????????.csv | cut -d' ' -f1 >"${TempDest}timestamp.txt"
}

# what is downloaded from the service, by the names it is kept under
Downloads=(RPE_PE.ZIP RPE_UL.ZIP RPE_HS.ZIP DRZAVNA_MEJA.ZIP)

# missing or older than max age
countTooOld=0
for file in "${Downloads[@]}"; do
	if [ ! -f "${DownloadDest}${file}" ] || [ -n "$(find "${DownloadDest}${file}" -mmin +${maxAge})" ]; then
		countTooOld=$((countTooOld + 1))
	fi
done

# exit if all are newer than max age
if [ "$countTooOld" -gt "0" ]; then
	echo "Need to download $countTooOld files (they are either missing or older than $maxAge minutes)"
	#------ Download all data we care about: ------
	downloadFile 119 12 RPE_PE.ZIP
	downloadFile 119 181 RPE_UL.ZIP
	downloadFile 121 141 RPE_HS.ZIP
	# "Evidenca državne meje": not a part of the register of spatial units
	downloadStaticFile 117 493 DRZAVNA_MEJA.ZIP
	# GitHub Actions: there is something new to keep in the cache
	if [ -n "${GITHUB_OUTPUT:-}" ]; then
		echo "downloaded=true" >>"${GITHUB_OUTPUT}"
	fi
else
	echo "No need to download anything (source files are already there and not older than $maxAge minutes)"
fi

if [ -n "${DocsDest}" ]; then
	downloadDoc RPE/Struktura_RPE.xlsx
	downloadDoc KN/Struktura_naslovi_HS.xlsx
	downloadDoc DRZ_MEJA/Drzavna_meja_obrazlozitev_zarisa_meje.docx
	downloadDoc Preberi_me.docx
fi

extractDownloaded

echo getSource finished.
