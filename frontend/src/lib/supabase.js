import { createClient } from '@supabase/supabase-js'

const supabaseUrl = (process.env.NEXT_PUBLIC_SUPABASE_URL || '').trim()
const supabaseAnonKey = (process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY || '').trim()

export const isSupabaseConfigured = !!(supabaseUrl && supabaseAnonKey && !supabaseUrl.includes('your_supabase'))

if (!isSupabaseConfigured) {
    console.warn('⚠️ Supabase credentials missing. Set NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY in .env.local')
}

// Use a dummy URL to prevent createClient from crashing when not configured
export const supabase = createClient(
    isSupabaseConfigured ? supabaseUrl : 'https://placeholder.supabase.co',
    isSupabaseConfigured ? supabaseAnonKey : 'placeholder-key',
    {
        auth: {
            autoRefreshToken: true,
            persistSession: true,
            detectSessionInUrl: true,
        }
    }
)

// ── Auth helpers ──

export async function signUp(email, password, fullName) {
    const { data, error } = await supabase.auth.signUp({
        email,
        password,
        options: {
            data: { full_name: fullName }
        }
    })
    if (error) throw error
    return data
}

export async function signIn(email, password) {
    const { data, error } = await supabase.auth.signInWithPassword({
        email,
        password,
    })
    if (error) throw error
    return data
}

export async function signOut() {
    const { error } = await supabase.auth.signOut()
    if (error) throw error
}

export async function getUser() {
    const { data: { user } } = await supabase.auth.getUser()
    return user
}

export async function getSession() {
    const { data: { session } } = await supabase.auth.getSession()
    return session
}

// ── Project CRUD (Supabase DB with RLS) ──

export async function fetchUserProjects() {
    const { data, error } = await supabase
        .from('projects')
        .select('id, name, description, prompt, plan, file_list, created_at, updated_at')
        .order('created_at', { ascending: false })
    if (error) throw error
    return data || []
}

export async function fetchProject(projectId) {
    const { data, error } = await supabase
        .from('projects')
        .select('*')
        .eq('id', projectId)
        .single()
    if (error) throw error
    return data
}

export async function saveProject({ id, name, description, prompt, plan, files }) {
    const user = await getUser()
    if (!user) throw new Error('Not authenticated')

    const fileList = files ? Object.keys(files) : []

    const { data, error } = await supabase
        .from('projects')
        .upsert({
            id,
            user_id: user.id,
            name: name || 'Untitled',
            description: description || '',
            prompt: prompt || '',
            plan: plan || {},
            files: files || {},
            file_list: fileList,
            updated_at: new Date().toISOString(),
        }, { onConflict: 'id' })
        .select()
        .single()

    if (error) throw error
    return data
}

export async function deleteProjectFromDB(projectId) {
    const { error } = await supabase
        .from('projects')
        .delete()
        .eq('id', projectId)
    if (error) throw error
}
