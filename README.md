# Convert Flower

[![Tests](https://github.com/benwolf21/convert-flower/actions/workflows/tests.yml/badge.svg)](https://github.com/benwolf21/convert-flower/actions/workflows/tests.yml)

Convert Flower checks and converts files on your computer.

**[Try a customer import in your browser](https://benwolf21.github.io/imports/)** · [Essayer en français](https://benwolf21.github.io/imports/#fr)

Three customer requests go in. Three rows come out. Why would one customer still be waiting for help? In this practice exercise, two contacts share account `002`. Check the customer’s directory and change West to `003`. Each request should now reach exactly one contact.

[Check for missing orders with the command line](docs/reconcile.md#reproduce-the-mismatch)

<p align="center">
  <img src="docs/hero.png" alt="Convert Flower: the flower page showing the hidden GPS position, camera and date inside a photo" width="100%">
</p>

You drop a file in the heart of the flower and it reads the file's real contents first, whatever its name says. Then the petals that can work with that file open: Images, Video, Audio, Archives, Text & data, Documents and Privacy. The browser works on a temporary local copy. Download each result you want to keep. The command line saves new audio exports beside the original. Processing stays on your computer.

## The problem

Everyday files come in every format, and the usual answer is a different website for each job: one to turn a HEIC photo into a JPEG, another to cut a video, another to unzip a RAR, another to fix a spreadsheet. Each one means uploading your file to a stranger's server. Meanwhile the files themselves say more than you think: a phone photo carries the exact place it was taken, and a file's name can be wrong about what it is.

## What it does

- **What it really is.** Every file is identified by its bytes (with the system's `file` tool, and [Siegfried](https://github.com/richardlehane/siegfried) too when it is installed), and it says when the name and the contents disagree. A photo renamed `.pdf` is caught, saved under its real ending, and the right petals open.
- **Images.** Convert between JPEG, PNG, TIFF and HEIC, resize, add a text watermark, shrink a PNG without losing a pixel, and score how sharp a picture is.
- **Video.** Trim, compress, make a looping GIF, take the audio out, rotate, change the speed or remove the sound. Subtitles can be shifted or converted between SRT and VTT. Check cue timing and text before exporting. A negative shift clips cues that cross zero and reports any dropped cues. If all would disappear, no file is written. Conversion keeps plain cue text and timing, without VTT styles or placement.
- **Audio.** Convert to MP3, AAC, FLAC, WAV, AIFF, Ogg Vorbis or Opus. [Check encoder availability in English or French](docs/audio-encoders.md). These conversions publish the finished file using a hard link and pick a numbered name if another export gets there first. Use a destination volume that supports hard links. Checked WAV/AIFF export measures the new file and compares decoded samples for eligible integer PCM conversions. A matching report covers the decoded source supplied to the converter. [Troubleshoot an incomplete WAV in English or French](docs/incomplete-wav.md).
- **Archives.** Extract ZIP, 7Z, RAR, TAR and Zstandard archives safely, or make ZIP, 7Z and TAR.GZ. Paths that try to escape the folder and archives that would grow too large are refused. Files can also be preserved as checksum-validated BagIt packages.
- **Text & data.** Clean a CSV (empty rows, duplicate rows even when a phone number is written differently, shouting emails), inspect a table, and convert between CSV, JSON, YAML, TOML, XML and Excel. Large tables are streamed instead of loaded whole.
- **Documents.** Convert between Markdown, HTML, Word, OpenDocument, RTF, EPUB and plain text.
- **Privacy.** See the hidden data inside photos, audio and video (GPS position, camera, dates, software, tags) in plain words, then save a clean copy. JPEG, PNG and WebP are cleaned without re-compressing the picture; video and audio streams are checked packet by packet after cleaning.

## Check a customer import for missing records

Two rows for the same customer can have different phone numbers even when the last ten digits match. Earlier cleanup could drop the second row. It could also mistake `Hotel` for a telephone column because the name ends in `tel`.

Try **Clean CSV** with this synthetic file.

```csv
Account,Hotel,Phone
Demo,North,+1 (202) 555-0100
Demo,North,+1.202.555.0100
Demo,South,+1 (202) 555-0100
Demo,North,+44 202 555 0100
```

Expect **three rows kept and one duplicate removed**. The first two rows differ only in phone formatting. The other rows change the hotel or country prefix. Check the saved copy against the original before importing it.

If a pickup note spans several lines, Clean CSV keeps the line breaks and indentation. A two-line address stays separate from a one-line version even if the name and phone number match.

The report shows up to five duplicate matches without displaying customer details. “3 matches 1” means the third nonblank record repeats the first. Count each customer entry once, even when a note spans several lines. Skip the header.

Cleanup compares entire rows after whitespace and selected field cleanup. It keeps the first phone spelling, preserves a leading `+`, and compares extensions literally. Case differences in ticket IDs count. Recognized email fields still lowercase addresses. Run `python -m pytest -q tests/test_contact_cleanup.py` to reproduce these checks.

## Three orders went in and three came out. Why is one missing?

An inner join can drop an order and repeat another one. In this [customer import exercise](docs/reconcile.md), a duplicate contact hides a missing match. Run `convert-flower check-join orders.csv contacts.csv --key account` to locate missing or ambiguous matches before creating an export.

Even a perfect match count can send a ticket to the wrong person. [Try a three-ticket import](https://benwolf21.github.io/imports/) or [check the approved recipient for each record](docs/reconcile.md#catch-a-swap-that-passes-the-count-check) with the command line.

## Did an API response change after a release?

Save two JSON responses locally and run `convert-flower compare-json before.json after.json`. The command writes a new report beside the first file. Keep the report private if either input contains customer data. It includes changed values.

For example, if a reading changes from `1e-400` to `0.0`, the report now flags the change. Converting both numbers to ordinary floating point used to hide it. **Tidy JSON** also preserves the decimal value.

- Check `details.equal` in the command output. Exit code zero means the comparison completed, including when the responses differ.
- Check `details.truncated` before treating the report as complete. The report lists up to 10,000 changes.
- Object key order is ignored. A changed array appears as one replacement. Integers, decimals, strings and booleans stay distinct. Decimal spellings such as `1.00` and `1e0` compare equal.

[Run the regression cases](tests/test_json_review.py) with `python -m pytest -q tests/test_json_review.py`.

## Why did two different readings export as the same number?

An older JSON to CSV export rounded both `9007199254740992.0` and `9007199254740993.0` to the first value. The row count still matched. The converter now copies the original number text, including trailing zeros and exponent notation, into the CSV.

If two readings look identical, open the CSV in a text editor and compare the cells against the original JSON. If the file is accurate, import the column as **Text** in your spreadsheet. If the CSV already lost digits, export again from the original JSON. An existing rounded CSV cannot recover them.

[The download test](tests/test_web.py) uploads four synthetic readings through the local API and compares every downloaded field. Run it with `python -m pytest -q tests/test_web.py -k distinct_decimal`.

## Why did one order turn into two rows?

A pickup note copied from another system can contain a carriage return. Earlier exports left that character unquoted when it appeared by itself. A CSV reader could then treat the second half of the note as another record.

If an older export has extra rows, keep the original file and export again from that source. Reopen the new copy with **Inspect a table**. Compare the record count with the source and check that the whole note still belongs to the same order ID. A text editor can display several lines for a single valid record.

[Six regression cases](tests/test_record_boundaries.py) check JSON round trips, CSV and TSV cleanup, and a table join. Run them with `python -m pytest -q tests/test_record_boundaries.py`.

### What if the record count is right but the cell text changed?

A downloaded Excel workbook could keep the right number of rows while changing a carriage return inside a header or a note to a line feed. This matters when another system compares the text exactly.

The [download tests](tests/test_web.py) upload fictional CSV and TSV files, run the converter, download the workbook and read its worksheet XML. They compare every cell with the input, including leading zeros, accented characters, three kinds of line breaks and text that looks like a formula. Run `python -m pytest -q tests/test_web.py -k spreadsheet` to check the exported file without opening a spreadsheet app.

## Check a photo before sharing

Choose **Privacy → See hidden data**. The preview shows up to 30 fields. It puts possible location, camera and author details first, even when they occur late in the file. A highlight is a prompt to review a field. Some values are harmless, and a short preview cannot rule out sensitive content. Inspect the saved copy again before sharing it.

[Browser regression test](tests/browser-metadata.mjs) · With the local app running, Chrome and Playwright Core available, run `node tests/browser-metadata.mjs 8765`. It uses fictional metadata to check long lists, nested fields and ordinary conversion results on narrow and wide screens.

## Why did the training captions move over a button?

An earlier time shift dropped WebVTT positioning. To move a subtitle track one second earlier, use `convert-flower video subtitle_shift training.vtt shift=-1`. The new VTT copy keeps cue IDs, placement, styles, regions and translator notes. Review those notes before sharing the file. SRT conversion does not carry WebVTT layout.

Open the shifted copy alongside the video. Check the first caption, any text that appears word by word and the last caption. Words already revealed by time zero appear immediately. Captions that ended before playback began are counted as dropped. [Regression cases](tests/test_captions.py) cover positioning, French text and timing inside a cue.

## Keyboard controls

Tab through the flower or use the arrow keys to move between available tools. Home and End jump to the first and last available tools. Enter or Space opens the selected tool. Tab through the options and start the conversion. After it finishes, Tab reaches the download link. Clear selection returns focus to the file picker.

**En français** — Utilisez Tab ou les flèches pour parcourir les outils disponibles. Les touches Début et Fin permettent de passer au premier ou au dernier outil. Appuyez sur Entrée ou sur la barre d’espace pour ouvrir un outil. Après la conversion, appuyez sur Tab pour accéder au lien de téléchargement.

[Browser regression test](tests/browser-keyboard.mjs) · With the local app running, Chrome, Node.js, Playwright Core and an FFmpeg build with libopus available, run `node tests/browser-keyboard.mjs`. Pass a local port number if you changed the default. The test generates a short stereo clip, simulates a failed startup request and checks keyboard navigation and conversion at three viewport sizes.

## How it's built

- **Python 3.9 or newer**, one package (`convert_flower/`) with a module per petal and one list (`petals.py`) that says what each petal accepts and can do.
- **The flower page** is a single HTML file served by Python's built-in HTTP server on `127.0.0.1` only. Uploads go to a temporary folder under a random token; file names are sanitised and downloads cannot leave that folder.
- **The command line** runs every petal directly and prints JSON, so it can be scripted.
- **The heavy lifting** is done by well-known tools: [ffmpeg](https://ffmpeg.org) for audio and video, [Pillow](https://python-pillow.org) for images, [pandoc](https://pandoc.org) for documents, libarchive for archives, and the Library of Congress's [bagit-python](https://github.com/LibraryOfCongress/bagit-python) (public domain, vendored) for BagIt.
- **Tests:** The pytest checks make real photos, videos, sounds, archives and tables at test time, run every petal on them and check the results, including that a photo's GPS and camera tags are really gone and that a malicious archive cannot write outside its folder.

## Run it

```bash
pip install .
convert-flower serve          # opens the flower at http://127.0.0.1:8765
```

Or from the command line:

```bash
convert-flower identify photo.pdf
convert-flower privacy inspect holiday.jpg
convert-flower images convert_format holiday.heic to=jpeg
convert-flower video trim clip.mp4 start=00:00:05 end=00:00:12
convert-flower audio convert mix.wav to=opus
convert-flower audio checked_export mix.wav container=wav bits=24 rate=48000 dither=none
convert-flower data clean_csv customers.csv
convert-flower petals         # every petal and what it can do
```

Each option takes the form `key=value`. Quote the entire option if the value contains spaces, as in `"text=Mix = take 3"`. A malformed or repeated option returns a JSON problem with exit code 1 before conversion starts.

Video and audio need ffmpeg, and documents need pandoc (`brew install ffmpeg pandoc` on a Mac). Built and tested on macOS.

```bash
pip install ".[test,archives]"
pytest -q
```

## Screenshots

<p align="center">
  <img src="docs/1-what-it-really-is.png" alt="A photo renamed Invoice March.pdf is caught and the Images and Privacy petals open" width="100%">
  <img src="docs/2-privacy.png" alt="The Privacy petal listing the GPS position, iPhone model and date hidden inside a photo" width="100%">
  <img src="docs/3-text-and-data.png" alt="A messy customer CSV cleaned: empty row, duplicate and uppercase email fixed" width="100%">
  <img src="docs/4-one-command-line.png" alt="The same petals run from the terminal, and the test suite passing" width="100%">
</p>

## How I built it

I handle files of every kind every day: sound packs in archives, audio in every format, phone photos and videos, spreadsheets. Convert Flower started as one room of a larger personal app I use daily, and this is that room on its own. I built it with Claude Code, an AI coding agent. Most of the code was written by the agent under my direction. My part:

- **The idea and the shape.** One place for every file, where the file's real contents decide what you can do, shown as a flower whose petals open.
- **The rules.** Originals are never touched, nothing leaves the computer, and nothing is claimed that was not checked, which is why the tools report what they verified and what they did not.
- **Testing.** I ran it on my own files, reported what was wrong, and checked each fix. The automated tests keep those fixes from breaking again.

## Licence

MIT. See [LICENSE](LICENSE). The vendored bagit-python keeps its own notice in `convert_flower/bagit_vendor/`.
