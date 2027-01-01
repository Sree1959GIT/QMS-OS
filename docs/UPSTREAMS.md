# QMS OS — Upstream components

One entry per adopted upstream, with the fields `docs/SPECIFICATION.md` asks for: version or tag, checked date, licence,
interface used, privacy behaviour, OS fit and the tests that pass with it. A licence entry records what the package
metadata states; it is not a legal opinion. Installed package metadata is a **secondary** source; a licence is
*verified* only when read from the project's own repository, release page or model card at a recorded tag, commit or
digest. Each primary read records the source URL, the commit SHA or digest, and the date read.

Tiers (legend; the meanings used below and in `docs/HANDOFF.md`):

- **A** — base application stack (`apps/api` core and `dev` dependencies): pinned versions; licences read at the
  tag's commit, installed package metadata only as a secondary source.
- **B** — model runtime and local models: recorded from primary sources, not adopted.
- **C** — services named in the specification: one version-and-licence row each, not adopted; feature claims are
  not verified unless a note names the file read.
- **D** — named, not adopted, not inspected.

## Base application stack (`apps/api`, core and `dev` dependencies; added 2026-10-07)

Versions are the pins in `apps/api/constraints-ci.txt`, confirmed against the installed `.venv` (Python 3.12.7) on
2026-10-07. The secondary column is the installed metadata (`License-Expression`, else `License`, else the licence
classifier); the repository is the one named in that metadata.

**Primary-source check (read 2026-10-07, read-only WebFetch, no credentials).** For each package: the tag's commit
from `https://api.github.com/repos/<repo>/git/ref/tags/<tag>` (annotated tags dereferenced through `…/git/tags/<sha>`),
then the licence file at `https://github.com/<repo>/blob/<commit>/<file>`. A first attempt to read FastAPI's commit
from `…/commit/0.141.1.patch` (a guessed URL form) returned `404`; the documented ref endpoint above was used instead.
The licence column names the licence the file states; it is not a legal opinion.

