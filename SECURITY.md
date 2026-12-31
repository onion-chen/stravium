# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `main` | Yes |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues.

Instead, report them privately via **GitHub Security Advisories** (`https://github.com/<your-org>/stravium/security/advisories/new`) with:

- A clear description of the vulnerability and affected service (`console-server`, `map-server`, `processor`, or `console-web`).
- Minimal steps to reproduce or a proof of concept.
- Potential impact assessment.

We aim to acknowledge reports within **3 business days** and provide an initial remediation plan within **7 business days**.

## Security Baselines

- `map-server` runs strictly read-only (`SELECT` only) against `gis_core` and `gis_data`, with zero access to `public` or `gis-raw`.
- Mapnik XML credentials are injected in memory via `${PG_READ_*}` placeholders and never persisted in plain text.
- `processor` isolates GDAL/Node execution in subprocesses and rejects Zip Slip, symlinks, and external `/vsi*` virtual paths.
- Private layer access is gated via gateway `auth_request` calling `GET /internal/auth/check-layer`.
