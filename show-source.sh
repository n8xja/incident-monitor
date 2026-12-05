#!/usr/bin/env bash
# Prints a source's settings, its last 10 runs and the newest original page kept, e.g.:  bash show-source.sh boone911
# Add --full to print the whole page. The page is as the source published it: don't paste it anywhere public.
source "$(dirname "$0")/scripts/common.sh"
need_env
if [ $# -lt 1 ]; then echo "Usage: bash show-source.sh SOURCE_ID [--full]   (ids are on Admin > Sources)"; exit 1; fi
cli source "$@"
# Original pages live in a folder only the collector container can see.
tty=(); [ -t 0 ] && [ -t 1 ] && tty=(-it)
compose run --rm --no-deps "${tty[@]}" collector python -m app.collector.rawstore "$@"
