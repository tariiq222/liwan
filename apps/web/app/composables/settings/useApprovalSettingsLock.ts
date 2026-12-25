/**
 * Whether the signed-in account is kept off the customer's approval settings (vendor support while the customer's switch
 * is off), and the one line that says so. The server refuses regardless: this only makes the control read-only.
 */
export function useApprovalSettingsLock() {
  const { me } = useMe()
  const { t } = useI18n()
  const locked = computed(() => me.value?.can_change_approval_settings === false)
  const reason = computed(() => (locked.value ? t('access.supportAccess.locked') : undefined))
  return { locked, reason }
}
