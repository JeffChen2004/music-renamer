# YouTube Audio Downloader Metadata Schema

## 1. Purpose

This document describes the metadata contract currently produced by the existing YouTube Audio Downloader.

The Music Renamer is a separate project and must not depend on the Downloader source code. Instead, it should use this document as the compatibility contract for audio files produced by the Downloader.

The Renamer should also remain capable of processing ordinary audio files that do not contain Downloader-specific metadata.

---

# 2. Supported Downloader Output Containers

The primary metadata-aware output formats are:

* Opus (`.opus`)
* M4A (`.m4a`)

Metadata is written without re-encoding the audio.

The Downloader currently uses:

* Mutagen `OggOpus` for Opus metadata
* Mutagen `MP4` for M4A metadata

The same logical metadata may therefore use different physical tag names depending on the container.

The Renamer should normalize these differences into one internal metadata model.

---

# 3. Standard Metadata

## 3.1 Title

Logical field:

```text
title
```

Downloader source priority:

```text
track
→ title
```

Physical tags:

```text
Opus:
TITLE

M4A:
©nam
```

Notes:

`track` represents the song/track title when yt-dlp provides structured music metadata.

If `track` is unavailable, the YouTube video `title` is used.

Therefore, `title` should not automatically be assumed to be a clean song title. For ordinary YouTube videos it may contain labels such as:

```text
Official Music Video
MV
歌枠
【...】
(...)
```

The Renamer should preserve the value exactly during initial metadata normalization. Cleanup belongs to a later processing stage.

---

## 3.2 Artist

Logical field:

```text
artist
```

Physical tags:

```text
Opus:
ARTIST

M4A:
©ART
```

The Downloader attempts to derive an artist from yt-dlp metadata.

Possible sources include structured artist information and fallbacks such as uploader/channel information.

Therefore:

```text
ARTIST != guaranteed musical artist
```

For normal YouTube videos, the value may actually represent the uploader or channel.

The Renamer must not silently treat every ARTIST value as verified musical-artist information.

---

## 3.3 Album

Logical field:

```text
album
```

Physical tags:

```text
Opus:
ALBUM

M4A:
©alb
```

Availability:

```text
conditional
```

Many ordinary YouTube videos will not provide album metadata.

Missing album metadata is valid and must not be treated as a parsing error.

---

## 3.4 Track Number

Logical field:

```text
track_number
```

Physical tags:

```text
Opus:
TRACKNUMBER

M4A:
trkn
```

Availability:

```text
conditional
```

For M4A, the Downloader only writes the value when it can be converted to an integer.

Do not confuse:

```text
track
```

with:

```text
track_number
```

`track` is used as a possible title source.

`track_number` represents track ordering.

---

## 3.5 Date

Logical field:

```text
date
```

Physical tags:

```text
Opus:
DATE

M4A:
©day
```

Downloader source priority:

```text
release_date
→ upload_date
→ release_year
```

Availability:

```text
conditional
```

The value may therefore represent either:

* release date
* YouTube upload date
* release year

The Renamer should initially preserve the raw value rather than assuming one specific semantic meaning.

---

# 4. YouTube Identity Metadata

These fields are particularly important for identifying the original YouTube source.

## 4.1 YouTube ID

Logical field:

```text
youtube_id
```

Physical tags:

```text
Opus:
YOUTUBE_ID

M4A:
----:com.apple.iTunes:YOUTUBE_ID
```

Source:

```text
yt-dlp id
```

This is the preferred stable source identifier for files downloaded from YouTube.

Potential future uses include:

* identifying source videos
* duplicate detection
* YouTube metadata lookup
* metadata recovery
* matching renamed files with their original source

The Renamer should treat this as optional because non-Downloader files may not contain it.

---

## 4.2 Source URL

Logical field:

```text
source_url
```

Physical tags:

```text
Opus:
SOURCE_URL

M4A:
----:com.apple.iTunes:SOURCE_URL
```

Source priority:

```text
webpage_url
→ original_url
```

