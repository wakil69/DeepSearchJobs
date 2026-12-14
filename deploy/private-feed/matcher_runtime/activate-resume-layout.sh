#!/usr/bin/env bash
set -euo pipefail
d=$(cat "$HOME/.dsj-matcher-readiness-dir")
case "$d" in "$HOME"/deepsearchjobs-matcher-readiness.*) ;; *) exit 1;; esac
g=dsj-source-release-matcher-gateway-1
ingress=deepsearchjobs-google_matcher-ingress
old=dsj-gateway-candidate:pdf-source-73d1cc4
new=dsj-gateway-candidate:resume-layout-6120724
export MATCHER_AUTH_FILE="$d/config.json" MATCHER_MODEL_FOLDER="$d/model"
export MATCHER_ENABLE_UPLOADS=true MATCHER_WORKER_IMAGE=dsj-worker-candidate:pdf-source-73d1cc4 MATCHER_GATEWAY_IMAGE="$new"
com=(docker compose -p dsj-source-release -f "$d/compose.matcher.staging.yml")
test "$(docker image inspect "$new" --format '{{.Id}}')" = sha256:23afa9cf8c6628cc2321e174c7d0206c7e4b8bb09809b381eb25b6555f7d5897
if test "$(docker inspect "$g" --format '{{.Image}}')" = "$(docker image inspect "$new" --format '{{.Id}}')"; then
  echo 'Résumé layout release already running.'
  exit 0
fi
test "$(docker inspect "$g" --format '{{.Image}}')" = "$(docker image inspect "$old" --format '{{.Id}}')"
idle(){
  test "$(docker exec "$g" python -c 'import sqlite3; db=sqlite3.connect("file:/state/queue.sqlite?mode=ro",uri=True); print(db.execute("select count(*) from operations where state in (\x27queued\x27,\x27running\x27)").fetchone()[0])')" = 0 || return 1
  for n in one two; do
    test "$(docker exec "dsj-source-release-matcher-$n-1" python -c 'import json,pathlib; print(sum(len(rows) for p in pathlib.Path("/data").glob("*.json") for k,rows in json.loads(p.read_bytes()).items() if k in {"resumes","jobs","improvements"}))')" = 0 || return 1
  done
}
if ! idle; then echo 'Existing résumé workspace retained; release deferred.'; exit 3; fi
detached=false
changed=false
restore(){
  if "$changed"; then
    MATCHER_GATEWAY_IMAGE="$old" "${com[@]}" up -d --no-deps --no-build --force-recreate matcher-gateway
    docker network connect --alias matcher-gateway "$ingress" "$g" || true
  elif "$detached"; then
    docker network connect --alias matcher-gateway "$ingress" "$g"
  fi
}
trap restore EXIT
docker network disconnect "$ingress" "$g"
detached=true
sleep 2
if ! idle; then echo 'Existing résumé workspace retained; release deferred.'; exit 3; fi
changed=true
"${com[@]}" up -d --no-deps --no-build --force-recreate matcher-gateway
ready=false
for i in $(seq 1 25); do
 if docker exec "$g" python -c 'from urllib.request import urlopen; from urllib.error import HTTPError
try: urlopen("http://127.0.0.1:8308/match/original?draft=example",timeout=2)
except HTTPError as e: assert e.code==403
else: raise SystemExit(1)' >/dev/null 2>&1; then ready=true; break; fi
 sleep 2
done
"$ready"
docker network connect --alias matcher-gateway "$ingress" "$g"
test "$(curl -sS --max-time 8 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/jobs)" = 403
test "$(curl -sS --max-time 8 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/match)" = 403
test "$(curl -sS --max-time 8 -o /dev/null -w '%{http_code}' 'https://jobs.signalworklabs.dev/oauth2/sign_in?rd=%2Fmatch')" = 200
# The browser host remains routed through the same Google proxy.
touch "$d/layout-release-active"
trap - EXIT
echo 'Résumé layout and unchanged original PDF download are live.'

