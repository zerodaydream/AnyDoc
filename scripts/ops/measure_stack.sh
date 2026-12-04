#!/usr/bin/env bash
# Peak memory and CPU of each container in a compose project, sampled while you use the app. Ctrl-C prints the peaks
# (used to set the memory limits in docker-compose.demo.yml). Samples go to a CSV for a closer look.
# Usage: scripts/ops/measure_stack.sh [project=everydoc-demo] [seconds between samples=2]
set -euo pipefail

project=${1:-everydoc-demo}
every=${2:-2}
out="measure-$project-$(date +%Y%m%d-%H%M%S).csv"
echo "time,container,mem_mib,cpu_pct" >"$out"

# docker stats prints "1.2GiB / 5GiB": keep the used part, in MiB.
to_mib='function mib(v) { n = v + 0; if (v ~ /GiB/) return n * 1024; if (v ~ /KiB/) return n / 1024; if (v ~ /B$/ && v !~ /iB/) return n / 1048576; return n }'

summary() {
  echo
  echo "Peaks ($out):"
  printf "%-32s %10s %8s\n" container "peak MiB" "peak CPU"
  awk -F, 'NR > 1 { if ($3 > m[$2]) m[$2] = $3; if ($4 > c[$2]) c[$2] = $4 }
    END { for (k in m) printf "%-32s %10.0f %7.0f%%\n", k, m[k], c[k] }' "$out" | sort
  if command -v free >/dev/null; then echo; free -m; fi # host RAM and swap now (Linux)
  exit 0
}
trap summary INT TERM

echo "Sampling project '$project' every ${every}s into $out. Upload sample files now; Ctrl-C to stop."
while true; do
  ids=$(docker ps -q --filter "label=com.docker.compose.project=$project")
  if [ -z "$ids" ]; then echo "No running containers in project '$project'." >&2; exit 1; fi
  now=$(date +%H:%M:%S)
  # shellcheck disable=SC2086 # one id per word
  docker stats --no-stream --format '{{.Name}},{{.MemUsage}},{{.CPUPerc}}' $ids |
    awk -F, -v t="$now" "$to_mib"' { split($2, u, " / "); gsub("%", "", $3); printf "%s,%s,%.1f,%s\n", t, $1, mib(u[1]), $3 }' >>"$out"
  sleep "$every"
done
