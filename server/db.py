"""SQLite storage for chains, branches, products and shelf prices."""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / ".data" / "prices.sqlite"

SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS chains (
    slug        TEXT PRIMARY KEY,
    name        TEXT,
    name_he     TEXT,
    updated_at  TEXT            -- last successful ingest
);

CREATE TABLE IF NOT EXISTS stores (
    id          INTEGER PRIMARY KEY,
    chain       TEXT NOT NULL REFERENCES chains(slug),
    store_id    TEXT NOT NULL,  -- the chain's own branch id
    name        TEXT,
    address     TEXT,
    city_code   TEXT,
    city        TEXT,           -- resolved Hebrew city name
    lat         REAL,
    lon         REAL,
    geo_quality TEXT,           -- 'address' | 'city' | NULL (not geocoded)
    prices_at   TEXT,           -- time of the price file loaded for this branch
    UNIQUE (chain, store_id)
);

CREATE TABLE IF NOT EXISTS products (
    id           INTEGER PRIMARY KEY,
    code         TEXT NOT NULL UNIQUE,  -- item code / barcode as published
    name         TEXT,
    manufacturer TEXT,
    unit_qty     TEXT,
    is_weighted  INTEGER,
    n_stores     INTEGER DEFAULT 0,     -- how many branches sell it (search ranking)
    n_chains     INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS prices (
    product_id  INTEGER NOT NULL,
    store_pk    INTEGER NOT NULL,
    price       REAL NOT NULL,
    PRIMARY KEY (product_id, store_pk)
) WITHOUT ROWID;

-- every chain words names differently ("במבה 80 גרם" / "חטיף במבה קלאסית"), so all
-- variants are kept and searched; products.name is the most common one
CREATE TABLE IF NOT EXISTS product_names (
    id          INTEGER PRIMARY KEY,
    product_id  INTEGER NOT NULL,
    name        TEXT NOT NULL,
    n           INTEGER DEFAULT 1,      -- branches using this wording
    UNIQUE (product_id, name)
);

DROP TABLE IF EXISTS products_fts;
CREATE VIRTUAL TABLE IF NOT EXISTS names_fts USING fts5(
    name, content='product_names', content_rowid='id', tokenize='trigram'
);

-- geocoder cache, so addresses are only ever looked up once
CREATE TABLE IF NOT EXISTS geocache (
    query TEXT PRIMARY KEY,
    lat   REAL,
    lon   REAL
);

CREATE TABLE IF NOT EXISTS localities (
    code TEXT PRIMARY KEY,
    name TEXT
);
"""


def connect(path=DB_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con
