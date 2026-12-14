"""Private production-entry candidate. Must sit behind verified OAuth ingress."""
from pathlib import Path
import json
import os

from matcher_adapter import ResumeMatcher
from matcher_certs import GoogleCertificates
from matcher_google import GoogleBoundary, google_token_verifier
from matcher_listings import resolve_listing
from matcher_portal import Portal
from matcher_queue import MatchQueue
from matcher_workflow import MatcherWorkflow


def from_private_config(config_path="/run/matcher/config.json", state_path="/state"):
    config_file = Path(config_path)
    if config_file.stat().st_mode & 0o077:
        raise ValueError("Matcher config must be private")
    with config_file.open("rb") as source:
        raw = source.read(16_385)
    if len(raw) > 16_384:
        raise ValueError("Matcher config is invalid")
    conf = json.loads(raw)
    state = Path(state_path)
    sessions = bytes.fromhex(conf["session_secret"])
    forms = bytes.fromhex(conf["form_secret"])
    if sessions == forms:
        raise ValueError("Use independent session and form secrets")
    boundary = GoogleBoundary(audience=conf["audience"], allowed=conf["accounts"],
                              pins=state/"pins.sqlite", session_secret=sessions,
                              verify=google_token_verifier(GoogleCertificates()))
    boundary.init_pins()
    allow_uploads = os.environ.get("MATCHER_ENABLE_UPLOADS") == "true"
    workspace = MatcherWorkflow(MatchQueue(state/"queue.sqlite"), ResumeMatcher, resolve_listing)
    if allow_uploads:
        workspace.start()
    return Portal(("0.0.0.0", 8308), boundary, workspace, forms, allow_uploads=allow_uploads)


if __name__ == "__main__":
    os.umask(0o077)
    from_private_config().serve_forever()
