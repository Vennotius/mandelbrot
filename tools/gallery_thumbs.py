"""Keeps the gallery thumbnails in step with favorites.js: renders a thumbnail for each new
favourite, deletes those of removed favourites and writes gallery/index.json, which maps each
favourite to its thumbnail. Commit the gallery folder together with favorites.js.

    python tools/gallery_thumbs.py [repo]

repo defaults to the repository this script is in. Needs the same as favourites_map.py: the
thumbnails are rendered by the app itself in headless Chrome, as 480px WebP files named by a hash
of the favourite. A thumbnail is only rendered when its file is missing, so after a change to the
renderer or a palette, delete the gallery folder to render them all again.
"""
import json
import os

from favourites_map import REPO, read_favorites, render_thumbnails, thumb_key

GALLERY = os.path.join(REPO, 'gallery')
SIZE = 480

if __name__ == '__main__':
    entries = read_favorites()
    files = {thumb_key(e) + '.webp': e for e in entries}
    render_thumbnails(files, GALLERY, SIZE, 'image/webp')
    removed = [f for f in os.listdir(GALLERY) if f.endswith('.webp') and f not in files]
    for f in removed:
        os.remove(os.path.join(GALLERY, f))
    with open(os.path.join(GALLERY, 'index.json'), 'w', encoding='utf8', newline='\n') as fh:
        json.dump({e: thumb_key(e) + '.webp' for e in entries}, fh, indent=0)
        fh.write('\n')
    print(f'{len(files)} thumbnails in {GALLERY}, {len(removed)} removed')
