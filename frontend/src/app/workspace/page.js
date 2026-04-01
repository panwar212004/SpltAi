"use client"

import Link from 'next/link'
import { useState, useRef, useEffect, useCallback, Suspense } from 'react'
import { useSearchParams } from 'next/navigation'
import {
    Folder, ChevronDown, ChevronRight,
    Mic, MicOff, MoreHorizontal, RefreshCw, X, Plus, ExternalLink,
    FolderOpen, Send, Paperclip, Eye, Loader2, CheckCircle2,
    Circle, Play, Settings, AlertCircle, ImageIcon, LogOut
} from 'lucide-react'
import { generatePlan, generateCode, chatWithAI, getPreviewUrl, healthCheck, getFiles, getBackendSession, enhancePrompt, saveFileToBackend } from '@/lib/api'
import { useAuth } from '@/components/AuthProvider'
import { saveProject, fetchProject } from '@/lib/supabase'

// ─── Syntax Highlighting ──
function highlightCode(code) {
    const lines = code.split('\n')
    const keywords = ['import', 'export', 'default', 'function', 'return', 'const', 'let', 'var', 'if', 'else', 'from', 'class', 'extends', 'async', 'await', 'try', 'catch', 'new', 'true', 'false', 'null', 'for', 'while']
    return lines.map((line, idx) => {
        let result = ''
        let i = 0
        while (i < line.length) {
            if (line[i] === '"' || line[i] === "'" || line[i] === '`') {
                const q = line[i]; let e = i + 1
                while (e < line.length && line[e] !== q) { if (line[e] === '\\') e++; e++ }
                const s = line.substring(i, e + 1).replace(/</g, '&lt;').replace(/>/g, '&gt;')
                result += `<span style="color:#fcd34d">${s}</span>`; i = e + 1; continue
            }
            if (line.substring(i, i + 2) === '//') {
                result += `<span style="color:#6b7280">${line.substring(i).replace(/</g, '&lt;').replace(/>/g, '&gt;')}</span>`; break
            }
            if (line[i] === '<') {
                let e = i + 1; const cl = line[e] === '/'; if (cl) e++; let ts = e
                while (e < line.length && /[\w.-]/.test(line[e])) e++
                const tn = line.substring(ts, e)
                if (tn) { result += `<span style="color:#9ca3af">${cl ? '&lt;/' : '&lt;'}</span><span style="color:#22d3ee">${tn}</span>`; i = e; continue }
            }
            if (line[i] === '>') { result += `<span style="color:#9ca3af">&gt;</span>`; i++; continue }
            if (line.substring(i, i + 2) === '/>') { result += `<span style="color:#9ca3af">/&gt;</span>`; i += 2; continue }
            if (/[a-zA-Z_]/.test(line[i])) {
                let e = i; while (e < line.length && /[\w]/.test(line[e])) e++
                const w = line.substring(i, e)
                if (keywords.includes(w)) result += `<span style="color:#c084fc">${w}</span>`
                else if (/^[A-Z]/.test(w)) result += `<span style="color:#22d3ee">${w}</span>`
                else result += w
                i = e; continue
            }
            if (line[i] === '<') result += '&lt;'; else if (line[i] === '>') result += '&gt;'; else result += line[i]
            i++
        }
        return { num: idx + 1, content: result || '&nbsp;' }
    })
}

function getFileIcon(f) {
    if (!f) return '📄'
    if (f.endsWith('.html')) return '🌐'
    if (f.endsWith('.css')) return '🎨'
    if (f.endsWith('.js')) return '⚡'
    return '📄'
}

