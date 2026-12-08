-- Only the Node migrator can fill the sealed boxes during this transaction.
DO $$ BEGIN
  IF current_setting('liwan.seal_payment_tokens', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION 'payment token sealing requires the control-plane Node migrator';
  END IF;

  -- Take the table lock before the token fence, the same order as the retirement check.
  LOCK TABLE payment_methods IN ACCESS EXCLUSIVE MODE;
  PERFORM pg_advisory_xact_lock_shared(1414482756, 1);
  ALTER TABLE payment_methods
    DROP CONSTRAINT payment_methods_token_present_check,
    DROP CONSTRAINT payment_methods_token_unique,
    ADD COLUMN token_fingerprint bytea;
END $$;

-- data-step: seal-payment-tokens
DO $$ BEGIN
  IF current_setting('liwan.seal_payment_tokens', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION 'payment token sealing requires the control-plane Node migrator';
  END IF;

  -- The migrator has replaced each non-null text token with the hex of its sealed box and filled its fingerprint.
  ALTER TABLE payment_methods
    ALTER COLUMN provider_token TYPE bytea USING decode(provider_token, 'hex'),
    ADD CONSTRAINT payment_methods_token_present_check CHECK (
      (provider_token IS NULL AND status = 'removed' AND token_fingerprint IS NULL)
      OR (provider_token IS NOT NULL AND octet_length(provider_token) >= 31
          AND token_fingerprint IS NOT NULL AND octet_length(token_fingerprint) = 32)
    ),
    ADD CONSTRAINT payment_methods_token_unique UNIQUE (provider, mode, token_fingerprint);

  -- Every token writer, including direct SQL, shares the checker's advisory fence until commit.
  CREATE FUNCTION payment_methods_token_write_fence() RETURNS trigger LANGUAGE plpgsql AS $fence$
  BEGIN
    PERFORM pg_advisory_xact_lock_shared(1414482756, 1);
    RETURN NULL;
  END;
  $fence$;
  CREATE TRIGGER payment_methods_token_write_fence
    BEFORE INSERT OR UPDATE OF provider_token, token_fingerprint OR DELETE OR TRUNCATE ON payment_methods
    FOR EACH STATEMENT EXECUTE FUNCTION payment_methods_token_write_fence();
END $$;
