# Hosted Resume Matcher integration checkpoint

This branch carries an **unwired adapter**, not a working hosted feature.
Production access remains unchanged. The API contract is from the reviewed
srbhr/Resume-Matcher source at 943aaf94f5a8e8ec32e8c33cb2905f438920d1b5.
Do not deploy the unmodified upstream app to a public interface.

Use one Google login and website, with separate private Resume Matcher
containers/data volumes per account. The upstream master resume is shared
inside a runtime by default, so it is not safe for both accounts to use
one runtime or one SQLite/TinyDB path. Pin the upstream code and all images.
Do not store names, emails, credentials, or real CVs in git.

Before enabling any route:
- Configure isolated ingress and verified Google identity. Strip user-supplied
  identity headers at the edge and revalidate the email is exactly one known
  principal on the trusted hop; reject duplicate, malformed and missing headers.
  Add tests spoofing these headers on both authenticated and anonymous requests.
- Derive the internal destination server-side from a one-to-one mapping. Mount
  each tenant's storage in only that tenant's runtime; use a private network,
  no published upstream ports, no broad API proxy, and no config routes.
  An internal-only inference endpoint must not cache inputs between requests
  or forward data externally. No external model is approved.
- Add the Jobs upload/preview/approve UI with bounded input reads, server-side
  CSRF (bind to operation/account/session), rate limits, deletion, and no-store
  for every private response. Accept only supported documents; enforce
  page/decompression/processing limits and document-scanner isolation before
  accepting arbitrary PDFs or DOCX. Do not log resume text or model prompts.
  Fetch any job description only from the fixed public Himalayas API and
  recheck that it is active and explicitly India-eligible.
- Start only one inference operation at a time across both accounts. Verify an
  ARM64 image and dependency versions, benchmark representative synthetic parsing,
  preview, and PDF export on the VPS (2 vCPUs, about 7.9 GiB available at the
  preflight, no swap); check search response and other services remain healthy.
- In staging, use two synthetic signed-in accounts and test both directions for
  read, preview, confirmation, export, and deletion with guessed/reused IDs.
  Verify Google authorization persists and old anonymous/unsupported behavior
  remains private. Keep employer submission manual.

## Synthetic acceptance stage

Run `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_matcher_staging -v` from this directory.
All listeners bind to localhost and are started and stopped by the test.
The fixture UI previews only a fake document, lists and reopens owned drafts,
confirms a draft, returns fake PDF bytes and deletes synthetic resume records.
Two mock Matcher HTTP services use separate temporary SQLite files. These
are not production containers, and PDF bytes prove request routing only.

The gateway adapter requires a timestamped, request-bound signature from a
trusted ingress and rejects absent, forged, ambiguous and expired identity
headers. In the harness the mock ingress resolves its own test session and
signs a canonical Google `issuer + sub`. Email and request-supplied slots are
not identity. In production validate the real OIDC issuer, audience, expiry
and signature before creating the session and signed identity. Do not
treat the loopback fixture signer or current downstream email allowlist as
verification of a real Google subject. See Google's OIDC definition:
https://developers.google.com/identity/openid-connect/openid-connect

Still required before production: the real trusted OAuth ingress, isolated
upstream ARM containers, local inference benchmark, legitimate upload/preview
and actual PDF render, and persistent account data quotas/deletion. Upstream's
job-description router has no delete endpoint; the mock resume deletion is not
a production data-erasure guarantee. Profile recovery, complete data deletion
and the hosted UX are not claimed by this harness.

## Backend-only candidate (December 14)

The bundled Next frontend must not be used in this rollout. Its production
dependency scan reported critical/high results, and the old Python lock also
had matches. The replacement worker builds from the pinned upstream Git
object, allows only health/upload/read/preview/approve/delete/job-upload,
drops LiteLLM and uses one fixed internal Ollama destination. The generated
44-distribution ARM lock had zero matches in an OSV batch on Dec 14. This
is a time-bounded package check only, not an image audit or a security guarantee.
The exact lock installed and passed local Mac ARM contract tests under the
reduced routes. Windows/other environments were not tested.

