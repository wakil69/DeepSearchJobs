#!/usr/bin/env bash
set -euo pipefail
d=$(cat "$HOME/.dsj-matcher-readiness-dir")
case "$d" in "$HOME"/deepsearchjobs-matcher-readiness.*) ;; *) exit 1;; esac
old=deepsearchjobs-google-matcher-gateway-1
ng=dsj-source-release-matcher-gateway-1
ingress=deepsearchjobs-google_matcher-ingress
export MATCHER_AUTH_FILE="$d/config.json" MATCHER_MODEL_FOLDER="$d/model"
export MATCHER_ENABLE_UPLOADS=true
export MATCHER_WORKER_IMAGE=dsj-worker-candidate:pdf-source-73d1cc4
export MATCHER_GATEWAY_IMAGE=dsj-gateway-candidate:pdf-source-73d1cc4
test "$(docker image inspect "$MATCHER_WORKER_IMAGE" --format '{{.Id}}')" = sha256:6176dc76487adc13b3607510334807683bf75894e5a9e652f2e695789a67e50c
test "$(docker image inspect "$MATCHER_GATEWAY_IMAGE" --format '{{.Id}}')" = sha256:7b33a5a4fe22981bb5e6484b5fc4e66f3701f7babe7c47d76563f1bc2c604c20
com=(docker compose -p dsj-source-release -f "$d/compose.matcher.staging.yml")
count_work(){
  docker exec "$old" python -c 'import sqlite3; db=sqlite3.connect("file:/state/queue.sqlite?mode=ro",uri=True); print(db.execute("select count(*) from operations where state!=\x27failed\x27").fetchone()[0])'
}
test "$(count_work)" = 0
feed=$(docker inspect deepsearchjobs-google-feed-1 --format '{{.Id}}')
auth=$(docker inspect deepsearchjobs-google-auth-1 --format '{{.Id}}')
model=$(docker inspect deepsearchjobs-google-matcher-model-1 --format '{{.Id}}')
old_disconnected=false
new_connected=false
rollback(){
  if "$new_connected"; then docker network disconnect "$ingress" "$ng" || true; fi
  if "$old_disconnected"; then docker network connect --alias matcher-gateway "$ingress" "$old"; fi
  "${com[@]}" down --timeout 3 >/dev/null 2>&1 || true
}
trap rollback EXIT
"${com[@]}" config --no-env-resolution --quiet
"${com[@]}" up -d --no-deps --no-build --wait --wait-timeout 90 matcher-one matcher-two
for n in one two; do
  w="dsj-source-release-matcher-$n-1"
  network="deepsearchjobs-google_matcher-$n-model"
  test "$(docker network inspect "$network" --format '{{.Internal}}')" = true
  docker network connect "$network" "$w"
  docker exec "$w" python -c 'import json; from urllib.request import urlopen; r=urlopen("http://matcher-model:11434/api/tags",timeout=4); assert any(m["name"].startswith("rm-qwen-probe:") for m in json.load(r)["models"])'
done
"${com[@]}" up -d --no-deps --no-build matcher-gateway
ready=false
for _ in $(seq 1 25); do
  if docker exec "$ng" python -c 'from urllib.request import urlopen; from urllib.error import HTTPError
try: urlopen("http://127.0.0.1:8308/match",timeout=3)
except HTTPError as e: assert e.code==403
else: raise SystemExit(1)' >/dev/null 2>&1; then ready=true; break; fi
  sleep 2
done
"$ready"
test "$(docker inspect "$ng" --format '{{.HostConfig.PortBindings}}')" = 'map[]'
test "$(count_work)" = 0
docker network disconnect "$ingress" "$old"
old_disconnected=true
test "$(count_work)" = 0
docker network connect --alias matcher-gateway "$ingress" "$ng"
new_connected=true
actual=$(docker inspect "$ng" --format '{{(index .NetworkSettings.Networks "deepsearchjobs-google_matcher-ingress").IPAddress}}')
docker run --rm --network "$ingress" --read-only --cap-drop ALL --security-opt no-new-privileges --memory 64m --cpus 0.2 --entrypoint python "$MATCHER_GATEWAY_IMAGE" -c 'import socket,sys; from urllib.request import urlopen; from urllib.error import HTTPError
assert socket.gethostbyname("matcher-gateway")==sys.argv[1]
try: urlopen("http://matcher-gateway:8308/match",timeout=4)
except HTTPError as e: assert e.code==403
else: raise SystemExit(1)
print("Existing private ingress resolves to corrected gateway")' "$actual"
for p in jobs match; do
 test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "https://jobs.signalworklabs.dev/$p")" = 403
done
test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' 'https://jobs.signalworklabs.dev/oauth2/sign_in?rd=%2Fmatch')" = 200
test "$(docker inspect deepsearchjobs-google-feed-1 --format '{{.Id}}')" = "$feed"
test "$(docker inspect deepsearchjobs-google-auth-1 --format '{{.Id}}')" = "$auth"
test "$(docker inspect deepsearchjobs-google-matcher-model-1 --format '{{.Id}}')" = "$model"
touch "$d/source-release-active"
trap - EXIT
echo 'PDF timeout fix live; original failed attempt remains in the old private workspace.'

