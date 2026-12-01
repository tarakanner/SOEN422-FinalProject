CREATE TABLE IF NOT EXISTS device (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mode TEXT NOT NULL DEFAULT 'phone' CHECK (mode IN ('phone', 'manual')),
    phone_lat REAL,
    phone_lon REAL,
    accuracy_m REAL,
    captured_at REAL,
    manual_lat REAL,
    manual_lon REAL,
    phone_source TEXT NOT NULL DEFAULT 'phone'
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
    impact_unit TEXT,
    detected_at REAL,
    location_method TEXT NOT NULL DEFAULT 'arrival'
);

CREATE INDEX IF NOT EXISTS incidents_area_created ON incidents (area_id, created_at);
CREATE INDEX IF NOT EXISTS incidents_created ON incidents (created_at);

CREATE TABLE IF NOT EXISTS unlocated_impacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    detected_at REAL NOT NULL,
    created_at REAL NOT NULL,
    impact REAL,
    impact_unit TEXT
);

-- Short-lived GPS history for placing delayed Reporter events at detection time.
CREATE TABLE IF NOT EXISTS phone_fixes (
    captured_at REAL PRIMARY KEY,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    accuracy_m REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'phone'
);

-- Latest wheel speed from the rider device (reed switch). Separate table so existing databases gain it automatically.
CREATE TABLE IF NOT EXISTS rider (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    speed_kmh REAL,
    updated_at REAL
);
INSERT OR IGNORE INTO rider (id) VALUES (1);
