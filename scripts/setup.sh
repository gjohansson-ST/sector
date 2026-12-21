#!/bin/sh

set -e

cd "$(dirname "$0")/.."
python3 -m pip install \
      homeassistant \
      "pytest-homeassistant[bluetooth]" \
      debugpy