| Package | Version | Repository, tag | Tag commit | Licence file at that commit | Licence (primary) | Metadata (secondary) | Used for |
|---|---|---|---|---|---|---|---|
| fastapi | 0.141.1 | `fastapi/fastapi`, `0.141.1` | `95f8322ee1dcda7ceace7b1c4f6c9915b36d748f` | `LICENSE` (read at the tag) | MIT | MIT | Web framework (`qms_os.api`) |
| starlette | 1.7.0 | `Kludex/starlette`, `1.7.0` | `2269e9a08c1edd3dfdea865710f40f84c857b623` | `LICENSE.md` | BSD-3-Clause | BSD-3-Clause | FastAPI's ASGI toolkit; test client |
| pydantic | 2.13.5 | `pydantic/pydantic`, `v2.13.5` | `001dea020e0809844e5b17666432c9135a976f46` | `LICENSE` | MIT | MIT | Request and response models |
| pydantic-core | 2.46.5 | `pydantic/pydantic` (folder `pydantic-core`), `core-v2.46.5` | `001dea020e0809844e5b17666432c9135a976f46` (same commit) | `pydantic-core/LICENSE` | MIT | MIT | Pydantic's compiled core |
| pydantic-settings | 2.15.0 | `pydantic/pydantic-settings`, `v2.15.0` | `f725ca187bee4212e9ef799eefa3cb25be788462` | `LICENSE` | MIT | MIT | Settings from environment variables |
| sqlalchemy | 2.1.1 | `sqlalchemy/sqlalchemy`, `rel_2_1_1` | `5b470bec3440c30f7d2d9cc49bcbc844aa304a99` | `LICENSE` | MIT | MIT | ORM and database access |
| uvicorn | 0.54.0 | `Kludex/uvicorn`, `0.54.0` | `3eb9a9ab9af69005c687728097461c1fd2a95db9` | `LICENSE.md` | BSD-3-Clause | BSD-3-Clause | ASGI server (`tests/test_startup_smoke.py`) |
| h11 | 0.16.0 | `python-hyper/h11`, `v0.16.0` | `1c5b07581f058886c8bdd87adababd7d959dc7ca` | `LICENSE.txt` | MIT | MIT | Uvicorn and httpcore HTTP/1.1 |
| click | 8.5.0 | `pallets/click`, `8.5.0` | `8b19813f2bfca99f1018a587a8cf54fc959f2e5d` | `LICENSE.txt` | BSD-3-Clause | BSD-3-Clause | Uvicorn command line |
| colorama | 0.4.6 | `tartley/colorama`, `0.4.6` | `3de9f013df4b470069d03d250224062e8cf15c49` | `LICENSE.txt` | BSD-3-Clause | BSD License (classifier only) | Click on Windows only |
| anyio | 4.15.1 | `agronholm/anyio`, `4.15.1` | `ffcd1542cd6d127980205f90a0100078849dd703` | `LICENSE` | MIT | MIT | Starlette and httpx async layer |
| idna | 3.20 | `kjd/idna`, `v3.20` | `d55e65e1a3b1ede7f556bc202738066f5597e249` | `LICENSE.md` | BSD-3-Clause | BSD-3-Clause | anyio and httpx host names |
| annotated-types | 0.8.0 | `annotated-types/annotated-types`, `v0.8.0` | `9eb96680138269811a39d838d720abc3dce33954` | `LICENSE` | MIT | MIT | Pydantic constraints |
| annotated-doc | 0.0.5 | `fastapi/annotated-doc`, `0.0.5` | `ef48d6ad51d226f772fd9c5284f55199afe4007c` | `LICENSE` | MIT | MIT | FastAPI parameter docs |
| typing-extensions | 4.16.0 | `python/typing_extensions`, `4.16.0` | `f29cd28d8ed7642cafb1d18daf5aa41be6a5c0aa` | `LICENSE` | PSF-2.0 (the file also carries the historical BeOpen, CNRI and CWI Python licences and a zero-clause BSD licence for documentation code) | PSF-2.0 | Typing back-ports |
| typing-inspection | 0.4.4 | `pydantic/typing-inspection`, `v0.4.4` | `83d4dbb74fc367db4403c76be8c0f83cd4b63fbe` | `LICENSE` | MIT | MIT | Pydantic type introspection |
| python-dotenv | 1.2.3 | `theskumar/python-dotenv`, `v1.2.3` | `49515afee2d50c33cad9419b3800b3a0dc93fc59` | `LICENSE` | BSD-3-Clause | BSD-3-Clause | pydantic-settings `.env` support (QMS OS does not point it at `.env`) |
| pytest | 9.1.1 | `pytest-dev/pytest`, `9.1.1` | `cf470ec0bf7eb89cd97dd56df4859eae5db46447` | `LICENSE` | MIT | MIT | Tests (`dev` extra) |
| pluggy | 1.6.0 | `pytest-dev/pluggy`, `1.6.0` (read 2026-10-09; repository from the project's own documentation, https://pluggy.readthedocs.io/en/stable/, "Fork me on GitHub" link, and the PyPI page's provenance section, https://pypi.org/project/pluggy/1.6.0/, which names the same publishing commit) | `fd08ab5f811a9b2fa9124ae8cbbd393221151e2c` (lightweight tag) | `LICENSE` | MIT ("The MIT License (MIT)") | MIT | pytest plugins |
| iniconfig | 2.3.0 | `pytest-dev/iniconfig`, `v2.3.0` | `7faed13ae50bad7c5da3f5782f254a8a7736bb84` | `LICENSE` | MIT | MIT | pytest configuration |
| packaging | 26.3 | `pypa/packaging`, `26.3` | `929fd4b1410ac7ef61ef3f45b2f5d7e87711a9b5` | `LICENSE`, `LICENSE.BSD` (`LICENSE.APACHE` not read) | Apache-2.0 OR BSD-2-Clause (`LICENSE`: "either of the licenses found in LICENSE.APACHE or LICENSE.BSD") | Apache-2.0 OR BSD-2-Clause | pytest version handling |
| pygments | 2.21.0 | `pygments/pygments`, `2.21.0` | `a43b45dcf081b6010c6ab4428f149f7f6d2499c4` | `LICENSE` | BSD-2-Clause | BSD-2-Clause | pytest output |
| httpx | 0.28.1 | `encode/httpx`, `0.28.1` | `26d48e0634e6ee9cdc0533996db289ce4b430177` | `LICENSE.md` | BSD-3-Clause | BSD-3-Clause | Test client transport (`dev` extra) |
| httpcore | 1.0.9 | `encode/httpcore`, `1.0.9` | `98209758cc14e1a5f966fe1dfdc1064b94055d8c` | `LICENSE.md` | BSD-3-Clause | BSD-3-Clause | httpx transport |
| certifi | 2026.7.22 | `certifi/python-certifi`, `2026.07.22` | `f4bc676bc101fe2235846e37044e8c693d6cbaf4` | `LICENSE` | MPL-2.0 (the file states the CA bundle is derived from Mozilla's root certificates) | MPL-2.0 | httpx CA bundle |

- 25 of 25 licences are verified against the repository at the tag's commit; all 25 agree with the installed
  metadata. pluggy was added on 2026-10-09: the PyPI JSON API (read 2026-10-07) names no repository, but the
  project's documentation and the PyPI page's provenance section do.
- certifi's MPL-2.0 is file-level copyleft; it is a test-only dependency used unmodified.
- None of these packages is configured by QMS OS to make outbound calls; httpx is used only as the in-process test
  client. This is from the code that uses them, not from a review of the packages' source.
- Tests passing with these versions: see `docs/HANDOFF.md` (*Tests*).

## PostgreSQL driver and migrations (`apps/api`, optional extra `postgres`)

Checked 2026-10-05 on Windows 11, Python 3.12.7, against PostgreSQL 17.11 in the local `compose.yaml` container
(R-2). Installed from PyPI wheels; exact versions are pinned in `apps/api/constraints-ci.txt`. CI did not install
this extra then; since pull request #15 the CI job `postgres` installs it (`.github/workflows/ci.yml`).

| Package | Version | Licence (package metadata) | Used for |
|---|---|---|---|
| psycopg | 3.3.6 | LGPL-3.0-only | PostgreSQL driver behind SQLAlchemy (`postgresql+psycopg://`) |
| psycopg-binary | 3.3.6 | LGPL-3.0-only | Prebuilt psycopg implementation; bundles libpq 18.4 (PostgreSQL Licence) and OpenSSL 3 (`libssl`, `libcrypto`; Apache-2.0) — the bundled components and their licences are not verified (no source recorded) |
| alembic | 1.20.0 | MIT | Schema migrations (`apps/api/migrations`) |
| mako | 1.4.3 | MIT | Alembic dependency: renders new migration files from `script.py.mako` |
| markupsafe | 3.0.4 | BSD-3-Clause | Mako dependency |
| tzdata | 2026.5 | Apache-2.0 | psycopg dependency on Windows only (IANA time-zone data) |

**Licence note (psycopg, psycopg-binary; LGPL-3.0-only).**
- Both are used unmodified, as separate pip dependencies; QMS OS does not copy or change their code.
- Internal use within the organisation does not convey them to anyone.
- If the software is delivered to another organisation, include the licence texts and notices, including those for
  the components bundled in the binary wheel (libpq, OpenSSL). Do not modify psycopg, and keep it replaceable by
  another version.
- This is not legal advice; the organisation should confirm.
- The Admin chose psycopg over the BSD-licensed pg8000 on 2026-10-05.

**Privacy and security behaviour**
- Not verified (no source recorded): psycopg/libpq connect only to the host in the configured URL, and send no
  telemetry. libpq also reads connection
  defaults from `PG*` environment variables (for example `PGPASSWORD`) and, if present, from the user's
  `%APPDATA%\postgresql\pgpass.conf` and `pg_service.conf`. Keep those empty on development machines, so that only
  the explicit URL is used.
- TLS: with the default `sslmode=prefer` the local container connection is unencrypted. That is acceptable only for
  `127.0.0.1`. Any non-local database needs `sslmode=verify-full`; this is not configured or tested.
- Not verified (no source recorded): the binary wheel carries its own libpq and OpenSSL, so security fixes arrive
  only through new psycopg-binary releases. Whether production uses the binary wheel or a locally built psycopg is
  open (Production stage).
- Not verified (no source recorded): Alembic makes no network calls of its own, and autogenerate reads the database
  catalogue, not table contents. It connects to the database named in `QMS_DATABASE_URL`; `alembic.ini` holds no
  URL.
- Test runs read the test-database URL from the git-ignored `.private/pg-test-url.txt` inside
  `scripts\run-pg-tests.bat` only, and use only synthetic fixture data.

**Tests passing (2026-10-05, local only)**
- `scripts\run-pg-tests.bat` (marker `postgres`): `12 passed, 112 deselected, 1 warning`.
- `scripts\run-pg-tests.bat full` (whole suite on PostgreSQL): `124 passed, 1 warning`.
- `scripts\run-pg-tests.bat alembic check`: `No new upgrade operations detected.`
- `scripts\run-tests.bat` (SQLite, as in CI): `112 passed, 1 skipped, 1 warning`.

## Authentication (`apps/api`, core dependencies; R-3)

Checked 2026-10-06 on Windows 11, Python 3.12.7. Installed from PyPI wheels; exact versions are pinned in
`apps/api/constraints-ci.txt`. These are core dependencies, so CI installs them; the first CI run with them passed
on pull request #10 (run 37449326911; `docs/HANDOFF.md`, *Verified state*).

| Package | Version | Licence (package metadata) | Compiled code | Used for |
|---|---|---|---|---|
| argon2-cffi | 25.1.0 | MIT | no | Argon2id password hashing (`PasswordHasher`, library defaults) |
| argon2-cffi-bindings | 26.1.0 | MIT | yes (bundles the Argon2 reference C library, CC0-1.0 OR Apache-2.0) | argon2-cffi's native core |
| cffi | 2.1.1 | MIT-0 | yes | Needed by argon2-cffi-bindings and cryptography |
| pycparser | 3.0 | BSD-3-Clause | no | Needed by cffi |
| pyotp | 2.10.0 | MIT | no | TOTP codes and set-up links (RFC 6238; checked against the RFC test vectors) |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | yes (bundles OpenSSL 3: not verified, no source recorded) | AES-GCM encryption of TOTP secrets |

**Vendored data: common-password list.** `apps/api/qms_os/auth/data/common-passwords.txt` is SecLists
`Passwords/Common-Credentials/10k-most-common.txt` (10,000 entries), unmodified below a source header, from
https://github.com/danielmiessler/SecLists at commit `913b327317496d062bcc7cace524aaad8a693be2`, file SHA-256
`68782d6a4a19a4768d5f15dd66bd534e7a33055cc755411e33f16d18c50fdcce`. MIT License, Copyright (c) 2018 Daniel Miessler;
the licence text is shipped beside it as `common-passwords.LICENSE.txt`. Checked 2026-10-06.

**Privacy and security behaviour**
- Not verified (the packages' source was not reviewed): none of these packages makes network calls. QMS OS's
  password checks, including the common-password list, run locally; no breached-password service is queried.
- pyotp produces `otpauth://` set-up links containing the secret; QMS OS returns them once to the person enrolling and
  stores the secret only AES-GCM-encrypted.
- The AES-GCM key is a local file named by `QMS_AUTH_KEY_FILE`, outside Git. Back it up separately from database
  backups; without it every person must re-enrol TOTP.
- argon2-cffi-bindings, cffi and cryptography ship compiled modules on Windows (whether they are signed: not
  verified). Smart App Control can block unsigned modules (it blocked a SQLAlchemy module on 2026-10-06 while it was
  on).
- Not verified (no source recorded): cryptography's bundled OpenSSL receives security fixes only through new
  cryptography releases.

**Tests passing (2026-10-06, local only)**
- `scripts\run-tests.bat` (SQLite, as in CI): `155 passed, 1 skipped, 1 warning`.
- `scripts\run-pg-tests.bat` (marker `postgres`): `17 passed, 155 deselected, 1 warning`.
- `scripts\run-pg-tests.bat full` (whole suite on PostgreSQL): `172 passed, 1 warning`.
- `scripts\run-pg-tests.bat alembic check`: `No new upgrade operations detected.` (head `0b13751a07cc`).

## CI tools and images (`.github/workflows/ci.yml`; added 2026-10-06)

Verified in CI on 2026-10-07: jobs `postgres` and `secret-scan` succeeded on pull request #15 (run 37565023452) and
on `main` at `0f66d47` (run 37566508358), read from the public GitHub API (job logs not readable without a token).

| Component | Version / pin | Licence | Used for |
|---|---|---|---|
| gitleaks | 8.30.1, Linux x64 release archive verified by SHA-256 `551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb` (from the release's checksums file; tag `v8.30.1` = commit `83d9cd684c87d95d656c1458ef04895a7f1cbd8e`) | MIT (not verified: no source recorded) | Job `secret-scan`: default rules plus `.gitleaks.toml` |
| postgres (Docker Official Image) | `postgres:17.11@sha256:d74eeac9a635390a49bc21bd49fccd973de707e2a53a76ac49b552b8712ec46f` (PostgreSQL 17.11, Debian `17.11-1.pgdg13+2`; the image used locally) | PostgreSQL Licence (not verified: no source recorded) | Jobs `postgres-tests` and `postgres-suite`: a throw-away service container each |
| actions/checkout, actions/setup-python | pinned by commit SHA (`v7.0.1`, `v7.0.0`), unchanged from job `test` | MIT (not verified: no source recorded) | All jobs |
| actions/upload-artifact | `v7.0.2` pinned by commit SHA `cf430e030ddbb5b0abf93d22962f4752f3646cd9` (lightweight tag resolved with `gh api`, release published 2026-10-07; added 2026-12-09, R-98) | MIT (not verified: no source recorded) | Job `e2e`, only when it fails: uploads the test server log `e2e-server-log` (14 days). Not yet run in CI |

- gitleaks runs on the CI runner against the checked-out repository only, and no token or secret is passed to it.
  Not verified (no source recorded): that it downloads nothing at scan time and that `--redact` keeps any matched
  value out of the log.
- Checked locally on 2026-10-06 with the Windows build of the same version (checksum-verified): the whole history
  (17 commits) gives no findings with the default rules and with `.gitleaks.toml`; a fake AWS-style key is detected
  in an ordinary file and ignored only at the vendored list's path. The workflow file passed `actionlint` 1.7.12
  (MIT; local check only, not part of CI).

## Lint and type-check tools (`apps/api`, optional extra `lint`; added 2026-10-07)

Checked 2026-10-07 on Windows 11, Python 3.12.7, from PyPI wheels; exact versions are pinned in
`apps/api/constraints-ci.txt`. Development tools only: not imported by `qms_os` and not installed by the test jobs.
Used by `scripts\run-lint.bat` and the CI jobs `lint` (ruff only) and `types` (mypy), which run in CI since pull
request #20 (merged as `5b3e181`; CI run 37648488409, as reported by the Admin).

| Package | Version | Licence (package metadata) | Compiled code | Used for |
|---|---|---|---|---|
| ruff | 0.16.10 | MIT | yes (one Rust executable) | Lint (`ruff check`; rules listed in `pyproject.toml`) |
| mypy | 2.4.0 | MIT | yes (mypyc-compiled modules) | Type checks on `qms_os` |
| mypy-extensions | 1.1.0 | MIT | no | Needed by mypy |
| pathspec | 1.1.1 | MPL-2.0 | no | Needed by mypy (file matching) |
| librt | 0.16.0 | MIT | yes | Needed by mypy (runtime of its compiled modules) |
| ast-serialize | 0.12.1 | MIT | yes | Needed by mypy |

- None of these tools makes network calls; they read the source files and write caches only (`scripts\run-lint.bat`
  puts them under the `env.bat` cache folder; CI under the runner's temp folder).
- pathspec's MPL-2.0 is file-level copyleft: it applies to pathspec's own files, which are used unmodified and are
  not distributed with QMS OS.
- ruff, mypy, librt and ast-serialize ship compiled code on Windows (whether it is signed: not verified); Smart App
  Control can block unsigned code if it is turned on again (see *Authentication* above).

## Admin web UI (`apps/admin-web`; added 2026-10-15)

Checked 2026-10-15 on Windows 11 with Node 24.13.1 and pnpm 10.26.1; on 2026-10-21 the lockfile was regenerated
(vite 8.3.3) and the checks re-run locally with pnpm 10.34.6, the version CI uses (CI: Node 24.13.1 through
`actions/setup-node` v7.0.0 at commit `820762786026740c76f36085b0efc47a31fe5020`, pnpm 10.34.6 pinned by hash in
`packageManager`). On 2026-12-07 eslint and typescript-eslint, and on 2026-12-17 vite, were raised for a dependency
audit (below) and the checks re-run locally with the same Node and pnpm.
Exact versions in `apps/admin-web/package.json`, all resolved packages in `apps/admin-web/pnpm-lock.yaml`. Each
version was the newest stable release at least 14 days old, except where an `engines` limit needed an older one
(jsdom 29.1.1: jsdom 30 needs Node 24.15). Licences are the packages' own metadata (secondary), not read from the
licence files: not verified (R-70). Only `react` and `react-dom` reach the built bundle; the rest are build and test
tools.

| Package | Version | Licence (package metadata) | Used for |
|---|---|---|---|
| react | 19.3.0 | MIT | UI components (in the bundle) |
| react-dom | 19.3.0 | MIT | Rendering in the browser (in the bundle) |
| vite | 8.3.7 | MIT | Development server and production build |
| @vitejs/plugin-react | 6.1.1 | MIT | React support for Vite |
| typescript | 6.0.3 | Apache-2.0 | Type checks (`tsc --noEmit`) |
| vitest | 5.0.3 | MIT | Unit and component tests |
| jsdom | 29.1.1 | MIT | Browser environment for the tests |
| @testing-library/react | 16.3.3 | MIT | Component tests |
| @testing-library/dom | 10.4.2 | MIT | Component tests |
| @types/react | 19.3.0 | MIT | Type definitions |
| @types/react-dom | 19.3.0 | MIT | Type definitions |
| eslint | 10.15.0 | MIT | Lint |
| @eslint/js | 10.0.1 | MIT | Lint rules |
| typescript-eslint | 8.73.0 | MIT | Lint rules for TypeScript |
| eslint-plugin-react-hooks | 7.1.1 | MIT | Lint rules for React hooks |
| globals | 17.13.0 | MIT | Lint configuration |
| @playwright/test | 1.63.0 | Apache-2.0 | Browser end-to-end tests (slice 10b; brings `playwright` and `playwright-core` 1.63.0, both Apache-2.0 in their metadata) |

- Transitive packages: 218 in all (2026-10-15), 221 with Playwright (2026-10-21), checked by `apps/admin-web/scripts/check-licences.mjs` against an
  allowlist of permissive licences from their metadata; production dependencies get no exception.
- lightningcss 1.33.0 and its platform builds (Vite's CSS tool, build time only, not in the bundle) declare MPL-2.0,
  file-level copyleft; used unmodified and not distributed, like pathspec above. Kept as a build-only exception in
  the licence check (Admin, R-73, 2026-10-15; `apps/admin-web/scripts/licence-rules.mjs`): only the name
  `lightningcss` or `lightningcss-<os>-<arch>[-<libc>]` with the operating systems, architectures and libc names
  spelled out, only at the installed lightningcss version, never for production dependencies (widened from three
  named packages on 2026-10-21 after CI on Linux also installed `lightningcss-linux-x64-musl`). Each host checks only
  the platform builds it installs: pnpm reads licences from `node_modules`, and `pnpm-lock.yaml` records none. To be
  reviewed again if the package is modified, vendored or shipped in a distributed artifact.
- `pnpm audit --audit-level high` passed on 2026-12-22 (registry advisory data), after parse5 8.0.1 was raised to 8.1.1
  (released 2026-11-07, MIT) in the lockfile, with its one dependency entities 8.1.0 to 9.0.0 (released 2026-10-29,
  BSD-2-Clause); jsdom 29.1.1 accepts it (`^8.0.1`), so `package.json` is unchanged and no `pnpm.overrides` entry is
  set. Before that it reported GHSA-wp8c-jm64-5g84 (high, reviewed by GitHub 2026-12-21): denial of service through
  incorrect low-surrogate pairing, fixed in 8.1.1. parse5 is used only by jsdom, the tests' browser environment; it is
  not in the bundle. The CI job `frontend` failed this audit on pull request #90 before the change.
- `pnpm audit --audit-level high` passed on 2026-12-17 (registry advisory data), after vite 8.3.3 was raised to 8.3.7
  (released 2026-11-09). Before that it reported GHSA-p4f5-76q4-ffq7 (critical, published 2026-12-16; CVE-2026-140097):
  remote code execution through a Vite development server exposed to the network, fixed in 8.3.7. QMS OS does not
  expose it (`vite.config.ts` binds it to `127.0.0.1`), and the production build is served by the API. With vite the
  lockfile raises rolldown 1.2.14 to 1.2.19, `@oxc-project/types` 0.154.0 to 0.156.0 and postcss 8.5.30 to 8.5.34, and
  adds a second source-map-js (1.3.0, for postcss; 1.2.2 stays) and rolldown's optional WebAssembly build with its helpers (`@emnapi/*`,
  `@napi-rs/wasm-runtime`, `@tybys/wasm-util`, tslib), not installed on the Windows host. Each was at least 14 days
  old: the lockfile was made with pnpm's `minimum-release-age` set for that one command, so postcss 8.5.35 (6 days
  old) was not taken. **Still reported, below the CI threshold:** GHSA-rfgr-cjwv-66j6 (moderate, twice) in `semver`,
  through typescript-eslint and eslint-plugin-react-hooks, lint tools only.
- `pnpm audit` reported no known vulnerabilities on 2026-12-07 (registry advisory data; with and without
  `--audit-level high`), after eslint 10.11.0 was raised to 10.15.0 (released 2026-11-13) and typescript-eslint
  8.71.0 to 8.73.0 (released 2026-11-16), each the newest release at least 14 days old. Before that, the audit on
  2026-12-07 reported five advisories, all in lint tools (development only, not in the bundle): in `cross-spawn`
  7.0.6 (through eslint) GHSA-ghv9-86vm-4v8m (critical), GHSA-m6qr-m48x-3xhh (high) and GHSA-w3gc-668g-rf8f
  (high), Windows command and argument injection, all fixed in 7.1.1; in `minimatch` 10.2.6 (through eslint and
  typescript-eslint) GHSA-g3hv-75wg-m249 (moderate, fixed in 11.0.1) and GHSA-c859-jr93-m5j4 (moderate, fixed in
  11.0.8). The raised packages accept `cross-spawn` `^7.0.6` and `minimatch` `^11`, so the lockfile now resolves
  cross-spawn 7.1.2 (released 2026-11-29) and minimatch 11.0.10 (released 2026-11-30), and adds one transitive
  package, `@isaacs/nonrecursive-glob-match` 1.1.0 (BlueOak-1.0.0 in its metadata). Both resolved versions are under
  14 days old (every fixed cross-spawn is); no `pnpm.overrides` entry is set. The CI job `frontend` failed this
  audit on pull request #46 before the change.
- `pnpm audit --audit-level high` reported no known vulnerabilities on 2026-10-21 (registry advisory data), after
  vite 8.3.2 was raised to 8.3.3 (released 2026-10-06; 8.3.4 was not taken, under 14 days old). vite 8.3.2 had
  three advisories in `launch-editor`, used by the development server only, all fixed in 8.3.3:
  GHSA-587h-7wmj-h5pm (high; a Windows-only existence-check bypass), GHSA-698v-4r3x-3vcv (moderate) and
  GHSA-r825-w8mm-5pxw (moderate). On 2026-10-15 the audit had reported none.
- None of these packages is loaded from a CDN; the UI makes requests to its own origin only (R-66, R-69).
- Both CI jobs (`frontend`, `e2e`) install with `pnpm install --frozen-lockfile --ignore-scripts` (the `frontend`
  job without `--ignore-scripts` until 2026-10-21). No package in `pnpm-lock.yaml` declares an install script
  (`requiresBuild`), no `onlyBuiltDependencies` is set, and pnpm's list of pending builds was empty (local
  install, 2026-10-21).
- Browser for the end-to-end tests (R-70 supply-chain item, added 2026-10-21): `playwright install chromium`
  downloads Chrome for Testing 153.0.8010.12 (revision 1243, as pinned in `playwright-core` 1.63.0's
  `browsers.json`) and its headless shell from Playwright's download host, outside npm. `pnpm-lock.yaml` cannot
  verify this download: the lockfile holds hashes of the npm packages only, and whether Playwright checks the
  browser archive against a pinned hash is not verified. In CI, `--with-deps` also installs Chromium's system
  libraries with apt from the runner's Ubuntu mirrors, versions not pinned. The browser runs only in the `e2e` job
  and on a developer machine (locally under `PLAYWRIGHT_BROWSERS_PATH`, outside the repository); it is never part
  of the UI or the API. Its licence is not read.
- The browser tests run against the production build served by the API on one origin (R-66), in test mode
  (`apps/api/tests/e2e_server.py`). The built UI renders under the API's Content-Security-Policy in Chromium 153
  with no violation reported (`e2e/smoke.spec.ts`): locally on Windows 11 and in CI on the Linux runner (job `e2e`,
  pull request #42 run 39562347176 and `main` run 39562889995, both succeeded). The watcher was shown to report an
  injected inline script in a local scratch run only (2026-10-21). The Vite development server's proxy (`vite.config.ts`, `/api` to the local API) passing the session
  cookie and the `X-QMS-CSRF` header is not tested: the browser tests do not use the development server.
- Chromium 153 keeps the session cookie the API sets over plain `http://127.0.0.1` (Secure, HttpOnly,
  SameSite=Strict, Path=/api/v1), sends it back after a reload, hides it from `document.cookie` and drops it at
  sign-out (`e2e/signin.spec.ts`: local run 2026-10-21 on Windows 11, and the `e2e` job on the Linux runner in
  pull request #42 run 39562347176 and `main` run 39562889995). Chromium treats the loopback address as a secure
  origin; other browsers and other host names are not tested.
- Whether the Linux runner still installs the musl platform builds after `bc9c83a` (the lockfile now records
  `libc`) is shown by the `e2e` job's "Installed platform builds (R-73)" step; its log needs a GitHub sign-in.

## Model runtime and local models (Tier B; not adopted; added 2026-10-07)

Ollama and `gemma4:12b` are the first evaluated candidate, not a fixed choice: the architecture does not fix a
model or runtime (R-26), and another runtime or provider family gets its own entry here before its adapter is
enabled.

Nothing below is installed, configured or tested on this machine. Sources were read on 2026-10-07 with read-only
WebFetch and no credentials.

Rows marked 2026-10-10 were read from the source archive of the `v0.40.0` tag commit: the tag is lightweight and
points to commit `0d0720e51fb2fd9aa58781c3d720c06d720c2e7b` (`git ls-remote`, GitHub ref API `type: commit`);
archive https://codeload.github.com/ollama/ollama/tar.gz/0d0720e51fb2fd9aa58781c3d720c06d720c2e7b, 26,640,988
bytes, SHA-256 `067aa7fc2928f2459b3e2531cb7a98e1cce3f562f428fb834f70bbdca3995de9`, pax header commit `0d0720e5…`,
one top-level folder. It was extracted read-only outside the repository, never built or run, and searched with
local grep; citations are `path:line` at that commit. No credentials were used.

### Ollama

| Field | Value | Source |
|---|---|---|
| Release | `v0.40.0`, published 2026-09-25T03:31:52Z (latest release on the day read) | https://github.com/ollama/ollama/releases/latest; https://api.github.com/repos/ollama/ollama/releases/tags/v0.40.0 |
| Tag commit | `0d0720e51fb2fd9aa58781c3d720c06d720c2e7b` | https://api.github.com/repos/ollama/ollama/git/ref/tags/v0.40.0 |
| Code licence | MIT ("MIT License") | https://github.com/ollama/ollama/blob/v0.40.0/LICENSE |
| Windows installer | `OllamaSetup.exe`, 1,578,287,264 bytes, SHA-256 `135bf4d927b1de03e884cd2fe66729bdf4d6a2983c5a453b99eb403489e460e1` | release API, asset `digest` field |
| Windows archive | `ollama-windows-amd64.zip`, SHA-256 `3623e256762ca89bd6fa99b0cc4106401919ce9df926411673e632e3ea287bb5` | release API |
| Linux archive | `ollama-linux-amd64.tar.zst`, SHA-256 `c94aa4156b3d13e64ebc2efe5ea53f015384c882be776e6695cfb37fb180d5ad` | release API |
| Docker image | `ollama/ollama:0.40.0`, index digest `sha256:1bef639749741b375e9a1eb2c1346fb57ce52f5432de1f74846e44ccc18e1687`, linux/amd64 `sha256:2b28812c24b17215d15f8f1c0c2bf939d3b5426ba1e8bea15b046f43d5bd2746`. The tag's `last_updated` is 2026-10-06, after the release date, so pin by digest, not by tag | https://hub.docker.com/v2/repositories/ollama/ollama/tags/0.40.0 |

Claims, with what the primary source says:

| Claim (specification §7, §10) | Status | Evidence |
|---|---|---|
| Below 24 GiB of VRAM Ollama defaults far below 256K | **Verified (documentation):** "< 24 GiB VRAM: 4k context, 24-48 GiB VRAM: 32k context, >= 48 GiB VRAM: 256k context" | https://docs.ollama.com/context-length (A18) |
| The context is configurable and the actual allocation can be inspected | **Verified (documentation):** `OLLAMA_CONTEXT_LENGTH` sets the server default; `ollama ps` shows a `CONTEXT` column | A18 |
| Per-request context (`num_ctx`) | **Verified (code and docs at `0d0720e5`, read 2026-10-10):** the native `/api/generate` and `/api/chat` accept `options.num_ctx` (`api/types.go:105,160,595`; `server/routes.go:559,3122`; `docs/faq.mdx:39-48`; `docs/api.md:53,513`). It is a load-time runner option, so a different value reloads the model (`api/types.go:593`; `server/sched.go:1405-1424`). The OpenAI-compatible `/v1/chat/completions`, `/v1/completions` and `/v1/responses` and the Anthropic-compatible `/v1/messages` have no context-size field and never set it (`openai/openai.go:112-131,171-184,736-772,884-918`; `openai/responses.go:730-746`; `anthropic/anthropic.go:363-378`); the docs say "The OpenAI API does not have a way of setting the context size" and point to a Modelfile `PARAMETER num_ctx` or `OLLAMA_CONTEXT_LENGTH` (`docs/api/openai-compatibility.mdx:384-393`) | source archive, `0d0720e5` |
| Listen address | **Verified (documentation):** "Ollama binds 127.0.0.1 port 11434 by default"; `OLLAMA_HOST` changes it | https://docs.ollama.com/faq |
| Prompts stay local | Documentation statement: "Ollama runs locally. We don't see your prompts or data when you run locally." (`docs/faq.mdx:161` at `0d0720e5`). The daemon's background requests below carry no prompt content in the code read; not checked at runtime | FAQ; source archive, `0d0720e5` |
| Daemon network contact (`ollama serve`) | **Verified (code read at `0d0720e5`, 2026-10-10):** by default the daemon contacts `ollama.com`. `Serve` starts two caches at boot (`server/routes.go:2367,2429`; `server/model_caches.go:17-26`): one fetches `GET https://ollama.com/api/experimental/model-recommendations` at start and then every 4 h with jitter (`server/model_recommendations.go:23,26,206`); the other fills a cloud-model cache at start from `/api/tags` and one `/api/show` per cloud model (`server/model_show_cache.go:137,304-305,364,396`; base URL `server/cloud_proxy.go:29`). Requests to `ollama.com` are signed with the installation key `~/.ollama/id_ed25519`, and the `Authorization` header carries `<pubkey>:<signature>` (`server/model_recommendations.go:202`; `server/cloud_proxy.go:372-385`; `auth/auth.go:53-84`). No prompt content in these requests in the code read | source archive, `0d0720e5` |
| Turning cloud contact off | **Verified (code and docs at `0d0720e5`, 2026-10-10):** `OLLAMA_NO_CLOUD=1`, or `"disable_ollama_cloud": true` in `~/.ollama/server.json`, disables cloud features (remote inference and web search) and both background fetches; the log then shows `Ollama cloud disabled: true` (`envconfig/config.go:332,384,443-449`; `internal/cloud/policy.go:11-13`; `server/model_recommendations.go:189`; `server/model_show_cache.go:305`; `server/routes.go:2370-2371`; `docs/faq.mdx:163-181`). `OLLAMA_REMOTES` lists the hosts allowed for remote models, default `ollama.com` (`envconfig/config.go:341`) | source archive, `0d0720e5` |
| Telemetry and other outbound calls | **Grep at `0d0720e5` (2026-10-10):** no analytics SDK strings (posthog, sentry, mixpanel, statsig, telemetry) in non-test Go code or the desktop UI's TypeScript; pull, push, web search and web fetch are request routes (`server/routes.go:2300-2301,2318-2319`); daemon start-up otherwise does local work (pruning, GPU discovery; `server/routes.go:2367-2470`). No other outbound host strings found by grep at the tag commit; absence in dependencies and at runtime not verified | source archive, `0d0720e5` |
| Updates | **Finding (docs):** "Ollama on macOS and Windows will automatically download updates" (`docs/faq.mdx:7`). **Verified (code read at `0d0720e5`, 2026-10-10):** the desktop app checks `GET https://ollama.com/api/update` 3 s after start and then hourly, sending OS, architecture, version and a timestamp (and a device id on macOS), signed with the installation key (`app/updater/updater.go:33,35-36,61-99,366,374`; started at `app/cmd/app/app.go:295`). The check always runs (`app/updater/updater.go:388`); the `AutoUpdateEnabled` setting, on by default (`app/store/database.go:91`), controls only the download (`app/updater/updater.go:401`). No setting found that disables the update check, and the updater does not read `OLLAMA_NO_CLOUD`. Only the desktop app imports the updater; the Docker image runs `ollama serve` (`Dockerfile:341-342`). The installed desktop version can drift from the pinned one; the benchmark must record `ollama --version` for every run | FAQ; source archive, `0d0720e5` |
| GPU in a Linux container under Docker Desktop/WSL2 | Documented as supported ("Linux or Windows (with WSL2)", needs `nvidia-container-toolkit`). **Checked by the Admin on 2026-10-12** in the benchmark container `ollama-bench` (Admin-supplied output, not run by Claude Code): `nvidia-smi` inside the container showed the RTX 4080 Laptop GPU, and the smoke test ran `gemma4:12b` at 100% GPU (`docs/BENCHMARK-PLAN.md`, section 5). Throughput and fit are slice 4 measurements | FAQ; `docs/BENCHMARK-PLAN.md` section 5 |
| Cloud models | **Finding:** cloud tags exist (`gemma4:cloud`, `gemma4:31b-cloud`); configure only local tags, so that no prompt leaves the host unintentionally. Ollama's cloud terms are not verified. Admin decision R-17 (2026-10-09): `:cloud` tags are rejected unless an admin enables them (ROADMAP slice 3). **Naming rule not verified (2026-10-09):** Ollama's `docs/cloud.mdx` at commit `28a9f8c955b7af35bf69b7967e2f3866169f6822` (committed 2026-09-16; read through https://docs.ollama.com/cloud and the raw file at that commit) shows one example, `gemma4:cloud` (app and CLI), states no general rule, and says API calls to ollama.com use names without "cloud" (`gemma4:31b`). The gateway therefore treats any Ollama model name containing "cloud" (any case) as `third_party_cloud`, and a live adapter must also classify by endpoint host (ADR 0005) | https://ollama.com/library/gemma4/tags |

### Gemma 4, tag `gemma4:12b` (specification A17)

| Field | Value | Source |
|---|---|---|
| Tag exists | **Yes**; the specification's tag is used, nothing substituted | https://ollama.com/library/gemma4/tags; https://ollama.com/library/gemma4:12b |
| Published context | **256K**, matching the specification | both Ollama pages; Hugging Face model data |
| Pin | registry manifest of `library/gemma4:12b`: model layer `sha256:bb722270d54346adc198f213851dbe0207e87c3ecf2a0aff4d92262726215391` (7,381,383,680 bytes); projector `sha256:0cb0cd0a5c499d92942caa22fe5abb98f6e8874868d590e2b094ece4ac8e6d28`; draft `sha256:7008a656050bed18f6741406a631e83fa75ee1a02308f2e4f40d978cfbb3ce4b`; licence `sha256:0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594`; config `sha256:e5ca99f918964e7d5a912f974eae708ae59370883a5b182fc0660fe7adf3f0e4` | https://registry.ollama.ai/v2/library/gemma4/manifests/12b |
| Short ID **conflict** | the model page shows `c7597fc90b86`, the tags page `312246b09fab`, for the same tag on the same day. Pin by the model-layer digest above and record `ollama show` output when pulling | both Ollama pages |
| Weights licence (Ollama distribution) | **Apache License 2.0:** the manifest's licence layer was downloaded and hashed locally (SHA-256 matches `0d542e0c…4594`, 10,174 bytes); it is the Apache License 2.0 text and does not mention "Gemma Terms of Use" or a "Prohibited Use Policy" | registry blob |
| Weights licence (publisher) | **Apache 2.0:** Hugging Face `google/gemma-4-12B-it`, revision `707f0a3b8a3c7ad586ed01e27eafbad8a27dd0f7` (last modified 2026-07-20), `cardData.license: apache-2.0`, not gated | https://huggingface.co/api/models/google/gemma-4-12B-it |
| Capabilities **conflict** | Ollama lists the input of `gemma4:12b` as "Text, Image"; the family page shows badges "vision tools thinking audio"; the Hugging Face card lists text, image, audio and video for 12B-it. Re-read 2026-10-10: the model page says Gemma 4 models handle "text and image input"; its modalities table covers E2B and E4B (with audio), 31B and 26B A4B (without), not 12B | Ollama pages; Hugging Face card |
| Audio input in Ollama `v0.40.0` | **Verified (code read at `0d0720e5`, 2026-10-10):** OpenAI `input_audio` content parts (`openai/openai.go:669-682`), `POST /v1/audio/transcriptions` (`server/routes.go:2341`; `middleware/openai.go:1295-1331`; `openai/openai.go:940-972`) and audio items in native embed input (`docs/api.md:1677,1758`); WAV and MP3 are detected by magic bytes (`llm/media.go:17-38`). A model gets the `audio` capability from GGUF `audio.block_count` or a projector with `has_audio_encoder` (`server/images.go:196-200,228-229,430-443`), suppressed for Nemotron and `gemma3nv` projectors (`server/images.go:497-563`). Audio in native `/api/chat` is not documented in `docs/api.md` | source archive, `0d0720e5` |
| Audio capability of `gemma4:12b` | **Metadata read (partial read, hash not verified), 2026-10-10:** the config blob `e5ca99f9…` (hash checked) has no `capabilities` field (`gguf`, `gemma4`, `11.9B`, `Q4_K_M`, `requires 0.30.9`). The projector blob `0cb0cd0a…` was read by HTTP Range request (the first 8,388,608 of 175,115,616 bytes; one `307` redirect to a `*.r2.cloudflarestorage.com` host; all 37 GGUF keys were inside the range): `clip.has_audio_encoder = true`, `clip.audio.projector_type = gemma4ua`, `clip.audio.num_mel_bins = 128`, `clip.vision.projector_type = gemma4uv`. By the code read above, `v0.40.0` would report the `audio` capability for this tag; **not run**, and audio quality is a slice 4 measurement. The model layer was not read | https://registry.ollama.ai/v2/library/gemma4/manifests/12b and its blobs |
| Tool calls | The family page states "native function-calling support"; JSON-schema reliability is a benchmark item | Ollama pages; Hugging Face card |
| Fit and throughput on the 12 GB VRAM host | **not verified**; measurement only (slice 4). The model layer alone is about 7.4 GB | — |

## Services named in the specification (Tier C; not adopted; added 2026-10-07)

One version-and-licence row each, read on 2026-10-07 (latest release on that day). Feature claims are **not
verified** unless a note below names the file read.

| Spec ID | Name | Release, tag commit | Code licence (file at the tag) | Model or weights licence | Notes from the files read |
|---|---|---|---|---|---|
| A27 | WeKnora (`Tencent/WeKnora`) | `v0.8.2` (2026-09-24), `3e8b0bfc80b845b2d4b2ed683994748741450a97` | MIT, except third-party components under their own licences (`LICENSE` points to `THIRD_PARTY_NOTICES.md` and `licenses/`; both read 2026-10-09, see below) | not verified: `docker-compose.yml` at the tag sets no model defaults (models are configured, for example through `OLLAMA_BASE_URL`) | `docker-compose.yml` at the tag defines its own services, including `paradedb/paradedb:v0.22.6-pg17`, `redis:7.0-alpine`, `quay.io/minio/minio:RELEASE.2025-09-07T16-13-09Z`, `searxng/searxng:latest`, `neo4j:2025.10.1`, `qdrant/qdrant:v1.16.2`, `milvusdb/milvus:v2.6.11`, `semitechnologies/weaviate:1.28.4`, Apache Doris, Dex and Langfuse; its own images default to `:latest` (`WEKNORA_VERSION`). Which services are optional profiles is not verified. It brings its own object store (MinIO) and SearXNG; neither is chosen for QMS OS (R-15) |
| A28 | Hermes agent (`NousResearch/hermes-agent`) | `v2026.9.24` (2026-09-24), annotated tag → `f97608f178d1ffeca59860195ab7da295f7c8e5f` | MIT | not verified | skills, `skills.write_approval` and the Telegram gateway: not verified |
| A10 | Hindsight (`vectorize-io/hindsight`) | `v0.10.2` (2026-09-29), annotated tag → `5fc4ce20917b916240cef27c212c387a177f115b` | MIT | not verified: the README at the tag names no default embedding or reranking model | The README at the tag gives the image `ghcr.io/vectorize-io/hindsight:latest` (digest not read) and does not mention Hermes; the Hermes plugin and `bank_id_template` are **not verified**; for `v1.4.1` see *Hindsight* below (read 2027-01-01) |
| — | Object store | **no product chosen** (Admin decision R-15; a slice 1 blocker) | — | — | — |
| — | Speech recognition and text to speech | none named in the specification | — | — | — |
| — | edge-tts (`rany2/edge-tts`, the repository named in its PyPI metadata) | `7.2.8` (2026-03-22), `4bdb8e4c6ea62f151a45a3fceb4cf6ff696bb89f` | LGPL-3.0 for all files except `src/edge_tts/srt_composer.py` (MIT), per `LICENSE` | n/a | **Privacy finding (verified from source):** `src/edge_tts/constants.py` at the tag sets `BASE_URL = "speech.platform.bing.com/consumer/speech/synthesize/readaloud"` and `WSS_URL = f"wss://{BASE_URL}/edge/v1?TrustedClientToken=…"`, and the README says it uses "Microsoft Edge's online text-to-speech service". Text to be spoken is therefore sent to a Microsoft online service: unsuitable for confidential text; local TTS stays the default (specification §8). Admin decision R-20 (2026-10-09): not used for confidential content, off by default, any use needs Admin approval, and if enabled it is a `third_party_cloud` provider with an opt-in, a UI notice and an audit log entry |
| A19 | Digital-Secretary | default branch `main` at `7cf6701ee8792d9f7bd9f7218ef20de26a7cda2a` (2026-05-24; project version `0.1.0` in `pyproject.toml`), read 2026-12-11 (R-114); owner's repository, its location kept outside this repository | MIT (`LICENSE` at that commit) | none in the repository; its recogniser downloads model weights on first use (their licence not read) | Reviewed for R-114: see *Digital-Secretary review* below; nothing copied |
| A20 | Telegram Bot API | a hosted service, not a release | service terms, not verified | — | voice notes are asynchronous files; long polling is outbound only: not verified |

### WeKnora third-party notices (read 2026-10-09)

Read at commit `3e8b0bfc80b845b2d4b2ed683994748741450a97` (tag `v0.8.2`) with read-only WebFetch:
https://github.com/Tencent/WeKnora/blob/3e8b0bfc80b845b2d4b2ed683994748741450a97/THIRD_PARTY_NOTICES.md and
https://api.github.com/repos/Tencent/WeKnora/contents/licenses?ref=3e8b0bfc80b845b2d4b2ed683994748741450a97 (and
`licenses/sources`). What the files state; not a legal opinion:

| Component (as stated) | Licence (as stated) | Where (as stated) | `licenses/` file, blob SHA |
|---|---|---|---|
| Go MySQL Driver `github.com/go-sql-driver/mysql` v1.10.0 | Mozilla Public License 2.0 | backend and desktop binaries (Doris MySQL protocol); unmodified | `go-sql-driver-mysql-MPL-2.0.txt`, `a612ad9813b006ce81d1ee438dd784da99a54007` |
| go-m1cpu `github.com/shoenig/go-m1cpu` v0.1.6 | Mozilla Public License 2.0 | macOS dependency chain through gopsutil; absent from the Linux backend build; unmodified | `go-m1cpu-MPL-2.0.txt`, `be2cc4dfb609fb6c38f6365ec345bded3350dd63` |
| OpenCC dictionary data (`TSPhrases.txt`, `TSCharacters.txt`) from `github.com/longbridgeapp/opencc` v0.3.13 | Apache-2.0 | copied unchanged; data only, WeKnora's own lookup code | `OpenCC-Apache-2.0.txt`, `261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64` |
| Wails v2.12.0 Windows installer template | MIT | build only; `cmd/desktop/build/windows/installer/project.nsi`, with local changes | `Wails-MIT.txt`, `28f2a3683c3a98f8a157a2151af3ebab2e1ff6a8` |
| cbindgen 0.29.4 | MPL-2.0 | build only (generates a C header in the Rust build); not shipped per the build recipes | no file in `licenses/` |

- `licenses/sources/` holds one file, `modules.tsv` (blob `638cc01af8d629f7fa0749a7bf09378fb3831211`, 204 bytes;
  contents not read). The notices say source archives of the MPL-2.0 modules are bundled in binary releases, and
  that the notices, `LICENSE` and `licenses/` must accompany redistributed backend and desktop packages.
- Scope: this covers WeKnora's own code and the components it lists. The images in its `docker-compose.yml` (ParadeDB,
  Redis, MinIO, SearXNG, Neo4j, Qdrant, Milvus, Weaviate, Doris, Dex, Langfuse) carry their own licences, which are
  **not verified**; the spike (ROADMAP slice 3b, R-22) decides which of them would be used. The images the slice 8
  spike would need are listed in the next section (read 2026-12-10); the others stay not verified.

### WeKnora spike images (read 2026-12-10)

Read on 2026-12-10, metadata only: nothing was pulled, installed or run. Sources: `docker-compose.yml` and the
Dockerfiles at `3e8b0bfc80b845b2d4b2ed683994748741450a97` (tag `v0.8.2`, A27) through the GitHub API; for each image
the Docker Hub tags API (`hub.docker.com/v2/repositories/<repo>/tags/<tag>`), whose `digest` equals the
`Docker-Content-Digest` header of the registry's manifest response (`registry-1.docker.io/v2/<repo>/manifests/<tag>`,
anonymous pull token); the linux/amd64 manifest and its config blob (labels, environment, exposed ports; no layer
downloaded). Licences: the licence file at the component's tag, read with the GitHub licence API (SPDX identifier as
GitHub detects it, blob SHA). What the files state; not a legal opinion. An image's licence here is its main
component's; every image also holds a base distribution and packages under their own licences, not listed.

- **Default set.** Five compose services have no `profiles` key and so start with a plain `docker compose up`:
  `frontend`, `app`, `docreader`, `postgres` and `redis`. Every other service has one (`sandbox` and `mcp`: `full`;
  `odl-hybrid`; `searxng` with `searxng-init`; `minio`; `neo4j`; `qdrant`; `milvus`; `weaviate`; `doris` for
  `doris-fe` and `doris-be`; `dex`; `langfuse` for its five services). The default retrieval store is the
  `postgres` service (`RETRIEVE_DRIVER` default `postgres`) and the default file store is local (`STORAGE_TYPE`
  default `local`), so no vector database or object store is in the default set.
- **Source match.** The three WeKnora images carry `org.opencontainers.image.revision`
  `3e8b0bfc80b845b2d4b2ed683994748741450a97` and `org.opencontainers.image.version` `v0.8.2`, the A27 pin; their
  `org.opencontainers.image.licenses` label is `NOASSERTION`. The ParadeDB and Redis images carry no revision label,
  so which source commit built them is not verified.
- **Newer releases (as of 2026-12-10; the newest of 2027-01-01 is in the next section).** WeKnora `v0.8.3` (2026-10-14), `v0.9.0` (2026-10-29) and `v0.9.1` (2026-11-24) exist. This list
  is for the A27 pin; a new pin needs a new read. The `v0.8.2` release has no binary assets.

| Image (compose service) | Tag | Index digest | linux/amd64 digest; compressed size | Licence (source read) | What it does | Network and ports (compose at the tag) | Offline |
|---|---|---|---|---|---|---|---|
| `wechatopenai/weknora-app` (`app`) | `v0.8.2` (compose default `${WEKNORA_VERSION:-latest}`) | `sha256:bc8a534799fcb54045100daf4bc5db86270b38ae45c5f761c410c50b4dcd6cdc` | `sha256:c58836f2b161d33133d4e952a5b0c0f3c6b1332bb9d119da2911bd1e122977db`; 579 MB | WeKnora MIT with listed exceptions (A27; `LICENSE` blob `14d7c9f96b125cd6c4bd18084a5cd0f8c2c29361`, which GitHub reports as `NOASSERTION`); the image also holds DuckDB, the anydoc engine (`WITH_ANYDOC=1`), a browser-skill build, `uv`/`uvx`, Python 3 and a licence bundle (`Dockerfile.app`), not read | Go backend: REST API on 8080, ingestion through `docreader`, retrieval, chat, agent and skill features, database migrations at start | publishes `8080` on all host interfaces (`${APP_PORT:-8080}:8080`); bridge network `WeKnora-network` (not `internal`); `extra_hosts` `host.docker.internal:host-gateway`; `OLLAMA_BASE_URL` default `http://host.docker.internal:11434` (`OLLAMA_OPTIONAL` default `true`); `LANGFUSE_HOST` default `https://cloud.langfuse.com`, used only when Langfuse keys are set; reads `.env` (`env_file`) | not verified. Nothing in the compose file needs the internet at start; an embedding or chat model needs a reachable endpoint (whether retrieval works with no embedding model is C-100); skill download from GitHub, `uvx` and web search would need egress |
| `wechatopenai/weknora-ui` (`frontend`) | `v0.8.2` | `sha256:83cfd9272e1219b5b5729f89d9c3f8d15a16e1b8cc17cacf638153cc0417290f` | `sha256:1b362a1411b338e6ec4c8c9547a019e5c8e20b41a4fee2aa11fc0eda677f70c2`; 32 MB | WeKnora MIT as above; base `nginx:1.30.3-alpine` (`frontend/Dockerfile`, pinned by digest there): nginx BSD-2-Clause (`LICENSE` at `release-1.30.3`, blob `4366554533723cee5e155e317b0eb014867c1f0a`) | nginx serving the built web UI and proxying to `app:8080` | publishes `80` on all host interfaces (`${FRONTEND_PORT:-80}:80`); `WeKnora-network` | static files; whether the UI loads anything from the internet is not verified |
| `wechatopenai/weknora-docreader` (`docreader`) | `v0.8.2` | `sha256:3c36e7e738ba515315523876d8041f9bb02809145a4e3b331e2550e4bff98b7a` | `sha256:179fdb979298e83387b68f5a3c54a98fd36a35c7eeec03776981e4693618e887`; 1,580 MB | WeKnora MIT as above; Python 3.10.18 with LibreOffice and Playwright WebKit (`Dockerfile.docreader`); locked dependencies (`docreader/uv.lock`) include markitdown 0.1.3 (MIT, `LICENSE` on `main`), textract 1.5.0 (MIT, `LICENSE` on `master`), opendataloader-pdf 2.4.7 (Apache-2.0, `LICENSE` on `main`), trafilatura (Apache-2.0, `LICENSE` on `master`) and **EbookLib 0.20 (AGPL-3.0, `LICENSE.txt` at tag `v0.20`, blob `dba13ed2ddf783ee8118c6a581dbf75305f816a3`)**; the other dependencies not read | gRPC document parser (PDF, Office, e-book, HTML and URL import) used by `app`; `app` waits for it to be healthy | `50051` exposed on `WeKnora-network` only, not published ("ships without auth/TLS", compose comment); `extra_hosts` host gateway; its own SSRF whitelist settings for URL fetching | parsing a local file: not verified (no network call is named in the compose file); URL import needs egress |
| `paradedb/paradedb` (`postgres`) | `v0.22.6-pg17` | `sha256:58bf87d2a6f1e72f56590b0f0ae1467e82c3f99ca203dde646672c8ac13148b2` | `sha256:3b8e10c460ef82b8afdc5bbc8699ee32779b334069243c011d3c4a3f642b6b52`; 522 MB | **AGPL-3.0** (`LICENSE` at tag `v0.22.6` → `0b5f5714895d3226ae9025f04f5867cf6e63215d`, blob `0ad25db4bd1d86c452db3f9602ccdbe172438f52`); PostgreSQL 17.9 (image environment `PG_VERSION=17.9-1.pgdg13+1`; also `POSTGIS_VERSION_MAJOR=3`) | WeKnora's own database and default retrieval store (PostgreSQL with ParadeDB's extensions); not the QMS OS authority and separate from its `postgres:17.11` (R-21) | `5432` on `WeKnora-network` only, not published; credentials from `DB_USER`, `DB_PASSWORD`, `DB_NAME` | yes, as far as read (a database server with a local volume) |
| `redis` (`redis`; Docker official image `library/redis`) | `7.0-alpine` (Redis 7.0.15, image environment `REDIS_VERSION`; tag last updated 2024-09-08) | `sha256:c9d92d840fd011c908f040592857c724ae6d877f2aba5c40ad963276507386b2` | `sha256:0a34d7c44fe60c6ba273c0cddc26d1571a5ccd69280623a66b70393231a9eed9`; 14 MB | BSD-3-Clause (`COPYING` at tag `7.0.15` → `f35f36a265403c07b119830aa4bb3b7d71653ec9`, blob `a381681a1c2524ed586c6a87dfeb9ccdf1e86ded`); image packaging `docker-library/redis` BSD-3-Clause (`LICENSE` on `master`) | task queue and stream state for `app` | `6379` on `WeKnora-network` only, not published; `--requirepass ${REDIS_PASSWORD}`, append-only file in the container (no volume named) | yes, as far as read |

Not in the default set and not needed for the spike (nothing more read): `wechatopenai/weknora-sandbox:v0.8.2` (profile
`full`; index `sha256:cd19e2c4ad4c72746aba52216ae3f1117c45272c347e6b1bd61545b5f8854f6f`, amd64
`sha256:8aac94dd74e99b9897fe0d411d52493a05e551c52ad3af779f6ebbb548b87969`, 196 MB; user `root`, command `python3`),
used only when the app starts per-session code containers; `mcp` and `odl-hybrid` (built locally, no published
image); the other profiles' images (A27 row). A local model for embeddings would be a provider entry under ADR 0005:
`ollama/ollama:0.40.0` is already pinned (Ollama rows above, `compose.yaml` service `ollama-bench`); no embedding model
is chosen, and fetching one needs `ollama.com` at set-up time and its own weights licence and digest entry.

Configuration at the tag that bears on R-84 (compose defaults and comments only; WeKnora's code was not read, so C-100
stays not verified):

- **Sandbox.** `WEKNORA_SANDBOX_DOCKER_ENABLED` defaults to `false`. The comments say a system administrator can also
  switch it on in the settings screen, taking effect at once, and that it needs the host's `docker.sock` mounted,
  which "equals host root". So the variable alone does not keep it off; not mounting `docker.sock` is the boundary
  the compose file shows.
- **Skills and agent tools.** Skill bundles can be uploaded as a zip or fetched from a GitHub source
  (`MAX_SKILL_BUNDLE_SIZE_MB`, on `frontend` and `app`); the compose file shows no switch that turns skill
  installation off. MCP tool calls of the agent wait for human approval and fail closed by default
  (`WEKNORA_AGENT_TOOL_APPROVAL_FAIL_OPEN`).
- **Network.** `WeKnora-network` is a plain bridge, so containers have egress; `app` and `docreader` add the host
  gateway. An internal network (`internal: true`) removes egress, but Docker does not publish ports from a container
  attached only to an internal network, so a host-side adapter needs either a client container on that network or a
  second network for `app` that gives it a route out (Docker behaviour as understood; Docker's documentation was not read in this session and it was not tried on this
  host).
- **Secrets and defaults.** `app` requires a `.env` file (`env_file`) and takes `DB_PASSWORD`, `REDIS_PASSWORD`,
  `SYSTEM_AES_KEY`, `JWT_SECRET` and others; `LOG_LEVEL` defaults to `debug` and `TZ` to `Asia/Shanghai`.
- **Download size.** The default set is about 2.7 GB compressed for linux/amd64 (579 + 32 + 1,580 + 522 + 14 MB),
  before the Ollama image and an embedding model; uncompressed size not read.

### WeKnora `v0.9.3` and the AGPL parts (read 2027-01-01)

Reading only: nothing was pulled, installed or run. Sources: files of `Tencent/WeKnora` at tag `v0.9.3` (2026-12-25, the
newest release on that day; commit `4818e29f8a7dd6d33402181e4eb7441a6691270f`) through the GitHub API; digests, sizes and
labels from the registry's manifests and config blobs. What the files state; not a legal opinion. This is not a new pin.

**Licence of WeKnora itself.** `LICENSE` (blob `08ad298cc277d43af6caa1df8218fd4d9d86b5bf`): MIT, except the third-party
parts it lists. Neither `LICENSE` nor the README mentions AGPL, EbookLib or ParadeDB's licence.

| Image in the default set | Index digest | linux/amd64 digest; compressed size | Licence of the main part |
|---|---|---|---|
| `wechatopenai/weknora-app:v0.9.3` | `sha256:c56ea3cec9f6914c75d2ba7ac711b90e07d190dac7f9d6dafc7629219bef8202` | `sha256:2d702f580a7e757ff69e8b4a26b43a00fd2e970b83d2a84743b81a661b9fc418`; 589 MB | MIT with the listed exceptions |
| `wechatopenai/weknora-ui:v0.9.3` | `sha256:6baf0f2615ae83ba1ca3d9fa088fc36ac5ea83afcfc496bf5925dda9ae29a53f` | `sha256:e4530536cdb47134bbcc91b620ac040d9e26d6d7b168d5fc1860dec3a6f96f26`; 35 MB | as above |
| `wechatopenai/weknora-docreader:v0.9.3` (also used once at start for its access token) | `sha256:86d2b3d66e617b7418f7eef11201c5afcba5d15403b7be4edd44044fa7e3a762` | `sha256:2fddfb141466007a6154d445a1550464a74dde3f2c0b320bf2c1241311f0ee2a`; 1,689 MB | as above; **contains EbookLib 0.20, AGPL-3.0** (`LICENSE.txt` at `v0.20`, blob `dba13ed2ddf783ee8118c6a581dbf75305f816a3`) |
| `paradedb/paradedb:v0.25.11-pg17` | `sha256:78d65750f0f88a56548526201bcab9910f83b90fe929cdbf979890f3f80b0f95` | `sha256:07356fcbfdf68c446a964dd378b6d89af901b7737de6f514da5c2b81a0c23118`; 367 MB | **AGPL-3.0** (`LICENSE` at `v0.25.11`, blob `0ad25db4bd1d86c452db3f9602ccdbe172438f52`) |
| `redis:7.0-alpine` (unchanged since the read of 2026-12-10) | `sha256:c9d92d840fd011c908f040592857c724ae6d877f2aba5c40ad963276507386b2` | `sha256:0a34d7c44fe60c6ba273c0cddc26d1571a5ccd69280623a66b70393231a9eed9`; 14 MB | BSD-3-Clause |

The three WeKnora images carry the commit above and `v0.9.3` in their labels; their licence label is `NOASSERTION`.

**Does it still need ParadeDB and EbookLib?** In the default set, yes, both.

- ParadeDB is the image of the `postgres` service (`docker-compose.yml:628`) and of the Helm chart, and the default search
  store. One migration creates the extension `pg_search`.
- EbookLib is a direct dependency of the document reader (`docreader/pyproject.toml`, `docreader/uv.lock`), it is also required
  by textract 1.5.0 there, and `docreader/parser/epub_parser.py:17-18` imports it.

**Is there a documented set-up without them?** For each part alone, yes. For both together there is no ready recipe.

| Set-up | ParadeDB | EbookLib | Where it is documented | What it means |
|---|---|---|---|---|
| PostgreSQL without `pg_search`, search in another store (the example uses `qdrant/qdrant:v1.16.2`, Apache-2.0) | not needed | still there, in the document reader that the example keeps | `website-docs/03-features/05-retrieval-engines.md` | An own override file for Compose (2.24.4 or later). The PostgreSQL needs the extensions `uuid-ossp` and `pg_trgm`. Redis stays |
| Converter `anydoc` inside the app instead of the document reader | (a separate choice) | not needed | `website-docs/03-features/03-document-parsing.md`, last part, which names it for set-ups that do not want the reader | MIT (`third_party/anydoc-go/LICENSE`). The published app image contains it. It reads office files, EPUB and PDF, of a PDF only the text layer: no scans, pictures or tables. PDF must be assigned to it by hand. The shipped Compose file still starts the reader and makes the app wait for it, so an own override is needed here too |
| Lite edition: one program with SQLite | not needed | not needed; the document reader is optional | `docs/LITE.md`, `.env.lite.example`, `website-docs/01-getting-started/02-installation.md` | One workspace, no shared ones, and only a parser for simple formats unless `anydoc` is built in. Releases `v0.8.3` to `v0.9.3` have no ready program attached, so it must be built from source (Go 1.26, C compiler, Node) |

So a set-up without both AGPL parts looks possible from the documentation: the first two rows together, or the Lite edition. The
first two rows together are our own combination, not a documented recipe, and nobody has tried it here.

**Not verified:** whether the app image or the Lite program contains other parts under the AGPL; whether the app starts without the
document reader; whether any of these set-ups works, for nothing was run; search quality and access rules (C-100). An embedding
model is still needed, and the files read name no default. The sandbox is still off by default, and skill bundles can still be
uploaded.

**For the Admin's licence decision** (R-113, R-139): the facts are the two AGPL-3.0 parts above, where they sit, and the
set-ups without them. Whether the AGPL is acceptable for the planned use is the Admin's judgement, with legal advice if wanted.

### Hindsight `v1.4.1` (read 2027-01-01)

Reading only, as above. The repository has moved from `vectorize-io/hindsight` to `hindsightai/hindsight`. Newest release on that
day: `v1.4.1` (2026-12-22), commit `7dcd90ed76fe565b22fbc47a520b71963196f09f`. Files read: `LICENSE`, README, the pages on
installation, configuration and models, the Hermes page (`hindsight-docs/docs-integrations/hermes.md`) and the Compose example
with an external database. This is not a new pin.

| Need | At `v1.4.1` |
|---|---|
| Licence | MIT (`LICENSE`, blob `8dce7b4d4c2632990bdf8b4101694ea19ba6ad46`) |
| Image, full | `ghcr.io/vectorize-io/hindsight:1.4.1`, index `sha256:d0d945aebef83315ed7e6347a2472849b28fb0107987dc80eef6d35dc74d3c8a`, linux/amd64 `sha256:ab6613a96956bc6af104a80a1ae15c6dbaa1ec32619aa194d9b3270a908798ee`; about 4.5 GB by its documentation; embedding and ranking run inside |
| Image, slim | `1.4.1-slim`, index `sha256:3a5bb2e759240270e4ee789cdefe452d0207a13be58cc14eaf93dbed3a58e679`, linux/amd64 `sha256:7cbfb66862693bb5fd20e0411b37f8c4669ac371535a48bf3d9e1bcf4bdccde3`; about 1.4 GB; embedding and ranking come from outside |
| Database | PostgreSQL 14 or later with a vector extension, pgvector by default. Without a setting it starts an embedded one that its documentation does not recommend for production. The Compose example uses `pgvector/pgvector:pg18`. QMS OS's own PostgreSQL image is a plain one; no pgvector is set up in it, and the trial would get its own database anyway |
| Embedding model | default `BAAI/bge-small-en-v1.5` (English, 384 dimensions, about 130 MB, runs inside on the processor); other models can be set |
| Ranking model | default `hindsight-ai/hs-rerank-1` (114M parameters, on the processor), or `rrf`, a method without a model |
| Licences of these two models | `mit` by the metadata of their pages on Hugging Face; the licence texts were not read |
| Language model | default is the cloud provider `openai` with `gpt-6-luna`, **which R-168 does not allow**. Ollama can be set instead (documented default `gemma3:12b`). With `HINDSIGHT_API_LLM_PROVIDER=none` it runs without one |
| Access | **no sign-in by default**; an API key must be switched on. A log of model requests can store their text |
| Memory | 1.5 to 2 GB for the full image, 0.5 to 1 GB for the slim one, and 0.5 to 1 GB for PostgreSQL, by its documentation |

**What could be tested without a graphics card** (after the Admin has approved the exact downloads): with the language model set to
`none`, storing and finding memories works by the documentation, while `reflect` answers with an error and merging of memories is off.
In that mode one could test that one bank cannot read another, that a request without a key is refused, that memories survive a
restart and a restore, that deleting works, and that nothing goes out to the internet once the models are there. **Not testable
that way:** extracting facts, `reflect`, and the quality of merged memories.

The small embedding model is still a model. Today's rule is that none is loaded, downloaded or called before the Admin says that the
testing of Founder-OS has stopped (R-168), so this trial waits for that word or for an exception from the Admin.

**Separate banks for Hermes.** The Hermes page documents `bank_id_template` with placeholders such as `{profile}` and `{user}`. It
also says that an empty placeholder falls away: with `hermes-{user}`, all users without an id would share the bank `hermes`. That
separation holds was not tested, and the page was not compared with the Hermes release named above (C-106). In QMS OS the server
derives the bank itself (R-132), so it does not depend on that template.

**Not verified:** whether the full image holds both default models or fetches them at the first start; whether it then runs without the
internet; everything that needs a run.

### Digital-Secretary review (R-114; read 2026-12-11)

ADR 0010 (j), R-114 A: the licence, the speech dependency and the adapter shape, reviewed before the Telegram adapter
(MVP-3 slice 6). Facts only; **no code, text or identifier was copied** into this repository.

- **How it was read.** Through the authorised GitHub read path (`gh`, the Admin's read access, 2026-12-11), read
  only: the default branch `main` at `7cf6701ee8792d9f7bd9f7218ef20de26a7cda2a` (latest commit 2026-05-24), its file tree, then single files
  fetched with `gh api` into a scratch folder outside this repository (`D:\QMS-OS-TEMP`). Not cloned; nothing pushed;
  no issue or comment opened. Not run: every statement below is from the files, not from behaviour.
- **Files read:** `LICENSE`, `pyproject.toml`, `requirements.txt`, `antidote/channels/base.py`,
  `antidote/channels/stt.py`, `antidote/channels/tts.py`, `antidote/channels/telegram.py`; searched only (token and
  secret handling): `antidote/main.py`, `antidote/config.py`, `antidote/security/secrets.py`.
- **Licence:** MIT (`LICENSE`, a copyright notice of the owner; the repository's licence as GitHub reports it is the
  same). The licences of its dependencies were not read.
- **Speech dependency** (the A19 question): recognition with `faster-whisper` (`>=1.0.0`, not pinned) on the CPU,
  model size `base` by default, its weights downloaded from Hugging Face on first use, the audio decoded by the
  library itself (`stt.py`); synthesis with `edge-tts` (`>=7.0.0`), Microsoft's online service (`tts.py`; C-108).
- **Adapter shape:** an abstract channel with `start(on_message)`, `send(message)` and `stop()`; an incoming message
  (text, sender id, sender display name, chat id, time, media, a voice flag) and an outgoing message (text, chat id,
  media, reply-to) (`base.py`). Telegram through `python-telegram-bot` (`>=21.0`) by long polling, started with
  pending updates dropped; private chats only; any private sender accepted; a voice file downloaded to the system
  temporary folder and recognised, the recognised text then answered as the message; the written reply always sent,
  then for a voice message a separately composed spoken summary as a voice note; "read it" and "explain" recognised
  by matching the whole normalised message against fixed phrase lists; a long reply split into parts of at most
  4,096 characters at paragraph, line or word boundaries; the bot token read from an encrypted local file, falling
  back to an environment variable (`telegram.py`, `config.py`).

| Pattern | Here | Why |
|---|---|---|
| A narrow channel interface, inbound and outbound message types | **Reused as a pattern** (no code): the adapter maps an update to the existing `InboundAgentEvent` or voice message, and the response or receipt back to a message | the contract already exists (ADR 0009 (e), R-115) |
| Private chats only | **Reused** | specification section 8 |
| The written reply always sent; speech composed separately | **Reused as a pattern**; already R-90 and R-117 | specification section 8 |
| Long polling, outbound only | **Reused** against the local fake Bot API only | R-104 B |
| A long reply split at line boundaries under 4,096 characters | **Reused as a pattern** (own code); Telegram's own limit not verified here | a written answer must arrive whole |
| Any private sender accepted | **Rejected**: enrolled numeric user ids only | specification section 8; R-115 |
| The display name carried and logged | **Rejected**: never read | specification section 8 |
| Update id unused; pending updates dropped at start | **Rejected**: the update id is the idempotency key; nothing is dropped, an unacknowledged update is delivered again and replayed | journey 3 and 6; R-111 |
| Recognised text answered at once | **Rejected**: the speaker confirms or corrects first | R-108 A |
| Read it and explain from free-text phrase matching; explain written by a model | **Rejected**: explicit commands only; explain is the template | R-109 A, R-89 |
| `faster-whisper` (a model download and an audio decoder) and `edge-tts` (an online service) | **Rejected** for MVP-3: `simulated` recogniser and synthesiser | R-105 B, R-106 B, R-107 A, R-20 |
| Bot token from an encrypted file or the environment | **Rejected**: the test adapter has no token and reads none | R-104 B |
| Voice files in the system temporary folder; recognised text in the log | **Rejected**: the evidence store by hash; audit events hold ids and hashes only | R-107 A, R-115; CLAUDE.md |
| Markdown first, plain text on any error, send errors swallowed | **Rejected**: plain text; a failed send stops the poll, so the update is delivered again | no lost reply |

Not verified: the dependencies' licences and installed versions; Telegram's message limit and voice format (A20); any
behaviour of the reviewed code.

## Named, not adopted, not inspected (Tier D)

Listed so that the matrix does not imply they were checked. Each needs its own entry and an explicit go/no-go before
any use.

- Laya, `NandhaKishorM/laya` (A14): no decision-routing integration is approved (`docs/DECISIONS.md`, *Scope
  statement*). A39 and A40 are similarly named repositories that were **not** chosen.
- CLM code and `CLM-v0.1-8B` checkpoint (A15, A16): the checkpoint is described as built on Qwen3-8B, so the base
  model's licence and the CLM head's licence would both need reading.
- SearXNG (A29), cloudflared (A30), Webcmd (A13), second-brain-os (A11), K-Plex (A12), Obsidian (A31).
- Paid model providers named as candidates: OpenRouter, Perplexity, OpenAI, Anthropic, Gemini; each needs its terms,
  data-retention region and endpoint checked, not a code licence.
- Docker Desktop and WSL2 (the local platform): their licence and subscription terms are not recorded here yet.

## Open-source tools reviewed, not adopted (read 2026-12-28 and 2026-12-30)

Six public projects the Admin asked about on 2026-12-28. **None is adopted**: no dependency, download, container or
network call was added, no code or text was copied, and nothing was run. Any use needs its own entry, its own decision
row and the Admin's go-ahead. This section approves nothing.

How it was read: the README and licence file of each project at the commit below, on 2026-12-30, without credentials.
Statements marked † come from the first reading on 2026-12-28 (READMEs, licences and some issues) and were not read
again. Performance figures are the projects' own claims.

| Project | Commit read | Licence stated there | Possible use here | Verdict |
|---|---|---|---|---|
| tinyasr (`dkaraush/tinyasr`) | `c2e03f26442ab2e4b9e14c3919a85eede2f86d84` | Apache-2.0, model files included; GPL-3.0 until `ded454f` (2026-12-29) | local speech recognition | **Not adopted; possible later test** |
| NeuTTS (`neuphonic/neutts`) | `dfd1c3c88297c190f69ca6b7f7b3431373a211fa` | code and Mini 1: NeuTTS Open License 1.1; NeuTTS-2E model: Apache-2.0 | local spoken answers | **Not adopted; possible later test, 2E only** |
| RustXNG (`RustXNG/RustXNG`) | `b1f06f9e758910c69c7cbcaa7bd1797818a9899c` | AGPL-3.0-or-later | alternative to SearXNG (A29) | **Not adopted; later option** |
| OntoSmith (`Dongbumlee/ontosmith`) | `ae106513555f2ff00a76f3bbfb78b1f622b740af` | MIT | links between CAPAs, findings and SOPs | **Not adopted; ideas only** |
| Atlas (`navant/atlas`) | `ef469e676052e72df639ded24a8478fd7ddc3957` | Apache-2.0 | agent memory | **Rejected** |
| NucleusIQ (`nucleusbox/NucleusIQ`) | `2ef55068e719cbd5c6ae7a18eaacc341eb1f60e4` | MIT | agent runtime | **Rejected** |

Reasons:

- **tinyasr:** the README states an English word error rate of 7.8% (FLEURS) and 13.5% (Common Voice 17); no figure
  for Indian-accented English was seen. The library's C header offers no confidence score for the recognised words,
  which the voice design needs to ask about unclear names, dates and amounts. An open issue (number 12) reports
  Italian amounts losing a zero.†
- **NeuTTS:** the NeuTTS Open License limits commercial use at a yearly revenue of US$1 million or more, and it covers
  the Python package, so the 2E model would need another way to run. 2E speaks English only. Model downloads need a
  Hugging Face account. Mini 1 sends anonymous usage counts unless `NEUTTS_TELEMETRY=0` is set.
- **RustXNG:** about two months old; an audit in November 2026 found serious security gaps, and whether all are fixed
  was not checked.† Its AGPL licence raises the question still open for WeKnora's AGPL parts.
- **OntoSmith:** a build needs Neo4j and a language model, and its default setup sends document text to a cloud
  service.† Idea worth keeping: a list of link types approved by a person, with evidence for every proposed link,
  which PostgreSQL can hold.
- **Atlas:** the project states that it is early (0.4). QMS OS has its own memory banks and vault export, with
  access rules enforced by the server.
- **NucleusIQ:** overlaps with Hermes (A28), the agent runtime the specification names.

## Claims register (slice 2 labelling pass; added 2026-10-13)

Every statement in `docs/` (this file, `ROADMAP.md`, `DECISIONS.md`, `HANDOFF.md`, `BENCHMARK-PLAN.md`, `adr/`,
`LOCAL-RUNTIME.md`, `MVP1-EXIT.md` and `DEMO.md` (both since 2026-10-22), `MVP2-EXIT.md` (since 2026-12-10,
R-102), `MVP3-EXIT.md` (since 2026-12-12, R-124), `MVP4-EXIT.md` (since 2026-12-25, R-162); there is no README)
that asserts a
feature, capability, licence, version or behaviour of an
upstream or service, at the line where it stands (regenerated with `qms_superadmin claims-register`; R-28).
about QMS OS's own code are covered by its tests and are not listed. **Verified** names the source already in the
repository and its date; nothing was researched for this register. **Not verified** claims are labelled in place
where a stage needs them. **Flagged** claims are not verified and no stage needs them: 10 flagged, kept as
labelled by the Admin: 9 on 2026-10-13 (C-28, C-51, C-62, C-66, C-67, C-111, C-126, C-129, C-130; R-28) and
C-147 on 2026-10-15 (R-73); none was removed or researched.
Line numbers move when the documents change; the anchor is the claim text.

Completeness search (slice 6, 2026-10-13): every line in `docs/` (except the specification and this register)
that names an upstream or service and contains a claim word (licence, version, default, support, send, contact,
bind, bundle, require, allow, accept, block, update, expose, telemetry, network, read, write, store, run, only,
always, never) and is not cited here was reviewed by hand. Lines about QMS OS's own code, decisions,
requirements, test results and section headings, continuation lines of a cited claim, and restatements in the
session log of `HANDOFF.md` are not separate claims. Four claims had no row (C-127 to C-130); four restatements
were added to their existing rows. C-129 and C-130 are among the 9 flagged claims kept as labelled on 2026-10-13.

| # | Where | Claim | Status | Source and date, or note | Needed by |
|---|---|---|---|---|---|
| C-01 | `UPSTREAMS.md:32` | fastapi 0.141.1 is licensed MIT | verified | licence file at tag commit `95f8322e`, read 2026-10-07 | MVP-0 (in use) |
| C-02 | `UPSTREAMS.md:33` | starlette 1.7.0 is licensed BSD-3-Clause | verified | licence file at tag commit `2269e9a0`, read 2026-10-07 | MVP-0 (in use) |
| C-03 | `UPSTREAMS.md:34` | pydantic 2.13.5 is licensed MIT | verified | licence file at tag commit `001dea02`, read 2026-10-07 | MVP-0 (in use) |
| C-04 | `UPSTREAMS.md:35` | pydantic-core 2.46.5 is licensed MIT | verified | licence file at tag commit `001dea02`, read 2026-10-07 | MVP-0 (in use) |
| C-05 | `UPSTREAMS.md:36` | pydantic-settings 2.15.0 is licensed MIT | verified | licence file at tag commit `f725ca18`, read 2026-10-07 | MVP-0 (in use) |
| C-06 | `UPSTREAMS.md:37` | sqlalchemy 2.1.1 is licensed MIT | verified | licence file at tag commit `5b470bec`, read 2026-10-07 | MVP-0 (in use) |
| C-07 | `UPSTREAMS.md:38` | uvicorn 0.54.0 is licensed BSD-3-Clause | verified | licence file at tag commit `3eb9a9ab`, read 2026-10-07 | MVP-0 (in use) |
| C-08 | `UPSTREAMS.md:39` | h11 0.16.0 is licensed MIT | verified | licence file at tag commit `1c5b0758`, read 2026-10-07 | MVP-0 (in use) |
| C-09 | `UPSTREAMS.md:40` | click 8.5.0 is licensed BSD-3-Clause | verified | licence file at tag commit `8b19813f`, read 2026-10-07 | MVP-0 (in use) |
| C-10 | `UPSTREAMS.md:41` | colorama 0.4.6 is licensed BSD-3-Clause | verified | licence file at tag commit `3de9f013`, read 2026-10-07 | MVP-0 (in use) |
| C-11 | `UPSTREAMS.md:42` | anyio 4.15.1 is licensed MIT | verified | licence file at tag commit `ffcd1542`, read 2026-10-07 | MVP-0 (in use) |
| C-12 | `UPSTREAMS.md:43` | idna 3.20 is licensed BSD-3-Clause | verified | licence file at tag commit `d55e65e1`, read 2026-10-07 | MVP-0 (in use) |
| C-13 | `UPSTREAMS.md:44` | annotated-types 0.8.0 is licensed MIT | verified | licence file at tag commit `9eb96680`, read 2026-10-07 | MVP-0 (in use) |
| C-14 | `UPSTREAMS.md:45` | annotated-doc 0.0.5 is licensed MIT | verified | licence file at tag commit `ef48d6ad`, read 2026-10-07 | MVP-0 (in use) |
| C-15 | `UPSTREAMS.md:46` | typing-extensions 4.16.0 is licensed PSF-2.0 | verified | licence file at tag commit `f29cd28d`, read 2026-10-07 | MVP-0 (in use) |
| C-16 | `UPSTREAMS.md:47` | typing-inspection 0.4.4 is licensed MIT | verified | licence file at tag commit `83d4dbb7`, read 2026-10-07 | MVP-0 (in use) |
| C-17 | `UPSTREAMS.md:48` | python-dotenv 1.2.3 is licensed BSD-3-Clause | verified | licence file at tag commit `49515afe`, read 2026-10-07 | MVP-0 (in use) |
| C-18 | `UPSTREAMS.md:49` | pytest 9.1.1 is licensed MIT | verified | licence file at tag commit `cf470ec0`, read 2026-10-07 | MVP-0 (in use) |
| C-19 | `UPSTREAMS.md:50` | pluggy 1.6.0 is licensed MIT | verified | licence file at tag commit `fd08ab5f`, read 2026-10-09 | MVP-0 (in use) |
| C-20 | `UPSTREAMS.md:51` | iniconfig 2.3.0 is licensed MIT | verified | licence file at tag commit `7faed13a`, read 2026-10-07 | MVP-0 (in use) |
| C-21 | `UPSTREAMS.md:52` | packaging 26.3 is licensed Apache-2.0 OR BSD-2-Clause | verified | licence file at tag commit `929fd4b1`, read 2026-10-07 | MVP-0 (in use) |
| C-22 | `UPSTREAMS.md:53` | pygments 2.21.0 is licensed BSD-2-Clause | verified | licence file at tag commit `a43b45dc`, read 2026-10-07 | MVP-0 (in use) |
| C-23 | `UPSTREAMS.md:54` | httpx 0.28.1 is licensed BSD-3-Clause | verified | licence file at tag commit `26d48e06`, read 2026-10-07 | MVP-0 (in use) |
| C-24 | `UPSTREAMS.md:55` | httpcore 1.0.9 is licensed BSD-3-Clause | verified | licence file at tag commit `98209758`, read 2026-10-07 | MVP-0 (in use) |
| C-25 | `UPSTREAMS.md:56` | certifi 2026.7.22 is licensed MPL-2.0 | verified | licence file at tag commit `f4bc676b`, read 2026-10-07 | MVP-0 (in use) |
| C-26 | `UPSTREAMS.md:20` | Tier A versions are the pins in `constraints-ci.txt` | verified | installed `.venv` compared, 2026-10-07 | MVP-0 (in use) |
| C-27 | `UPSTREAMS.md:62` | QMS OS configures none of the Tier A packages to make outbound calls | verified | QMS OS code, 2026-10-07 (the packages' own source not reviewed, as stated) | MVP-0 (in use) |
| C-28 | `UPSTREAMS.md:61` | certifi's MPL-2.0 is file-level copyleft | not verified — flagged | licence interpretation, not a legal opinion; no stage distributes QMS OS; Admin: kept as labelled (R-28) | none |
| C-29 | `UPSTREAMS.md:74` | psycopg 3.3.6 is licensed LGPL-3.0-only | not verified | package metadata only (secondary), read 2026-10-05; primary source not read | MVP-1 (PostgreSQL as the authority) |
| C-30 | `UPSTREAMS.md:75` | psycopg-binary 3.3.6 is licensed LGPL-3.0-only | not verified | package metadata only (secondary), read 2026-10-05; primary source not read | MVP-1 (PostgreSQL as the authority) |
| C-31 | `UPSTREAMS.md:76` | alembic 1.20.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-05; primary source not read | MVP-1 (PostgreSQL as the authority) |
| C-32 | `UPSTREAMS.md:77` | mako 1.4.3 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-05; primary source not read | MVP-1 (PostgreSQL as the authority) |
| C-33 | `UPSTREAMS.md:78` | markupsafe 3.0.4 is licensed BSD-3-Clause | not verified | package metadata only (secondary), read 2026-10-05; primary source not read | MVP-1 (PostgreSQL as the authority) |
| C-34 | `UPSTREAMS.md:79` | tzdata 2026.5 is licensed Apache-2.0 | not verified | package metadata only (secondary), read 2026-10-05; primary source not read | MVP-1 (PostgreSQL as the authority) |
| C-35 | `UPSTREAMS.md:121` | argon2-cffi 25.1.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-06; primary source not read | MVP-1 (authentication; on `main`) |
| C-36 | `UPSTREAMS.md:122` | argon2-cffi-bindings 26.1.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-06; primary source not read | MVP-1 (authentication; on `main`) |
| C-37 | `UPSTREAMS.md:123` | cffi 2.1.1 is licensed MIT-0 | not verified | package metadata only (secondary), read 2026-10-06; primary source not read | MVP-1 (authentication; on `main`) |
| C-38 | `UPSTREAMS.md:124` | pycparser 3.0 is licensed BSD-3-Clause | not verified | package metadata only (secondary), read 2026-10-06; primary source not read | MVP-1 (authentication; on `main`) |
| C-39 | `UPSTREAMS.md:125` | pyotp 2.10.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-06; primary source not read | MVP-1 (authentication; on `main`) |
| C-40 | `UPSTREAMS.md:126` | cryptography 50.0.2 is licensed Apache-2.0 OR BSD-3-Clause | not verified | package metadata only (secondary), read 2026-10-06; primary source not read | MVP-1 (authentication; on `main`) |
| C-41 | `UPSTREAMS.md:182` | ruff 0.16.10 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-07; primary source not read | MVP-0 (CI jobs `lint` and `types`) |
| C-42 | `UPSTREAMS.md:183` | mypy 2.4.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-07; primary source not read | MVP-0 (CI jobs `lint` and `types`) |
| C-43 | `UPSTREAMS.md:184` | mypy-extensions 1.1.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-07; primary source not read | MVP-0 (CI jobs `lint` and `types`) |
| C-44 | `UPSTREAMS.md:185` | pathspec 1.1.1 is licensed MPL-2.0 | not verified | package metadata only (secondary), read 2026-10-07; primary source not read | MVP-0 (CI jobs `lint` and `types`) |
| C-45 | `UPSTREAMS.md:186` | librt 0.16.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-07; primary source not read | MVP-0 (CI jobs `lint` and `types`) |
| C-46 | `UPSTREAMS.md:187` | ast-serialize 0.12.1 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-07; primary source not read | MVP-0 (CI jobs `lint` and `types`) |
| C-47 | `UPSTREAMS.md:75`; `UPSTREAMS.md:126` | psycopg-binary bundles libpq 18.4 and OpenSSL 3; cryptography bundles OpenSSL 3 | not verified | no source recorded (labelled in place) | Production-2 (durable upgrades) |
| C-48 | `UPSTREAMS.md:91` | psycopg/libpq connect only to the configured host, send no telemetry, read `PG*` variables and `pgpass.conf` | not verified | no source recorded (labelled in place) | MVP-1 (PostgreSQL as the authority) |
| C-49 | `UPSTREAMS.md:98` | psycopg-binary security fixes arrive only through new releases | not verified | no source recorded (labelled in place) | Production-2 (durable upgrades) |
| C-50 | `UPSTREAMS.md:101` | Alembic makes no network calls; autogenerate reads the catalogue only | not verified | no source recorded (labelled in place) | MVP-1 (PostgreSQL as the authority) |
| C-51 | `UPSTREAMS.md:122` | argon2-cffi-bindings bundles the Argon2 reference C library (CC0-1.0 OR Apache-2.0) | not verified — flagged | no source recorded; no stage distributes QMS OS; Admin: kept as labelled (R-28) | none |
| C-52 | `UPSTREAMS.md:125` | pyotp produces RFC 6238 codes | verified | `tests/test_auth.py::test_totp_matches_rfc_6238_vectors`, passing since 2026-10-06 | MVP-1 (authentication) |
| C-53 | `UPSTREAMS.md:128` | The vendored list is SecLists 10k at commit `913b3273`, MIT | verified | commit and file SHA-256 recorded, 2026-10-06 | MVP-1 (authentication) |
| C-54 | `UPSTREAMS.md:135` | The authentication packages make no network calls | not verified | packages' source not reviewed (labelled in place) | MVP-1 (authentication) |
| C-55 | `UPSTREAMS.md:141`; `UPSTREAMS.md:193`; `adr/0003-auth-dev-identity.md:114` | These packages ship compiled code on Windows | verified | local installs from PyPI wheels, 2026-10-06 and 2026-10-07; whether the code is signed: not verified (labelled in place) | MVP-0 (local development) |
| C-56 | `HANDOFF.md:98` | Smart App Control blocked SQLAlchemy's unsigned `_row_cy` | verified | Code Integrity events 3033/3077, observed 2026-10-06 | MVP-0 (local development) |
| C-57 | `UPSTREAMS.md:144` | cryptography's OpenSSL fixes arrive only through new releases | not verified | no source recorded (labelled in place) | Production-2 (durable upgrades) |
| C-58 | `UPSTREAMS.md:160` | gitleaks 8.30.1 archive SHA-256 and tag commit | verified | release checksums file and tag, read 2026-10-06 | MVP-0 (CI job `secret-scan`) |
| C-59 | `UPSTREAMS.md:160` | gitleaks is licensed MIT | not verified | no source recorded (labelled in place) | MVP-0 (CI job `secret-scan`) |
| C-60 | `UPSTREAMS.md:166` | gitleaks downloads nothing at scan time; `--redact` keeps values out of the log | not verified | no source recorded (labelled in place) | MVP-0 (CI job `secret-scan`) |
| C-61 | `UPSTREAMS.md:169` | gitleaks finds no leaks in the history and detects a fake key outside the allow-list | verified | local runs, 2026-10-06 | MVP-0 (CI job `secret-scan`) |
| C-62 | `UPSTREAMS.md:171` | actionlint is licensed MIT | not verified — flagged | no source recorded; local check only, no stage uses it; Admin: kept as labelled (R-28) | none |
| C-63 | `UPSTREAMS.md:161`; `DECISIONS.md:61`; `HANDOFF.md:103` | The pinned image is PostgreSQL 17.11 (Debian 17.11-1.pgdg13+2) | verified | `select version()` on the local container, 2026-10-05 and 2026-10-10; CI job `postgres` | MVP-1 (PostgreSQL) |
| C-64 | `UPSTREAMS.md:161` | The postgres image is under the PostgreSQL Licence | not verified | no source recorded (labelled in place) | MVP-1 (PostgreSQL) |
| C-65 | `UPSTREAMS.md:162` | actions/checkout and setup-python are licensed MIT | not verified | no source recorded (labelled in place) | MVP-0 (CI) |
| C-66 | `UPSTREAMS.md:189` | ruff and mypy make no network calls | not verified — flagged | no source recorded; development tools only; Admin: kept as labelled (R-28) | none |
| C-67 | `UPSTREAMS.md:191` | pathspec's MPL-2.0 is file-level copyleft | not verified — flagged | licence interpretation, not a legal opinion; no stage distributes QMS OS; Admin: kept as labelled (R-28) | none |
| C-68 | `UPSTREAMS.md:319` | Ollama `v0.40.0`, published 2026-09-25 | verified | GitHub release API, read 2026-10-07 | slice 4 runs; MVP-2 and later |
| C-69 | `UPSTREAMS.md:320` | Tag `v0.40.0` = commit `0d0720e5` | verified | GitHub ref API, 2026-10-07; `git ls-remote`, 2026-10-10 | slice 4 runs |
| C-70 | `UPSTREAMS.md:321` | Ollama is licensed MIT | verified | `LICENSE` at the tag, read 2026-10-07 | slice 4 runs; MVP-2 and later |
| C-71 | `UPSTREAMS.md:322`; `UPSTREAMS.md:323`; `UPSTREAMS.md:324` | Release asset SHA-256 digests | verified | release API `digest` fields, read 2026-10-07 | slice 4 runs |
| C-72 | `UPSTREAMS.md:325`; `BENCHMARK-PLAN.md:142` | Image `ollama/ollama:0.40.0` index digest `1bef6397…` | verified | Docker Hub API, 2026-10-07; `docker buildx imagetools inspect`, 2026-10-12 | slice 4 runs |
| C-73 | `UPSTREAMS.md:331` | Below 24 GiB VRAM the default context is 4K | verified | docs.ollama.com/context-length, read 2026-10-07; smoke test showed CONTEXT 4096 (Admin, 2026-10-12) | slice 4 runs |
| C-74 | `UPSTREAMS.md:332` | `OLLAMA_CONTEXT_LENGTH` sets the default; `ollama ps` shows it | verified | docs.ollama.com/context-length, read 2026-10-07 | slice 4 runs |
| C-75 | `UPSTREAMS.md:333`; `BENCHMARK-PLAN.md:27`; `BENCHMARK-PLAN.md:63`; `ROADMAP.md:32` | Native API accepts per-request `num_ctx`; a new value reloads the model; OpenAI-compatible routes cannot set it | verified | source and docs at `0d0720e5`, read 2026-10-10 | slice 4 runs |
| C-76 | `UPSTREAMS.md:334` | Ollama binds 127.0.0.1:11434 by default | verified | docs.ollama.com/faq, read 2026-10-07 | slice 4 runs; MVP-2 and later |
| C-77 | `UPSTREAMS.md:335` | Ollama does not see prompts when run locally | not verified | documentation statement only (`docs/faq.mdx:161` at `0d0720e5`, 2026-10-10); not checked at runtime | before the first live Ollama adapter |
| C-78 | `UPSTREAMS.md:336`; `DECISIONS.md:84`; `HANDOFF.md:164`; `adr/0005-provider-contract-and-egress.md:55` | The daemon contacts ollama.com by default (recommendations, cloud-model cache), signed with the installation key | verified | source at `0d0720e5`, read 2026-10-10 | before the first live Ollama adapter (R-27) |
| C-79 | `UPSTREAMS.md:337` | `OLLAMA_NO_CLOUD=1` or `disable_ollama_cloud` turns that off | verified | source and docs at `0d0720e5`, read 2026-10-10; set in `ollama-bench` (Admin check, 2026-10-12) | before the first live Ollama adapter (R-27) |
| C-80 | `UPSTREAMS.md:338` | No other outbound calls or analytics in Ollama | not verified | grep of the tag's own code only, 2026-10-10; dependencies and runtime not verified (as stated) | before the first live Ollama adapter |
| C-81 | `UPSTREAMS.md:339`; `DECISIONS.md:73` | The desktop app checks ollama.com for updates hourly; no setting disables the check; Docker image runs `ollama serve` | verified | FAQ and source at `0d0720e5`, read 2026-10-10 | before any shared deployment (R-16 note) |
| C-82 | `UPSTREAMS.md:340` | The GPU is usable in a Linux container under Docker Desktop/WSL2 on the benchmark host | verified | Admin-supplied output, 2026-10-12 (`nvidia-smi` in `ollama-bench`; smoke test at 100% GPU); updated in place | slice 4 runs |
| C-83 | `UPSTREAMS.md:341`; `DECISIONS.md:74` | Cloud tags exist (`gemma4:cloud`, `gemma4:31b-cloud`) | verified | ollama.com tags page, read 2026-10-07 | only if an admin enables cloud (R-17) |
| C-84 | `UPSTREAMS.md:341`; `adr/0005-provider-contract-and-egress.md:51` | A general cloud-tag naming rule; Ollama's cloud terms | not verified | `docs/cloud.mdx` at `28a9f8c9` gives one example and no rule (read 2026-10-09); terms not read | before the first live Ollama adapter |
| C-85 | `UPSTREAMS.md:347` | Tag `gemma4:12b` exists | verified | ollama.com library pages, read 2026-10-07; pulled in the smoke test (Admin, 2026-10-12) | slice 4 runs |
| C-86 | `UPSTREAMS.md:348`; `ROADMAP.md:79` | `gemma4:12b` publishes a 256K context | verified | Ollama pages and Hugging Face model data, read 2026-10-07 (published value only; use on 12 GB is B1) | slice 4 runs |
| C-87 | `UPSTREAMS.md:349` | Manifest layer digests of `gemma4:12b` | verified | registry manifest, read 2026-10-07; layer prefixes matched in the smoke test (Admin, 2026-10-12) | slice 4 runs |
| C-88 | `UPSTREAMS.md:350`; `BENCHMARK-PLAN.md:189` | Which value Ollama's short model ID is derived from | not verified | two pages disagree (2026-10-07); smoke-test ID `6114515d63c1` matches neither (2026-10-12) | slice 4 runs |
| C-89 | `UPSTREAMS.md:351`; `ROADMAP.md:79` | Ollama's `gemma4:12b` weights licence is Apache-2.0 | verified | licence blob downloaded and hashed, 2026-10-07 | slice 4 runs; any live use |
| C-90 | `UPSTREAMS.md:352` | Publisher's Gemma 4 12B weights are Apache-2.0 | verified | Hugging Face API, revision `707f0a3b`, read 2026-10-07 | slice 4 runs; any live use |
| C-91 | `UPSTREAMS.md:353`; `UPSTREAMS.md:355`; `BENCHMARK-PLAN.md:80` | `gemma4:12b` accepts audio input | not verified | sources conflict (2026-10-07, 2026-10-10); projector metadata read partially, hash not verified; not run | slice 4 (B7 probe); MVP-3 |
| C-92 | `UPSTREAMS.md:354`; `ROADMAP.md:32` | Ollama `v0.40.0` has audio input paths | verified | source at `0d0720e5`, read 2026-10-10 | slice 4 (B7); MVP-3 |
| C-93 | `UPSTREAMS.md:356` | `gemma4:12b` has native function calling | not verified | documentation statement only (Ollama family page, 2026-10-07); reliability is B4 | slice 4 (B4) |
| C-94 | `UPSTREAMS.md:357` | Fit and throughput on the 12 GB VRAM host | not verified | a measurement (B1, B3, B5) | slice 4 runs (not an exit item, R-28) |
| C-95 | `BENCHMARK-PLAN.md:193` | A per-request control for `gemma4:12b` thinking output | not verified | none recorded; request field `think` exists in the source (2026-10-13), effect not verified | slice 4 runs (open item 12) |
| C-96 | `BENCHMARK-PLAN.md:333` | Response field names of `POST /api/chat` | verified | source at `0d0720e5`, read 2026-10-13 (live behaviour not verified) | slice 4 runs |
| C-97 | `BENCHMARK-PLAN.md:337`; `BENCHMARK-PLAN.md:340`; `BENCHMARK-PLAN.md:341` | Whether `eval_count` counts thinking tokens; duration units; `/api/tags` digest vs `ollama list` ID | not verified | as stated in the plan | slice 4 runs |
| C-98 | `UPSTREAMS.md:366` | WeKnora `v0.8.2` (commit `3e8b0bfc`) is licensed MIT, with listed exceptions | verified | `LICENSE` at the tag, read 2026-10-07; notices read 2026-10-09 | slice 3b; MVP-2 |
| C-99 | `UPSTREAMS.md:366` | Services and images in WeKnora's `docker-compose.yml` | verified | `docker-compose.yml` at the tag, read 2026-10-07; which are optional profiles read 2026-12-10 | slice 3b; MVP-2 |
| C-100 | `UPSTREAMS.md:366`; `MVP2-EXIT.md:74`; `MVP3-EXIT.md:117`; `MVP4-EXIT.md:188` | WeKnora model defaults; retrieval and ACL features | not verified | not researched (R-28: no Tier C claim for its own sake) | slice 3b; MVP-2 |
| C-101 | `UPSTREAMS.md:382` | WeKnora's third-party notices and `licenses/` files | verified | files at `3e8b0bfc`, read 2026-10-09 | slice 3b; MVP-2 |
| C-102 | `UPSTREAMS.md:394`; `UPSTREAMS.md:398` | Licences of the images in WeKnora's compose file | verified | the five default-set images only: licence files at the components' tags and registry metadata, read 2026-12-10 (the other profiles' images not verified) | MVP-2 slice 8 |
| C-103 | `UPSTREAMS.md:367` | Hermes agent `v2026.9.24` (commit `f97608f1`) is licensed MIT | verified | `LICENSE` at the tag, read 2026-10-07 | MVP-2 |
| C-104 | `UPSTREAMS.md:367`; `MVP2-EXIT.md:77`; `MVP4-EXIT.md:184` | Hermes skills, `skills.write_approval`, Telegram gateway | not verified | not researched (R-28) | MVP-2 |
| C-105 | `UPSTREAMS.md:368` | Hindsight `v0.10.2` (commit `5fc4ce20`) is licensed MIT; README image `:latest` | verified | `LICENSE` and README at the tag, read 2026-10-07 | MVP-4 |
| C-106 | `UPSTREAMS.md:368`; `MVP4-EXIT.md:180` | Hindsight embedding defaults, Hermes plugin, `bank_id_template` | not verified | documented at `v1.4.1` (read 2027-01-01, C-161 and C-162); that banks stay separate was not tested | MVP-4 |
| C-107 | `UPSTREAMS.md:371` | edge-tts `7.2.8` is LGPL-3.0 (one MIT file) | verified | `LICENSE` at the tag, read 2026-10-07 | only if an admin enables it (R-20) |
| C-108 | `UPSTREAMS.md:371`; `DECISIONS.md:77`; `MVP3-EXIT.md:108` | edge-tts sends text to a Microsoft online service | verified | `src/edge_tts/constants.py` and README at the tag, read 2026-10-07 | only if an admin enables it (R-20) |
| C-109 | `UPSTREAMS.md:372`; `MVP3-EXIT.md:108` | Digital-Secretary version, licence and modules | verified | `LICENSE`, `pyproject.toml` and `antidote/channels/` at `7cf6701e`, read 2026-12-11 (R-114) | MVP-3 slice 6 |
| C-110 | `UPSTREAMS.md:373`; `MVP3-EXIT.md:107`; `MVP4-EXIT.md:325` | Telegram Bot API terms; voice notes as files; outbound-only polling | not verified | not researched (R-28) | MVP-2 (text simulator), MVP-3 |
| C-111 | `UPSTREAMS.md:595` | CLM-v0.1-8B is built on Qwen3-8B | not verified — flagged | no source recorded; Tier D, not adopted; Admin: kept as labelled (R-28) | none |
| C-112 | `UPSTREAMS.md:600` | Docker Desktop and WSL2 licence and subscription terms | not verified | not recorded (as stated) | MVP-0 (local runtime, in use) |
| C-113 | `LOCAL-RUNTIME.md:51` | Docker Desktop's default disk-image location and setting | not verified | no source recorded (labelled in place) | MVP-0 (local runtime) |
| C-114 | `DECISIONS.md:62` | psycopg is LGPL-3.0-only (same claim as the psycopg row above) | not verified | package metadata only, 2026-10-05 | MVP-1 (PostgreSQL as the authority) |
| C-115 | `adr/0003-auth-dev-identity.md:23` | argon2-cffi defaults are 64 MiB, 3 passes, 4 lanes | not verified | no source recorded (labelled in place) | MVP-1 (authentication) |
| C-116 | `adr/0005-provider-contract-and-egress.md:42` | SQLite allows one writer; PostgreSQL has no such restriction | not verified | no source recorded (labelled in place) | MVP-0 (provider gateway on `main`) |
| C-117 | `adr/0005-provider-contract-and-egress.md:58` | Any real provider's endpoints, privacy, errors, keys, spend caps | not verified | as stated | before the first live adapter |
| C-118 | `BENCHMARK-PLAN.md:35`; `BENCHMARK-PLAN.md:37`; `BENCHMARK-PLAN.md:47` | Benchmark host hardware, driver and Docker Desktop facts | verified | Admin-supplied, 2026-10-11 (not measured by Claude Code) | slice 4 runs |
| C-119 | `BENCHMARK-PLAN.md:49` | The existing `ollama/ollama:0.32.1` container's image, settings and stack | verified | Admin-supplied, 2026-10-11 | slice 4 (not the benchmark target) |
| C-120 | `BENCHMARK-PLAN.md:55` | Whether the Cloudflare tunnel exposes the existing Ollama container | not verified | dashboard route and Access policy not checked (open; specification line 119) | now (Admin open item) |
| C-121 | `BENCHMARK-PLAN.md:144`; `BENCHMARK-PLAN.md:148`; `BENCHMARK-PLAN.md:151`; `BENCHMARK-PLAN.md:152` | Benchmark container checks: version 0.40.0, loopback port, `OLLAMA_NO_CLOUD=1`, GPU visible | verified | Admin-supplied output, 2026-10-12 | slice 4 runs |
| C-122 | `BENCHMARK-PLAN.md:166` | Compose resolves variables for the whole file | not verified | no source recorded (labelled in place) | slice 4 runs |
| C-123 | `BENCHMARK-PLAN.md:167` | `docker compose down -v` in `reset-db.bat` may delete the benchmark models volume | not verified | not tested (as stated) | slice 4 runs |
| C-124 | `BENCHMARK-PLAN.md:173`; `BENCHMARK-PLAN.md:177` | Smoke test: pull, one-word reply, `ollama ps`, `nvidia-smi` (one sample) | verified | Admin-supplied output, 2026-10-12 (not a benchmark result) | slice 4 runs |
| C-125 | `HANDOFF.md:91` | The R-3 compiled dependencies install on Linux (CI) | verified | CI step results, read 2026-10-06 (log not read) | MVP-1 (authentication) |
| C-126 | `HANDOFF.md:172` | Whether the PostgreSQL digest is a multi-arch index | not verified — flagged | not checked; only amd64 hosts are used; Admin: kept as labelled (R-28) | none |
| C-127 | `BENCHMARK-PLAN.md:108`; `HANDOFF.md:168` | Memory inside a container is capped by the Docker Desktop allocation | not verified | no source recorded | slice 4 runs |
| C-128 | `HANDOFF.md:171` | Compose ignores the unused `POSTGRES_TAG` in `.env` | not verified | no source recorded | MVP-0 (local runtime) |
| C-129 | `UPSTREAMS.md:81` | LGPL-3.0 obligations for psycopg (internal use conveys nothing; notices and replaceability on delivery) | not verified — flagged | licence interpretation; the note itself says it is not legal advice; no stage delivers QMS OS to another organisation; Admin: kept as labelled (R-28) | none |
| C-130 | `UPSTREAMS.md:88` | pg8000 is BSD-licensed | not verified — flagged | no source recorded; pg8000 is not adopted; Admin: kept as labelled (R-28) | none |
| C-131 | `UPSTREAMS.md:211` | react 19.3.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-132 | `UPSTREAMS.md:212` | react-dom 19.3.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-133 | `UPSTREAMS.md:213` | vite 8.3.7 is licensed MIT | not verified | package metadata only (secondary), read 2026-12-17; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-134 | `UPSTREAMS.md:214` | @vitejs/plugin-react 6.1.1 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-135 | `UPSTREAMS.md:215` | typescript 6.0.3 is licensed Apache-2.0 | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-136 | `UPSTREAMS.md:216` | vitest 5.0.3 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-137 | `UPSTREAMS.md:217` | jsdom 29.1.1 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-138 | `UPSTREAMS.md:218` | @testing-library/react 16.3.3 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-139 | `UPSTREAMS.md:219` | @testing-library/dom 10.4.2 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-140 | `UPSTREAMS.md:220` | @types/react 19.3.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-141 | `UPSTREAMS.md:221` | @types/react-dom 19.3.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-142 | `UPSTREAMS.md:222` | eslint 10.15.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-12-07; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-143 | `UPSTREAMS.md:223` | @eslint/js 10.0.1 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-144 | `UPSTREAMS.md:224` | typescript-eslint 8.73.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-12-07; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-145 | `UPSTREAMS.md:225` | eslint-plugin-react-hooks 7.1.1 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-146 | `UPSTREAMS.md:226` | globals 17.13.0 is licensed MIT | not verified | package metadata only (secondary), read 2026-10-15; primary source not read | MVP-1 (admin web UI, slice 10) |
| C-147 | `UPSTREAMS.md:231` | lightningcss 1.33.0 and its platform builds (Vite's CSS tool, build time only) are MPL-2.0, file-level copyleft | not verified — flagged | package metadata only (secondary), read 2026-10-15 (musl build: CI log, 2026-10-21); licence interpretation, not a legal opinion; Admin: kept as labelled, build-only exception (R-73), widened to the platform-build pattern at the installed version on 2026-10-21; platform builds not installed on a host are not checked there | MVP-1 (admin web UI, slice 10) |
| C-148 | `UPSTREAMS.md:239`; `UPSTREAMS.md:245`; `UPSTREAMS.md:255`; `UPSTREAMS.md:267` | pnpm audit reported no known high or critical vulnerabilities in the admin web UI packages | not verified | registry advisory data, 2026-12-22 (after parse5 8.1.1; 8.0.1 had one high advisory, tests only), 2026-12-17 (after vite 8.3.7; 8.3.3 had one critical advisory, development server only; two moderate semver advisories remain, lint tools only), 2026-12-07 (after eslint 10.15.0 and typescript-eslint 8.73.0; before them one critical and two high cross-spawn and two moderate minimatch advisories, lint tools only) and 2026-10-21 (after vite 8.3.3; 8.3.2 had one high and two moderate advisories, development server only); advisories change over time | MVP-1 (admin web UI, slice 10) |
| C-149 | `UPSTREAMS.md:227` | @playwright/test 1.63.0, playwright 1.63.0 and playwright-core 1.63.0 are licensed Apache-2.0 | not verified | package metadata only (secondary), read 2026-10-21; primary source not read | MVP-1 (admin web UI, slice 10b) |
| C-150 | `UPSTREAMS.md:277` | Playwright 1.63.0 installs Chrome for Testing 153.0.8010.12 (revision 1243) | verified | `browsers.json` in the installed `playwright-core` 1.63.0, read 2026-10-21; the local download created `chromium-1243` | MVP-1 (admin web UI, slice 10b) |
| C-151 | `UPSTREAMS.md:280`; `MVP1-EXIT.md:140` | Playwright checks the browser archive against a pinned hash | not verified | not read in Playwright's source (R-70: the lockfile cannot verify the download) | MVP-1 (admin web UI, slice 10b) |
| C-152 | `UPSTREAMS.md:284`; `MVP1-EXIT.md:140` | The licence of the Chromium build Playwright downloads | not verified | not read | MVP-1 (admin web UI, slice 10b) |
| C-153 | `UPSTREAMS.md:286` | The built React UI renders under the API's Content-Security-Policy in Chromium with no violation | verified | browser test `apps/admin-web/e2e/smoke.spec.ts`: local run 2026-10-21 (Windows 11, Chromium 153) and CI: pull request #42 run 39562347176 (#88, ubuntu-24.04) and `main` run 39562889995 (#89), job `e2e`, step "Browser tests" succeeded (job and step conclusions from the GitHub public API, 2026-10-21; the test log was not read); the violation watcher reported an injected inline script in a local scratch run only; Chromium only, not other browsers | MVP-1 (admin web UI, slice 10b) |
| C-154 | `UPSTREAMS.md:290`; `MVP1-EXIT.md:134` | The Vite development server's proxy passes the session cookie and the `X-QMS-CSRF` header to the API | not verified | not tested: the browser tests use the production build on one origin, not the development server (Admin decision, 2026-10-21) | development only (no stage needs it) |
| C-155 | `UPSTREAMS.md:296`; `MVP1-EXIT.md:136` | The Linux runner no longer installs the musl platform builds since the lockfile records `libc` | not verified | expected from pnpm's `libc` handling; shown by the `e2e` job's log, which needs a GitHub sign-in (not read) | MVP-1 (admin web UI, slice 10) |
| C-156 | `UPSTREAMS.md:291`; `DEMO.md:303` | Chromium keeps and sends the Secure session cookie set over plain http://127.0.0.1 | verified | browser test `apps/admin-web/e2e/signin.spec.ts`: local run 2026-10-21 (Windows 11, Chromium 153) and CI: pull request #42 run 39562347176 (#88, ubuntu-24.04) and `main` run 39562889995 (#89), job `e2e`, step "Browser tests" succeeded (job and step conclusions from the GitHub public API, 2026-10-21; the test log was not read); Chromium only, loopback only | MVP-1 (admin web UI, slice 10b) |
| C-157 | `UPSTREAMS.md:441`; `UPSTREAMS.md:445` | WeKnora's sandbox can be switched on in its settings screen; skill bundles can be fetched from GitHub | verified | compose defaults and comments at `3e8b0bfc`, read 2026-12-10 (WeKnora's code not read; C-100 stays open) | MVP-2 slice 8 |
| C-158 | `UPSTREAMS.md:451` | Docker publishes no ports from a container attached only to an internal network | not verified | not read in Docker's documentation and not tried on this host | MVP-2 slice 8 |
| C-159 | `UPSTREAMS.md:480`; `UPSTREAMS.md:482` | WeKnora `v0.9.3`'s default set still contains ParadeDB and EbookLib (both AGPL-3.0) | verified | compose file, lockfile, parser source and the components' licence files at their tags, read 2027-01-01 | MVP-4 slice 15 |
| C-160 | `UPSTREAMS.md:489`; `UPSTREAMS.md:490`; `UPSTREAMS.md:491` | WeKnora documents set-ups without ParadeDB and without EbookLib | verified | its documentation at `v0.9.3`, read 2027-01-01; documented only, none of them was run | MVP-4 slice 15 |
| C-161 | `UPSTREAMS.md:517`; `UPSTREAMS.md:520`; `UPSTREAMS.md:524` | Hindsight `v1.4.1`: default models, and a mode without a language model | verified | its documentation at the tag, read 2027-01-01; documented only, not run | MVP-4 slice 16 |
| C-162 | `UPSTREAMS.md:533` | Hindsight's Hermes page documents `bank_id_template`; an empty placeholder falls away | verified | `hindsight-docs/docs-integrations/hermes.md` at `v1.4.1`, read 2027-01-01; documented only, not run | MVP-4 slice 16 |
| C-163 | `UPSTREAMS.md:496`; `UPSTREAMS.md:538` | Other AGPL parts in WeKnora's app image or Lite program; Hindsight's full image without the internet | not verified | not stated in the files read; needs a run or a list of parts | MVP-4 slices 15 and 16 |

Counts: 77 verified, 76 not verified, 10 flagged (not verified, no stage needs them), kept as labelled
by the Admin on 2026-10-13; 163 in all.
