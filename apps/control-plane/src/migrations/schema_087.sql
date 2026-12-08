-- Renumber at integration if PR #1060 (schema_087.sql) lands first.
-- Audit, operation and payment events are history: rows are appended and never removed.
CREATE TRIGGER operation_events_guard BEFORE UPDATE OR DELETE ON operation_events
  FOR EACH ROW EXECUTE FUNCTION commercial_immutable();

-- The workspace deletion run strips personal keys from metadata; nothing else in an audit row may change.
CREATE FUNCTION audit_events_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'audit_events_immutable'; END IF;
  IF to_jsonb(NEW) - 'metadata' IS DISTINCT FROM to_jsonb(OLD) - 'metadata' THEN
    RAISE EXCEPTION 'audit_events_immutable';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER audit_events_guard BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION audit_events_guard();

-- A confirmed provider event is recorded as accepted with no attempt, then judged once in the same transaction:
-- that judgement sets outcome, reason and attempt_id. A rejected event and an event bound to its attempt are final.
CREATE FUNCTION payment_events_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'payment_events_immutable'; END IF;
  IF OLD.outcome <> 'accepted' OR OLD.attempt_id IS NOT NULL THEN RAISE EXCEPTION 'payment_events_immutable'; END IF;
  IF to_jsonb(NEW) - 'outcome' - 'reason' - 'attempt_id' IS DISTINCT FROM to_jsonb(OLD) - 'outcome' - 'reason' - 'attempt_id' THEN
    RAISE EXCEPTION 'payment_events_immutable';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER payment_events_guard BEFORE UPDATE OR DELETE ON payment_events
  FOR EACH ROW EXECUTE FUNCTION payment_events_guard();
