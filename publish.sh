#!/bin/bash

# Automated releases run in .github/workflows/release.yml on version tags.
docker login ghcr.io

VERSION=$(grep -m 1 version pyproject.toml | tr -s ' ' | tr -d '"' | tr -d "'" | cut -d' ' -f3)

/bin/bash ./ci.sh

docker buildx build --platform linux/amd64 . \
  -t "ghcr.io/chiv2-community/server-browser-discord-bot:$VERSION" \
  -t "ghcr.io/chiv2-community/server-browser-discord-bot:latest" \
  --push
