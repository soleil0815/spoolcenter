#!/bin/sh
# Scans an image with Trivy: vulnerabilities HIGH/CRITICAL that already have a fix, plus secrets.
# Exceptions: .trivyignore (one ID per line, each with a comment giving the reason and an expiry date).
# Shows the findings in the run summary and as annotations; exit code 1 if there are any.
#   trivy-scan.sh <image.tar | image reference> <heading> [platform]
# Env: CONSEQUENCE (text for the error line, default "nothing is published")
#      FIXABLE_FILE (optional): gets "true" if the report has vulnerabilities (all HIGH/CRITICAL with a fix and not
#      excepted – a security update can fix them), else "false"; a failed scan or secrets alone give "false"
set -eu
target="${1:?usage: trivy-scan.sh <image.tar|image> <heading> [platform]}"
heading="${2:-Trivy}"
platform="${3:-}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
out="$(mktemp)"
trap 'rm -f "$out"' EXIT

set -- --scanners vuln,secret --severity HIGH,CRITICAL --ignore-unfixed --format json --output "$out" \
  --exit-code 0 --quiet
[ ! -f "$root/.trivyignore" ] || set -- "$@" --ignorefile "$root/.trivyignore"
[ -z "$platform" ] || set -- "$@" --platform "$platform"
if [ -f "$target" ]; then set -- "$@" --input "$target"; else set -- "$@" "$target"; fi
[ -z "${FIXABLE_FILE:-}" ] || echo false > "$FIXABLE_FILE"
rc=0
trivy image "$@" || rc=$?
if [ "$rc" != 0 ] || [ ! -s "$out" ]; then
  echo "::error title=Trivy::the scan itself failed (exit code ${rc}) – often a temporary download problem of the vulnerability database: run the workflow again"
  exit 1
fi

if [ -n "${FIXABLE_FILE:-}" ] && [ "$(jq '[.Results[]?.Vulnerabilities[]?] | length' "$out")" -gt 0 ]; then
  echo true > "$FIXABLE_FILE"
fi

rows="$(jq -r '
  .Results[]? | .Target as $t |
  ( .Vulnerabilities[]? | [.Severity, .VulnerabilityID, .PkgName, .InstalledVersion, (.FixedVersion // "-"), $t] ),
  ( .Secrets[]?         | [.Severity, "secret", .RuleID, (.Title // ""), "-", $t] )
  | @tsv' "$out")"
n=0
[ -z "$rows" ] || n="$(printf '%s\n' "$rows" | wc -l | tr -d ' ')"
{
  echo "### ${heading}"
  if [ "$n" -eq 0 ]; then
    echo "No HIGH/CRITICAL findings with a fix."
  else
    echo "| Severity | ID | Package | Installed | Fixed in | Where |"
    echo "|---|---|---|---|---|---|"
    printf '%s\n' "$rows" | awk -F '\t' '{printf "| %s | %s | %s | %s | %s | %s |\n",$1,$2,$3,$4,$5,$6}'
  fi
} >> "${GITHUB_STEP_SUMMARY:-/dev/stdout}"
if [ "$n" -eq 0 ]; then
  echo "Trivy: no findings."
  exit 0
fi
echo "::error title=Trivy::${n} finding(s) – ${CONSEQUENCE:-nothing is published}. Details in the run summary."
printf '%s\n' "$rows" | head -n 40 | awk -F '\t' '{printf "::warning title=%s %s::%s %s → fixed in %s (%s)\n",$1,$2,$3,$4,$5,$6}'
exit 1
