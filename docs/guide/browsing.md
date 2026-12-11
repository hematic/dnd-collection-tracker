# Browsing & Managing Your Collection

← [Back to README](../../README.md) · [Import a PDF library](pdf-import.md) · [Search inside PDFs](pdf-search.md) · [Back up and restore](../hosting/backup.md)

---

## Views & Navigation

Switch between **Shelves**, **Grid**, and **Table** in the toolbar:

- **Shelves** groups books by edition (newest RPG editions first, with *D&D Companions* and *Other* at the bottom). Use the **edition jump bar** above the shelves to hop straight to an edition, or **Collapse all / Expand all** to focus on one era.
- **Grid** displays covers in a responsive grid without shelf planks.
- **Table** shows sortable columns for Title, Edition, Type, Year, Release, Code, Module, Levels, Pages, Setting, and Owned.

Use the **Cover size** slider in the sidebar to scale thumbnails, and the **↑ Top** button when scrolled down a long shelf.

![Fresh install showing the AD&D 2e shelf, catalog filters, and color-coded placeholder covers](../media/fresh-shelves.png)

![Table view of 5e books sorted by year, with edition, type and release columns and the collection filters](../media/table-view.png)

## Searching, Filtering & Sorting

- **Search (`/`):** Press `/` anywhere outside an input to focus the search bar (`Escape` clears or blurs). Search matches title, description, notes, product code, module number (with or without hyphens), series, ISBN, setting, publisher, and box-set contents.
- **Sidebar filters:** Combine **Releases** (all releases separately, box-set contents, hide reprints/alt covers/digital/etc.), **My Collection** (physically owned, not physically owned, has linked PDF, has no linked PDF, PDF available to buy), **Year**, **Level** range, **Pages** range, **Edition**, **Book Type**, **Setting**, **Series**, **Tags**, and **Publisher**.
- **Active filter chips:** Active filters appear above the shelves with one-click removal and **Clear all**.
- **Bookmarkable URLs:** Every filter, sort order, view mode, and open book drawer is stored in the URL hash so you can bookmark or share a view.
- **Sorting:** Sort ascending or descending by Year, Title, Edition, Book type, Product code, Module, Level, **Series order**, Setting, or Publisher. Selecting a **Series** filter automatically sorts by **Series order**.

## Tracking Printings, Covers & PDF Bookmarks

Click a book's title (or a table row) to open the **release drawer**. Clicking a cover opens its linked PDF directly (or opens the drawer if it's a box set or has no linked PDF).

![Release drawer for Arcana Unleashed showing its original printing and alternate hobby store cover, each with print and PDF ownership checkboxes](../media/book-releases-example.png)

Inside the drawer you can:

- **Navigate without closing:** Use **‹ ›** or the `←` / `→` arrow keys to step through the current shelf (`Escape` closes).
- **Copy or pivot on metadata:** Click Title, Type, Product code, Module, Levels, Setting, or Series to copy the value; click **Filter** next to Edition, Type, Setting, or Series to jump straight to matching books.
- **Follow a Series:** Books in a named series show their position (e.g. *Book 1 of 3*) and a clickable ordered list of every book in the series.
- **Track ownership & collector notes per printing:** Toggle **Own print copy** and **Own PDF** independently for each printing, and choose which printing is the **Shelf default**. When **Own print copy** is checked, you can record condition, price paid (a currency and an amount, so it always counts toward your spend totals), where you acquired it, and the year and month you acquired it, either inline via **+ Collector notes** on the release card or inside the **Add book**, **Edit book**, **Add release**, and **Edit release** dialogs. Put anything else, such as shipping costs, in the notes. These purchase details and notes are shown to editors only.
- **Organize with custom tags:** Add lightweight tags (such as `Wishlist`, `Current Campaign`, or `One-Shot Ideas`) directly in a book's details or in bulk via Select mode. Click any tag chip to filter the collection, or use the **Tags** filter in the sidebar. Tags and collector notes are preserved across catalog updates and included in JSON backups.
- **Link a PDF:** Click **Browse PDF library** to pick a file from your configured library folder (or paste a full path on a local install). Page 1 automatically becomes the cover unless you upload a custom PNG/JPEG/WebP image. When a book has no owned or linked PDF and an official store link is available, a **Buy PDF on DMs Guild** (or **DriveThruRPG**) link appears in the drawer.
- **Save PDF page bookmarks:** On any linked PDF, click **+ Bookmark** to save named page shortcuts (e.g., *p. 142 · Magic Items*). Clicking a bookmark opens the PDF directly at that page. Bookmarks are included in JSON backups.

![Browse PDF library dialog open on the Official folder, listing Adventures, Campaign Setting, Core Rulebook, Monster Book, Other and Sourcebook](../media/pdf-add.png)

## Organizing, Box Sets & Bulk Edits

- **Add or edit books:** Use **+ Add book** for missing or third-party titles, or **Edit book** in the drawer. Edited catalog entries are preserved across catalog updates.
- **Box sets:** Use **+ New box set** (or **Put existing books in this set** in any book's drawer) to group contained booklets. Owning a box set counts as owning its contents; linking PDFs to its contents marks the box as having PDFs.
- **Bulk Select mode:** Click **Select** in the toolbar, click books (or `Shift`-click a range), and edit **Edition**, **Book type**, **First published**, **Setting**, **Series**, **Levels**, **Module**, **Box set**, **Publisher**, or ownership flags across all selected items in one transaction.
- **Custom branding:** Editors can click **✎** next to the header title to set a custom collection title, upload a header logo (PNG/JPEG/WebP), or both.

![Edit book form for Arcana Unleashed with edition, type, box set, release kind, publisher, product code, ISBN and ownership fields](../media/edit-book.png)

![Box set dialog for Starter Set: Heroes of the Borderlands with a filterable checklist of books to include](../media/set-management.png)

## Exports, JSON Backups & Link Health Check

Click **Export** in the top bar to:

- **Download CSV:** Export the **Current filtered view**, or a full, physically owned, or not-physically-owned inventory (optionally scoped to one edition).
- **JSON backup / restore** *(editors)*: Download or restore a portable JSON snapshot of your ownership, notes, collector details, custom tags, custom/edited books, deletions, PDF links, PDF page bookmarks, and custom header title. See [Back up and restore](../hosting/backup.md) for full `/data` disaster-recovery backups.
- **Check PDF links** *(editors)*: Audit all linked PDFs for missing/unreadable files on disk or multiple releases pointing to the same PDF, with one-click navigation and unlinking.

Click **Stats** in the top bar for an at-a-glance completion summary (total books, Print/PDF ownership percentages, total owned pages, and clickable per-edition progress bars). Use the **?** buttons (or press `?`) throughout the app for contextual help, version info, and release notes.
