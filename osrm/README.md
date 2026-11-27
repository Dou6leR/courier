# Local OSRM

Public demo server `router.project-osrm.org` rate-limits requests to roughly
1 req/sec per IP — during a demo with auto-drive that triggers HTTP 429 almost
immediately. Run OSRM locally to remove the limit.

## Automatic setup via root Docker Compose

From the repository root, `docker compose up -d --build` (and `docker-compose.dev.yml`) automatically runs the `osrm` container, which downloads `lviv_oblast-latest.osm.pbf` (~71 MB, resumable) and builds the MLD graph into `osrm/data/` on first start, then launches `osrm-routed` on `http://localhost:5001` (and `/osrm` via the frontend proxy).

## Standalone manual preparation (optional)

Download an OSM PBF that covers Lviv (Lviv Oblast extract is ~71 MB):

```bash
cd osrm
mkdir -p data
curl -L https://download.openstreetmap.fr/extracts/europe/ukraine/lviv_oblast-latest.osm.pbf \
     -o data/lviv_oblast-latest.osm.pbf
```

Extract + contract the graph for the MLD (multi-level Dijkstra) algorithm:

```bash
docker run --rm -v "$PWD/data:/data" ghcr.io/project-osrm/osrm-backend \
  osrm-extract -p /opt/car.lua /data/lviv_oblast-latest.osm.pbf

docker run --rm -v "$PWD/data:/data" ghcr.io/project-osrm/osrm-backend \
  osrm-partition /data/lviv_oblast-latest.osrm

docker run --rm -v "$PWD/data:/data" ghcr.io/project-osrm/osrm-backend \
  osrm-customize /data/lviv_oblast-latest.osrm
```

This takes a few minutes the first time and produces the `*.osrm*` files under
`data/`. These files are the serving artefacts — the PBF itself is no longer
needed but is left in place for re-processing.

## Run the server

From the repository root:

```bash
docker compose up -d osrm
```

OSRM now listens on `http://127.0.0.1:5001` (and `/osrm` via the frontend proxy).

Quick sanity check:

```bash
curl "http://localhost:5001/route/v1/driving/24.0297,49.8397;24.0353,49.8360?overview=full&geometries=geojson"
```

## Point the frontend at it

In `frontend/.env.development` (or `.env.local`):

```
VITE_OSRM_URL=http://localhost:5000
```

Restart `npm run dev`. The OSRM helper in `frontend/src/lib/osrm.ts` picks up
this env at build time; all courier/client maps then route through the local
instance (and the in-memory LRU cache further reduces call volume).
