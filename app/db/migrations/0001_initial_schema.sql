CREATE TABLE dealerships (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  timezone TEXT NOT NULL,
  working_hours TEXT NOT NULL
);

CREATE TABLE service_types (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  duration_mins INTEGER NOT NULL CHECK (duration_mins > 0),
  required_bay_type TEXT NOT NULL,
  required_skill TEXT NOT NULL
);

CREATE TABLE service_bays (
  id TEXT PRIMARY KEY,
  dealership_id TEXT NOT NULL REFERENCES dealerships(id),
  bay_number TEXT NOT NULL,
  bay_type TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1,
  UNIQUE (dealership_id, bay_number)
);

CREATE TABLE technicians (
  id TEXT PRIMARY KEY,
  dealership_id TEXT NOT NULL REFERENCES dealerships(id),
  name TEXT NOT NULL,
  skills TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE technician_shifts (
  id TEXT PRIMARY KEY,
  technician_id TEXT NOT NULL REFERENCES technicians(id),
  shift_start TEXT NOT NULL,
  shift_end TEXT NOT NULL,
  CHECK (shift_end > shift_start)
);

CREATE TABLE appointments (
  id TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL UNIQUE,
  customer_id TEXT NOT NULL,
  vehicle_id TEXT NOT NULL,
  dealership_id TEXT NOT NULL REFERENCES dealerships(id),
  service_type_id TEXT NOT NULL REFERENCES service_types(id),
  bay_id TEXT REFERENCES service_bays(id),
  technician_id TEXT REFERENCES technicians(id),
  start_time TEXT NOT NULL,
  end_time TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PROCESSING','CONFIRMED','FAILED','CANCELLED')),
  failure_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
