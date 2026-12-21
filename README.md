# Global Company Intelligence

A source-traceable company discovery and intelligence system for five fixed sectors: power accessories; solar PV modules and BOS accessories; heat-pump components; machine-tool machining; and energy-storage accessories.

## Data layers

1. Company universe: legal entities, registry IDs, countries, official activity codes, websites and source evidence. Registry existence is not proof of buying intent.
2. Target customer pool: importers, distributors, wholesalers, manufacturers, OEM/ODM brands, integrators, installers and service/spare-parts channels, with role and product-fit evidence.
3. Buying-signal pool: separately evidenced expansion, launches, replenishment, supplier searches, outsourcing and hiring. Inferred opportunities remain hypotheses until verified.
4. China manufacturer pool: domestic factories and evidenced capabilities, separate from overseas prospects.

## Prospect qualification data model

Company roles, product fit and buying signals are separate evidence-backed records:

- Roles describe a company's observed channel or business position (importer, distributor, wholesaler, manufacturer, OEM/ODM brand, integrator, installer, retailer or service/repair channel).
- Product fit uses only the five fixed target sectors: power accessories, solar PV/BOS accessories, heat-pump components, machine-tool machining and energy-storage accessories.
- Buying signals cover new products, expansion, replenishment, supplier searches, outsourcing, hiring and tender/award notices. A role or product fit alone is never a buying signal.

Every qualification record must reference a source record belonging to the same company, include an evidence excerpt, confidence from 0 to 1, evidence status (observed, inferred or verified) and review status (pending, accepted or rejected). Database constraints enforce allowed codes, confidence bounds and source/company ownership. Inferred opportunities remain hypotheses until reviewed; a registry record alone cannot create buying intent.

## Data quality and human review

- Stable registry identifiers remain the first deduplication key. Similar names or shared website domains create reviewable match candidates only; no automatic company merge occurs.
- Conflicting values from a new source are stored with both the existing and incoming values, linked to the incoming source record, and added to the review queue. The existing company value is preserved until a reviewer resolves the conflict.
- Website checks are stored as dated observations. Quality snapshots score identity completeness (30%), source freshness (25%), website validation (20%) and role/product-fit evidence coverage (25%).
- Review decisions and changes to roles, product fits, buying signals, matches, conflicts and website checks are written to the company audit trail.

The quality score is a triage aid, not a certification. A low score means missing or stale evidence; it does not prove a company is invalid. A high score does not establish purchasing intent.

## Principles

Prefer official registries, company websites, public procurement notices and lawful public directories. Preserve source URL, type, retrieval time and evidence notes. Distinguish registry facts, company claims, third-party evidence and analyst inference. Never fabricate records or buying intent. Respect source terms, privacy laws, rate limits and access controls. SIC codes are discovery filters, not proof of products or demand.

## Current implementation

The system includes the UK Companies House search API adapter, automatic discovery of official basic-data ZIP links, streaming ZIP-to-CSV ingestion, batch PostgreSQL upserts, SHA-256 download provenance, a public-page Playwright reader with constrained navigation clicks, and API endpoints.

The official Free Company Data Product is a snapshot of live companies, not a complete historical register. Search API results are separately limited and are not a census. Browser automation is restricted to configured HTTPS domains and respects robots.txt; it does not bypass authentication, CAPTCHAs, paywalls or technical access controls. Only public links and non-submit buttons are eligible for automated clicks.

## Running the collection worker

Seed the source catalog and enqueue a one-off job only after an operator has validated and activated that source:

    python -m app.cli seed-sources
    python -m app.cli enqueue-job --source-code gleif_lei_search --parameters-json '{"name":"Example Holdings","limit":100}'
    python -m app.cli worker --once

Run the worker continuously in a dedicated process:

    python -m app.cli worker --poll-seconds 5

The worker enqueues due non-manual schedules, recovers stale leases, claims jobs with row-level locking and `SKIP LOCKED`, enforces shared-domain delay/concurrency rules, heartbeats its lease, records retry/error metrics and resumes from saved page or file checkpoints. Supported adapters are Companies House search, GLEIF name search, ABN Lookup name search and the monthly Companies House bulk snapshot import/download workflow.

Only sources marked both `enabled=true` and `status=operational` can be claimed. The worker never activates a source. For scheduled sources, configure `default_parameters` before enabling a schedule. The Companies House bulk worker downloads the latest published snapshot to `data/companies_house` by default; mount a persistent data volume or set the `directory` job parameter before production use.

### Docker worker process

For a local Docker deployment, copy `.env.example` to `.env`, set `ADMIN_API_KEY` and any source credentials, then run:

    docker compose up -d db
    docker compose run --rm api alembic upgrade head
    docker compose up -d api
    docker compose --profile worker up -d worker

The worker profile is opt-in. It shares the persistent `gci_data` volume with the API container; downloaded Companies House snapshots are stored under `/app/data/companies_house`. Do not enable a source until its credentials, parameters, terms and repeatable live test have been reviewed.

## Australian ABN Lookup adapter

The ABN Lookup Web Services adapter requires an ABN Lookup GUID. Register for access, then set `ABN_LOOKUP_GUID` in the runtime environment. The source is seeded as discovered and disabled; it is not activated automatically.

Example:

    python -m app.cli discover-au --name "Example Industrial" --state NSW --postcode 2000 --limit 100

