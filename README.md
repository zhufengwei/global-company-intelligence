# Global Company Intelligence

A source-traceable company discovery and intelligence system for five fixed sectors: power accessories; solar PV modules and BOS accessories; heat-pump components; machine-tool machining; and energy-storage accessories.

## Data layers

1. Company universe: legal entities, registry IDs, countries, official activity codes, websites and source evidence. Registry existence is not proof of buying intent.
2. Target customer pool: importers, distributors, wholesalers, manufacturers, OEM/ODM brands, integrators, installers and service/spare-parts channels, with role and product-fit evidence.
3. Buying-signal pool: separately evidenced expansion, launches, replenishment, supplier searches, outsourcing and hiring. Inferred opportunities remain hypotheses until verified.
4. China manufacturer pool: domestic factories and evidenced capabilities, separate from overseas prospects.

## Principles

Prefer official registries, company websites, public procurement notices and lawful public directories. Preserve source URL, type, retrieval time and evidence notes. Distinguish registry facts, company claims, third-party evidence and analyst inference. Never fabricate records or buying intent. Respect source terms, privacy laws, rate limits and access controls. SIC codes are discovery filters, not proof of products or demand.

## Scaffold

Python, FastAPI, PostgreSQL, SQLAlchemy 2.x, Pydantic Settings, HTTPX, Playwright, Docker Compose and pytest. APIs and structured bulk sources are preferred; Playwright is a controlled fallback for explicitly allowlisted public HTTPS pages.

The first adapter targets UK Companies House: bounded company search and streaming CSV parser. Search results are not a complete company census. Bulk imports must be tested against a dated official snapshot before coverage claims. Browser automation must not bypass authentication, CAPTCHAs, paywalls or technical access controls. Production schema changes require reviewed Alembic migrations. Never commit secrets or raw data exports.

## Development status

The current code is an initial scaffold, not a deployed service. Database migrations, import checkpointing, live source validation, and scheduled collection remain follow-on milestones. The GitHub Actions test workflow is included; passing status must be checked on each commit before release.
