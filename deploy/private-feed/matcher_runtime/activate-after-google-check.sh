#!/usr/bin/env bash
# Called only for the requested rollout; no match uploads until a real allowed
# identity has reached the read-only portal. No account values are read.
set -euo pipefail
d=$(cat "$HOME/.dsj-matcher-readiness-dir")
case "$d" in "$HOME"/deepsearchjobs-matcher-readiness.*) ;; *) exit 1;; esac
deploy="$HOME/deepsearchjobs-fork/deploy/private-feed"
export MATCHER_AUTH_FILE="$d/config.json" MATCHER_GATEWAY_IMAGE=dsj-gateway-candidate:oauth-readiness
export MATCHER_WORKER_IMAGE=dsj-worker-candidate:ba718cc MATCHER_MODEL_FOLDER="$d/model"
export MATCHER_FEED_IMAGE=dsj-feed-candidate:resume-link
export MATCHER_ENABLE_UPLOADS=false JOBS_ENABLE_MATCHER_LINK=false
base=(docker compose -p deepsearchjobs-google --project-directory "$deploy" -f "$deploy/compose.yml")
current=("${base[@]}" -f "$d/compose.matcher.staging.yml" -f "$d/compose.matcher.activation.example.yml")
next=("${base[@]}" -f "$d/compose.matcher.staging.yml" -f "$d/compose.matcher.activation.next.yml")
confirmed=$(docker exec deepsearchjobs-google-matcher-gateway-1 python -c \
'import sqlite3; db=sqlite3.connect("file:/state/pins.sqlite?mode=ro",uri=True); print(db.execute("SELECT COUNT(*) FROM google_pins").fetchone()[0])')
if ! [[ "$confirmed" =~ ^[12]$ ]]; then printf 'Waiting for a real Google sign-in.\n'; exit 3; fi
for n in matcher-one matcher-two matcher-model; do
  test "$(docker inspect "deepsearchjobs-google-$n-1" --format '{{.State.Health.Status}}')" = healthy
done
test "$(docker inspect deepsearchjobs-google-feed-1 --format '{{.Image}}')" = sha256:f65fc67665b3dcda50932d4a4364e9480e64e4abe355c6b1fb3322d838ea0022
rollback(){
  MATCHER_ENABLE_UPLOADS=false JOBS_ENABLE_MATCHER_LINK=false "${current[@]}" up -d --no-deps --no-build --force-recreate matcher-gateway
  "${base[@]}" up -d --no-deps --no-build --force-recreate feed
}
trap rollback EXIT
MATCHER_ENABLE_UPLOADS=true JOBS_ENABLE_MATCHER_LINK=true "${next[@]}" up -d --no-deps --no-build --force-recreate matcher-gateway feed
expected=false
for _ in $(seq 1 30); do
  if docker exec deepsearchjobs-google-matcher-gateway-1 python -c 'from urllib.request import urlopen; from urllib.error import HTTPError
try: urlopen("http://127.0.0.1:8308/match",timeout=2)
except HTTPError as e: assert e.code==403
else: raise SystemExit(1)' >/dev/null 2>&1; then expected=true; break; fi
  sleep 2
done
"$expected"
docker exec deepsearchjobs-google-feed-1 python -c 'from urllib.request import urlopen,Request; assert urlopen(Request("http://127.0.0.1:8307/health",headers={"Host":"feed:8307"}),timeout=3).status==200; import app; assert "Find a job and prepare" in app.shell("AI Engineer","","mid")'
docker exec deepsearchjobs-google-matcher-gateway-1 python -c 'import os; assert os.environ["MATCHER_ENABLE_UPLOADS"]=="true"'
test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/jobs)" = 403
test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' https://jobs.signalworklabs.dev/match)" = 403
test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' 'https://jobs.signalworklabs.dev/oauth2/sign_in?rd=%2Fmatch')" = 200
trap - EXIT
printf 'Matcher enabled behind Google; feed link on; anonymous routes blocked.\n'

