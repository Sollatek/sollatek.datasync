#!/usr/bin/env bash
set -euo pipefail

image=${1:?image required}
root=$(mktemp -d "${RUNNER_TEMP:-/tmp}/datasync-smoke.XXXXXX")
network=''
schema=''
worker=''
cleanup() {
    if [ -n "$worker" ]; then docker rm -f -v "$worker" >/dev/null; fi
    if [ -n "$schema" ]; then docker rm -f "$schema" >/dev/null; fi
    if [ -n "$network" ]; then docker network rm "$network" >/dev/null; fi
    rm -r -- "$root"
}
trap cleanup EXIT
mkdir -p "$root/schema/cgi-bin"
cat > "$root/schema/swagger.json" <<'JSON'
{
  "openapi": "3.0.1",
  "paths": {},
  "components": {
    "schemas": {
      "Asset": {
        "type": "object",
        "properties": {
          "id": { "type": "string", "format": "uuid" }
        }
      }
    }
  },
  "x-sollatek-sync": {
    "version": 1,
    "entities": {
      "assets": {
        "schema": "#/components/schemas/Asset",
        "operationId": "Assets_Get",
        "table": "assets",
        "collection": "assets",
        "primaryKey": ["id"]
      }
    }
  }
}
JSON
cat > "$root/schema/cgi-bin/token" <<'SH'
#!/bin/sh
printf 'Content-Type: application/json\r\n\r\n{"access_token":"fixture-token","token_type":"Bearer","expires_in":300}'
SH
# The server runs scripts only under /cgi-bin, and the sign-in address is fixed.
echo 'P:/realms/platform/protocol/openid-connect/token:http://127.0.0.1:8080/cgi-bin/token' > "$root/schema/httpd.conf"
chmod -R a+rX "$root/schema"
chmod 0755 "$root/schema/cgi-bin/token"
jq '.SyncPlan = ["assets"]' deployment/publication/appsettings.public.json > "$root/appsettings.json"
chmod 0444 "$root/appsettings.json"
network=$(docker network create --internal "datasync-${root##*.}")
schema=$(docker run -d --network "$network" --read-only --cap-drop ALL \
    --mount "type=bind,source=$root/schema,target=/schema,readonly" \
    busybox:1.37.0@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec \
    httpd -f -p 127.0.0.1:8080 -h /schema -c /schema/httpd.conf)
# Sign-in over plain HTTP is accepted only on loopback, so both containers share one.
worker=$(docker run -d --network "container:$schema" --read-only --tmpfs /tmp --cap-drop ALL \
    --security-opt no-new-privileges \
    --mount "type=bind,source=$root/appsettings.json,target=/app/appsettings.json,readonly" \
    --env Settings__apiUrl=http://127.0.0.1:8080 --env Settings__oauthUrl=http://127.0.0.1:8080/ \
    --env Settings__clientKey=image-check --env Settings__clientSecret=fixture-only \
    --env SwaggerDocuments__0__name=data-v1 --env SwaggerDocuments__0__url=http://127.0.0.1:8080/swagger.json \
    --env Storage__provider=filesystem --env State__provider=filesystem --env FileExport__rootPath=/tmp/exports \
    --env Sync__runOnStartup=false --env Sync__schedule__mode=fixedDelay --env Sync__stopWhenFinished=false \
    "$image")
for ((attempt = 0; attempt < 30; ++attempt)); do
    if [ "$(docker inspect --format '{{.State.Running}}' "$worker")" != true ]; then break; fi
    log=$(docker logs "$worker" 2>&1)
    if grep -Fq 'Loaded swagger sync metadata for 1 selected entities: assets' <<<"$log" &&
        grep -Fq 'Application started.' <<<"$log"; then
        echo 'DataSync signed in, loaded the isolated Swagger fixture and started with the filesystem provider.'
        exit 0
    fi
    sleep 1
done
docker logs --tail 100 "$worker" >&2
echo 'DataSync did not start with the isolated release fixture.' >&2
exit 1
