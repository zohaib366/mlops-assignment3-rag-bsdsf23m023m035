#!/usr/bin/env bash
# Downloads the UBL Insurers policy-wordings snapshot into data/docs/
set -euo pipefail
cd "$(dirname "$0")/../data/docs"
B=https://ublinsurers.com/media/policy-wordings
for f in Domestic-Air-Travel-Policy-Wording.pdf Home-Insurance-Policy-Wording.pdf \
         Motor-Insurance-Policy-Wording.pdf Personal-Accident-Insurance-Policy-Wording.pdf \
         Policy-Wording-ScheduleEx.-Countries.pdf; do
  curl -fsSL -o "$f" "$B/$f" && echo "downloaded $f"
done
# International travel file has an odd name upstream; give it a clear one
mv -f Policy-Wording-ScheduleEx.-Countries.pdf International-Air-Travel-Policy-Wording.pdf
sha256sum *.pdf > ../SNAPSHOT_SHA256.txt; date -u > ../SNAPSHOT_DATE.txt; ls -la
