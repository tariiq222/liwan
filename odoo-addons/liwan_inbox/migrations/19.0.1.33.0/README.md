The ORM adds nullable Meta management fields and reserves a Meta phone id to one non-disabled channel, whether direct or linked. Disabling a channel releases the Meta phone id and retains its history. Existing channels derive their provider from their current account and keep their data.

The ORM adds the Twilio template ownership marker. Existing records are unowned, and synchronisation never grants remote deletion authority to an imported template.

Twilio-managed Flow rows record the Meta Business Account that created them. Native Meta rows and local starter drafts require no data changes.

Connected WhatsApp channels use a unique canonical physical number across companies and providers. The verification script stops an upgrade if pre-existing connected channels share a confirmed number. Choose which channel remains connected and disable the other before retrying. The migration makes no changes to channel states.
