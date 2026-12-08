-- Only the Node migrator can seal the existing tokens during this transaction.
DO $$ BEGIN
  IF current_setting('liwan.seal_payment_tokens', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION 'payment token deletion sealing requires the control-plane Node migrator';
  END IF;

  LOCK TABLE commercial_outbox IN ACCESS EXCLUSIVE MODE;
  PERFORM pg_advisory_xact_lock_shared(1414482756, 1);
END $$;

-- data-step: seal-payment-token-deletions
DO $$ BEGIN
  IF current_setting('liwan.seal_payment_tokens', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION 'payment token deletion sealing requires the control-plane Node migrator';
  END IF;

  -- Closed jobs do not need a token. The Node step only converts pending jobs.
  UPDATE commercial_outbox SET payload=payload-'token'
    WHERE kind='payment_token.delete' AND status<>'pending' AND payload ? 'token';

  ALTER TABLE commercial_outbox ADD CONSTRAINT commercial_outbox_payment_token_delete_box CHECK (
    kind <> 'payment_token.delete' OR NOT (payload ? 'token') OR (
      status = 'pending' AND COALESCE(
        payload->'token' = jsonb_build_object('box', payload#>>'{token,box}')
          AND (payload#>>'{token,box}') ~ '^([A-Za-z0-9+/]{4})+([A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$', false)
    )
  );

  -- A box written by direct SQL must also commit on one side of the key retirement check.
  CREATE TRIGGER commercial_outbox_token_write_fence
    AFTER INSERT OR UPDATE OF id, payload, kind ON commercial_outbox
    FOR EACH ROW WHEN (NEW.kind = 'payment_token.delete' AND NEW.payload ? 'token')
    EXECUTE FUNCTION payment_methods_token_write_fence();
END $$;