This normally identifies the original YouTube page.

It should not be required for ordinary Renamer operation.

---

# 5. Source Audio Metadata

The Downloader records information about the actual audio stream selected by yt-dlp.

These fields are useful for provenance and diagnostics but normally should not affect filename generation.

---

## 5.1 Source Format ID

Logical field:

```text
source_format_id
```

Physical tags:

```text
Opus:
SOURCE_FORMAT_ID

M4A:
----:com.apple.iTunes:SOURCE_FORMAT_ID
```

Examples:

```text
251
140
141
774
```

The value corresponds to the actual selected yt-dlp audio format.

---

## 5.2 Source Codec

Logical field:

```text
source_codec
```

Physical tags:

```text
Opus:
SOURCE_CODEC

M4A:
----:com.apple.iTunes:SOURCE_CODEC
```

Typical normalized values include:

```text
opus
aac
```

Other codec strings may also occur.

---

## 5.3 Source ABR

Logical field:

```text
source_abr
```

Physical tags:

```text
Opus:
SOURCE_ABR

M4A:
----:com.apple.iTunes:SOURCE_ABR
```

Represents the actual ABR value reported for the selected yt-dlp format.

The Downloader does not hard-code a nominal bitrate into this field.

---

## 5.4 Source Client

Logical field:

```text
source_client
```

Physical tags:

```text
Opus:
SOURCE_CLIENT

M4A:
----:com.apple.iTunes:SOURCE_CLIENT
```

Represents the YouTube/yt-dlp client associated with the selected download path.

This is primarily diagnostic metadata.

---

## 5.5 Source Quality

Logical field:

```text
source_quality
```

Physical tags:

```text
Opus:
SOURCE_QUALITY

M4A:
----:com.apple.iTunes:SOURCE_QUALITY
```

Current Downloader classification:

```text
774 → Premium Opus
141 → Premium AAC
251 → Standard Opus
other → Fallback
```

This classification belongs to the Downloader.

The Renamer should read it as informational metadata and should not duplicate this classification logic unless a future shared-core design explicitly requires it.

---

# 6. Download Metadata

## Download Date

Logical field:

```text
download_date
```

Physical tags:

```text
Opus:
DOWNLOAD_DATE

M4A:
----:com.apple.iTunes:DOWNLOAD_DATE
```

Represents the local date on which Downloader metadata processing completed.

This is different from:

```text
release_date
upload_date
date
```

It normally should not be used as the song release date.

---

# 7. Playlist Metadata

Playlist metadata is only written when the downloaded item actually belongs to a playlist.

The Downloader does not create fake playlist values for standalone videos.

---

## 7.1 Playlist Title

Logical field:

```text
playlist_title
```

Physical tags:

```text
Opus:
PLAYLIST_TITLE

M4A:
----:com.apple.iTunes:PLAYLIST_TITLE
```

Availability:

```text
conditional
```

---

## 7.2 Playlist Index

Logical field:

```text
playlist_index
```

Physical tags:

```text
Opus:
PLAYLIST_INDEX

M4A:
----:com.apple.iTunes:PLAYLIST_INDEX
```

Availability:

```text
conditional
```

Potential filename-template usage:

```text
{playlist_index} - {artist} - {title}
```

The Renamer should not assume playlist indices are globally unique.

---

## 7.3 Playlist ID

Logical field:

```text
playlist_id
```

Physical tags:

```text
Opus:
PLAYLIST_ID

M4A:
----:com.apple.iTunes:PLAYLIST_ID
```

Availability:

```text
conditional
```

---

# 8. Embedded Cover Art

The Downloader currently uses yt-dlp:

```text
--embed-thumbnail
--convert-thumbnails jpg
```

The thumbnail is converted to JPEG when necessary and embedded in the final audio container.

Physical representation:

```text
Opus:
METADATA_BLOCK_PICTURE

M4A:
covr
```

The standalone thumbnail image is normally not preserved.

The Renamer should not modify or remove embedded cover art during filename operations.

