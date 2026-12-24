#!/bin/bash
# Deploy the worker and hand it its secrets straight from the sealed vault. Nothing secret is printed.
# A git push does NOT update the worker; run this after changing worker/.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd worker && npx --yes wrangler@4.156.0 deploy)
if .venv/bin/python -m tools.worker_secrets --have-key; then
  .venv/bin/python -m tools.worker_secrets --push
  .venv/bin/python -m tools.worker_secrets --connect
else
  echo "The worker's code is deployed. Its secrets were left as they are: this Mac no longer holds the key."
fi
