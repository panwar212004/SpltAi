/**
 * Split AI - API Client
 * Backend API calls (generation, chat, preview) + Supabase for projects
 */

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

// ── Headers helper (adds auth token if available) ──
async function getHeaders() {
    const headers = { 'Content-Type': 'application/json' }
    try {
        const { supabase } = await import('@/lib/supabase')
        const { data: { session } } = await supabase.auth.getSession()
        if (session?.access_token) {
            headers['Authorization'] = `Bearer ${session.access_token}`
        }
    } catch {}
    return headers
}

/** Generate a project plan */
export async function generatePlan(prompt, imageBase64 = null) {
    const body = { prompt }
    if (imageBase64) body.image = imageBase64

    const res = await fetch(`${API_BASE}/api/plan`, {
        method: 'POST',
        headers: await getHeaders(),
        body: JSON.stringify(body)
    })
    if (!res.ok) {
        const err = await res.json()
        throw new Error(err.error || 'Plan generation failed')
    }
    return res.json()
}

/** Generate code via SSE streaming */
export async function generateCode(prompt, plan, onEvent) {
    const res = await fetch(`${API_BASE}/api/generate`, {
        method: 'POST',
        headers: await getHeaders(),
        body: JSON.stringify({ prompt, plan })
    })
    if (!res.ok) {
        const err = await res.json()
        throw new Error(err.error || 'Code generation failed')
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() || ''

        for (const line of lines) {
            if (line.startsWith('data: ')) {
                const data = line.slice(6).trim()
                if (data === '[DONE]') { onEvent({ type: 'done' }); return }
                try { onEvent(JSON.parse(data)) } catch (e) { /* skip */ }
            }
        }
    }
}

/** Get generated files from backend session */
export async function getFiles() {
    const res = await fetch(`${API_BASE}/api/files`)
    if (!res.ok) throw new Error('Failed to fetch files')
    return (await res.json()).files
}

/** Chat with AI */
export async function chatWithAI(message, history = []) {
    const res = await fetch(`${API_BASE}/api/chat`, {
        method: 'POST',
        headers: await getHeaders(),
        body: JSON.stringify({ message, history })
    })
    if (!res.ok) throw new Error('Chat failed')
    return res.json()
}

/** Get preview URL for iframe */
export function getPreviewUrl() {
    return `${API_BASE}/api/preview/index.html`
}

/** Get current backend session (for refresh recovery) */
export async function getBackendSession() {
    try {
        const res = await fetch(`${API_BASE}/api/session`)
        if (!res.ok) return null
        return res.json()
    } catch { return null }
}

/** Reset backend session */
export async function resetSession() {
    await fetch(`${API_BASE}/api/reset`, { method: 'POST' })
}

/** Health check */
export async function healthCheck() {
    try {
        const res = await fetch(`${API_BASE}/`)
        return res.json()
    } catch { return null }
}

/** Enhance a simple prompt into a detailed one */
export async function enhancePrompt(prompt) {
    try {
        const res = await fetch(`${API_BASE}/api/enhance-prompt`, {
            method: 'POST',
            headers: await getHeaders(),
            body: JSON.stringify({ prompt })
        })
        if (!res.ok) return prompt
        const data = await res.json()
        return data.enhanced || prompt
    } catch { return prompt }
}

/** Save file to backend (from code editor) */
export async function saveFileToBackend(filename, content) {
    try {
        await fetch(`${API_BASE}/api/save-file`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename, content })
        })
    } catch {}
}
