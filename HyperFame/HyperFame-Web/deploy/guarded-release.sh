#!/usr/bin/env bash
# Root-owned, HyperFame-only deploy helper installed at /usr/local/sbin/hyperfame-web-deploy.
# Manual terminal only: never modifies Scene, Nginx, Drive Bridge, Salad or VPS1 units.
set -Eeuo pipefail
umask 077
MODE="${1:-}"
SHA="${2:-}"
PACKAGE="${3:-}"
ARCHIVE_DIGEST="${4:-}"
fail() { echo "HyperFame release gate: $*" >&2; exit 1; }

[[ "$EUID" -eq 0 ]] || fail "restricted sudo is required"
[[ "$MODE" == "preflight" || "$MODE" == "deploy" ]] || fail "invalid operation"
[[ "$SHA" =~ ^[a-f0-9]{40}$ ]] || fail "invalid release SHA"
[[ "$(readlink -f -- "$0")" == "/usr/local/sbin/hyperfame-web-deploy" ]] ||
  fail "host-installed helper required"
[[ ! -L /usr/local/sbin/hyperfame-web-deploy ]] ||
  fail "host helper must not be symlinked"
[[ "$(stat -c %U /usr/local/sbin/hyperfame-web-deploy)" == root ]] ||
  fail "host helper is not root-owned"
[[ -z "$(find /usr/local/sbin/hyperfame-web-deploy -maxdepth 0 -perm /022 -print -quit)" ]] ||
  fail "host helper writable by non-root"
exec 9>/run/lock/hyperfame-web-deploy.lock
flock -n 9 || fail "another HyperFame release is in progress"

# No remote SSH command may write to VPS1/Scene locations.
id hyperfameweb >/dev/null || fail "dedicated hyperfameweb user missing"
id vps1deploy >/dev/null || fail "existing VPS1 deploy identity missing"
[[ -d /var/lib/hyperfame-web ]] || fail "HyperFame owner storage missing"
runuser -u hyperfameweb -- test -w /var/lib/hyperfame-web ||
  fail "HyperFame cannot write its own persistent state"
# The parent may be writable while a previously root-provisioned uploader
# directory is not. This produces a live /concat-uploader/* 503 even when
# /healthz and the installation package are healthy.
UPLOADER_ROOT='/var/lib/hyperfame-web/uploader'
[[ -d "$UPLOADER_ROOT" && ! -L "$UPLOADER_ROOT" ]] ||
  fail "Dedicated HyperFame Uploader state missing or unsafe"
for path in "$UPLOADER_ROOT" "$UPLOADER_ROOT/core" "$UPLOADER_ROOT/secure" "$UPLOADER_ROOT/staging"; do
  [[ ! -L "$path" ]] || fail "HyperFame Uploader runtime symlink blocked"
  if [[ -e "$path" ]]; then
    [[ -d "$path" ]] || fail "HyperFame Uploader runtime path must be a directory"
    runuser -u hyperfameweb -- test -r "$path" &&
      runuser -u hyperfameweb -- test -w "$path" &&
      runuser -u hyperfameweb -- test -x "$path" ||
      fail "HyperFame Uploader storage permissions invalid for hyperfameweb"
  fi
done
[[ -d /srv/hyperfame-web/releases ]] || fail "HyperFame releases path missing"
[[ "$(stat -c %U /srv/hyperfame-web/releases)" == root ]] ||
  fail "releases directory not root-owned"
[[ -f /etc/hyperfame-web/hyperfame-web.env && ! -L /etc/hyperfame-web/hyperfame-web.env ]] ||
  fail "private HyperFame environment missing"
[[ "$(stat -c %U /etc/hyperfame-web/hyperfame-web.env)" == root ]] ||
  fail "private environment not root-owned"
[[ "$(stat -c %a /etc/hyperfame-web/hyperfame-web.env)" == "600" ]] ||
  fail "private environment must be mode 600"
systemctl cat hyperfame-web.service >/dev/null 2>&1 ||
  fail "independent HyperFame unit missing"