The official name-search web service does not expose a page-number cursor and the ABR says its web-service name search has no upper result limit. This client deliberately caps each response at 500 records and supports state/postcode segmentation. ABR does not publish a numeric rate limit; the adapter applies a conservative local interval of 2 seconds (a local safety setting, not an ABR quota) and validates ABN checksums before ABN-specific lookups.

The adapter stores ABN, organisation name, entity type/status, GST effective status and the state/postcode fields returned by the public service. It deliberately excludes individual-only names and does not infer street addresses, phone numbers or ANZSIC industry codes. See the [ABN Lookup Web Services](https://abr.business.gov.au/Documentation/WebServiceMethods) and [ABR public-information field list](https://www.abr.gov.au/business-super-funds-charities/applying-abn/your-abn-details-abr). A live test cannot be completed until a valid GUID is configured.

## Internal operations API and dashboard

Set a long random secret in the runtime environment before using internal data routes:

    ADMIN_API_KEY=<long-random-secret>

The company and operations APIs require the `X-Admin-API-Key` header. If the key is not configured, the API fails closed with HTTP 503. The public `/health` endpoint exposes only service status; `/admin` serves a data-free login shell. API documentation is available at `/internal/docs` only after authentication.

Main endpoints:
- `GET /api/companies`: filter by country, name, target-sector product fit, company role, buying-signal type and minimum signal confidence.
- `GET /api/companies/{id}`: company dossier with source evidence, roles, product fit, signals, conflicts, website checks, quality and audit history.
- `GET /api/companies/export.csv`: filtered CSV export, capped at 50,000 rows and protected against spreadsheet formula injection.
- `GET /api/admin/sources`, `/sync-runs`, `/jobs`, `/review-queue`: internal operations views.
- `POST /api/admin/review-queue/{id}/decision`: record an accepted, rejected or needs-more-evidence decision.
- `GET /api/admin/audit/{company_id}`: retrieve the company audit trail.

The dashboard keeps the API key in page memory only; refreshing the page requires reconnecting. Do not expose the admin key in client-side source code, public environment variables or browser URLs. Deploy behind HTTPS and restrict network access to trusted operators.

## Source catalog and collection queue

Seed the initial source catalog and enqueue jobs whose configured schedule is due:

    python -m app.cli seed-sources
    python -m app.cli enqueue-due-jobs

Seeded sources start as disabled and discovered. They must not be marked operational or scheduled until a repeatable live test and terms/access review have succeeded. The catalog stores access method, country, source type, shared domain key, robots policy, terms URL, request limits, concurrency and schedule metadata.

The database-backed queue supports daily, weekly and calendar-month schedules, bounded per-domain concurrency, shared per-domain request pacing, retry backoff, stale-worker recovery, error classification, metrics and JSON checkpoints for resumable workers. Enqueueing jobs does not itself run a collection worker; an operator-managed worker must claim a job, periodically heartbeat its lease, execute the appropriate adapter, then mark it complete or failed. Jobs are never allowed to execute arbitrary commands or URLs from database fields. Recover expired worker leases with `python -m app.cli recover-stale-jobs --stale-after-seconds 900`.

## Local development

1. Copy .env.example to .env and set a local database password.
2. Set COMPANIES_HOUSE_API_KEY only if using the search API.
3. Set BROWSER_ALLOWED_DOMAINS to an explicit comma-separated list of public domains before using Playwright.
4. Run docker compose up --build.
5. Apply the initial development schema with alembic upgrade head.
6. Install dev dependencies with pip install -e '.[dev]'.
7. Run pytest.

Search GLEIF's public LEI reference data by legal-entity name (no API key is required):

    python -m app.cli discover-gleif --name "Example Holdings" --limit 100 --page-size 100

The GLEIF adapter stores LEIs in a namespaced registry ID (LEI:<code>) and records the API record URL as provenance. It imports legal name, LEI status, legal form and legal address where supplied. The API supports page sizes up to 200 and is rate-limited; keep request volume bounded. LEI coverage is not universal, and an absent LEI is not evidence that a company does not exist. GLEIF reference data establishes legal-entity identity details only; it does not establish products, customer role or buying intent.

Download the newest official snapshot:

    python -m app.cli download-uk-snapshot --directory data/companies_house

Import the selected snapshot after checking its date:

    python -m app.cli import-uk-snapshot --path data/companies_house --snapshot-date YYYY-MM-DD --batch-size 1000 --limit 1000

Omit --limit for a full import. The importer selects the newest dated ZIP set in a directory, prefers the single archive when present, validates split-part completeness, streams ZIP members without extracting multi-gigabyte CSV files, and upserts in bounded batches.

For a controlled public-page read and navigation click sequence:

    python -m app.cli browse-public --url https://example.com --click 'a[href="/products"]'

The domain must be listed in BROWSER_ALLOWED_DOMAINS. Browser navigation checks robots.txt and only clicks links or buttons explicitly typed as non-submit buttons. It will not submit forms or bypass authentication, CAPTCHAs, paywalls or technical access controls.

Keep original ZIPs and SHA-256 values for provenance. A full import is a large job; use persistent disk and monitor PostgreSQL capacity. Alembic migrations must be reviewed before production use; no production migration is run automatically. Never commit secrets or raw data exports.
