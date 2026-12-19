#!/usr/bin/env bash
# Puts the MCP registry's publishing tool in the current folder. Used by release.yml, on Linux.
# To upgrade, change both lines; the checksum is listed with the release on GitHub.
set -euo pipefail
version="v1.8.41"
sha256="19c312e8ca959461cdcd66dd64439a0cbfba0ba0ad546faf9ab2b69d66955821"

archive="$(mktemp)"
curl --fail --location --silent --show-error --retry 3 --output "$archive" \
  "https://github.com/modelcontextprotocol/registry/releases/download/${version}/mcp-publisher_linux_amd64.tar.gz"
echo "${sha256}  ${archive}" | sha256sum --check --quiet
tar xzf "$archive" mcp-publisher