systemctl cat hyperfame-web.service |
  grep -Fq '/srv/hyperfame-web/current/.venv/bin/python run.py' ||
  fail "unexpected HyperFame service executable"
[[ "$(systemctl show -P User hyperfame-web.service)" == hyperfameweb ]] ||
  fail "HyperFame service user mismatch"
nginx -t >/dev/null 2>&1 || fail "existing nginx config invalid"

# Only the HyperFame local administrator is an identity source. Never read
# the live Scene database or trust old SSO tickets/headers.
python3 - <<'PY'
from pathlib import Path
import os
import re
import stat
import sys
from urllib.parse import urlsplit

env = Path('/etc/hyperfame-web/hyperfame-web.env')
values = {}
for line in env.read_text().splitlines():
    if not line.strip() or line.lstrip().startswith('#'):
        continue
    if '=' not in line:
        sys.exit('Invalid local HyperFame environment line')
    key, value = line.split('=', 1)
    key = key.strip()
    if key in values:
        sys.exit('Duplicate local HyperFame environment setting')
    values[key] = value.strip().strip('"').strip("'")

required = (
    'HYPERFAME_AUTH_MODE', 'HYPERFAME_ADMIN_USERNAME',
    'HYPERFAME_ADMIN_PASSWORD_HASH', 'HYPERFAME_ADMIN_SESSION_SECRET',
    'HYPERFAME_WEB_SECURITY_DB', 'HYPERFAME_WEB_DATA_ROOT',
    'HYPERFAME_WEB_PUBLIC_ORIGIN', 'HYPERFAME_PUBLIC_ORIGIN',
    'HYPERFAME_UPLOADER_ENABLED', 'LUM_SESSION_SECRET',
    'LUM_DATA_DIR', 'HYPERFAME_CLOUD_RENDER_ROOT',
    'HYPERFAME_WEB_HOST', 'HYPERFAME_WEB_PORT',
)
if any(not values.get(k) for k in required):
    sys.exit('Missing private local admin/uploader configuration')
exact = {
    'HYPERFAME_AUTH_MODE': 'local-admin',
    'HYPERFAME_WEB_HOST': '127.0.0.1',
    'HYPERFAME_WEB_PORT': '18878',
    'HYPERFAME_WEB_DATA_ROOT': '/var/lib/hyperfame-web',
    'HYPERFAME_WEB_SECURITY_DB': '/var/lib/hyperfame-web/security.sqlite3',
    'HYPERFAME_UPLOADER_ENABLED': '1',
    'LUM_DATA_DIR': '/var/lib/hyperfame-web/uploader',
    'HYPERFAME_CLOUD_RENDER_ROOT': '/var/lib/hyperfame-web',
}
if any(values.get(k) != v for k, v in exact.items()):
    sys.exit('Unexpected HyperFame isolation or HTTPS setting')
for origin_key in ('HYPERFAME_WEB_PUBLIC_ORIGIN', 'HYPERFAME_PUBLIC_ORIGIN'):
    parsed = urlsplit(values[origin_key])
    if (parsed.scheme != 'https' or not parsed.netloc or parsed.path or parsed.query or
            parsed.fragment or parsed.username or parsed.password):
        sys.exit('HyperFame public origin must be an HTTPS origin')
if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', values['HYPERFAME_ADMIN_USERNAME']):
    sys.exit('Unsafe local admin username')
if values['HYPERFAME_ADMIN_USERNAME'] == '__default__':
    sys.exit('Legacy owner forbidden')
if len(values['HYPERFAME_ADMIN_SESSION_SECRET'].encode()) < 32 or len(values['LUM_SESSION_SECRET'].encode()) < 32:
    sys.exit('Private session secret too short')
if values['HYPERFAME_ADMIN_SESSION_SECRET'] == values['LUM_SESSION_SECRET']:
    sys.exit('Admin and uploader signing secrets must be distinct')
