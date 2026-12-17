#!/bin/sh
# Run inside the PostgreSQL container with a trusted Shortlist dump on stdin.
set -eu
: "${POSTGRES_USER:?Set POSTGRES_USER}"
drill="shortlist_drill_$(date +%s)_$$"
createdb -U "$POSTGRES_USER" --template=template0 "$drill" </dev/null
cleanup() {
    dropdb -U "$POSTGRES_USER" "$drill" </dev/null
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
pg_restore --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" -d "$drill"
psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$drill" <<'SQL'
DO $$
BEGIN
  IF (SELECT count(*) FROM alembic_version) <> 1 THEN
    RAISE EXCEPTION 'Missing or ambiguous Shortlist schema revision';
  END IF;
END $$;
SELECT version_num AS revision,
  (SELECT count(*) FROM users) AS owners,
  (SELECT count(*) FROM candidate_profiles) AS profiles,
  (SELECT count(*) FROM source_documents) AS documents,
  (SELECT count(*) FROM profile_claims) AS experience,
  (SELECT count(*) FROM jobs) AS jobs
FROM alembic_version;
SELECT format('SELECT %L AS inventory, count(*) FROM public.%I', tablename, tablename)
FROM pg_tables WHERE schemaname='public' AND tablename IN (
  'listings','daily_digests','listing_reviews','criteria_presets','listing_gaps',
  'handled_postings','source_schedules','pending_targets','discovery_runs','discovery_extractions'
)
\gexec
SQL
