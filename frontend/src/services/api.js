import axios from 'axios'

const BASE = import.meta.env.VITE_API_URL || ''

export async function getAuthHeaders({ fresh = false } = {}) {
  const headers = {}
  try {
    const token = await window.Clerk?.session?.getToken(fresh ? { skipCache: true } : undefined)
    if (token) headers.Authorization = `Bearer ${token}`
    else if (fresh && window.Clerk?.session) throw new Error('Your sign-in could not be verified. Please sign in again before uploading.')
  } catch (error) {
    if (fresh && window.Clerk?.session) {
      const authError = new Error('Your sign-in could not be verified. Please sign in again before uploading.', { cause: error })
      authError.code = 'UPLOAD_AUTH_REQUIRED'
      throw authError
    }
  }
  try {
    headers['X-Request-ID'] = crypto.randomUUID()
  } catch {}
  return headers
}

export async function apiFetch(url, options = {}) {
  const authHeaders = await getAuthHeaders()
  const merged = { ...options, headers: { ...authHeaders, ...options.headers } }
  const isRead = !options.method || options.method.toUpperCase() === 'GET'
  const maxAttempts = isRead ? 3 : 1
  let lastErr
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    if (attempt > 0) await new Promise(r => setTimeout(r, attempt * 600))
    try {
      const res = await fetch(url, merged)
      if (isRead && !res.ok && res.status >= 500 && attempt < maxAttempts - 1) {
        lastErr = new Error(`HTTP ${res.status}`)
        continue
      }
      return res
    } catch (err) {
      if (err.name === 'AbortError') throw err
      lastErr = err
    }
  }
  throw lastErr
}

// Authenticated file download: a plain link or window.open() cannot carry the
// Authorization header, so signed-in users' files would 404.
export async function downloadFile(url, filename) {
  const res = await apiFetch(url)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const href = URL.createObjectURL(await res.blob())
  const link = document.createElement('a')
  link.href = href
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  setTimeout(() => URL.revokeObjectURL(href), 30000)
}

async function jsonApi(url, options = {}) {
  const res = await apiFetch(url, options)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res.json()
}

export async function uploadFile(file, onProgress, headerRow = null) {
  const form = new FormData()
  form.append('file', file)
  if (headerRow !== null) form.append('header_row', headerRow)
  const headers = await getAuthHeaders({ fresh: true })

  const res = await axios.post(`${BASE}/api/upload`, form, {
    headers,
    timeout: 600000,
    onUploadProgress: (e) => {
      if (onProgress && e.total) {
        onProgress(Math.round((e.loaded * 100) / e.total))
      }
    }
  })
  return res.data
}

export async function fetchDatasets({ limit = 20, offset = 0 } = {}) {
  const params = new URLSearchParams({ limit, offset })
  return jsonApi(`${BASE}/api/datasets?${params}`)
}

export async function fetchDataset(id) {
  return jsonApi(`${BASE}/api/datasets/${id}`)
}

export async function deleteDataset(id) {
  return jsonApi(`${BASE}/api/datasets/${id}`, { method: 'DELETE' })
}

export async function loadDemo() {
  return jsonApi(`${BASE}/api/demo`, { method: 'POST' })
}

export async function fetchConfig() {
  return jsonApi(`${BASE}/api/config`)
}