try:
    scheme, n, r, p, salt, digest = values['HYPERFAME_ADMIN_PASSWORD_HASH'].split('$')
    valid_hash = (scheme == 'scrypt' and (int(n), int(r), int(p)) == (16384,8,1)
                  and len(bytes.fromhex(salt)) == 16
                  and len(bytes.fromhex(digest)) == 32)
except (ValueError, TypeError):
    valid_hash = False
if not valid_hash:
    sys.exit('Unsupported or malformed local password hash')
for path_str in ('/var/lib/hyperfame-web','/var/lib/hyperfame-web/uploader'):
    folder = Path(path_str)
    if not folder.is_dir() or folder.is_symlink() or stat.S_IMODE(folder.stat().st_mode) != 0o700:
        sys.exit('Private HyperFame data directory invalid')
db = Path('/var/lib/hyperfame-web/security.sqlite3')
if db.exists():
    info = db.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        sys.exit('Local HyperFame auth DB is not private')
print('HyperFame private local-admin and uploader readiness: PASS')
PY
if [[ "$MODE" == preflight ]]; then
  echo "PASS: isolated HyperFame service and private local-admin configuration; NO deployment"
  exit 0
fi

[[ "$PACKAGE" == "/tmp/hyperfame-web-$SHA.tgz" ]] ||
  fail "unexpected uploaded archive path"
[[ "$ARCHIVE_DIGEST" =~ ^[a-f0-9]{64}$ ]] || fail "missing archive SHA-256"
[[ -f "$PACKAGE" && ! -L "$PACKAGE" ]] || fail "missing regular archive"
[[ "$(stat -c %U "$PACKAGE")" == vps1deploy ]] || fail "unexpected archive owner"
[[ "$(stat -c %h "$PACKAGE")" == 1 ]] || fail "linked archive rejected"
[[ ! -e "/srv/hyperfame-web/releases/$SHA" ]] || fail "immutable release SHA already staged"

ROOT="/srv/hyperfame-web"
RELEASE="$ROOT/releases/$SHA"
PREVIOUS=""
if [[ -L "$ROOT/current" ]]; then
  PREVIOUS="$(readlink -f "$ROOT/current")"
  [[ "$PREVIOUS" == "$ROOT/releases/"* ]] || fail "unexpected previous release"
elif [[ -e "$ROOT/current" ]]; then
  fail "current release must be a symlink"
fi

# Copy untrusted SSH upload into root-owned private staging before validating.
STAGE="$(mktemp -d "$ROOT/releases/.staging.XXXXXXXX")"
SWITCHED=0
cleanup_and_rollback() {
  result=$?
  trap - EXIT
  if (( result != 0 && SWITCHED == 1 )); then
    echo "HyperFame release failed: restoring only previous HyperFame service" >&2
    if [[ -n "$PREVIOUS" ]]; then
      ln -s "$PREVIOUS" "$ROOT/.rollback-$SHA"
      mv -Tf "$ROOT/.rollback-$SHA" "$ROOT/current"
      systemctl restart hyperfame-web.service || true
    else
      systemctl stop hyperfame-web.service || true
      rm -f "$ROOT/current"
    fi
  fi
  if [[ -n "${STAGE:-}" && -d "$STAGE" ]]; then rm -rf -- "$STAGE"; fi
  exit "$result"
}
trap cleanup_and_rollback EXIT
cp -- "$PACKAGE" "$STAGE/release.tgz"
chmod 0600 "$STAGE/release.tgz"
echo "$ARCHIVE_DIGEST  $STAGE/release.tgz" | sha256sum -c - >/dev/null ||
  fail "uploaded source archive checksum mismatch"

