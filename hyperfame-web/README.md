# HyperFame Web

Independent FastAPI website migrated from the complete Scene Builder Web source tree. This migration preserves the existing application modules, APIs, authentication, admin dashboard, Studio workflows, GPU/cloud-render integration, media management, uploader, Google Sheets synchronization, channel management, queue, tests and deployment assets.

## Requirements

- Python 3.11 or newer.
- Dependencies pinned in `pyproject.toml` and `reused/uploader/part01/requirements.txt`.
- Optional external services: GPU worker/cloud rendering, Google OAuth/Sheets/Drive, YouTube uploader and the Drive bridge socket.

## Local installation

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[test]'
cp .env.example .env
```

On Windows, activate with `.venv\Scripts\Activate.ps1` and copy the sample with `Copy-Item .env.example .env`.

Set required `HYPERFAME_*` values in a private environment. Create administrator credentials and session secrets privately; never commit them. The bootstrap helper is `deploy/init-local-admin.py`.

Run locally with `python run.py`. The default listener is loopback at `127.0.0.1:18873`; the app intentionally refuses non-loopback binds.

## Configuration and secrets

- `HYPERFAME_WEB_PUBLIC_ORIGIN` must be an HTTPS origin without a path, query or fragment. The local default is `https://localhost`; production must use the actual HTTPS origin.
- Use a unique HyperFame data root and security database. Do not reuse Scene Builder production databases, credentials, OAuth tokens or secret stores.
- Keep administrator credentials, password hashes, session secrets, OAuth credentials, API keys and private keys out of source control.
- New `HYPERFAME_*` deployment variables are bridged to unchanged legacy internal settings where required. Uploader gateway values such as `LUM_ENGINE_INSTANCE=concat`, `/concat-uploader`, and `CONCAT_WEB_IN_PROCESS` remain unchanged for compatibility.

## Deployment

The included manual release helper expects the repository-level CI workflows `hyperfame-web-foundation-ci.yml` and `hyperfame-web-admin-security-ci.yml`. The destination repository currently has no workflows configured, so that guarded release path will remain blocked until those checks are added and verified. This migration deliberately does not create or modify files outside `hyperfame-web/`.

`deploy/hyperfame-web.service.example` is an inert systemd template. Review its service account, working directory, private environment file, writable data paths and port before installation.

`deploy/nginx-site.example.conf` is a template only. Replace the example hostname and TLS certificate placeholders with authorized deployment values, then validate Nginx before enabling it. Keep FastAPI on loopback behind HTTPS termination.

Use scripts in `deploy/` only after reviewing their target paths and host assumptions. This migration does not provision a production host, DNS name, credentials, database or external-service account.

## External integrations

Configure GPU worker connectivity, cloud-render credentials, Google OAuth/Sheets/Drive access, the authorized Drive bridge socket, YouTube/channel OAuth, reverse proxy, TLS, service account and persistent storage separately in the target environment. Missing credentials must be configured before using the corresponding workflow; no mock implementations replace them.

## Verification

```bash
python -m compileall -q app reused run.py
python -m unittest discover -s tests -p 'test_foundation.py' -v
python -m unittest discover -s tests -p 'test_admin_security.py' -v
python -m unittest discover -s tests -p 'test_reused_*.py' -v
python -m unittest app.modules.concat.test_routes -v
python -m unittest discover -s app/modules/uploader/tests -p 'test_*.py' -v
python -m unittest discover -s tests -p 'test_release_security_contract.py' -v
bash -n deploy/guarded-release.sh
```

Run external GPU, Google OAuth/Drive, Sheets and YouTube acceptance checks only in authorized staging with separately provisioned credentials.

## Compatibility

- Existing API routes and response contracts are retained.
- Internal `app.modules.concat` and `reused` package names remain unchanged where they are implementation or protocol identifiers.
- GPU worker protocols are not modified by this website migration.
- The original Scene Builder repository is not changed.
