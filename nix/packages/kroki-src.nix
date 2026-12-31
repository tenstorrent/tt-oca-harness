# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
{
  fetchurl,
  version ? "0.39.0",
  fetchFromGitHub,
  ...
}: {
  inherit version;

  jar = fetchurl {
    url = "https://github.com/yuzutech/kroki/releases/download/v${version}/kroki-standalone-server-v${version}.jar";
    hash = "sha256-wXkQb9dUH4itsCNp0R9IOh3t6iw5B0U3fUPnCcgwFJM=";
  };

  src = fetchFromGitHub {
    owner = "yuzutech";
    repo = "kroki";
    rev = "v${version}";
    hash = "sha256-wVRmttZOVbFzkgT0znHuGpngke+iYXKHAuDd81B64Z8=";
  };
}
