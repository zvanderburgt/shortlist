#!/bin/sh
# Run from a private Shortlist checkout on the intended Docker host.
set -eu
cd "$(dirname "$0")"
# Keep generated credentials and the updater directory private from creation.
umask 077
if [ ! -e .env ]; then
    password=$(openssl rand -hex 24)
    # Use a URL-safe password in both Postgres settings. Never replace a user's .env.
    (set -C; sed -e "s/shortlist_dev_change_me/$password/g" \
        -e 's/^LLM_API_KEY=.*/LLM_API_KEY=/' \
        -e 's/^MAX_DAILY_REQUESTS=.*/MAX_DAILY_REQUESTS=0/' .env.example > .env)
    echo 'Created .env. Open Shortlist to connect a model and choose limits. No automatic provider calls.'
fi
# Only the API sees the inner directory. The host-only parent stays private.
mkdir -p .upgrade/socket
chmod 700 .upgrade
chmod 711 .upgrade/socket
umask 022
docker compose up --build --detach --wait
