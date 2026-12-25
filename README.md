# Herb Adis

Two static pages, no build step. Preview from the repo root with
`python3 -m http.server 8000 --bind 127.0.0.1`, then visit
[localhost](http://127.0.0.1:8000/).

## Background video

The homepage selects `assets/videos/mobile.mp4` at widths up to 768px
and `assets/videos/real.mp4` on wider screens. Both loop silently.
With reduced motion or blocked autoplay, the poster stays visible and
visitors can start the video manually. The record page uses no JavaScript.

## Refresh the record list

Run from the repo root and enter the Discogs token at the hidden prompt.

```sh
python3 scripts/sync_discogs_collection.py --username oldgodnewgod --token
```

The script defaults to folder 0 (all records). It regenerates `recordList.html`
with the local sync date. Edit the generator for markup changes and
`css/records.css` for styling. For offline use, pass `--input-json FILE`
instead of `--token` and use `--output preview.html` to keep the current export.

## Publish manually to S3

Upload the contents of `assets/` and `css/` under the same paths in
`www.herbadis.com`, then upload `index.html` and `recordList.html` at the root.
Skip hidden files, scripts, credentials, and the Git directory.
Verify the homepage and record links before removing obsolete objects.

For later collection updates alone, upload just the regenerated
`recordList.html`. The site never runs Python or contacts the Discogs API.