Renaming a file must not rewrite the audio stream or metadata unless explicitly requested by a future metadata-editing feature.

---

# 9. Additional yt-dlp Standard Metadata

yt-dlp may embed additional standard metadata when available and supported by the target container.

Examples may include:

```text
genre
description
synopsis
composer
series
language
```

These fields are not guaranteed by the Downloader metadata contract.

The Renamer may expose them in the future, but Core v0.1 should not depend on them.

---

# 10. Metadata Not Currently Persisted Independently

yt-dlp may obtain significantly more information during extraction than the Downloader permanently stores.

Examples include:

```text
fulltitle
alt_title
channel_id
uploader_id
original_url
source duration
thumbnail URL
complete formats array
protocol
ASR
TBR
filesize
view count
like count
chapters
subtitles
availability
```

Some values may indirectly influence another stored field.

For example:

```text
original_url
```

may be used as a fallback for:

```text
SOURCE_URL
```

but it is not independently preserved.

Similarly, `uploader_id` may participate in yt-dlp fallback behavior without being stored as its own Downloader-specific tag.

The Renamer must not assume these fields are available offline.

---

# 11. `.info.json` Status

The Downloader currently does NOT persist `.info.json`.

It does not currently use:

```text
--write-info-json
```

or:

```text
--embed-info-json
```

The full yt-dlp extractor info dictionary exists during extraction/postprocessing but is not permanently retained.

Therefore, after download completion, metadata not written into the audio file cannot necessarily be recovered offline.

Core v0.1 of the Renamer should NOT require `.info.json`.

A future version may optionally use:

* `.info.json`
* embedded info JSON
* YouTube lookup using `youtube_id`
* YouTube lookup using `source_url`

but none of these should be required for basic renaming.

---

# 12. Source Comment Fallback

The Downloader also creates a source-information comment similar to:

```text
Source: YouTube | Format: <id> | Codec: <codec> | ABR: <value> kbps | Client: <client>
```

Existing comments are preserved and source information is appended while avoiding duplicate source lines.

This comment is primarily diagnostic.

The Renamer should prefer structured `SOURCE_*` fields instead of parsing this comment.

---

# 13. Recommended Normalized Model

The Renamer should convert container-specific tags into a container-independent model.

Conceptually:

```python
TrackMetadata(
    title=None,
    artist=None,
    album=None,
    track_number=None,
    date=None,

    youtube_id=None,
    source_url=None,

    playlist_title=None,
    playlist_index=None,
    playlist_id=None,

    source_format_id=None,
    source_codec=None,
    source_abr=None,
    source_client=None,
    source_quality=None,

    download_date=None,
)
```

Exact Python implementation is left to the Renamer project.

The important architectural rule is:

```text
Container-specific tags
        ↓
Metadata Reader
        ↓
TrackMetadata
        ↓
Renamer Core
```

Modules above the metadata reader should not need to know whether the source file is Opus or M4A.

For example, template rendering should access:

```text
metadata.artist
metadata.title
```

rather than:

```text
ARTIST
©ART
TITLE
©nam
```

---

# 14. Container Mapping Summary

