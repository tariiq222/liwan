-- A sealed value now names the key that sealed it: len(1) || key_id || iv || tag || body. The one key that existed before the
-- keyring is called k1 by rule, so existing boxes only gain the label (\x02 then "k1"); nothing is re-encrypted here.
UPDATE vendor_totp SET secret_box = '\x026b31'::bytea || secret_box;
UPDATE ai_provider SET api_key_sealed = '\x026b31'::bytea || api_key_sealed WHERE api_key_sealed IS NOT NULL;
