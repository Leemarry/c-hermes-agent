#!/usr/bin/env bash
set -euo pipefail

echo "Updating upstream NousResearch/hermes-agent submodule..."
git submodule update --init --remote --depth 1 vendor/hermes-agent
sha="$(git -C vendor/hermes-agent rev-parse --short HEAD)"
echo "Updated vendor/hermes-agent to ${sha}"
echo "Review changes and run: git add vendor/hermes-agent && git commit -m \"chore: bump hermes-agent to ${sha}\""
