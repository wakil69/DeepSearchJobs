#!/usr/bin/env bash
set -euo pipefail
deploy="$HOME/deepsearchjobs-fork/deploy/private-feed"
d=$(cat "$HOME/.dsj-matcher-readiness-dir")
case "$d" in "$HOME"/deepsearchjobs-matcher-readiness.*) ;; *) exit 1;; esac
old_gate=dsj-gateway-candidate:oauth-readiness
old_worker=dsj-worker-candidate:ba718cc
new_gate=dsj-gateway-candidate:pdf-0fdf86b
new_worker=dsj-worker-candidate:pdf-grounded
old_gate_id=$(docker image inspect "$old_gate" --format '{{.Id}}')
test "$(docker image inspect "$new_gate" --format '{{.Id}}')" = sha256:8d75e1e0f9a303d3e79a37690e83ea705da4f0c1e9fb01ad502a2b3c90dfce97
test "$(docker image inspect "$new_worker" --format '{{.Id}}')" = sha256:0fd81f568862eeb73f384666a0f8c1992875cb48b54d280a3841a7a56f4ff080
export MATCHER_AUTH_FILE="$d/config.json" MATCHER_MODEL_FOLDER="$d/model"
export MATCHER_ENABLE_UPLOADS=true JOBS_ENABLE_MATCHER_LINK=true MATCHER_FEED_IMAGE=dsj-feed-candidate:resume-link
export MATCHER_GATEWAY_IMAGE="$new_gate" MATCHER_WORKER_IMAGE="$new_worker"
com=(docker compose -p deepsearchjobs-google --project-directory "$deploy" -f "$deploy/compose.yml" -f "$d/compose.matcher.staging.yml" -f "$d/compose.matcher.activation.next.yml")
gateway=deepsearchjobs-google-matcher-gateway-1
ingress=deepsearchjobs-google_matcher-ingress
test "$(docker inspect "$gateway" --format '{{.Image}}')" = "$old_gate_id"
test "$(curl -sS --max-time 8 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/jobs)" = 403
test "$(curl -sS --max-time 8 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/match)" = 403
# No resume content or subjects are read. Don't replace an active workspace.
queue_count() {
  docker exec "$gateway" python -c 'import sqlite3; db=sqlite3.connect("file:/state/queue.sqlite?mode=ro",uri=True); print(db.execute("select count(*) from operations").fetchone()[0])'
}
if test "$(queue_count)" != 0; then echo 'Existing temporary drafts present; left production unchanged.'; exit 3; fi
changed=false
detached=false
rollback(){
  if "$changed"; then
    MATCHER_GATEWAY_IMAGE="$old_gate" MATCHER_WORKER_IMAGE="$old_worker" "${com[@]}" up -d --no-build --no-deps --wait --wait-timeout 90 matcher-one matcher-two
    MATCHER_GATEWAY_IMAGE="$old_gate" MATCHER_WORKER_IMAGE="$old_worker" "${com[@]}" up -d --no-build --no-deps matcher-gateway
  elif "$detached"; then
    docker network connect --alias matcher-gateway "$ingress" "$gateway"
  fi
}
trap rollback EXIT
docker network disconnect "$ingress" "$gateway"
detached=true
sleep 3
if test "$(queue_count)" != 0; then echo 'A new draft arrived; restoring ingress without changing workspace data.'; exit 3; fi
changed=true
"${com[@]}" up -d --no-build --no-deps --wait --wait-timeout 90 matcher-one matcher-two
"${com[@]}" up -d --no-build --no-deps matcher-gateway
ready=false
for _ in $(seq 1 30); do
  if docker exec "$gateway" python -c 'from urllib.request import urlopen; from urllib.error import HTTPError
try: urlopen("http://127.0.0.1:8308/match",timeout=2)
except HTTPError as e: assert e.code==403
else: raise SystemExit(1)' >/dev/null 2>&1; then ready=true; break; fi
  sleep 2
done
"$ready"
docker exec "$gateway" python -c 'import os, matcher_portal; assert os.environ["MATCHER_ENABLE_UPLOADS"]=="true"; assert "PDF with selectable text" in matcher_portal.LIMITED'
test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/jobs)" = 403
test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/match)" = 403
test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' 'https://jobs.signalworklabs.dev/oauth2/sign_in?rd=%2Fmatch')" = 200
trap - EXIT
echo 'PDF upload enabled behind the existing Google sign-in; Jobs and OAuth were not replaced.'

