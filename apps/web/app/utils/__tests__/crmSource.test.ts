import { describe, expect, it } from 'vitest'
import { crmSourcePresentation } from '../crmSource'

describe('crmSourcePresentation', () => {
  it('classifies WhatsApp with the branded icon and color token', () => {
    for (const name of ['واتساب', 'واتس آب', 'WhatsApp', ' whatsapp ']) {
      expect(crmSourcePresentation(name)).toEqual({
        icon: 'i-liwan-whatsapp',
        iconClass: 'text-(color:--liwan-whatsapp)',
      })
    }
  })

  it('classifies TikTok with the Liwan TikTok icon', () => {
    for (const name of ['تيك توك', 'تيكتوك', 'TikTok']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-liwan-tiktok' })
    }
  })

  it('classifies Excel, CSV, and file imports', () => {
    for (const name of ['ملف إكسل', 'اكسل', 'Excel Sheet', 'CSV', 'استيراد عملاء']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-file-spreadsheet' })
    }
  })

  it('classifies email, website, phone, walk-in/exhibition, referral, and social/ads', () => {
    for (const name of ['بريد إلكتروني', 'إيميل', 'ايميل', 'Email', 'Direct Mail']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-mail' })
    }
    for (const name of ['الموقع', 'موقع الشركة', 'Website', 'Main Site']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-globe' })
    }
    for (const name of ['اتصال هاتفي', 'هاتف', 'مكالمة واردة', 'Phone', 'Inbound Call']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-phone' })
    }
    for (const name of ['معرض', 'زيارة للفرع', 'Walk-in', 'Exhibition', 'Event', 'Branch']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-store' })
    }
    for (const name of ['توصية من عميل', 'إحالة', 'احالة', 'Partner Referral']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-users' })
    }
    for (const name of ['إنستغرام', 'انستقرام', 'انستغرام', 'سناب شات', 'Instagram', 'Snapchat', 'Facebook', 'LinkedIn', 'إعلان مدفوع', 'اعلان', 'حملة صيفية', 'Campaign', 'Google Ad', 'X', 'Twitter']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-megaphone' })
    }
  })

  it('falls back to radio-tower for unknown or custom source names without false positives', () => {
    for (const name of ['', '   ', 'شريك مبيعات', 'Custom Partner', 'Broadcast', 'External']) {
      expect(crmSourcePresentation(name)).toEqual({ icon: 'i-lucide-radio-tower' })
    }
  })
})
