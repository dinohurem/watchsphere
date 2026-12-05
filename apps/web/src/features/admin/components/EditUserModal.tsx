import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/services/api'

export interface EditableUser {
  id: string
  email: string
  name: string
  role: 'dealer' | 'collector' | 'admin'
  whatsapp_phone?: string | null
  country?: string | null
  city?: string | null
  admin_name?: string | null
  admin_remarks?: string | null
}

interface Props {
  user: EditableUser
  isSelf: boolean
  onClose: () => void
  onSaved: () => void
}

type Form = {
  email: string
  whatsapp_phone: string
  role: EditableUser['role']
  country: string
  city: string
  admin_name: string
  admin_remarks: string
}

const inputClass = 'w-full px-3 py-2 border rounded-lg text-sm'
const labelClass = 'block text-sm font-medium text-gray-700 mb-1'

export function EditUserModal({ user, isSelf, onClose, onSaved }: Props) {
  const { t } = useTranslation()
  const initial: Form = {
    email: user.email,
    whatsapp_phone: user.whatsapp_phone || '',
    role: user.role,
    country: user.country || '',
    city: user.city || '',
    admin_name: user.admin_name || '',
    admin_remarks: user.admin_remarks || '',
  }
  const [form, setForm] = useState<Form>(initial)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const set = (key: keyof Form) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    setForm({ ...form, [key]: e.target.value })

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    // Only send what changed, so an untouched legacy role (collector) is left alone.
    const changes: Record<string, string> = {}
    ;(Object.keys(form) as (keyof Form)[]).forEach((key) => {
      if (form[key].trim() !== initial[key].trim()) changes[key] = form[key].trim()
    })
    if (Object.keys(changes).length === 0) {
      onClose()
      return
    }
    setSaving(true)
    setError(null)
    try {
      await api.patch(`/admin/users/${user.id}`, changes)
      onSaved()
    } catch (err: any) {
      const detail = err.response?.data?.detail
      setError(
        typeof detail === 'string'
          ? detail
          : Array.isArray(detail)
            ? detail.map((d: any) => d.msg).join(', ')
            : t('admin.users.edit.failed')
      )
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4">
      <div className="bg-white rounded-lg shadow-xl w-full max-w-lg max-h-[90vh] overflow-y-auto">
        <div className="p-6 border-b">
          <h2 className="text-xl font-semibold text-gray-900">{t('admin.users.edit.title')}</h2>
          <p className="text-sm text-gray-500 mt-1">{user.name}</p>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {error && (
            <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-700">{error}</div>
          )}

          <div>
            <label className={labelClass}>{t('admin.users.edit.email')} *</label>
            <input type="email" required value={form.email} onChange={set('email')} className={inputClass} />
          </div>

          <div>
            <label className={labelClass}>{t('admin.users.edit.phone')}</label>
            <input
              type="tel"
              value={form.whatsapp_phone}
              onChange={set('whatsapp_phone')}
              placeholder="+387 61 234 567"
              className={inputClass}
            />
          </div>

          <div>
            <label className={labelClass}>{t('admin.users.edit.role')}</label>
            <select value={form.role} onChange={set('role')} disabled={isSelf} className={`${inputClass} disabled:bg-gray-50`}>
              {user.role === 'collector' && <option value="collector">{t('admin.users.edit.roleCollector')}</option>}
              <option value="dealer">{t('admin.users.edit.roleDealer')}</option>
              <option value="admin">{t('admin.users.edit.roleAdmin')}</option>
            </select>
            {isSelf && <p className="mt-1 text-xs text-gray-500">{t('admin.users.edit.ownRole')}</p>}
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelClass}>{t('admin.users.edit.country')}</label>
              <input type="text" value={form.country} onChange={set('country')} maxLength={80} className={inputClass} />
            </div>
            <div>
              <label className={labelClass}>{t('admin.users.edit.city')}</label>
              <input type="text" value={form.city} onChange={set('city')} maxLength={80} className={inputClass} />
            </div>
          </div>

          <div className="rounded-lg border border-amber-200 bg-amber-50/50 p-4 space-y-4">
            <p className="text-xs font-medium text-amber-800">{t('admin.users.edit.adminOnly')}</p>
            <div>
              <label className={labelClass}>{t('admin.users.edit.adminName')}</label>
              <input type="text" value={form.admin_name} onChange={set('admin_name')} maxLength={120} className={inputClass} />
            </div>
            <div>
              <label className={labelClass}>{t('admin.users.edit.remarks')}</label>
              <textarea
                value={form.admin_remarks}
                onChange={set('admin_remarks')}
                maxLength={2000}
                rows={4}
                className={inputClass}
              />
            </div>
          </div>

          <div className="flex justify-end gap-3 pt-4 border-t">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 text-sm font-medium text-gray-700 bg-white border rounded-lg hover:bg-gray-50"
            >
              {t('admin.users.inviteModal.cancel')}
            </button>
            <button
              type="submit"
              disabled={saving || !form.email.trim()}
              className="px-4 py-2 text-sm font-medium text-white bg-primary rounded-lg hover:bg-primary/90 disabled:opacity-50"
            >
              {saving ? t('admin.users.edit.saving') : t('admin.users.edit.save')}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
