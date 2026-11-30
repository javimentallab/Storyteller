# The `.storyteller` package (format 1)

A book in one file, to send by WhatsApp, Telegram, email or anything else that carries a file, and open in
Storyteller on a computer or in Storyteller Mobile. Nothing goes through a server: the file is the whole book.

Both apps write and read it: the desktop app in `st_share.py`, the Android app in `data/Package.kt`. Each one's
tests open a sample written by the other (`tests/data/movil.storyteller` here, `escritorio.storyteller` in the
Android repo), so a change on one side that the other can't read shows up as a failed test.

## What is shared

| The book has | What «Export to share» / «Share» offers |
|---|---|
| Only the EPUB (nothing narrated yet) | the EPUB, as it is |
| Narrated chapters (all or some) and the EPUB | to choose: the EPUB or the `.storyteller` package |
| A transcribed audiobook (no EPUB) | the `.storyteller` package |

Before writing it, both apps say how big it will be. Over 2 GB they warn that WhatsApp and Telegram won't take it;
over 25 MB, that email usually won't.

## The file

A ZIP with no folders. Audio and EPUB are stored as they are (they are compressed already); JSON is deflated.

| Name | What |
|---|---|
| `manifest.json` | what the book is (below) |
| `source.epub` | the EPUB, if the book has one |
| `capNN.<audio>` | each chapter's audio: `mp3` (desktop), `m4a` (AAC, phone), `wav` (a chapter half narrated), or the audio of a transcribed audiobook (`mp3`, `m4a`, `mp4`, `aac`, `ogg`, `oga`, `opus`, `flac`, `wav`, `wma`, `webm`) |
| `capNN.json` | its subtitles, the same file both apps keep in a book's folder: `{"title", "duration", "cues": [{"i", "start", "end", "text"}]}`, times in seconds |

`NN` is 2 to 4 digits.

### `manifest.json`

```json
{
  "format": "storyteller",
  "version": 1,
  "app": "Storyteller Mobile 1.1.4",
  "created": "2026-11-30T10:00:00Z",
  "title": "Leyendas",
  "kind": "narrate",
  "language": "es",
  "complete": false,
  "total": 12,
  "sentences": 3410,
  "epub": "source.epub",
  "chapters": [
    {"id": 1, "base": "cap01", "title": "Uno", "n": 42, "duration": 301.5, "done": true,
     "audio": "cap01.m4a", "cues": "cap01.json"},
    {"id": 2, "base": "cap02", "title": "Dos", "n": 7, "duration": 51.2, "done": false,
     "audio": "cap02.wav", "cues": "cap02.json", "sr": 24000, "frames": 1228800}
  ],
  "position": {"base": "cap01", "pos": 125300}
}
```

| Field | |
|---|---|
| `format` | always `"storyteller"` |
| `version` | `1`. A reader refuses a higher one with «saved by a newer version of Storyteller» |
| `app` | who wrote it, for information only |
| `created` | UTC, for information only |
| `title` | the book's title |
| `kind` | `"narrate"` (narrated from an EPUB) or `"import"` (a transcribed audiobook: exactly one chapter, `cap01`) |
| `language` | optional: the language it was narrated or transcribed in |
| `complete` | whether the narration or transcription finished |
| `total` | chapters (sections of the EPUB) the book has, narrated or not |
| `sentences` | optional, phone only: sentences in the whole book, for its progress bar |
| `covered`, `dur` | `import` only: seconds transcribed so far and the audio's length |
| `epub` | `"source.epub"` or `null` |
| `chapters` | the chapters with audio, by `id` (1-based section number) |
| `position` | where it was being listened to: chapter `base` and `pos` in milliseconds; `null` if nowhere |

Each chapter: `id`, `base` (`capNN`), `title`, `n` (subtitles / sentences narrated), `duration` (seconds),
`done`, `audio` and `cues` (file names, which must start with `base.`). A narrated chapter left halfway has
`done: false`, and if its audio is the WAV the engine writes, `sr` and `frames`: the WAV is cut to `frames`
samples and its subtitles to the first `n`, so that narrating can resume from there.

Unknown fields are ignored: a version 1 reader can open a version 1 file with more in it.

## Opening one

The book is always created in a **new folder**: a package never replaces or mixes into a book in the library.

- **If a book with the same title is already there**, the app asks whether to add it as a separate copy,
  «Title (2)». The book you have is not touched. Saying no adds nothing.
- The new book only shows in the library once it is complete (it is unpacked to `.incoming-<name>` next to the
  library on the desktop, and the index goes in last on the phone). Cancelled or failed, nothing is left.
- **Desktop:** audio that isn't MP3 is converted to MP3 at 128 kbit/s with the same ffmpeg the app uses, so
  playing, exporting to one MP3 and resuming work as for any other book. A chapter half narrated keeps its WAV
  (resuming reads it) and also gets its MP3. The listening place goes to `playback.json`.
- **Phone:** audio stays as it comes (the player takes MP3, AAC and WAV). The listening place becomes the book's
  bookmark.
- Both: a book with its EPUB and not finished can be resumed with **Resume**, on the other device too. Chapters
  whose text is cut differently there (another language setting, a different version) start over.

## What is refused

With a clear message, and without unpacking anything:

- not a ZIP, no `manifest.json`, or `format` isn't `"storyteller"`;
- `version` higher than the app knows;
- any entry that is a folder, has `/`, `\`, `:` or `..` in it, starts with a dot, or isn't one of the names above
  (so nothing can be written outside the book's folder);
- a chapter whose files are missing, whose names don't match its `base`, repeated `id` or `base`, a broken
  `manifest.json` or subtitles;
- more than 20,000 entries, `manifest.json` over 4 MB, subtitles over 64 MB, or more than 8 GB unpacked. Each entry
  is unpacked counting bytes, and stops if it gives more than it declares.