`matcher_runtime/prepare-worker-context <upstream-checkout> <new-context>`
copies only pinned app source, the license and build inputs, not local
configuration, keys or resumes. An isolated Linux ARM build and private model
benchmark on the actual VPS are still required. Do not run the full upstream
container, install globally, or prune unrelated Docker resources.

The Google boundary uses Google's signature verifier and checked claims, plus
a one-time pin to a single stable subject per private account slot. Wire it
behind the existing signed-in proxy only after confirming the edge removes
client Authorization, the proxy forwards only its verified Google ID token,
and the gateway never forwards that token to workers. Use a private,
cached CA-verified key transport and an independent session key. Expired
OAuth tokens must fail closed; verify sign-in/refresh behavior before release.

Smoke evidence: test-only RSA issuer fixture verifies signatures and rejects
the wrong key/audience. Actual upstream DOCX conversion and approve/fetch were
tested across separate worker databases using synthetic resumes and a simulated
model result. The PDF exporter retrieves the approved document from the same
account worker, checks its parent, and generates text-selectable Latin-script
PDF locally; custom-section exports fail instead of silently dropping fields.

Outstanding: wire the pending Jobs UI and Google gateway into the private
routing, give each worker its own encrypted or access-controlled volume and
network, constrain file parsing, implement complete deletion and bounded
retention, and verify real model quality and latency (one at a time), the full
two-account HTTP workflow, auth refresh, backups, and rollback in private
staging. No real resume or private OAuth credentials were used in these tests.

## Local gateway components (December 14)

The text-only DOCX admission check rejects unsupported archive parts,
external relationships, and files beyond the compressed and expanded
limits. It still needs to be called at the upload route before the isolated
parser. It is deliberately not a general DOCX/PDF scanner.

The queue persists only opaque operation references and verified account
keys. It accepts one active request per account and leases one operation at
a time across both accounts. A running lease does not expire into another
inference job; only a supervisor that has stopped the old inference can
mark it interrupted. This does not implement a service runner or expiry of
the separately stored résumé data.

## Release candidate: draft for the chosen listing

- Drafts are made only for the listing the user picks: each India-eligible
  Jobs row links to `/match?listing=<path>`. The automatic role-search pick
  was removed (Dec 16). With a draft open for one listing, another listing
  shows a 409 asking to delete the current draft first, so a draft is never
  reused for a different job. The approved page links that job's Apply URL.
  The existing provider Apply link is retained; no application is submitted.
- The current launch profile is one temporary draft, not a persistent résumé
  library or background application service. Users review the draft and approve
  before PDF export. Unsupported content must fail visibly rather than disappear.
- Six hashed Python gateway package pins had zero OSV matches at the check.
  The gateway no longer imports ReportLab or Pillow. Its text-only PDF uses no
  HTML markup, embedded images, links, or network readers.
- The two tenants need independent ephemeral workers, distinct private
  links to the model, and the tested single runner. No worker publishes ports.
  `compose.matcher.staging.yml` declares this layout but leaves live ingress
  unchanged. The Feed link is off by default.
- Before real uploads: prove the full isolated two-account release smoke with
  the actual model, then verify current Google token forwarding, refresh and
  rollback behind Jobs with an authorized sign-in. The stand-in identities in
  `smoke_matcher_release.py` are for a disposable internal test only.

The optional activation overlay is an example, not a deployed configuration.
It routes only `/match` and `/match/` to the private gateway using the existing
Google proxy. The public edge must strip client-supplied Authorization, and
the proxy must not accept an inbound token as a login substitute. The gateway
still independently verifies Google's ID token with the dedicated audience.
Keeping the base Compose configuration unmodified permits rollback by
restoring the previous feed/auth images and running the base configuration
for only those two services. Recheck the live signed-out 403, signed-in feed,
refresh, and internal route behavior before permitting uploads.

## PDF upload profile

The file picker accepts .pdf or .docx up to 2 MiB. PDF requires selectable
text and at most five pages; scans, protected/interactive documents,
excessive text and failed extraction are rejected rather than silently
creating a draft from partial data. Extraction uses the already pinned
PDFMiner package in a short-lived child process with CPU, memory and output
limits inside the private worker. Only extracted text reaches the local
model. PDF files go through the same approval and deletion flow as Word.
The rollout only replaces idle Matcher gateway and worker containers. It
does not replace Jobs, Google sign-in or the model.