function WorkspaceContent() {
    const searchParams = useSearchParams()
    const projectIdFromUrl = searchParams.get('project')

    // ── State ──
    const [files, setFiles] = useState({})
    const [activeFile, setActiveFile] = useState(null)
    const [openTabs, setOpenTabs] = useState([])
    const [status, setStatus] = useState('idle')
    const [statusMessage, setStatusMessage] = useState('')
    const [plan, setPlan] = useState(null)
    const [completedTasks, setCompletedTasks] = useState(new Set())
    const [messages, setMessages] = useState([
        { role: 'ai', text: "Hi! I'm Split AI. Describe the website you want to build, and I'll create it for you.", tags: ['Ready'] }
    ])
    const [chatInput, setChatInput] = useState('')
    const [isListening, setIsListening] = useState(false)
    const [transcript, setTranscript] = useState('')
    const recognitionRef = useRef(null)
    const [activePanel, setActivePanel] = useState('code')
    const [serverInfo, setServerInfo] = useState(null)
    const [userPrompt, setUserPrompt] = useState('')
    const [uploadedImage, setUploadedImage] = useState(null)
    const [imagePreview, setImagePreview] = useState(null)
    const fileInputRef = useRef(null)
    const chatEndRef = useRef(null)
    const [currentProjectId, setCurrentProjectId] = useState(null)

    const { user, profile, signOut } = useAuth()

    // ── Check backend + load project on mount ──
    const [savedSession, setSavedSession] = useState(null)

    const handleNewProject = async () => {
        try { await fetch((process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000') + '/api/reset', { method: 'POST' }) } catch(e) {}
        setFiles({})
        setPlan(null)
        setUserPrompt('')
        setStatus('idle')
        setStatusMessage('')
        setOpenTabs([])
        setActiveFile('')
        setSavedSession(null)
        setCurrentProjectId(null)
        setMessages([{ role: 'ai', text: "Hi! I'm Split AI. Describe the website you want to build, and I'll create it for you.", tags: ['Ready'] }])
    }

    const handleRestoreProject = (session) => {
        setFiles(session.files)
        setPlan(session.plan)
        setUserPrompt(session.prompt || '')
        setStatus('complete')
        setStatusMessage('Project restored')
        const fnames = Object.keys(session.files)
        setOpenTabs(fnames)
        setActiveFile(fnames[0])
        setSavedSession(null)
        setMessages(prev => [...prev, { role: 'ai', text: 'Previous project restored. Ask me to make changes or describe a new project.', tags: ['Restored'] }])
    }

    // Load project from Supabase if ?project= query param
    useEffect(() => {
        if (projectIdFromUrl && user) {
            setMessages(prev => [...prev, { role: 'ai', text: 'Loading project...', tags: ['Loading'] }])
            fetchProject(projectIdFromUrl)
                .then(project => {
                    if (project) {
                        setCurrentProjectId(project.id)
                        setPlan(project.plan || null)
                        setUserPrompt(project.prompt || '')

                        const projectFiles = project.files || {}
                        setFiles(projectFiles)
                        setStatus(Object.keys(projectFiles).length > 0 ? 'complete' : 'idle')
                        setStatusMessage(Object.keys(projectFiles).length > 0 ? 'Project loaded' : '')

                        const fnames = Object.keys(projectFiles)
                        setOpenTabs(fnames)
                        if (fnames.length > 0) setActiveFile(fnames[0])

                        // Also push files to backend for preview
                        Object.entries(projectFiles).forEach(([fname, content]) => {
                            saveFileToBackend(fname, content)
                        })

                        setMessages(prev => [...prev, {
                            role: 'ai',
                            text: `Project "${project.name}" loaded. ${fnames.length} files ready. Click "Run" to preview or ask me to make changes.`,
                            tags: ['Loaded']
                        }])
                    }
                })
                .catch(err => {
                    console.error('Failed to load project:', err)
                    setMessages(prev => [...prev, { role: 'ai', text: `Could not load project: ${err.message}`, tags: ['Error'] }])
                })
        }
    }, [projectIdFromUrl, user])

    useEffect(() => {
        healthCheck().then(info => {
            setServerInfo(info)
            if (info?.status === 'ok' && !projectIdFromUrl) {
                getBackendSession().then(session => {
                    if (session?.hasProject && session.files && Object.keys(session.files).length > 0) {
                        setSavedSession(session)
                        setMessages(prev => [...prev, { role: 'ai', text: `Found previous project: "${session.plan?.projectName || 'Untitled'}". Would you like to continue or start fresh?`, tags: ['Session'] }])
                    }
                })
            }
        })
    }, [projectIdFromUrl])

    // Auto scroll chat
    useEffect(() => { chatEndRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages])

    // ── Save project to Supabase ──
    const saveProjectToSupabase = async (projectFiles, projectPlan, prompt) => {
        if (!user) return
        try {
            const pid = currentProjectId || `proj_${Date.now()}`
            setCurrentProjectId(pid)
            await saveProject({
                id: pid,
                name: projectPlan?.projectName || 'Untitled',
                description: projectPlan?.description || '',
                prompt: prompt || '',
                plan: projectPlan,
                files: projectFiles,
            })
        } catch (err) {
            console.error('Failed to save project to Supabase:', err)
        }
    }

    // ── Image upload ──
    const handleImageUpload = (e) => {
        const file = e.target.files[0]
        if (!file) return
        setUploadedImage(file)
        const reader = new FileReader()
        reader.onloadend = () => setImagePreview(reader.result)
        reader.readAsDataURL(file)
    }
    const removeImage = () => { setUploadedImage(null); setImagePreview(null); if (fileInputRef.current) fileInputRef.current.value = '' }

    // ── File tabs ──
    const openFile = (fname) => { setActiveFile(fname); if (!openTabs.includes(fname)) setOpenTabs(p => [...p, fname]); setActivePanel('code') }
    const closeTab = (fname, e) => {
        e.stopPropagation()
        const t = openTabs.filter(x => x !== fname)
        setOpenTabs(t)
        if (activeFile === fname) setActiveFile(t.length > 0 ? t[t.length - 1] : null)
    }

    // ── Voice Recognition ──
    const toggleListening = useCallback(() => {
        if (typeof window === 'undefined') return
        const SR = window.SpeechRecognition || window.webkitSpeechRecognition
        if (!SR) {
            setMessages(prev => [...prev, { role: 'ai', text: 'Speech recognition is not supported in this browser. Please use Chrome.', tags: ['Error'] }])
            return
        }
        if (isListening) {
            recognitionRef.current?.stop()
            setIsListening(false)
        } else {
            const rec = new SR()
            rec.continuous = true
            rec.interimResults = true
            rec.lang = 'en-US'
            rec.onresult = (event) => {
                let final = '', interim = ''
                for (let i = 0; i < event.results.length; i++) {
                    if (event.results[i].isFinal) final += event.results[i][0].transcript
                    else interim += event.results[i][0].transcript
                }
                setTranscript(final || interim)
            }
            rec.onerror = (e) => { console.error('Speech error:', e); setIsListening(false) }
            rec.onend = () => setIsListening(false)
            recognitionRef.current = rec
            rec.start()
            setIsListening(true)
            setTranscript('')
        }
    }, [isListening])

    // ── Submit (text, voice, or transcript confirm) ──
    const handleSubmit = async (text = null) => {
        const prompt = text || chatInput || transcript
        if (!prompt.trim()) return

        setUserPrompt(prompt)
        setChatInput('')
        setTranscript('')
        if (isListening) { recognitionRef.current?.stop(); setIsListening(false) }

        setMessages(prev => [...prev, { role: 'user', text: prompt, imagePreview }])

        // Chat modification if project exists
        if (status === 'complete' && Object.keys(files).length > 0) {
            setMessages(prev => [...prev, { role: 'ai', text: 'Processing your request...', tags: ['Thinking'] }])
            try {
                const res = await chatWithAI(prompt, messages)
                if (res.type === 'modification' && res.files) {
                    const updatedFiles = { ...files, ...res.files }
                    setFiles(updatedFiles)
                    Object.keys(res.files).forEach(f => { if (!openTabs.includes(f)) setOpenTabs(prev => [...prev, f]) })
                    // Save updated project to Supabase
                    await saveProjectToSupabase(updatedFiles, plan, userPrompt)
                }
                setMessages(prev => [...prev, { role: 'ai', text: res.message || 'Done!', tags: [res.type === 'modification' ? 'Modified' : 'Answer'] }])
            } catch (err) {
                setMessages(prev => [...prev, { role: 'ai', text: `Error: ${err.message}`, tags: ['Error'] }])
            }
            return
        }

        // Generate plan
        setStatus('planning')
        setStatusMessage('Analyzing your request...')
        setMessages(prev => [...prev, { role: 'ai', text: "Analyzing your request and creating a plan...", tags: ['Planning'] }])

        try {
            let imgB64 = null
            if (imagePreview) imgB64 = imagePreview.split(',')[1]

            // Enhance the prompt first
            setStatusMessage('Enhancing your prompt...')
            const enhanced = await enhancePrompt(prompt)
            if (enhanced !== prompt) {
                setMessages(prev => [...prev, { role: 'ai', text: `Enhanced: "${enhanced.substring(0, 120)}..."`, tags: ['Enhanced'] }])
            }

            const { plan: genPlan } = await generatePlan(enhanced, imgB64)
            setPlan(genPlan)
            setStatus('plan_ready')
            setStatusMessage('Plan ready!')
            setActivePanel('plan')
            removeImage()
            setMessages(prev => [...prev, {
                role: 'ai',
                text: `Plan created for "${genPlan.projectName}". Review it and click "Proceed to Build".`,
                tags: ['Plan Ready']
            }])
        } catch (err) {
            setStatus('error')
            setStatusMessage(err.message)
            setMessages(prev => [...prev, { role: 'ai', text: `Error: ${err.message}. Is the backend running?`, tags: ['Error'] }])
        }
    }

    // ── Proceed to Build ──
    const handleProceedToBuild = async () => {
        if (!plan || !userPrompt) return
        setStatus('generating')
        setStatusMessage('Starting code generation...')
        setActivePanel('code')
        setCompletedTasks(new Set())
        setMessages(prev => [...prev, { role: 'ai', text: 'Generating your code now...', tags: ['Generating'] }])

        try {
            let generatedFiles = {}
            await generateCode(userPrompt, plan, (event) => {
                switch (event.type) {
                    case 'status': setStatusMessage(event.message); break
                    case 'file_start':
                        setFiles(prev => ({ ...prev, [event.filename]: '' }))
                        setOpenTabs(prev => prev.includes(event.filename) ? prev : [...prev, event.filename])
                        setActiveFile(event.filename)
                        break
                    case 'code_chunk':
                        if (event.filename) {
                            setFiles(prev => {
                                const updated = { ...prev, [event.filename]: (prev[event.filename] || '') + event.content }
                                generatedFiles = updated
                                return updated
                            })
                        }
                        break
                    case 'plan_task_complete':
                        setCompletedTasks(prev => new Set([...prev, event.taskIndex]))
                        break
                    case 'done':
                        setStatus('complete')
                        setStatusMessage('Generation complete!')
                        // Save to Supabase
                        saveProjectToSupabase(generatedFiles, plan, userPrompt)
                        setMessages(prev => [...prev, {
                            role: 'ai', text: 'Your website is ready! Click "Run" to preview, or ask me to make changes.', tags: ['Complete']
                        }])
                        break
                    case 'error':
                        setStatus('error'); setStatusMessage(event.message)
                        break
                }
            })
        } catch (err) {
            setStatus('error'); setStatusMessage(err.message)
            setMessages(prev => [...prev, { role: 'ai', text: `Error: ${err.message}`, tags: ['Error'] }])
        }
    }

    // ── Preview ──
    const handlePreview = () => { setActivePanel('preview') }

    // ── File tree ──
    const fileTree = Object.keys(files).length > 0 ? [{
        name: plan?.projectName || 'Project', type: 'folder', expanded: true,
        children: Object.keys(files).map(f => ({ name: f, type: 'file', path: f }))
    }] : []

    const renderFileTree = (items, depth = 0) => items.map((item, idx) => (
        <div key={idx}>
            <div
                className={`flex items-center gap-2 py-1.5 px-2 hover:bg-white/5 cursor-pointer text-sm ${item.type === 'file' && activeFile === item.path ? 'bg-blue-600/20 text-blue-400' : 'text-gray-300'}`}
                style={{ paddingLeft: `${depth * 12 + 8}px` }}
                onClick={() => item.type === 'file' && openFile(item.path)}
            >
                {item.type === 'folder' ? (
                    <>{item.expanded ? <ChevronDown className="w-4 h-4 text-gray-500" /> : <ChevronRight className="w-4 h-4 text-gray-500" />}
                    {item.expanded ? <FolderOpen className="w-4 h-4 text-yellow-500" /> : <Folder className="w-4 h-4 text-yellow-500" />}</>
                ) : (<><span className="w-4" /><span className="text-sm">{getFileIcon(item.name)}</span></>)}
                <span>{item.name}</span>
            </div>
            {item.type === 'folder' && item.expanded && item.children && renderFileTree(item.children, depth + 1)}
        </div>
    ))

    const currentCode = activeFile ? (files[activeFile] || '') : ''
    const highlightedCode = currentCode ? highlightCode(currentCode) : []

    const getStatusColor = () => {
        switch (status) {
            case 'planning': return 'bg-yellow-500'
            case 'plan_ready': return 'bg-blue-500'
            case 'generating': return 'bg-orange-500'
            case 'complete': return 'bg-emerald-500'
            case 'error': return 'bg-red-500'
            default: return 'bg-[#0d419d]'
        }
    }

    const isBackendReady = serverInfo?.status === 'ok'
    const modelInfo = serverInfo?.primary_model || 'Connecting...'

    const getUserInitial = () => {
        const name = profile?.full_name || user?.user_metadata?.full_name || user?.email || 'U'
        return name[0].toUpperCase()
    }

    const apiBase = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

    return (
        <div className="h-screen bg-[#0d1117] flex flex-col overflow-hidden">
            {/* ── Header ── */}
            <header className="h-12 bg-[#161b22] border-b border-[#30363d] flex items-center justify-between px-4 flex-shrink-0">
                <div className="flex items-center gap-3">
                    <Link href="/"><div className="w-7 h-7 rounded-lg bg-gradient-to-br from-blue-500 to-purple-600 flex items-center justify-center"><span className="text-white text-xs font-bold">AI</span></div></Link>
                    <span className="font-semibold text-white text-sm">Split AI</span>
                    <span className="text-gray-600 text-xs">•</span>
                    <span className="text-gray-400 text-xs">{plan?.projectName || 'New Project'}</span>
                </div>
                <div className="flex items-center gap-3">
                    <div className={`flex items-center gap-1.5 text-xs ${isBackendReady ? 'text-emerald-400' : 'text-red-400'}`}>
                        <span className={`w-2 h-2 rounded-full ${isBackendReady ? 'bg-emerald-500' : 'bg-red-500'}`} />
                        {isBackendReady ? modelInfo : 'Backend offline'}
                    </div>
                    {status === 'complete' && (
                        <>
                        <button onClick={handlePreview}
                            className="flex items-center gap-2 bg-gradient-to-r from-emerald-500 to-teal-500 text-white text-xs font-medium px-4 py-1.5 rounded-lg hover:opacity-90">
                            <Eye className="w-3.5 h-3.5" /> Run
                        </button>
                        <button onClick={() => window.open(`${apiBase}/api/preview/index.html`, '_blank')}
                            className="flex items-center gap-1.5 text-gray-400 hover:text-white text-xs font-medium px-2 py-1.5 rounded-lg hover:bg-[#30363d] transition-all"
                            title="Open preview in new tab">
                            <ExternalLink className="w-3.5 h-3.5" />
                        </button>
                        </>
                    )}
                    <button onClick={handleNewProject}
                        className="flex items-center gap-1.5 text-gray-400 hover:text-white text-xs font-medium px-2 py-1.5 rounded-lg hover:bg-[#30363d] transition-all"
                        title="Start a new project">
                        <Plus className="w-3.5 h-3.5" /> New
                    </button>
                    <Link href="/dashboard"><div className="w-8 h-8 rounded-full bg-gradient-to-br from-orange-400 to-pink-500 flex items-center justify-center"><span className="text-white text-xs font-bold">{getUserInitial()}</span></div></Link>
                </div>
            </header>

            {/* ── Main ── */}
            <div className="flex-1 flex overflow-hidden">
                {/* Left - File Explorer */}
                <aside className="w-56 bg-[#0d1117] border-r border-[#30363d] flex flex-col flex-shrink-0">
                    <div className="px-4 py-3 flex items-center justify-between">
                        <span className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Explorer</span>
                        <button onClick={() => getFiles().then(f => { const nf = {}; Object.values(f).forEach(x => { nf[x.name] = x.content }); setFiles(prev => ({ ...prev, ...nf })) })} className="text-gray-500 hover:text-white"><RefreshCw className="w-3.5 h-3.5" /></button>
                    </div>
                    <div className="flex-1 overflow-y-auto">
                        {fileTree.length > 0 ? renderFileTree(fileTree) : (
                            <div className="px-4 py-8 text-center"><div className="text-2xl mb-2">⚡</div><p className="text-gray-500 text-xs">Describe your project to generate files</p></div>
                        )}
                    </div>
                    <div className="p-3 border-t border-[#30363d]">
                        <button className="flex items-center gap-2 text-sm text-gray-400 hover:text-white w-full px-2 py-1.5 hover:bg-white/5 rounded"><Settings className="w-4 h-4" />Settings</button>
                    </div>
                </aside>

                {/* Center - Code/Plan/Preview */}
                <main className="flex-1 flex flex-col bg-[#0d1117] overflow-hidden">
                    {/* Tabs */}
                    {(openTabs.length > 0 || plan || activePanel === 'preview') && (
                        <div className="flex bg-[#161b22] border-b border-[#30363d]">
                            {openTabs.map(tab => {
                                const isActive = tab === activeFile && activePanel === 'code'
                                return (
                                    <div key={tab} onClick={() => { setActiveFile(tab); setActivePanel('code') }}
                                        className={`flex items-center gap-2 px-4 py-2 text-xs cursor-pointer border-r border-[#30363d] ${isActive ? 'bg-[#0d1117] text-white border-t-2 border-t-blue-500' : 'text-gray-400 hover:text-white hover:bg-white/5'}`}>
                                        <span className="text-sm">{getFileIcon(tab)}</span>{tab}
                                        <button onClick={(e) => closeTab(tab, e)} className="ml-1 hover:bg-white/10 rounded p-0.5"><X className="w-3 h-3" /></button>
                                    </div>
                                )
                            })}
                            {plan && (
                                <div onClick={() => setActivePanel('plan')}
                                    className={`flex items-center gap-2 px-4 py-2 text-xs cursor-pointer border-r border-[#30363d] ${activePanel === 'plan' ? 'bg-[#0d1117] text-white border-t-2 border-t-purple-500' : 'text-gray-400 hover:text-white hover:bg-white/5'}`}>
                                    📋 Plan
                                </div>
                            )}
                            {status === 'complete' && (
                                <div onClick={() => setActivePanel('preview')}
                                    className={`flex items-center gap-2 px-4 py-2 text-xs cursor-pointer border-r border-[#30363d] ${activePanel === 'preview' ? 'bg-[#0d1117] text-white border-t-2 border-t-emerald-500' : 'text-gray-400 hover:text-white hover:bg-white/5'}`}>
                                    <Eye className="w-3.5 h-3.5" /> Preview
                                </div>
                            )}
                        </div>
                    )}

                    <div className="flex-1 overflow-auto">
                        {/* Plan View */}
                        {activePanel === 'plan' && plan && (
                            <div className="p-6 max-w-3xl mx-auto">
                                <div className="flex items-center justify-between mb-2">
                                    <h2 className="text-2xl font-bold text-white">📋 {plan.projectName || 'Project Plan'}</h2>
                                    <div className="flex gap-3">
                                        <button onClick={() => { setPlan(null); setStatus('idle'); setActivePanel('code') }}
                                            className="px-4 py-2 text-sm text-gray-400 bg-[#21262d] rounded-lg hover:bg-[#30363d]">Cancel</button>
                                        {status === 'plan_ready' && (
                                            <button onClick={handleProceedToBuild}
                                                className="px-5 py-2 text-sm font-medium bg-red-600 text-white rounded-lg hover:bg-red-500 flex items-center gap-2">
                                                <Play className="w-4 h-4" /> Proceed to Build
                                            </button>
                                        )}
                                    </div>
                                </div>
                                {plan.description && <p className="text-gray-400 text-sm mb-6">{plan.description}</p>}
                                <div className="space-y-3">
                                    {plan.tasks?.map((task, idx) => (
                                        <div key={idx} className="flex items-center gap-3 p-4 bg-[#161b22] rounded-lg border border-[#30363d]">
                                            {completedTasks.has(idx) ? <CheckCircle2 className="w-5 h-5 text-emerald-500 flex-shrink-0" />
                                                : status === 'generating' ? <Loader2 className="w-5 h-5 text-blue-400 flex-shrink-0 animate-spin" />
                                                : <Circle className="w-5 h-5 text-gray-600 flex-shrink-0" />}
                                            <span className={`text-sm ${completedTasks.has(idx) ? 'text-gray-400 line-through' : 'text-gray-300'}`}>{task}</span>
                                        </div>
                                    ))}
                                </div>
                                {plan.files && (
                                    <div className="mt-6">
                                        <h3 className="text-sm font-semibold text-gray-400 mb-3">Files to generate:</h3>
                                        <div className="flex gap-2 flex-wrap">
                                            {plan.files.map((f, i) => (
                                                <span key={i} className="px-3 py-1.5 bg-[#21262d] border border-[#30363d] rounded-lg text-xs text-gray-300 flex items-center gap-2">
                                                    {getFileIcon(typeof f === 'string' ? f : f.name)}
                                                    {typeof f === 'string' ? f : f.name}
                                                </span>
                                            ))}
                                        </div>
                                    </div>
                                )}
                            </div>
                        )}

                        {/* Code Editor */}
                        {activePanel === 'code' && activeFile && (
                            <div className="font-mono text-sm h-full flex">
                                <div className="w-12 text-right pr-3 text-gray-600 select-none flex-shrink-0 py-1 bg-[#0d1117] overflow-hidden" style={{lineHeight: '1.5rem'}}>
                                    {currentCode.split('\n').map((_, i) => (
                                        <div key={i} className="py-0">{i + 1}</div>
                                    ))}
                                </div>
                                <textarea
                                    value={currentCode}
                                    onChange={(e) => {
                                        const updated = { ...files, [activeFile]: e.target.value }
                                        setFiles(updated)
                                        saveFileToBackend(activeFile, e.target.value)
                                    }}
                                    className="flex-1 bg-transparent text-gray-300 resize-none outline-none py-1 px-2 leading-6"
                                    style={{ fontFamily: 'ui-monospace, SFMono-Regular, SF Mono, Menlo, Consolas, monospace', fontSize: '0.8125rem', lineHeight: '1.5rem', tabSize: 2 }}
                                    spellCheck={false}
                                />
                                {status === 'generating' && (
                                    <div className="absolute bottom-4 right-4 flex items-center gap-2 px-3 py-1.5 bg-blue-600/20 rounded-lg border border-blue-500/30">
                                        <Loader2 className="w-4 h-4 animate-spin text-blue-400" /><span className="text-xs text-blue-400">Generating...</span>
                                    </div>
                                )}
                            </div>
                        )}

                        {/* Empty */}
                        {activePanel === 'code' && !activeFile && (
                            <div className="h-full flex flex-col items-center justify-center text-gray-500">
                                <div className="text-4xl mb-4">⚡</div>
                                <p className="text-sm">Describe your project to start building</p>
                            </div>
                        )}

                        {/* Preview */}
                        {activePanel === 'preview' && (
                            <div className="h-full bg-white">
                                <iframe src={getPreviewUrl()} className="w-full h-full border-0" title="Preview" />
                            </div>
                        )}
                    </div>

                    {/* Status Bar */}
                    <div className={`h-7 ${getStatusColor()} flex items-center justify-between px-4 text-xs text-white flex-shrink-0 transition-colors`}>
                        <div className="flex items-center gap-4">
                            {(status === 'generating' || status === 'planning') && <span className="flex items-center gap-1.5"><Loader2 className="w-3 h-3 animate-spin" />{statusMessage}</span>}
                            {status === 'complete' && <span className="flex items-center gap-1.5"><CheckCircle2 className="w-3 h-3" />{statusMessage}</span>}
                            {status === 'plan_ready' && <span>● Plan Ready — click Proceed to Build</span>}
                            {status === 'idle' && <span>● Ready</span>}
                            {status === 'error' && <span className="flex items-center gap-1.5"><AlertCircle className="w-3 h-3" />{statusMessage}</span>}
                        </div>
                        <div className="flex items-center gap-4">
                            {activeFile && <span>{activeFile.split('.').pop().toUpperCase()}</span>}
                            <span>UTF-8</span>
                        </div>
                    </div>
                </main>

                {/* Right - AI Chat */}
                <aside className="w-80 bg-[#0d1117] border-l border-[#30363d] flex flex-col flex-shrink-0">
                    <div className="px-4 py-3 flex items-center justify-between border-b border-[#30363d]">
                        <div className="flex items-center gap-2">
                            <span className={`w-2 h-2 rounded-full ${isBackendReady ? 'bg-emerald-500 animate-pulse' : 'bg-red-500'}`} />
                            <span className="font-medium text-white text-sm">AI Assistant</span>
                        </div>
                        <button className="text-gray-500 hover:text-white"><MoreHorizontal className="w-4 h-4" /></button>
                    </div>

                    {/* Voice + Upload */}
                    <div className="flex flex-col items-center py-5 px-4 border-b border-[#30363d]">
                        <button onClick={toggleListening} disabled={status === 'planning' || status === 'generating'}
                            className={`w-16 h-16 rounded-full flex items-center justify-center mb-3 transition-all ${isListening ? 'bg-blue-600 shadow-lg shadow-blue-600/30 animate-pulse' : 'bg-[#21262d] hover:bg-[#30363d]'} ${(status === 'planning' || status === 'generating') ? 'opacity-50' : ''}`}>
                            {isListening ? <Mic className="w-7 h-7 text-white" /> : <MicOff className="w-7 h-7 text-gray-400" />}
                        </button>
                        <span className={`text-xs font-medium ${isListening ? 'text-blue-400' : 'text-gray-500'}`}>
                            {isListening ? 'Listening... (click to stop)' : 'Click to speak'}
                        </span>

                        {isListening && (
                            <div className="flex items-end gap-1 mt-3 h-6">
                                {[...Array(5)].map((_, i) => (
                                    <div key={i} className="w-1 bg-blue-500 rounded-full animate-pulse" style={{ height: `${Math.random() * 20 + 6}px`, animationDelay: `${i * 0.15}s` }} />
                                ))}
                            </div>
                        )}

                        {/* Transcript */}
                        {transcript && (
                            <div className="mt-3 w-full">
                                <div className="p-3 bg-[#21262d] rounded-xl">
                                    <p className="text-gray-300 text-xs mb-2">&quot;{transcript}&quot;</p>
                                    <button onClick={() => handleSubmit(transcript)}
                                        className="w-full py-1.5 bg-blue-600 text-white text-xs rounded-lg hover:bg-blue-500">
                                        ✓ Send this message
                                    </button>
                                </div>
                            </div>
                        )}

                        {/* Upload */}
                        <div className="flex gap-2 mt-3">
                            <button onClick={() => fileInputRef.current?.click()}
                                className="flex items-center gap-1.5 text-xs text-gray-500 hover:text-gray-300 bg-[#21262d] px-3 py-1.5 rounded-lg hover:bg-[#30363d]">
                                <ImageIcon className="w-3.5 h-3.5" /> Upload Design
                            </button>
                        </div>
                        <input ref={fileInputRef} type="file" accept="image/*" onChange={handleImageUpload} className="hidden" />

                        {imagePreview && (
                            <div className="mt-3 relative">
                                <img src={imagePreview} alt="Upload" className="w-20 h-20 object-cover rounded-lg border border-[#30363d]" />
                                <button onClick={removeImage} className="absolute -top-2 -right-2 w-5 h-5 bg-red-500 rounded-full flex items-center justify-center"><X className="w-3 h-3 text-white" /></button>
                            </div>
                        )}
                    </div>

                    {/* Messages */}
                    <div className="flex-1 overflow-y-auto px-4 py-4 space-y-4">
                        {messages.map((msg, idx) => (
                            <div key={idx} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                                <div className="max-w-[90%]">
                                    <div className={`flex items-center gap-2 mb-1 ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                                        {msg.role === 'user' ? (
                                            <><span className="text-xs text-gray-500">You</span><div className="w-5 h-5 rounded-full bg-blue-600 flex items-center justify-center"><span className="text-[10px]">👤</span></div></>
                                        ) : (
                                            <><div className="w-5 h-5 rounded-full bg-emerald-500 flex items-center justify-center"><span className="text-[10px]">🤖</span></div><span className="text-xs text-gray-500">AI</span></>
                                        )}
                                    </div>
                                    <div className={`rounded-2xl px-4 py-3 ${msg.role === 'user' ? 'bg-blue-600 text-white' : 'bg-[#21262d] text-gray-300'}`}>
                                        {msg.imagePreview && <img src={msg.imagePreview} alt="Uploaded" className="w-16 h-16 object-cover rounded-lg mb-2" />}
                                        <p className="text-sm">{msg.text}</p>
                                        {msg.tags && <div className="flex gap-2 mt-2 flex-wrap">{msg.tags.map(t => <span key={t} className="px-2 py-0.5 bg-blue-500/20 text-blue-400 text-xs rounded">{t}</span>)}</div>}
                                        {msg.tags?.includes('Session') && savedSession && (
                                            <div className="flex gap-2 mt-3">
                                                <button onClick={() => handleRestoreProject(savedSession)} className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-medium rounded-lg transition-all">Continue Previous</button>
                                                <button onClick={handleNewProject} className="px-3 py-1.5 bg-gray-700 hover:bg-gray-600 text-white text-xs font-medium rounded-lg transition-all">New Project</button>
                                            </div>
                                        )}
                                    </div>
                                </div>
                            </div>
                        ))}
                        <div ref={chatEndRef} />
                    </div>

                    {/* Text Input */}
                    <div className="p-3 border-t border-[#30363d]">
                        <div className="flex items-center gap-2 bg-[#21262d] rounded-xl px-3 py-2">
                            <input type="text" value={chatInput} onChange={e => setChatInput(e.target.value)}
                                onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleSubmit(chatInput) } }}
                                placeholder={status === 'complete' ? 'Ask to modify...' : 'Describe your website...'}
                                className="flex-1 bg-transparent text-sm text-white placeholder-gray-500 outline-none"
                                disabled={status === 'planning' || status === 'generating'} />
                            <button onClick={() => handleSubmit(chatInput)}
                                disabled={!chatInput.trim() || status === 'planning' || status === 'generating'}
                                className="p-1.5 text-blue-500 hover:text-blue-400 disabled:text-gray-600 disabled:cursor-not-allowed">
                                {status === 'planning' || status === 'generating' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                            </button>
                        </div>
                    </div>
                </aside>
            </div>
        </div>
    )
}

export default function Workspace() {
    return (
        <Suspense fallback={
            <div className="h-screen bg-[#0d1117] flex items-center justify-center">
                <Loader2 className="w-8 h-8 text-blue-500 animate-spin" />
            </div>
        }>
            <WorkspaceContent />
        </Suspense>
    )
}
