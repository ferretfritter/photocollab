# PhotoCollab

Label and date old family photos together. Relatives sign in, add comments, dates
("summer 1978" is fine) and names. The owner approves, edits or disapproves each
suggestion, and approved ones are written into the photo files.

The originals are never changed. PhotoCollab reads them from a read-only folder and
works on its own copies.

## Install on TrueNAS

1. Create a dataset or folder for PhotoCollab's data, and give the `apps` user (568)
   permission to change it. The same user needs to be able to read your photo folder.
2. Copy this repository to the server, for example to `/mnt/POOL/apps/photocollab-src`.
3. In **Apps > Discover**, open the three-dot menu and choose **Install via YAML**.
   Name it `photocollab`, paste [truenas-compose.yml](truenas-compose.yml), and change
   the three `/mnt/POOL/...` paths.
4. Open `http://your-server:8080` and create the owner account. **Do this before you make
   the site reachable from the internet**, because the first visitor becomes the owner.

Every change to `main` also publishes an image. To use it, replace the `build:` line with
`image: ghcr.io/ferretfritter/photocollab:latest`. While the repository is private, TrueNAS has
to sign in to `ghcr.io` with a GitHub token that can read packages.

On any other Docker machine, edit the two paths in `docker-compose.yml` and run `docker compose up -d --build`.

When you put it on the internet, use a reverse proxy with HTTPS that sets
`X-Forwarded-Proto`, so that the sign-in cookie is only sent securely.

## Using it

- New photos are copied in at startup, every hour, and with **Check for new photos**.
  Exact duplicates are skipped.
- Relatives see only albums shared with them. Use **Select** to put photos into an album,
  then **Album settings** to choose who sees it. Add people with **Relatives**.
- **Changes to review** holds every photo with a suggestion. Each change can be undone
  from the message that follows it.

## Files

Copies are in `library/` inside the data folder, as `yyyy/mm/yyyymmdd_hhmmss_source.ext`.
Photos without a date are in `library/Undated/`. If a name is taken, the next free second
is used.

### Dates

An approximate date is filed at the start of its period: summer 1978 becomes
`1978/07/19780701_000000_sc.jpg`. Winter, spring, summer and fall start in January, April,
July and October.

When a photo is copied in, its date comes from a `yyyymmdd_hhmmss` filename, then a
`yyyy/mm` folder (as an approximate month), then the date inside the file. Scanners often
record the day of the scan there, so dates from 2000 on are ignored unless
`TRUST_EXIF_DATES` is `true`.

### What is written into a photo

Nothing is written until a change is approved or saved. Then the file gets:

| Detail | Tags |
| --- | --- |
| Date | `EXIF:DateTimeOriginal`, `XMP-exif:DateTimeOriginal`, and `XMP-photoshop:DateCreated` with only the parts that are known |
| Approximate date | The keyword `Approximate date: Summer 1978` in `XMP-dc:Subject` |
| People | `XMP-iptcExt:PersonInImage` |
| Description | `XMP-dc:Description`, `EXIF:ImageDescription` |
| Source | `XMP-photoshop:Source` |

JPEG, PNG, TIFF, WebP, HEIC, GIF and BMP are supported. GIF gets only the XMP tags, and
BMP cannot hold any, so its details go in an `.xmp` file beside it.

## Backups

Everything is in the data folder. `library/` and `photocollab.db` matter; `cache/` is
rebuilt when needed. Stop the app before copying the database.

## Development

Needs [uv](https://docs.astral.sh/uv/) and ExifTool.

```sh
uv run pytest -n 4
SOURCE_DIR=./photos DATA_DIR=./data uv run uvicorn photocollab.main:create_app --factory --reload
```
