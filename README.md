<p align="center">
  <img src="docs/design/brand/gis-console-mark.svg" alt="Stravium" width="84" />
</p>

<h1 align="center">Stravium</h1>

<p align="center">
  An open-source, decoupled geospatial data management platform for vectors, imagery, terrain, 3D models, gravity fields, and borehole geology models.
</p>

<p align="center">
  <strong>English</strong> | <a href="./README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-Apache--2.0-blue.svg" alt="License: Apache-2.0" />
  <img src="https://img.shields.io/badge/Java-25-orange.svg" alt="Java 25" />
  <img src="https://img.shields.io/badge/Python-3.12-3776AB.svg" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Vue-3-42b883.svg" alt="Vue 3" />
</p>

---

## Overview

**Stravium** is structured as a single monorepo while keeping four independently deployable services strictly decoupled across build, runtime, and scaling boundaries:

| Service | Directory | Role | Stack | Local Port |
|---|---|---|---|---|
| **Control Plane** | `services/console-server` | Auth, API Keys, metadata, styles, job/outbox orchestration | Java 25 / Spring Boot 4.2 / MyBatis-Plus / Flyway | `8081` |
| **Serving Plane** | `services/map-server` | Stateless read-only XYZ/WMS/WFS/MVT, terrain, 3D Tiles, models, gravity & geology delivery | Python 3.12 / FastAPI / Gunicorn / Mapnik | `8082` |
| **Compute Plane** | `services/processor` | Async GDAL/Python/Node processing worker (no public HTTP API) | Python 3.12 / GDAL / Node 24 | `9090` (probes only) |
| **Console Web** | `apps/console-web` | Unified admin console & 3-engine spatial preview | Vue 3 / TypeScript / Vite / Naive UI / OL / Cesium / Three | `5173` |

## Six Spatial Asset Categories

| Category | Typical Formats | Standardized Storage | Publishable Services |
|---|---|---|---|
| `vector` | Shapefile ZIP, GeoJSON, GPKG | PostGIS `gis_data.layer_<id>` (EPSG:4326 + GIST) | `wms_wmts`, `wfs`, `mvt` |
| `imagery` | GeoTIFF, pre-tiled ZIP | S3 `gis-cog` (COG or XYZ tiles) | `wms_wmts` |
| `terrain` | DEM GeoTIFF, pre-tiled terrain ZIP | S3 `gis-terrain` (Quantized-Mesh / Terrain-RGB) | `terrain` |
| `model_3d` | 3D Tiles, glTF/GLB, OBJ, FBX, STL, PLY, OSGB | S3 `gis-models` | `3dtiles`, `three_model` |
| `gravity_field` | NetCDF, GeoTIFF, `.gfc`/`.shc`, CSV/JSON | S3 `gis-cog` (`gravity/<id>/`) | `gravity_field` |
| `geology` | Dual-table borehole ZIP / XLSX / CSV | S3 `gis-models` (`geology/<id>/`) | `geology_model` |

## Architecture

```mermaid
flowchart TB
  Client["Console Web / QGIS / ArcGIS / Cesium"]
  GW["Nginx / APISIX / Ingress"]
  API["console-server :8081"]
  MAP["map-server :8082"]
  PROC["processor :9090"]
  PG[("PostgreSQL 18 + PostGIS 3.7")]
  S3[("RustFS (S3): raw / cog / terrain / models / styles")]
  MQ[("RabbitMQ / PG polling")]

  Client --> GW
  GW -->|"/api/v1/**"| API
  GW -->|"/tiles /ogc /mvt /terrain /3dtiles /models /gravity /geology /styles"| MAP
  GW -. "auth_request" .-> API
  API --> PG
  API --> MQ
  API --> S3
  MQ --> PROC
  PROC --> PG
  PROC --> S3
  MAP --> PG
  MAP --> S3
```

## Quick Start (Docker Compose)

Run the full evaluation stack behind a single Nginx entry point at `http://127.0.0.1:8080`:

```bash
git clone https://github.com/<your-org>/stravium.git
cd stravium
docker compose -f deploy/docker-compose.yml up --build -d
```

> **Note**: `deploy/docker-compose.yml` uses demo defaults strictly for local evaluation. Before any shared or production deployment, create `deploy/.env` and replace all passwords and `JWT_SECRET`.

## Local Development

Start only the prerequisite infrastructure (PostGIS, RustFS, Redis, RabbitMQ):

```bash
docker compose -f deploy/docker-compose.dev.yml up -d
```

Then check service health and run the read-only smoke test on Windows PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev-status.ps1 -Smoke
```

Per-service guides: [console-web](apps/console-web/README.md) · [console-server](services/console-server/README.md) · [map-server](services/map-server/README.md) · [processor](services/processor/README.md)

## Documentation

- [Documentation Index](docs/README.md)
- [Architecture Overview](docs/architecture/overview.md)
- [Contracts](docs/contracts/console-web.md) (`console-web`, `map-server`, `processor`, `geology-model`)
- [Domain Glossary](docs/GLOSSARY.md)
- [Architecture Decision Records (ADRs)](docs/adr/README.md)
- [Active Tasks](docs/TASKS.md)

## Contributing & Security

- Read [CONTRIBUTING.md](./CONTRIBUTING.md) before opening a Pull Request.
- Please report security vulnerabilities privately as described in [SECURITY.md](./SECURITY.md).

## License

Licensed under the [Apache License, Version 2.0](./LICENSE).
