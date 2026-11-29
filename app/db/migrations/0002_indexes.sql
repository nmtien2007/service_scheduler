CREATE INDEX idx_service_bays_dealer ON service_bays(dealership_id, bay_type) WHERE is_active = 1;
CREATE INDEX idx_technicians_dealer ON technicians(dealership_id) WHERE is_active = 1;
CREATE INDEX idx_shifts_tech_time ON technician_shifts(technician_id, shift_start, shift_end);
CREATE INDEX idx_appt_bay_time ON appointments(bay_id, start_time, end_time) WHERE status = 'CONFIRMED';
CREATE INDEX idx_appt_tech_time ON appointments(technician_id, start_time, end_time) WHERE status = 'CONFIRMED';
CREATE INDEX idx_appt_dealer_day ON appointments(dealership_id, status, start_time);
CREATE INDEX idx_appt_processing ON appointments(created_at) WHERE status = 'PROCESSING';
