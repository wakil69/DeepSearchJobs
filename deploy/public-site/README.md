# Jobs public landing preview

This static page is a reviewable marketing asset, not a public job feed. All visible sample listings, résumé text and tracker entries are invented. Visuals are hand-authored in HTML/CSS to illustrate the current private feed and matcher flow; they are not production data or live app screenshots. No script, form, storage, analytics, external asset, API call, or private token is included.

The current Jobs gateway protects its entire host behind the Google proxy, with an explicit `X-Robots-Tag: noindex, nofollow`. This change does **not** alter that policy, Caddy, Compose, OAuth, routing, or any Jobs service. The two workspace actions link to the established private host. They do not promise open registration.

For local review, open `index.html` from a static HTTP server serving **only this directory**. The preview deliberately declares `noindex, nofollow` and no canonical URL until an approved public destination exists. A later, separate rollout can publish only these static assets on an approved studio marketing origin, with an explicit public canonical URL; never bypass the Jobs auth proxy or publish the repo root / deployment directory. Verify anonymous requests to every private Jobs path still require sign-in and cannot return private data before approving that rollout.

Run `PYTHONDONTWRITEBYTECODE=1 python3 deploy/test_public_site.py` from the repository root for the dependency-free static-boundary checks.
