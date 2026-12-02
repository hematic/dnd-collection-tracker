# Import an Existing PDF Library

← [Back to README](../../README.md) · [Browsing & managing](browsing.md) · [Search inside PDFs](pdf-search.md) · [Configuration reference](../hosting/configuration.md)

---

Editors can open **Import PDFs** in the top bar whenever a [PDF library folder](../hosting/configuration.md#app-settings) (`DND_TRACKER_PDF_ROOT`, configured automatically in Docker) is set.

## How scanning works

Click **Scan library** to scan the configured library folder and all subfolders.

- **Read-only on your files:** PDFs are never moved, copied, renamed, or modified.
- **Fast metadata matching:** Suggestions are computed from file names, folder names, and embedded PDF titles—not full page contents.
- **Safe by default:** Already-linked PDFs are skipped, existing links are never overwritten, and nothing is linked until you approve it.

## Review tiers

Scanned files are sorted into four tabs:

| Tab | What's in it | What to do |
|---|---|---|
| **Ready to link** | Confident, unambiguous matches (preselected on the current page) | Check the proposed printing and page-1 preview, then click **Link selected**. Use **Select all ready matches in filter** for larger batches. |
| **Needs review** | Multiple plausible printings, conflicting edition clues, or two files matching the same printing | Pick one of the suggested printings, click **Choose printing** to search manually, or **Ignore** the file. |
| **No match** | Extras (maps, handouts, character sheets) or titles not yet in your catalog | Click **Choose printing** to link manually, add the missing book first, or **Ignore** the file. |
| **Ignored** | Files you chose to skip | Click **Restore** if you want to review a file again later. |

Review decisions and ignored files are saved in the database, so you can work through a large library across multiple sessions.

## After linking

Importing PDFs does **not** automatically start OCR or full-text indexing. Once you've linked a batch, open [PDF Search](pdf-search.md) and click **Start indexing** when you're ready to make them searchable.
