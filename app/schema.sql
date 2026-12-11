CREATE TABLE IF NOT EXISTS work (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    edition     TEXT NOT NULL,
    book_type   TEXT NOT NULL,
    first_year  INTEGER,
    setting     TEXT,
    module      TEXT,               -- e.g. 'B2'; NULL = never set, '' = cleared by user
    module_aliases TEXT,
    level_min   INTEGER,            -- starting character level (e.g. 1); NULL = unrated
    level_max   INTEGER,            -- ending character level (e.g. 3); NULL with level_min = "N+"
    series      TEXT,               -- e.g. 'Avatar Trilogy', 'Saltmarsh'
    series_order INTEGER,           -- 1-based position in series
    page_count  INTEGER,            -- published page count
    store_url   TEXT,               -- verified official PDF store link (DMs Guild / DriveThruRPG)
    description TEXT,               -- short catalog summary; always refreshed from the catalog
    notes       TEXT,
    primary_release_override INTEGER NOT NULL DEFAULT 0,
    source      TEXT NOT NULL DEFAULT 'catalog',  -- 'catalog' | 'user'
    parent_id   TEXT REFERENCES work(id) ON DELETE SET NULL  -- box set this book ships in
);

CREATE TABLE IF NOT EXISTS release (
    id              TEXT PRIMARY KEY,
    work_id         TEXT NOT NULL REFERENCES work(id) ON DELETE CASCADE,
    release_kind    TEXT NOT NULL DEFAULT 'Original',
    label           TEXT,
    year            INTEGER,
    publisher       TEXT,
    product_code    TEXT,
    isbn            TEXT,
    is_primary      INTEGER NOT NULL DEFAULT 0,
    pdf_path        TEXT,
    cover_path      TEXT,
    cover_source    TEXT,               -- 'pdf' | 'upload' | NULL
    owned_physical  INTEGER NOT NULL DEFAULT 0,
    owned_pdf       INTEGER NOT NULL DEFAULT 0,
    copy_condition  TEXT,
    price_paid      TEXT,
    acquired_from   TEXT,
    acquired_date   TEXT,
    notes           TEXT,
    source          TEXT NOT NULL DEFAULT 'catalog'
);

CREATE INDEX IF NOT EXISTS idx_release_work ON release(work_id);
CREATE INDEX IF NOT EXISTS idx_release_pdf ON release(work_id) WHERE pdf_path IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_release_cover ON release(cover_path) WHERE cover_path IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_work_edition ON work(edition);
CREATE INDEX IF NOT EXISTS idx_work_type ON work(book_type);
CREATE INDEX IF NOT EXISTS idx_work_setting ON work(setting);

-- No foreign keys: these records must survive deletion of the catalog entry.
CREATE TABLE IF NOT EXISTS catalog_deletion (
    entity_type TEXT NOT NULL CHECK (entity_type IN ('work', 'release')),
    entity_id   TEXT NOT NULL,
    PRIMARY KEY (entity_type, entity_id)
);

