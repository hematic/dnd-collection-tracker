# Search Inside Your PDFs

← [Back to README](../../README.md) · [Browsing & managing](browsing.md) · [Import a PDF library](pdf-import.md) · [Docker hosting](../hosting/docker.md)

---

In the [Docker setup](../hosting/docker.md), a background OCR worker container (`dnd-tracker-ocr`) indexes your linked PDFs so you can search their full text directly from the **PDF Search** tab.

- **Local & non-destructive:** Extracted text is stored in your SQLite database (`tracker.db`); your source PDFs are mounted read-only and never modified.
- **Embedded text + local OCR:** Pages with embedded text are extracted directly; scanned image pages are automatically OCRed locally with Tesseract.
- **Opt-in indexing:** Indexing never runs until an editor starts it. Readers can search the completed index.

![PDF search for rakshasa, with separate progress, controls, and failure cards on the left and an expanded book printing showing two matching pages on the right](../media/search-pdf.png)

## Searching

1. Open **PDF Search** in the top bar and enter a query. Results update automatically when you pause typing or press `Enter`.
2. Choose a match mode: **All words**, **Any word**, or **Exact phrase**.
3. Narrow results by **Book type**, **Setting**, and **Edition** toggle pills.
4. Matches are grouped by printing in alphabetical book-title order. Expand any printing to read highlighted snippets and click a page link to open the PDF directly at that page (`#page=N`).

## Exporting search matches

Click **Export matches (CSV)** to download every matching PDF page for the active query and filters—including pages not yet loaded on screen.

The CSV includes the book title, edition, book type, publisher, release, physical ownership, and matching page numbers. Three or more consecutive pages are collapsed into a range (for example, `187-190`).

## Managing the OCR worker (editors)

On wide screens, indexing status moves to the left of active search results.

- **Start / Pause / Resume:** Use **Indexing controls** to start indexing unindexed or changed PDFs, or pause/resume the worker at any time.
- **Maintenance:** Expand **Maintenance** to **Re-index all** or **Retry failures** in bulk.
- **Indexing failures:** Expand **Indexing failures** to inspect per-book errors and retry individual PDFs.
- **OCR page counts:** Once indexed, each printing in the book details drawer shows how many pages required OCR (e.g., `OCR: 12 of 96 PDF pages`).
- **Moved/renamed PDFs:** Relinking the same file after reorganizing your library preserves its existing search index and cover without re-running OCR.

### Oversized scanned pages

If a scanned page exceeds the PDF renderer's image-size limit during OCR, the worker automatically retries that page at a lower resolution (`100 DPI`). If the page still cannot be rendered, **Indexing failures** reports the exact page number—link a smaller or optimized copy of that PDF and click **Retry**.
