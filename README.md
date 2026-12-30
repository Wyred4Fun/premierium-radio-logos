# Premierium radio logos

The US radio station logos the Premierium Android TV app shows, built and cleaned here every day by
`.github/workflows/radio-logos.yml`. The app reads everything with no key.

- **Release `radio-logos`**: `radio_logos.tsv.gz` (call sign | band | frequency | logo address, plus a line `=<name>` for each clean copy),
  and the job's caches (`radio_logos_cache.json.gz`, `radio_logos_clean.json.gz`).
- **`logos/`**: a copy of every logo, `logos/<first 2>/<name>.png`, where `<name>` is the first 16 letters of the SHA-1 of the
  logo's address: cleaned (a plain white ground taken off) where it had one, as it is otherwise. The app loads every logo from here.
- `build_radio_logos.py` builds the table (Wikipedia first, TuneIn second); `clean_logos.py` takes a plain white ground off a picture;
  `clean_job.py` runs it over every logo and keeps the copies; `fcc_calls.tsv.gz` is a copy of the app's FCC station list.
- `seed/` holds the last table and cache of the old job (on the app's private repo), used once by the first run.

- **Nothing is removed from `logos/`.** `remembered_logos.tsv` notes each station's last good logo; when Radio Browser drops it, the job adds a row to
  `web_logos.tsv` so the app still finds the copy.

Tests: `python -m unittest test_build_radio_logos test_clean_logos` (needs numpy, pillow and scipy; `test_logos/` holds seven real logos).

The logos belong to their stations; they are copied here only so the app can show them without a white box.
