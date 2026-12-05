# The catalog

← [Back to README](../../README.md)

## Extending the catalog

The catalog covers the core rules, sourcebooks, setting books, adventures and
accessories across editions, but it is not every product ever published.
Add personal or missing books with the in-app form, or add factual entries
to [`data/catalog.json`](../../data/catalog.json) in this format (`releases` is optional):

```json
{"id": "2e-my-book", "title": "My Book", "edition": "AD&D 2e", "type": "Sourcebook",
 "year": 1994, "code": "2150", "setting": "Forgotten Realms", "module": "FRQ1",
 "level_min": 1, "level_max": 3, "series": "Avatar Trilogy", "series_order": 1,
 "description": "A one-sentence summary in your own words.",
 "releases": [
   {"key": "orig", "kind": "Original", "primary": true, "label": "First printing"},
   {"key": "2013", "kind": "Premium Reprint", "year": 2013}
 ]}
```

Valid editions, types and release kinds are listed in [`app/db.py`](../../app/db.py).

### Book type definitions

- **Core Rulebook** — Primary rulebooks required to play an edition (*Player's Handbook*, *Dungeon Master's Guide*, *Rules Cyclopedia*, OD&D core booklets).
- **Monster Book** — Books whose primary content is monster stat blocks and monster lore (*Monster Manual*, *Fiend Folio*, *Monstrous Compendium*, *Draconomicon*, *Libris Mortis*, *Lords of Madness*, *Fiendish Codex*, *Volo's Guide to Monsters*, *Fizban's Treasury of Dragons*, *Van Richten's Guides*, *Children of the Night*, *Monstrous Arcana*).
- **Campaign Setting** — Core world guides and regional gazetteers that define a campaign setting or major region (*Eberron: Rising from the Last War*, *Van Richten's Guide to Ravenloft*, *Mystara Gazetteers*).
- **Adventure** — Playable scenarios, modules, campaigns, and adventure anthologies (*B2*, *Curse of Strahd*, *Tales from the Yawning Portal*).
- **Sourcebook** — Rules expansions, player/DM option books, class/race/magic guides, and spell or item compendiums (*Unearthed Arcana*, *Xanathar's Guide*, *PHBR*, *DMGR*, *3.5 Complete/Races*, *Encyclopedia Magica*).
- **Supplement** — Smaller game aids and reference accessories such as almanacs, *Book of Lairs*, map folios, dungeon tiles, decks/cards, and DM kits.
- **Boxed Set** — Multi-component boxed products containing booklets, poster maps, or dice (physical boxed-set packaging takes precedence, e.g. Starter Sets, *Planescape*, *Night Below*).
- **Third Party** — Non-TSR / non-WotC publications (available for user-added books).
- **Other** — Art books, world atlases, retrospectives, trail maps, and miscellaneous tie-ins.

`description` is a short summary shown in the book details. It comes only from the catalog: catalog updates always refresh it, even on books you've edited, and it is kept separate from your own notes. Write descriptions in your own words; don't copy publisher blurbs.

## How catalog updates treat your data

| Path | What |
|---|---|
| `data/catalog.json` | Shared catalog and fresh seed: 1,344 top-level books/sets, 43 child books, 1,387 total works / 1,521 releases, across OD&D to 5e 2024 and edition-independent companions. Factual metadata only; no PDFs, covers or personal ownership data are included. |
| `data/tracker.db` | Your data: PDF links, owned flags, covers, notes, books you added, and saved catalog compatibility/history records. Back this up. |
| `data/covers/` | Rendered/uploaded cover images. |

The catalog is loaded every time the app starts. Re-seeding updates catalog facts but **never** overwrites your PDF links, covers, owned flags or notes. If you edit a catalog book in the app, it becomes yours and the seed leaves it alone from then on. PDF page text and the full-text search index are also stored in `tracker.db`; the database may grow as PDFs are indexed.

On a brand-new install, the app fills your collection with the full catalog the first time it starts. It only adds books and releases. It never marks anything as owned or links any PDFs for you.

On an existing collection, updates are careful not to undo your choices. Books you've edited stay as you left them, and anything you deleted stays deleted.

Deleting a catalog book or release is permanent in your database: restarting or updating the app does not bring it back. Deleting a box set keeps its contained books as separate entries. Your shelf-default release choice also survives catalog updates without preventing other unedited catalog facts from being refreshed. These preferences are stored in `tracker.db` and included in its backups.

## Applying the catalog setting updates

Product code, module and setting changes in 1.4.0, with sources: [catalog-changes-1.4.0.csv](./catalog-history/catalog-changes-1.4.0.csv). Adventure level ranges added in 1.7.0, with sources: [catalog-levels-1.7.0.csv](./catalog-history/catalog-levels-1.7.0.csv). Book series links added in 1.8.0, with sources: [catalog-series-1.8.0.csv](./catalog-history/catalog-series-1.8.0.csv). Like setting updates, these refresh only catalog books you haven't edited; module numbers, blank level ranges, blank series, and blank settings are also filled on edited books.

Change lists: [1.1.6 (since 1.1.5)](./catalog-history/catalog-setting-changes-1.1.6.csv) · [1.1.5 (since 1.1.4)](./catalog-history/catalog-setting-changes-1.1.5.csv) · [1.1.4 (since 1.1.3)](./catalog-history/catalog-setting-changes-1.1.4.csv).

[Back up your collection](../hosting/backup.md), then upgrade and restart the app. It fills in the new settings on eligible catalog entries automatically; no CSV import or database commands are needed. Your ownership, PDF links, covers, and notes are kept.

Each change list includes the catalog work ID, title, edition, and old and new settings (a blank old setting means unassigned). Books you edited locally or that are mapped to a local record still get a setting when theirs is blank, but a setting you chose yourself is never replaced. Custom entries are left alone. To apply a change to one of those books, find it by title and edition, open **Edit book**, and update **Setting**. Deleted entries are not restored, and entries held back by the existing catalog reconciliation rules are not added by this update.

The review uses the published setting or a named framing location, such as Waterdeep's Yawning Portal. **Setting Agnostic** identifies books designed for use without a specific campaign setting, such as general rulebooks and reference books. Use **No setting set** for entries that still lack an assignment; it does not mean they are setting agnostic. References include [TSR Archive](https://www.tsrarchive.com/), the [Mystara product index](https://www.pandius.com/prodlist.html), the [Great Library of Greyhawk](https://greyhawkonline.com/greyhawkwiki/Category:Adventures), and the [4e published adventure index](https://dnd4.fandom.com/wiki/List_of_Published_Adventures).
