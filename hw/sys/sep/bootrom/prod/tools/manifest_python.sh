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
# installed wheel fails to load, and under an exclusive lock, so callers that pass
# a platform never import the package while another one is reinstalling it.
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

probe='from cryptography.hazmat.bindings._rust import openssl'

loads() {
    run python -c "$probe" >/dev/null 2>&1
}

if ! loads; then
    venv=${UV_PROJECT_ENVIRONMENT:-$project/.venv}
    mkdir -p "$venv"
    (
        flock 9
        loads || run --reinstall-package cryptography python -c 'import cryptography'
    ) 9>"$venv/.cryptography-reinstall.lock"
    if ! loads; then
        echo "manifest_python: cryptography still fails to load for $platform after reinstalling it:" >&2
        run python -c "$probe" || true
        exit 1
    fi
fi
exec "$uv" --project "$project" run --locked --group manifest --python-platform "$platform" python "$@"
