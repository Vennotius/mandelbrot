#!/usr/bin/env bash
# Render thumbnails for new favourites and remove those of deleted ones.
# Afterwards, commit the gallery folder together with favorites.js.
set -e
cd "$(dirname "$0")"
py tools/gallery_thumbs.py
