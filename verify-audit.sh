#!/usr/bin/env bash
# Checks the audit log's hash chain. Note the "Latest hash" it prints somewhere safe now and then.
source "$(dirname "$0")/scripts/common.sh"
need_env
cli audit verify
