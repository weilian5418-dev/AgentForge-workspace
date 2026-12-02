export type MessageRecipient = { id: string; label: string }

/**
 * Only real recipient ids from the async list may be sent.
 * Display labels such as「自动调度」must never become recipientRef.
 */
export function resolveRecipientRef(
  selected: string | undefined | null,
  recipients: readonly MessageRecipient[] | undefined | null,
): string | undefined {
  if (!recipients || !selected) return undefined
  return recipients.some(item => item.id === selected) ? selected : undefined
}

/** Drop a stale selection after the recipient list reloads. */
export function syncRecipientSelection(
  selected: string,
  recipients: readonly MessageRecipient[] | undefined | null,
): string {
  if (!recipients?.length) return ''
  return recipients.some(item => item.id === selected) ? selected : ''
}
