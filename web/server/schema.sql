CREATE TABLE IF NOT EXISTS device (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mode TEXT NOT NULL DEFAULT 'phone' CHECK (mode IN ('phone', 'manual')),
    phone_lat REAL,
    phone_lon REAL,
    accuracy_m REAL,
    captured_at REAL,
    manual_lat REAL,
    manual_lon REAL
);
INSERT OR IGNORE INTO device (id) VALUES (1);

CREATE TABLE IF NOT EXISTS areas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    incident_count INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_id INTEGER NOT NULL REFERENCES areas(id),
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    location_source TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at REAL NOT NULL,
    impact REAL,
    impact_unit TEXT
);