| Logical field      | Opus                     | M4A                                      |
| ------------------ | ------------------------ | ---------------------------------------- |
| `title`            | `TITLE`                  | `©nam`                                   |
| `artist`           | `ARTIST`                 | `©ART`                                   |
| `album`            | `ALBUM`                  | `©alb`                                   |
| `track_number`     | `TRACKNUMBER`            | `trkn`                                   |
| `date`             | `DATE`                   | `©day`                                   |
| `youtube_id`       | `YOUTUBE_ID`             | `----:com.apple.iTunes:YOUTUBE_ID`       |
| `source_url`       | `SOURCE_URL`             | `----:com.apple.iTunes:SOURCE_URL`       |
| `source_format_id` | `SOURCE_FORMAT_ID`       | `----:com.apple.iTunes:SOURCE_FORMAT_ID` |
| `source_codec`     | `SOURCE_CODEC`           | `----:com.apple.iTunes:SOURCE_CODEC`     |
| `source_abr`       | `SOURCE_ABR`             | `----:com.apple.iTunes:SOURCE_ABR`       |
| `source_client`    | `SOURCE_CLIENT`          | `----:com.apple.iTunes:SOURCE_CLIENT`    |
| `source_quality`   | `SOURCE_QUALITY`         | `----:com.apple.iTunes:SOURCE_QUALITY`   |
| `download_date`    | `DOWNLOAD_DATE`          | `----:com.apple.iTunes:DOWNLOAD_DATE`    |
| `playlist_title`   | `PLAYLIST_TITLE`         | `----:com.apple.iTunes:PLAYLIST_TITLE`   |
| `playlist_index`   | `PLAYLIST_INDEX`         | `----:com.apple.iTunes:PLAYLIST_INDEX`   |
| `playlist_id`      | `PLAYLIST_ID`            | `----:com.apple.iTunes:PLAYLIST_ID`      |
| cover              | `METADATA_BLOCK_PICTURE` | `covr`                                   |

---

# 15. Renamer Compatibility Rules

The Music Renamer should follow these compatibility rules.

### Rule 1 — Downloader-specific metadata is optional

A file without:

```text
YOUTUBE_ID
SOURCE_URL
SOURCE_*
```

must still be usable when ordinary metadata such as `TITLE` and `ARTIST` exists.

This allows the Renamer to eventually support audio files not created by this Downloader.

### Rule 2 — Preserve metadata

Filename renaming must not alter embedded metadata.

Core filename-renaming operations should only change the filesystem path/name.

### Rule 3 — Preserve extension

The rename engine must preserve the original audio extension.

Example:

```text
abc.opus
→
YOASOBI - アイドル.opus
```

not:

```text
YOASOBI - アイドル.m4a
```

### Rule 4 — Missing metadata is valid

Fields such as:

```text
album
track_number
date
playlist_*
```

are optional.

Missing optional metadata must not cause a general metadata parsing failure.

### Rule 5 — Artist/title may require later validation

Embedded `ARTIST` and `TITLE` are useful rename candidates but are not guaranteed to represent clean musical artist/title values.

Core v0.1 should read them faithfully.

Future layers may perform:

```text
Metadata evaluation
→ Rule-based cleanup
→ YouTube lookup
→ AI resolution
→ User review
```

These later stages should not be implemented inside the basic metadata reader.

### Rule 6 — Prefer structured metadata

When Downloader-specific structured fields exist, use them directly.

Do not parse the diagnostic source comment to reconstruct values already available as:

```text
SOURCE_FORMAT_ID
SOURCE_CODEC
SOURCE_ABR
SOURCE_CLIENT
...
```

### Rule 7 — No dependency on Downloader source code

The Renamer must not import or require the existing Downloader project.

This document defines the current interoperability contract.

A future shared-core architecture may replace duplicated metadata definitions with a common package.

---

# 16. Current Validation Status

The existing Downloader has been verified against a local Opus sample.

The sample confirmed readable metadata including:

```text
TITLE
ARTIST
DATE
comment
purl
synopsis
genre
YOUTUBE_ID
SOURCE_*
```

Embedded cover art was also present.

At the time this schema was prepared, an equivalent local M4A sample had not yet been validated end-to-end.

M4A mappings documented here are based on the Downloader's actual metadata writer implementation.

Therefore, M4A interoperability should receive an explicit integration test in the Music Renamer project.

---

# 17. Initial Renamer Scope

For Renamer Core v0.1, this schema is intended to support:

```text
.opus
.m4a
    ↓
Read embedded metadata
    ↓
Normalize to TrackMetadata
    ↓
Generate filename from template
    ↓
Sanitize filename
    ↓
Detect conflicts/errors
    ↓
Produce dry-run RenamePlan
```

Core v0.1 should NOT require:

```text
AI
YouTube network lookup
.info.json
Downloader source code
metadata modification
automatic artist/title correction
```

These capabilities may be added later without changing the basic metadata contract.
