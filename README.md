# Global Company Intelligence

A source-traceable company discovery and intelligence system for five fixed sectors: power accessories; solar PV modules and BOS accessories; heat-pump components; machine-tool machining; and energy-storage accessories.

## Data layers

1. Company universe: legal entities, registry IDs, countries, official activity codes, websites and source evidence. Registry existence is not proof of buying intent.
2. Target customer pool: importers, distributors, wholesalers, manufacturers, OEM/ODM brands, integrators, installers and service/spare-parts channels, with role and product-fit evidence.
3. Buying-signal pool: separately evidenced expansion, launches, replenishment, supplier searches, outsourcing and hiring. Inferred opportunities remain hypotheses until verified.
4. China manufacturer pool: domestic factories and evidenced capabilities, separate from overseas prospects.

## Principles

Prefer official registries, company websites, public procurement notices and lawful public directories. Preserve source URL, type, retrieval time and evidence notes. Distinguish registry facts, company claims, third-party evidence and analyst inference. Never fabricate records or buying intent. Respect source terms, privacy laws, rate limits and access controls. SIC codes are discovery filters, not proof of products or demand.

## Current implementation

The existing repository foundation is retained. The first increment adds the UK Companies House search adapter, streaming basic-data CSV parser, provenance-aware ingestion helpers, a bounded CLI, a public-page Playwright reader, and API endpoints.

API search results are not a complete company census. Bulk imports must be tested against a dated official snapshot before coverage claims. Browser automation is restricted to configured HTTPS domains and must respect robots.txt. It does not bypass authentication, CAPTCHAs, paywalls or technical access controls.

## Local development

1. Copy .env.example to .env and set a local database password.
2. Set COMPANIES_HOUSE_API_KEY only if using the official API.
3. Run docker compose up --build.
4. Apply the initial development schema with alembic upgrade head.
5. Install dev dependencies with pip install -e '.[dev]'.
6. Run pytest.

The CLI accepts a local Companies House bulk CSV and requires the snapshot date to be recorded. Alembic migrations must be reviewed before production use; no production migration is run automatically. Never commit secrets or raw data exports.
