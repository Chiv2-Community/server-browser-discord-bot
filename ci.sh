#!/bin/bash
set -eu

poetry install --no-root
poetry run mypy src
PYTHONPATH=src poetry run python -m unittest discover -s tests
