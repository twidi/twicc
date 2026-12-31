#!/bin/sh
set -eu

binary=${TWICC_AGENT_REAL_BINARY:?Missing agent executable}
unset TWICC_AGENT_REAL_BINARY

# Set the memory and swap budget for one agent and its child processes.
exec systemd-run --user --scope --quiet --expand-environment=no \
    -p MemoryMax=4G \
    -p MemorySwapMax=1G \
    -p OOMPolicy=continue \
    -- "$binary" "$@"