# Reject links, devices, traversal, duplicate paths and unexpectedly huge files.
python3 - "$STAGE/release.tgz" <<'PY'
import sys, tarfile
from pathlib import PurePosixPath
seen, size = set(), 0
with tarfile.open(sys.argv[1], mode='r:gz') as archive:
    for entry in archive:
        path = PurePosixPath(entry.name)
        if (path.is_absolute() or '..' in path.parts or not path.parts or
            entry.name.startswith('./') or not (entry.isfile() or entry.isdir()) or
            entry.name in seen or entry.size > 1073741824):
            sys.exit('Unsafe release archive entry')
        seen.add(entry.name)
        size += entry.size
        if size > 2147483648:
            sys.exit('Release archive exceeds size limit')
    if not {'run.py', 'pyproject.toml'}.issubset(seen):
        sys.exit('Missing application entrypoint')
PY
mkdir -m 0755 "$RELEASE"
tar --no-same-owner --no-same-permissions -xzf "$STAGE/release.tgz" -C "$RELEASE"
[[ -f "$RELEASE/run.py" && -d "$RELEASE/app" && -d "$RELEASE/reused" ]] ||
  fail "missing required HyperFame source"

# Cache dependencies independently of releases; install only this release's application.
RUNTIMES="$ROOT/runtimes"
if [[ ! -e "$RUNTIMES" && ! -L "$RUNTIMES" ]]; then
  install -d -o root -g root -m 0755 "$RUNTIMES"
fi
[[ -d "$RUNTIMES" && ! -L "$RUNTIMES" && "$(stat -c '%U:%a' "$RUNTIMES")" == root:755 ]] || fail 'Unsafe dependency runtime directory'
# Resolve only declared runtime and build dependencies, never install the app in the shared runtime.
python3 - "$RELEASE/pyproject.toml" > "$STAGE/runtime-requirements.txt" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    data = tomllib.load(f)
if data["build-system"]["build-backend"] != "setuptools.build_meta":
    raise SystemExit("Review unsupported package build backend")
for item in sorted(set(data["project"]["dependencies"] + data["build-system"]["requires"])):
    if not isinstance(item, str) or not item.strip() or item.startswith("-") or "\n" in item or "\r" in item:
        raise SystemExit("Unsafe dependency requirement")
    print(item)
PY
RUNTIME_KEY="$(
  {
    sha256sum "$STAGE/runtime-requirements.txt" | awk '{print $1}'
    python3 -VV
    sha256sum "$(readlink -f "$(command -v python3)")" | awk '{print $1}'
    uname -m
    cat /etc/os-release
  } | sha256sum | awk '{print $1}'
)"
RUNTIME="$RUNTIMES/$RUNTIME_KEY"
if [[ -e "$RUNTIME" || -L "$RUNTIME" ]]; then
  [[ -d "$RUNTIME" && ! -L "$RUNTIME" && "$(stat -c '%U:%a' "$RUNTIME")" == root:755 ]] || fail 'Unsafe cached runtime'
  if [[ -f "$RUNTIME/.verified" && ! -L "$RUNTIME/.verified" && "$(stat -c '%U:%a' "$RUNTIME/.verified")" == root:644 && "$(cat "$RUNTIME/.verified")" == "$RUNTIME_KEY" ]]; then
    [[ -z "$(find "$RUNTIME" -xdev \\( -type l -o ! -user root -o -perm /022 \\) -print -quit)" ]] || fail 'Cached runtime writable or untrusted'
    [[ -r "$RUNTIME/bin/python" && -x "$RUNTIME/bin/python" ]] || fail 'Cached runtime interpreter unreadable'
    echo 'DEPENDENCIES=REUSED'
  else
    # Recover only this exact root-owned, unverified cache left by an interrupted first install.
    [[ ! -e "$RUNTIME/.verified" && ! -L "$RUNTIME/.verified" ]] || fail 'Invalid cached runtime marker'
    [[ -z "$(find "$RUNTIME" -xdev \\( -type l -o ! -user root \\) -print -quit)" ]] || fail 'Unverified runtime contains untrusted files'
    rm -rf -- "$RUNTIME"
    echo 'DEPENDENCIES=INCOMPLETE_CACHE_REMOVED'
  fi
