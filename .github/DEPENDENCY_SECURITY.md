# Dependency security checks

The read-only dependency-security workflow runs on PRs into main, pushes to
main, manual runs, and weekly even when no PR changes. It does not log in to a
registry, publish images, deploy, or access private application data.

- npm: scan each of the three committed lockfiles, including development
  dependencies; moderate and above fail. No dependency installation or
  lifecycle scripts are needed.
- Python: strictly audit both hash-locked private Matcher dependencies, including
  transitives, without installing the application packages. Any advisory or
  skipped dependency fails the check.
- Containers: build the private feed and gateway on Linux ARM64, then scan the
  exact local image archives for high/critical OS and library advisories
  (including unfixed advisories). No Docker socket is passed to the scanner.

The workflow now also builds the ARM Matcher worker from the pinned public
upstream Git commit using the tracked `prepare-worker-context` script. It
probes the exact image's non-root private health endpoint with no network or
persistent data, then scans an archive of that candidate. A separate job
builds a temporary ARM64 wrapper over the pinned official Ollama runtime,
installs the exact signed Ubuntu fixes, then exercises the real non-root
service without network/model weights and scans the exact image archive. Both use the same strict high and
critical threshold, including unfixed advisories.

The current live workers were separately built and are not asserted identical
to the new CI candidate. Compare their immutable image IDs and test the exact
replacement before any deployment. The prior live Ollama runtime digest (`d7edb565…`) was verified against the old Compose pin. The ARM64 Ollama v0.40.26 vendor base uses x/net v0.64.0; the patched wrapper is a separate candidate and production is not switched. The original upstream worker deployment also
has separate, incompletely locked runtime dependencies (including unpinned
`hf_xet`); npm audits cover its frontend/backend but not that Python runtime.
This workflow does not establish security of all services, model artifacts,
or the original upstream deployment.

Dependabot configuration asks GitHub for weekly dependency update PRs. This
does not enable repository-level alerts or security updates by itself, and
custom Python input/hash filenames must be checked for updater support. Review
and regenerate hash locks when an upstream version changes, and never merge
an update PR before the check results are reviewed. A finding must be fixed
or the release held; do not ignore advisories just to get a passing check.

## December 23 remediation

The initial Debian candidates had unfixed base distribution advisories.
Both private service candidates now use the official pinned Python 3.13
Alpine 3.24 base and signed Alpine package upgrades. All six original
gateway dependencies downloaded successfully with their existing hashes
for CPython 3.13/musllinux ARM64: cffi and cryptography have native wheels
and the remaining four dependencies have universal wheels. No package
version, service path, port, or numeric user changed. This is a candidate
base change, not a production migration; the separately built model worker
and its glibc lock are untouched.

The gateway uses hash-pinned pip 26.3.1 with patched vendored msgpack and
urllib3 during build. Neither private service needs an installer at runtime,
so both remove pip and ensurepip's bundled wheel. CI checks non-root UID/GID,
CA trust, SQLite, imports, absence of installers, and runs existing
synthetic feed/authorization/ownership/PDF tests inside exact candidates
on native Linux ARM64 with no network, read-only filesystems, and temporary
test state. App source is not overlaid, only synthetic tests and the
hash-verified test-only PDF reader. The actual candidate build/test/scan
must pass before any release is considered. No scan findings are suppressed.

Legacy npm lockfiles were updated within their existing direct dependency
ranges using `npm audit fix --package-lock-only --ignore-scripts` (no
`--force`). The root audit cleared, the legacy backend reduced to 12
findings (5 moderate, 7 high), and the legacy frontend to 2 (1 low, 1
moderate); both legacy TypeScript builds succeeded after script-free
`npm ci`. Remaining findings need separately reviewed dependency upgrades,
and any remaining candidate image findings still block release. This is
not a claim of a clean full-stack audit.

The second remediation round upgraded the existing adm-zip, protobufjs, and
sharp pins to 0.6.1, 7.6.6, and 0.35.6 respectively, within their immediate
dependents' stated compatible ranges. Removed the global brace-expansion 1.x
override so each consumer can resolve its intended major version. Updated
i18next to the fixed 26.x line and migrated the removed `initImmediate`
option to `initAsync` per the upstream migration guide; the patched
i18next-http-backend 4.x is retained. Root and frontend audits now clear;
backend has four remaining findings. Both builds and three offline synthetic
tests passed, covering the compiled Fastify translation/ICU plugin,
React locale rendering/fallback, and the patched ZIP, protobuf, and native
image APIs. These checks run independently of the audit result in CI.

## December 24 remediation candidate

The remaining four audit rows were caused by two outdated upstream dependency
ranges. Instead of downgrading ExcelJS, forcing an audit fix, or suppressing a
finding, the candidate uses two scoped, exact npm overrides:

- Only `@fastify/swagger-ui` resolves `@fastify/static@11.0.0`, which allows
  patched glob 14.0.9 and minimatch 11.0.22. The direct Swagger UI and Fastify
  dependency versions remain unchanged. The smoke registers the development
  documentation plugin, requests its generated OpenAPI spec, page and local
  JavaScript/CSS, and checks missing assets and CSP.
- Only `exceljs` resolves `unzipper@0.12.5` (patched Zip Slip advisory
  GHSA-2756-j7rr-9464). Workbook roundtrip, streaming reader, and the actual
  compiled company CSV/XLSX upload route are exercised with fake database
  writes and synthetic data.

Both overrides are outside the immediate dependents' published ranges; they
are intentional, narrowly scoped compatibility candidates, not a claim of
upstream support. Remove each override when an upstream release supports the
patched version and rerun these tests plus the unchanged strict npm audit.
The new lockfile resolves zero npm audit findings in the backend at the time
of the check. CI must still pass; worker image coverage remains as documented
above. No production configuration or application data is changed.

## December 25 worker/model qualification

The first worker image scan found 39 OS rows (2 critical: SQLite and zlib)
and five high Python rows from old installer/vendor tooling; the application's
hash lock already requires urllib3 2.8.0. The current candidate moves to
Wolfi glibc CPython 3.13, keeps the existing fully hashed ARM64 dependency
closure, puts the installer in a discarded build stage and verifies CA trust
and native wheel imports. The model pin uses the official v0.40.26 ARM64
manifest published December 24, whose source go.mod specifies x/net v0.64.0
(fixed for the old image's Go advisories). These changes need strict scans and
actual synthetic model/worker workflow qualification; neither image is a
release authorization. No findings are suppressed.

The v0.40.26 vendor scan cleared the original Go and glibc findings, leaving
two high shadow-utils rows (CVE-2026-150246, `login` and `passwd`). Ubuntu
noble-security's ARM64 package metadata lists the fixed release
`1:4.13+dfsg1-4ubuntu3.4` for both. No newer official Ollama release was
available at review. `matcher_runtime/Dockerfile.model` upgrades only those
packages through the signed apt repository, verifies exact installed versions,
and keeps the vendor executable and CMD. CI builds, probes and scans the
wrapper, not the vulnerable vendor base. The staging Compose now requires the
verified model image (`MATCHER_MODEL_IMAGE`) alongside the verified worker and
gateway images. Future operator invocations using that example must supply the
reviewed local model image ID; previously copied production configuration and
historical pinned activation scripts are unchanged. A full inference and
rollback rehearsal remains required before model/worker replacement. No runtime
or scanner exception is introduced.
