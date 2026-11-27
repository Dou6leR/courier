#!/bin/sh
set -e

PBF_URL="https://download.openstreetmap.fr/extracts/europe/ukraine/lviv_oblast-latest.osm.pbf"
PBF_FILE="/data/lviv_oblast-latest.osm.pbf"
OSRM_BASE="/data/lviv_oblast-latest.osrm"

if [ -f "${OSRM_BASE}.mldgr" ] && [ -f "${OSRM_BASE}.cell_metrics" ]; then
  echo "OSRM MLD data already prepared, skipping init."
else
  mkdir -p /data

  if [ ! -f "${PBF_FILE}" ]; then
    echo "Downloading ${PBF_URL}..."
    attempt=0
    until curl -fL -C - --speed-limit 10000 --speed-time 30 --retry 5 --retry-delay 5 --retry-all-errors "${PBF_URL}" -o "${PBF_FILE}.tmp"; do
      attempt=$((attempt + 1))
      if [ "${attempt}" -ge 10 ]; then
        echo "Failed to download ${PBF_URL} after ${attempt} attempts." >&2
        exit 1
      fi
      echo "Download interrupted (attempt ${attempt}/10), resuming in 5s..."
      sleep 5
    done
    mv "${PBF_FILE}.tmp" "${PBF_FILE}"
  fi

  echo "Extracting OSRM graph..."
  osrm-extract -p /opt/car.lua "${PBF_FILE}"

  echo "Partitioning OSRM graph..."
  osrm-partition "${OSRM_BASE}"

  echo "Customizing OSRM graph..."
  osrm-customize "${OSRM_BASE}"

  echo "OSRM initialization complete."
fi

exec "$@"