fi
if [[ ! -e "$RUNTIME" ]]; then
  install -d -o hyperfameweb -g hyperfameweb -m 0755 "$RUNTIME"
  # Keep the environment isolated; pip receives a normal readable-file umask.
  install -o root -g root -m 0644 "$STAGE/runtime-requirements.txt" "$RUNTIME/requirements.txt"
  runuser -u hyperfameweb -- env -i PATH=/usr/bin:/bin HOME=/var/lib/hyperfame-web bash -c 'umask 022; exec python3 -m venv "$1"' _ "$RUNTIME"
  runuser -u hyperfameweb -- env -i PATH=/usr/bin:/bin HOME=/var/lib/hyperfame-web bash -c 'umask 022; exec "$1" -m pip install --no-input --disable-pip-version-check -r "$2"' _ "$RUNTIME/bin/python" "$RUNTIME/requirements.txt"
  chown -hR root:root "$RUNTIME"
  chmod -R a+rX "$RUNTIME"
  chmod -R go-w "$RUNTIME"
  runuser -u hyperfameweb -- "$RUNTIME/bin/python" -m pip check
  printf '%s\\n' "$RUNTIME_KEY" > "$RUNTIME/.verified"
  chmod 0644 "$RUNTIME/.verified"
  echo 'DEPENDENCIES=INSTALLED'
fi
# Per-release venv and installed application are isolated from shared dependencies.
chown -R hyperfameweb:hyperfameweb "$RELEASE"
runuser -u hyperfameweb -- python3 -m venv --without-pip "$RELEASE/.venv"
BASE_SITE="$(runuser -u hyperfameweb -- "$RUNTIME/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
RELEASE_SITE="$(runuser -u hyperfameweb -- "$RELEASE/.venv/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
[[ "$BASE_SITE" == "$RUNTIME/"* && "$RELEASE_SITE" == "$RELEASE/.venv/"* && -d "$BASE_SITE" && -d "$RELEASE_SITE" ]] || fail 'Unexpected runtime site-packages'
printf '%s\n' "$BASE_SITE" > "$RELEASE_SITE/shared-dependencies.pth"
chmod 0644 "$RELEASE_SITE/shared-dependencies.pth"
runuser -u hyperfameweb -- env -i PATH=/usr/bin:/bin HOME=/var/lib/hyperfame-web "$RELEASE/.venv/bin/python" -m pip install --no-input --disable-pip-version-check --no-deps --no-build-isolation "$RELEASE"
chown -hR root:root "$RELEASE"
chmod -R a+rX "$RELEASE"
chmod -R go-w "$RELEASE"
runuser -u hyperfameweb -- env -i PATH=/usr/bin:/bin HOME=/var/lib/hyperfame-web "$RELEASE/.venv/bin/python" -m pip check
runuser -u hyperfameweb -- env -i PATH=/usr/bin:/bin HOME=/var/lib/hyperfame-web PYTHONDONTWRITEBYTECODE=1 "$RELEASE/.venv/bin/python" -I -c 'import fastapi, uvicorn, httpx, PIL, googleapiclient, app, reused'
echo 'VPS_RUNTIME_SMOKE=PASS'
ln -s "$RELEASE" "$ROOT/.candidate-$SHA"
mv -Tf "$ROOT/.candidate-$SHA" "$ROOT/current"
SWITCHED=1
systemctl restart hyperfame-web.service

HEALTHY=0
for i in {1..12}; do
  if curl --fail --silent --show-error --max-time 3 http://127.0.0.1:18878/healthz |
       grep -Fq '"service":"hyperfame-web"'; then
    HEALTHY=1
    break
  fi
  sleep 2
done
[[ "$HEALTHY" == 1 ]] || fail "HyperFame-only loopback health failed"
for path in /api/v1/session /dashboard; do
  status="$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 6 "http://127.0.0.1:18878$path" || true)"
  [[ "$status" == 401 ]] || fail "anonymous private endpoint was not denied: $path"
done
rm -f -- "$PACKAGE"
echo "PASS: HyperFame SHA $SHA staged privately; public Nginx and VPS1 services unchanged"
