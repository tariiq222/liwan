export interface CrmSourcePresentation {
  icon: string
  iconClass?: string
}

const SOURCE_RULES: ReadonlyArray<{ pattern: RegExp; presentation: CrmSourcePresentation }> = [
  { pattern: /واتساب|واتس|whatsapp/, presentation: { icon: 'i-liwan-whatsapp', iconClass: 'text-(color:--liwan-whatsapp)' } },
  { pattern: /تيك\s*توك|تيكتوك|tiktok/, presentation: { icon: 'i-liwan-tiktok' } },
  { pattern: /إكسل|اكسل|excel|\bcsv\b|استيراد|ملف/, presentation: { icon: 'i-lucide-file-spreadsheet' } },
  { pattern: /بريد|إيميل|ايميل|email|\bmail\b/, presentation: { icon: 'i-lucide-mail' } },
  { pattern: /موقع|web|site/, presentation: { icon: 'i-lucide-globe' } },
  { pattern: /اتصال|هاتف|مكالمة|phone|\bcall\b/, presentation: { icon: 'i-lucide-phone' } },
  { pattern: /معرض|فرع|زيارة|walk|exhibition|\bevent\b|branch/, presentation: { icon: 'i-lucide-store' } },
  { pattern: /توصية|إحالة|احالة|referral/, presentation: { icon: 'i-lucide-users' } },
  { pattern: /إنستغرام|انستقرام|انستغرام|سناب|instagram|snapchat|facebook|linkedin|إعلان|اعلان|حملة|campaign|\bads?\b|\bx\b|twitter/, presentation: { icon: 'i-lucide-megaphone' } },
]

const FALLBACK: CrmSourcePresentation = { icon: 'i-lucide-radio-tower' }

/** Classifies a tenant-defined CRM source name (Arabic or English) into an icon and optional color class. */
export function crmSourcePresentation(name: string): CrmSourcePresentation {
  const normalized = name.trim().toLowerCase()
  if (!normalized) return FALLBACK
  return SOURCE_RULES.find(rule => rule.pattern.test(normalized))?.presentation ?? FALLBACK
}
