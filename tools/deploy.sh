#!/bin/bash
# Deploy the worker and hand it its secrets straight from the sealed vault. Nothing secret is printed.
# A git push does NOT update the worker; run this after changing worker/.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd worker && npx --yes wrangler@4.156.0 deploy)
.venv/bin/python -m tools.worker_secrets | (cd worker && npx --yes wrangler@4.156.0 secret bulk)
if [ -f .vault.enc ]; then .venv/bin/python -m tools.worker_secrets --connect; fi
