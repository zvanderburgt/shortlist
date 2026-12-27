#!/bin/sh
# Run from the root of the running Shortlist checkout. No reset, stash or down.
set -eu
# Override the updater's private umask so Git creates readable build inputs.
umask 022
fail() { echo "Upgrade stopped: $*" >&2; exit 1; }
[ -f .env ] && [ -f docker-compose.yml ] || fail 'Run in your existing Shortlist directory with its .env.'
[ "$(git branch --show-current)" = main ] || fail 'Expected main.'
[ -z "$(git status --porcelain)" ] || fail 'Local changes detected. Review and commit or move them first.'
command -v python3 >/dev/null || fail 'Install Python 3 to validate the updated Compose configuration.'
old=$(git rev-parse HEAD)
git fetch origin main
target=$(git rev-parse FETCH_HEAD)
[ -z "$(git ls-tree "$target" -- .env)" ] || fail 'Remote tree contains a tracked .env.'
git merge-base --is-ancestor "$old" "$target" || fail 'Not a fast-forward. Review local commits.'
[ "$old" != "$target" ] || { echo "Already at $old"; exit 0; }

# Require the running service in this checkout, including any existing project override.
pg=$(docker compose ps -q postgres)
[ -n "$pg" ] || fail 'No running PostgreSQL. Check the original directory and COMPOSE_PROJECT_NAME.'
project=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$pg")
workdir=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$pg")
[ "$workdir" = "$(pwd -P)" ] || fail 'PostgreSQL belongs to a different checkout.'
volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$pg")
[ "$volume" = "${project}_shortlist_pgdata" ] || fail 'Unexpected data volume. Review the deployment manually.'
export COMPOSE_PROJECT_NAME="$project"
umask 077
backup_root=${SHORTLIST_BACKUPS:-"$HOME/.local/share/shortlist-backups"}
mkdir -p "$backup_root"
backup=$(mktemp -d "$backup_root/$project-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")
echo "Backing up $project ($volume) in $backup"
printf '%s\n' "$old" > "$backup/revision"
printf '%s\n' "$project" > "$backup/project"
cp .env "$backup/.env"
docker compose exec -T postgres sh -ec 'exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$backup/db.dump"
test -s "$backup/db.dump" || fail 'Empty backup.'
docker compose exec -T postgres pg_restore --list < "$backup/db.dump" > "$backup/contents"
grep -q 'TABLE DATA public users ' "$backup/contents" || fail 'Not a Shortlist dump.'
# Old releases have no server key. Back up a generated key on subsequent upgrades.
volumes=$(docker compose config --volumes)
if printf '%s\n' "$volumes" | grep -qx shortlist_keys; then
    docker compose exec -T api sh -ec 'if test -f /var/lib/shortlist/provider.key; then cat /var/lib/shortlist/provider.key; fi' > "$backup/provider.key"
    if [ ! -s "$backup/provider.key" ] && ! docker compose exec -T api sh -ec 'test -n "$APP_MASTER_KEY"'; then
        saved=$(docker compose exec -T postgres sh -ec 'psql -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select count(*) from users where provider_ciphertext is not null"')
        [ "$saved" = 0 ] || fail 'Saved providers exist but server key is missing.'
    fi
fi
umask 022
git merge --ff-only --no-overwrite-ignore "$target"
cmp -s .env "$backup/.env" || fail 'Settings changed during backup. Check .env before restarting.'
docker compose config --quiet
# Check the resolved volume before Compose can create an empty replacement.
docker compose config --format json | python3 -c '
import json, sys
config=json.load(sys.stdin)
vol=config["volumes"]["shortlist_pgdata"]
mounts=config["services"]["postgres"]["volumes"]
if vol["name"]!=sys.argv[1] or not any(m.get("source")=="shortlist_pgdata" and
    m.get("target")=="/var/lib/postgresql/data" for m in mounts):
    sys.exit("Refusing a changed PostgreSQL volume or mount")
' "$volume"
./start.sh
docker compose exec -T api alembic current
echo "Updated $project from $old to $target. Keep $backup private."