-- Legacy catalog decisions remain part of the collection after tool retirement.
CREATE TABLE IF NOT EXISTS catalog_work_mapping (
    catalog_id TEXT PRIMARY KEY,
    local_id TEXT NOT NULL UNIQUE REFERENCES work(id) ON DELETE CASCADE,
    backup_name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS catalog_release_mapping (
    catalog_id TEXT PRIMARY KEY,
    local_id TEXT NOT NULL UNIQUE REFERENCES release(id) ON DELETE CASCADE,
    backup_name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TRIGGER IF NOT EXISTS mapped_work_deleted BEFORE DELETE ON work BEGIN
    INSERT OR IGNORE INTO catalog_deletion(entity_type, entity_id)
        SELECT 'work', catalog_id FROM catalog_work_mapping WHERE local_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS mapped_release_deleted BEFORE DELETE ON release BEGIN
    INSERT OR IGNORE INTO catalog_deletion(entity_type, entity_id)
        SELECT 'release', catalog_id FROM catalog_release_mapping WHERE local_id = old.id;
END;

CREATE TABLE IF NOT EXISTS catalog_metadata_repair (
    repair_id       TEXT PRIMARY KEY,
    batch_id        TEXT NOT NULL,
    work_id         TEXT NOT NULL REFERENCES work(id) ON DELETE CASCADE,
    release_id      TEXT NOT NULL REFERENCES release(id) ON DELETE CASCADE,
    backup_name     TEXT NOT NULL,
    changes_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- No foreign keys: the full repair audit must survive later user deletions.
CREATE TABLE IF NOT EXISTS catalog_copy_repair (
    repair_id       TEXT PRIMARY KEY,
    backup_name     TEXT NOT NULL,
    details_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS catalog_work_redirect (
    old_id          TEXT PRIMARY KEY,
    work_id         TEXT NOT NULL REFERENCES work(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pdf_index (
    release_id      TEXT PRIMARY KEY REFERENCES release(id) ON DELETE CASCADE,
    status          TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'processing', 'done', 'error')),
    file_size       INTEGER,
    file_mtime_ns   INTEGER,
    page_count      INTEGER NOT NULL DEFAULT 0,
    indexed_pages   INTEGER NOT NULL DEFAULT 0,
    ocr_pages       INTEGER,
    force_reindex   INTEGER NOT NULL DEFAULT 0,
    error           TEXT,
    updated_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pdf_index_control (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),
    paused              INTEGER NOT NULL DEFAULT 1,
    worker_id           TEXT,
    worker_heartbeat    REAL
);

INSERT OR IGNORE INTO pdf_index_control (id, paused) VALUES (1, 1);

CREATE TABLE IF NOT EXISTS pdf_text_page (
    id              INTEGER PRIMARY KEY,
    release_id      TEXT NOT NULL REFERENCES release(id) ON DELETE CASCADE,
    page_number     INTEGER NOT NULL,
    text            TEXT NOT NULL,
    UNIQUE (release_id, page_number)
);

CREATE VIRTUAL TABLE IF NOT EXISTS pdf_text_fts USING fts5(
    text,
    content='pdf_text_page',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS pdf_text_page_ai AFTER INSERT ON pdf_text_page BEGIN
    INSERT INTO pdf_text_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER IF NOT EXISTS pdf_text_page_ad AFTER DELETE ON pdf_text_page BEGIN
    INSERT INTO pdf_text_fts(pdf_text_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

CREATE TRIGGER IF NOT EXISTS pdf_text_page_au AFTER UPDATE ON pdf_text_page BEGIN
    INSERT INTO pdf_text_fts(pdf_text_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO pdf_text_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE IF NOT EXISTS app_setting (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS pdf_import_scan (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    generation     INTEGER NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'idle'
                   CHECK (status IN ('idle', 'scanning', 'done', 'error')),
    scanned        INTEGER NOT NULL DEFAULT 0,
    already_linked INTEGER NOT NULL DEFAULT 0,
    skipped        INTEGER NOT NULL DEFAULT 0,
    finished_at    TEXT,
    error          TEXT
);

INSERT OR IGNORE INTO pdf_import_scan (id) VALUES (1);

CREATE TABLE IF NOT EXISTS pdf_import_file (
    path            TEXT PRIMARY KEY,
    fingerprint     TEXT NOT NULL,
    metadata_title  TEXT,
    tier            TEXT NOT NULL CHECK (tier IN ('ready', 'review', 'none')),
    candidates_json TEXT NOT NULL,
    query           TEXT NOT NULL,
    note            TEXT,
    ignored         INTEGER NOT NULL DEFAULT 0,
    chosen_release  TEXT REFERENCES release(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS pdf_bookmark (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    release_id  TEXT NOT NULL REFERENCES release(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    label       TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_pdf_bookmark_release ON pdf_bookmark(release_id, page_number);

CREATE TABLE IF NOT EXISTS work_tag (
    work_id TEXT NOT NULL REFERENCES work(id) ON DELETE CASCADE,
    tag     TEXT NOT NULL,
    PRIMARY KEY (work_id, tag)
);

CREATE INDEX IF NOT EXISTS idx_work_tag_tag ON work_tag(tag COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS app_user (
    id                TEXT PRIMARY KEY,
    auth_source       TEXT NOT NULL CHECK (auth_source IN ('oidc', 'proxy')),
    external_sub      TEXT,
    username          TEXT,
    email             TEXT,
    display_name      TEXT,
    role              TEXT NOT NULL DEFAULT 'reader' CHECK (role IN ('admin', 'reader', 'disabled')),
    oidc_groups_json  TEXT NOT NULL DEFAULT '[]',
    last_login_at     TEXT,
    created_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_app_user_sub ON app_user(auth_source, external_sub);

CREATE TABLE IF NOT EXISTS user_session (
    token_hash    TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    created_at    REAL NOT NULL,
    expires_at    REAL NOT NULL,
    last_seen_at  REAL NOT NULL,        -- refreshed while the session is used; drives the idle timeout
    validated_at  REAL,                 -- when the identity provider last confirmed this user's groups
    refreshable   INTEGER NOT NULL DEFAULT 0  -- 1 = the browser holds a refresh token for re-checks
);

CREATE INDEX IF NOT EXISTS idx_user_session_user ON user_session(user_id);
CREATE INDEX IF NOT EXISTS idx_user_session_expires ON user_session(expires_at);

CREATE TABLE IF NOT EXISTS oidc_auth_state (
    state          TEXT PRIMARY KEY,
    nonce          TEXT NOT NULL,
    code_verifier  TEXT NOT NULL,
    next_path      TEXT NOT NULL DEFAULT '/',
    created_at     REAL NOT NULL,
    expires_at     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS access_group (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    description       TEXT,
    oidc_group        TEXT,
    is_guest_default  INTEGER NOT NULL DEFAULT 0,
    role              TEXT NOT NULL DEFAULT 'reader' CHECK (role IN ('admin', 'reader')),
    can_read_pdfs     INTEGER NOT NULL DEFAULT 1,
    allow_all_works   INTEGER NOT NULL DEFAULT 0,
    editions_json     TEXT NOT NULL DEFAULT '[]',
    book_types_json   TEXT NOT NULL DEFAULT '[]',
    settings_json     TEXT NOT NULL DEFAULT '[]',
    series_json       TEXT NOT NULL DEFAULT '[]',
    tags_json         TEXT NOT NULL DEFAULT '[]',
    created_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS access_group_work (
    group_id  TEXT NOT NULL REFERENCES access_group(id) ON DELETE CASCADE,
    work_id   TEXT NOT NULL REFERENCES work(id) ON DELETE CASCADE,
    mode      TEXT NOT NULL CHECK (mode IN ('include', 'exclude')),
    PRIMARY KEY (group_id, work_id)
);

CREATE TABLE IF NOT EXISTS user_access_group (
    user_id   TEXT NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    group_id  TEXT NOT NULL REFERENCES access_group(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, group_id)
);

