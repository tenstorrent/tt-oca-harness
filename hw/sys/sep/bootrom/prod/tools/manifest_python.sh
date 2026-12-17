#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# Run Python from the manifest dependency group.
#
# Usage: manifest_python.sh <uv> <project dir> <wheel platform or empty> [python args...]
#
# With a wheel platform, a shared environment can hold a cryptography wheel
# built for a newer glibc than this host's. Such a wheel is replaced with one
# for the given platform before Python runs. The replacement runs only when the
# installed wheel fails to load, and under an exclusive lock, so parallel
# callers never import the package while another one is reinstalling it.
set -eu

uv=$1
project=$2
platform=$3
shift 3

if [ -z "$platform" ]; then
    exec "$uv" --project "$project" run --locked --group manifest python "$@"
fi

run() {
    "$uv" --project "$project" run --locked --group manifest --python-platform "$platform" "$@"
}

loads() {
    run python -c 'from cryptography.hazmat.bindings._rust import openssl' >/dev/null 2>&1
}

if ! loads; then
    venv=${UV_PROJECT_ENVIRONMENT:-$project/.venv}
    (
        flock 9
        loads || run --reinstall-package cryptography python -c 'import cryptography'
    ) 9>"$venv/.cryptography-reinstall.lock"
fi
exec "$uv" --project "$project" run --locked --group manifest --python-platform "$platform" python "$@"
