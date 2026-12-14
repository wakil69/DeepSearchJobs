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
