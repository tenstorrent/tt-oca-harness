# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU boot scenarios: opt-in, so vp-test (sep-vp only) never runs them."""

import os

import pytest


def pytest_collection_modifyitems(config, items):
    run = os.environ.get("SEPVP_SMU_BOOT") == "1"
    skip = pytest.mark.skip(reason="SMU boot scenarios run under `make smu-test-boot`")
    for item in items:
        if "smu_boot" in str(item.fspath):
            item.add_marker(pytest.mark.smu_boot)
            if not run:
                item.add_marker(skip)
