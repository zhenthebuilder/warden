#!/usr/bin/env sh
# Warden one-line installer.
#   curl -fsSL https://raw.githubusercontent.com/zhenthebuilder/warden/main/install.sh | sh
# Installs the `warden` CLI using uv (preferred), pipx, or pip --user.
set -eu

REPO="${WARDEN_REPO:-git+https://github.com/zhenthebuilder/warden}"

echo "Installing Warden from ${REPO} ..."

if command -v uv >/dev/null 2>&1; then
  echo "-> using: uv tool install"
  uv tool install "${REPO}"
elif command -v pipx >/dev/null 2>&1; then
  echo "-> using: pipx install"
  pipx install "${REPO}"
elif command -v pip3 >/dev/null 2>&1; then
  echo "-> using: pip3 install --user"
  pip3 install --user "${REPO}"
elif command -v pip >/dev/null 2>&1; then
  echo "-> using: pip install --user"
  pip install --user "${REPO}"
else
  echo "error: need one of uv, pipx, or pip on PATH." >&2
  echo "Install uv first: https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

echo ""
echo "Done. Try:"
echo "  warden --version"
echo "  warden init && warden verify -c contract.yaml"
