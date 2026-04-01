"use client"

import { createContext, useContext, useEffect, useState } from 'react'
import { useRouter, usePathname } from 'next/navigation'
import { supabase, isSupabaseConfigured } from '@/lib/supabase'

const AuthContext = createContext({
    user: null,
    profile: null,
    loading: true,
    signOut: async () => {},
})

export function useAuth() {
    return useContext(AuthContext)
}

// Routes that don't require authentication
const PUBLIC_ROUTES = ['/', '/login', '/signup']

export default function AuthProvider({ children }) {
    const [user, setUser] = useState(null)
    const [profile, setProfile] = useState(null)
    const [loading, setLoading] = useState(true)
    const router = useRouter()
    const pathname = usePathname()

    useEffect(() => {
        // Skip auth if Supabase not configured
        if (!isSupabaseConfigured) {
            setLoading(false)
            return
        }

        // Get initial session
        const initAuth = async () => {
            try {
                const { data: { session } } = await supabase.auth.getSession()
                if (session?.user) {
                    setUser(session.user)
                    // Fetch profile
                    const { data: prof } = await supabase
                        .from('profiles')
                        .select('*')
                        .eq('id', session.user.id)
                        .single()
                    setProfile(prof)
                }
            } catch (err) {
                console.error('Auth init error:', err)
            } finally {
                setLoading(false)
            }
        }

        initAuth()

        // Listen for auth changes
        const { data: { subscription } } = supabase.auth.onAuthStateChange(
            async (event, session) => {
                if (session?.user) {
                    setUser(session.user)
                    const { data: prof } = await supabase
                        .from('profiles')
                        .select('*')
                        .eq('id', session.user.id)
                        .single()
                    setProfile(prof)
                } else {
                    setUser(null)
                    setProfile(null)
                }
                setLoading(false)
            }
        )

        return () => subscription.unsubscribe()
    }, [])

    // Route protection
    useEffect(() => {
        if (loading || !isSupabaseConfigured) return

        const isPublicRoute = PUBLIC_ROUTES.includes(pathname)

        if (!user && !isPublicRoute) {
            router.push('/login')
        }
    }, [user, loading, pathname, router])

    const handleSignOut = async () => {
        await supabase.auth.signOut()
        setUser(null)
        setProfile(null)
        router.push('/login')
    }

    return (
        <AuthContext.Provider value={{
            user,
            profile,
            loading,
            signOut: handleSignOut,
        }}>
            {children}
        </AuthContext.Provider>
    )
}
