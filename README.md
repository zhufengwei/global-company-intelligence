# Global Company Intelligence

A source-traceable company discovery and intelligence system for international B2B customer development in five manufacturing sectors:

1. Power accessories
2. Solar PV modules and balance-of-system accessories
3. Heat-pump components
4. Machine-tool machining and subcontracting
5. Energy-storage components and accessories

## Core data layers

- **Company universe:** real legal entities, registry identifiers, country, official activity codes, website, business description, and source evidence. A company record is not proof of buying intent.
- **Target customer pool:** importers, distributors, wholesalers, manufacturers, OEM/ODM brands, integrators, installers, service and spare-parts channels, with explicit role and product-fit evidence.
- **Buying-signal pool:** separately evidenced expansion, new product launches, stock replenishment, supplier searches, outsourcing, hiring, and other procurement-adjacent signals. Inferred opportunities must be marked as hypotheses pending verification.
- **China manufacturer pool:** domestic manufacturers and their verified product capabilities, maintained separately from overseas prospects.

## Data principles

- Prefer official registries, company websites, public procurement notices, trade and industry directories, and other lawful public sources.
- Preserve source URL, source type, retrieval time, and evidence notes for every material claim.
- Record the distinction between registry facts, company self-description, third-party evidence, and analyst inference.
- Do not fabricate records or buying intent to meet volume targets.
- Respect source terms, rate limits, privacy requirements, and applicable law. Do not collect restricted personal data or bypass access controls.
- Deduplicate entities using country and registry identifiers where available; retain alternate names and source history.
- Treat industry/activity-code mappings as discovery filters, not proof of actual products or procurement needs.

## Initial technical direction

- Python, FastAPI, PostgreSQL
- SQLAlchemy 2.x and Pydantic Settings
- HTTPX for source adapters
- Docker Compose for local development
- Pytest for automated tests
- Alembic migrations before any production schema changes

Source adapters are country- and provider-specific. Each adapter must document coverage, access method, licensing/terms, pagination or bulk-download behavior, and known limitations.

## First implementation milestone

Start with the UK Companies House public company register:

1. Validate the official API behavior and authentication.
2. Implement bounded API discovery with explicit pagination and rate-limit handling.
3. Separately investigate and test the official bulk snapshot download/import path; search API results must never be described as a complete company census.
4. Normalize company records and retain source provenance.
5. Add repeatable tests, import checkpoints, and duplicate/update handling.

Subsequent candidate sources include Australia's ABN Lookup, India's public corporate datasets, and GLEIF legal-entity reference data, subject to source access and licensing review.

## Development status

This repository is being initialized. A source is not considered operational until a repeatable retrieval/import test has succeeded and its limitations are documented. No production database or deployment is configured by this repository yet.

## Configuration and local development

Copy `.env.example` to `.env` when the application scaffold is added. Never commit API keys, credentials, or production secrets.

Production database changes must use reviewed Alembic migrations. Development-only schema creation must not be used as a production migration strategy.
