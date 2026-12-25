import { useEffect, useMemo, useState } from 'react'
import { useRuntimeHealth } from './hooks/useRuntimeHealth'
import ProjectsPage from './pages/Projects/ProjectsPage'
import ProjectWorkspacePage from './pages/Projects/ProjectWorkspacePage'
import NewTaskPage from './pages/Tasks/NewTaskPage'
import TaskHistoryPage from './pages/Tasks/TaskHistoryPage'
import ProposalReviewPage from './pages/Tasks/ProposalReviewPage'
import AgentsPage from './pages/Agents/AgentsPage'
import ModelsPage from './pages/Providers/ModelsPage'
import TerminalPage from './pages/Terminal/TerminalPage'
import { NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import {
  Activity, Bot, Brain, Cable, ChevronDown, CircleHelp, Code2, Command,
  Database, FolderKanban, GitBranch, History, Menu, MessageSquare, Moon,
  PanelLeftClose, PanelLeftOpen, Plus, Search, Settings, ShieldCheck,
  SlidersHorizontal, Sparkles, Sun, Terminal, Workflow, X, Zap
} from 'lucide-react'

type Theme = 'light' | 'dark' | 'system'
type PageInfo = { title: string; description: string; icon: typeof Search }

const groups = [
  { label: 'Workspace', items: [
    ['/', 'New Chat', MessageSquare], ['/search', 'Search Chats', Search], ['/history', 'Chat History', History],
  ]},
  { label: 'Development', items: [
    ['/projects', 'Projects', FolderKanban], ['/agents', 'AI Agents', Bot], ['/workflows', 'Workflows', Workflow],
    ['/workspace', 'Code Workspace', Code2], ['/terminal', 'Terminal', Terminal],
  ]},
  { label: 'AI Ecosystem', items: [
    ['/models', 'AI APIs & Models', Zap], ['/connections', 'Connections', Cable],
    ['/tools', 'Tools & MCP Servers', Command], ['/router', 'Model Router', SlidersHorizontal],
  ]},
  { label: 'Management', items: [
    ['/tasks', 'Task History', Activity], ['/usage', 'Usage & Budget', Database],
    ['/memory', 'Memory & Knowledge', Brain], ['/security', 'Security Center', ShieldCheck],
  ]},
  { label: 'Preferences', items: [
    ['/settings', 'Settings', Settings], ['/help', 'Help & Documentation', CircleHelp],
  ]},
] as const

const pages: Record<string, PageInfo> = {
  '/search': { title: 'Search Chats', description: 'Find conversations stored in your local workspace.', icon: Search },
  '/history': { title: 'Chat History', description: 'Review and manage previous development conversations.', icon: History },
  '/projects': { title: 'Projects', description: 'Create, open, and manage isolated local development projects.', icon: FolderKanban },
  '/agents': { title: 'AI Agents', description: 'Configure specialist roles, permissions, and agent activity.', icon: Bot },
  '/workflows': { title: 'Workflows', description: 'Design repeatable development workflows with approval gates.', icon: Workflow },
  '/workspace': { title: 'Code Workspace', description: 'Browse project files, inspect changes, and edit code.', icon: Code2 },
  '/terminal': { title: 'Terminal', description: 'Run approved commands inside a scoped local workspace.', icon: Terminal },
  '/models': { title: 'AI APIs & Models', description: 'Configure local models and optional hosted providers.', icon: Zap },
  '/connections': { title: 'Connections', description: 'Manage developer integrations and their permissions.', icon: Cable },
  '/tools': { title: 'Tools & MCP Servers', description: 'Review available tools, MCP servers, and access policies.', icon: Command },
  '/router': { title: 'Model Router', description: 'Configure capability-aware, local-first model selection.', icon: SlidersHorizontal },
  '/tasks': { title: 'Task History', description: 'Inspect task states, execution logs, and validation evidence.', icon: Activity },
  '/usage': { title: 'Usage & Budget', description: 'Monitor measured local resources and external provider usage.', icon: Database },
  '/memory': { title: 'Memory & Knowledge', description: 'Manage project-scoped context and indexed knowledge.', icon: Brain },
  '/security': { title: 'Security Center', description: 'Control credentials, permissions, approvals, and audit events.', icon: ShieldCheck },
  '/help': { title: 'Help & Documentation', description: 'Read setup guides, architecture notes, and troubleshooting steps.', icon: CircleHelp },
}

function readPreference<T extends string>(key: string, fallback: T, allowed: readonly T[]): T {
  try {
    const value = window.localStorage.getItem(key)
    return value && allowed.includes(value as T) ? value as T : fallback
  } catch {
    return fallback
  }
}

export default function App() {
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => readPreference('nexus-sidebar-collapsed', 'false', ['true', 'false'] as const) === 'true')
  const [theme, setTheme] = useState<Theme>(() => readPreference('nexus-theme', 'dark', ['light', 'dark', 'system'] as const))
  const location = useLocation()
  const navigate = useNavigate()
  const runtimeState = useRuntimeHealth()
  const currentTitle = useMemo(() => location.pathname === '/' ? 'New Chat' : pages[location.pathname]?.title ?? (location.pathname === '/settings' ? 'Settings' : 'Workspace'), [location.pathname])

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try { window.localStorage.setItem('nexus-theme', theme) } catch { /* Storage may be unavailable in private contexts. */ }
  }, [theme])

  useEffect(() => {
    try { window.localStorage.setItem('nexus-sidebar-collapsed', String(sidebarCollapsed)) } catch { /* Preference persistence is optional. */ }
  }, [sidebarCollapsed])

  useEffect(() => setDrawerOpen(false), [location.pathname])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        navigate('/')
      }
      if (event.key === 'Escape') setDrawerOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [navigate])

  return (
    <div className={`shell ${sidebarCollapsed ? 'sidebar-collapsed' : ''}`}>
      {drawerOpen && <button className="scrim" aria-label="Close navigation" onClick={() => setDrawerOpen(false)} />}
      <aside className={`sidebar ${drawerOpen ? 'drawer-open' : ''}`} aria-label="Main navigation">
        <div className="brand-row">
          <NavLink to="/" className="brand" aria-label="NEXUS IDE home">
            <span className="brand-mark"><Command size={18} strokeWidth={1.8} /></span>
            <span className="brand-copy"><strong>NEXUS <span>IDE</span></strong><small>AI DEVELOPMENT WORKSPACE</small></span>
          </NavLink>
          <button className="icon-button sidebar-collapse" onClick={() => setSidebarCollapsed(value => !value)} aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'} title={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}>
            {sidebarCollapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
          </button>
          <button className="icon-button drawer-close" onClick={() => setDrawerOpen(false)} aria-label="Close navigation"><X size={18} /></button>
        </div>

        <NavLink to="/" end className="new-chat-link" title="New Chat">
          <Plus size={16} /><span>New Chat</span><kbd>⌘ K</kbd>
        </NavLink>

        <nav className="navigation">
          {groups.map(group => (
            <section className="nav-group" key={group.label}>
              <h2>{group.label}</h2>
              {group.items.map(([to, label, Icon]) => (
                <NavLink end={to === '/'} to={to} key={to} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`} title={label}>
                  <Icon size={17} strokeWidth={1.8} /><span>{label}</span>
                </NavLink>
              ))}
            </section>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className={"runtime-mini runtime-" + runtimeState}><span className="status-dot" /><span className="runtime-label">Local runtime</span><strong>{runtimeState.toUpperCase()}</strong></div>
          <div className="profile-row"><span className="profile-avatar">S</span><span className="profile-copy"><strong>Founder workspace</strong><small>Local profile</small></span><ChevronDown size={15} /></div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumb">
            <button className="icon-button mobile-menu" onClick={() => setDrawerOpen(true)} aria-label="Open navigation"><Menu size={19} /></button>
            <span className="breadcrumb-root">NEXUS IDE</span><span className="breadcrumb-separator">/</span><span>{currentTitle}</span>
          </div>
          <div className="topbar-actions">
            <div className={"runtime-status runtime-" + runtimeState} aria-live="polite"><span className="status-dot" />Local runtime <strong>{runtimeState === "connected" ? "Connected" : runtimeState === "checking" ? "Checking…" : "Not connected"}</strong></div>
            <div className="theme-switch" role="group" aria-label="Theme">
              <button className={theme === 'light' ? 'selected' : ''} onClick={() => setTheme('light')} aria-label="Light theme" aria-pressed={theme === 'light'} title="Light"><Sun size={15} /></button>
              <button className={theme === 'dark' ? 'selected' : ''} onClick={() => setTheme('dark')} aria-label="Dark theme" aria-pressed={theme === 'dark'} title="Dark"><Moon size={15} /></button>
              <button className={theme === 'system' ? 'selected' : ''} onClick={() => setTheme('system')} aria-label="System theme" aria-pressed={theme === 'system'} title="System"><Settings size={15} /></button>
            </div>
          </div>
        </header>

        <div className="route-content">
          <Routes>
            <Route path="/" element={<NewTaskPage />} />
            <Route path="/projects" element={<ProjectsPage />} />
            <Route path="/projects/:projectId" element={<ProjectWorkspacePage />} />
            <Route path="/tasks" element={<TaskHistoryPage />} />
            <Route path="/tasks/:taskId/proposals" element={<ProposalReviewPage />} />
            <Route path="/agents/runs/:runId/proposals" element={<ProposalReviewPage />} />
            <Route path="/models" element={<ModelsPage />} />
            <Route path="/terminal" element={<TerminalPage />} />
            <Route path="/agents" element={<AgentsPage />} />
            <Route path="/settings" element={<SettingsPage theme={theme} setTheme={setTheme} runtimeState={runtimeState} />} />
            {Object.entries(pages).filter(([path]) => path !== '/projects' && path !== '/tasks' && path !== '/models' && path !== '/agents' && path !== '/terminal').map(([path, info]) => <Route key={path} path={path} element={<PlaceholderPage info={info} />} />)}
            <Route path="*" element={<PlaceholderPage info={{ title: 'Page not found', description: 'This route is not part of the current workspace.', icon: CircleHelp }} />} />
          </Routes>
        </div>

        <footer className="app-footer"><strong>◈ NEXUS IDE</strong><span>Local-first by design</span><span>Made with care by Sabbir</span></footer>
      </main>
    </div>
  )
}

function Home() {
  const [prompt, setPrompt] = useState('')
  const [notice, setNotice] = useState('')
  return (
    <section className="home-page">
      <div className="hero-mark"><span><Sparkles size={24} strokeWidth={1.5} /></span></div>
      <p className="eyebrow"><span /> YOUR LOCAL AI DEVELOPMENT WORKSPACE</p>
      <h1>Build something<br /><em>extraordinary.</em></h1>
      <p className="hero-description">One prompt. A whole AI team.<br />Your code stays in your control.</p>
      <form className="prompt-composer" onSubmit={event => { event.preventDefault(); if (prompt.trim()) setNotice('Preview only: the local runtime is not connected, so this prompt has not been executed.') }}>
        <textarea value={prompt} onChange={event => { setPrompt(event.target.value); setNotice('') }} rows={3} placeholder="Describe what you want to build..." aria-label="Describe your development task" />
        <div className="composer-footer"><span>AI execution will be available after runtime connection.</span><button type="submit" disabled={!prompt.trim()}>Plan task <Zap size={14} /></button></div>
      </form>
      {notice && <p className="inline-notice" role="status">{notice}</p>}
      <div className="quick-actions">
        <article><Code2 size={17} /><strong>Build a feature</strong><span>Plan and implement a scoped change</span></article>
        <article><GitBranch size={17} /><strong>Review code</strong><span>Inspect code quality and risks</span></article>
        <article><ShieldCheck size={17} /><strong>Fix an issue</strong><span>Diagnose with evidence, not guesses</span></article>
      </div>
      <p className="privacy-note"><ShieldCheck size={14} /> Local-first workspace · Hosted AI requests remain optional</p>
    </section>
  )
}

function PlaceholderPage({ info }: { info: PageInfo }) {
  const Icon = info.icon
  return (
    <section className="page-shell">
      <div className="page-heading"><span className="page-icon"><Icon size={21} strokeWidth={1.7} /></span><div><p className="section-kicker">NEXUS WORKSPACE</p><h1>{info.title}</h1><p>{info.description}</p></div></div>
      <div className="implementation-state"><Sparkles size={22} strokeWidth={1.5} /><h2>Foundation ready</h2><p>This page is part of the navigation foundation. Its functional module will be connected to the local runtime in a later implementation phase.</p><span>NOT IMPLEMENTED</span></div>
    </section>
  )
}

function SettingsPage({ theme, setTheme, runtimeState }: { theme: Theme; setTheme: (value: Theme) => void; runtimeState: 'checking' | 'connected' | 'offline' }) {
  return (
    <section className="page-shell">
      <div className="page-heading"><span className="page-icon"><Settings size={21} /></span><div><p className="section-kicker">PREFERENCES</p><h1>Settings</h1><p>Configure the appearance and local behavior of this workspace.</p></div></div>
      <section className="settings-panel">
        <div className="settings-heading"><div><h2>Appearance</h2><p>Choose the monochrome theme used across NEXUS IDE.</p></div><Sun size={19} /></div>
        <label className="field-label">Theme mode</label>
        <div className="theme-options">{(['light', 'dark', 'system'] as Theme[]).map(value => <button key={value} className={theme === value ? 'chosen' : ''} onClick={() => setTheme(value)} aria-pressed={theme === value}>{value[0].toUpperCase() + value.slice(1)}{theme === value ? ' · Active' : ''}</button>)}</div>
        <p className="settings-hint">System mode follows your operating system appearance. Your choice is saved locally in this browser.</p>
      </section>
      <section className="settings-panel">
        <div className="settings-heading"><div><h2>Privacy & runtime</h2><p>Current frontend foundation status.</p></div><ShieldCheck size={19} /></div>
        <div className="settings-row"><span>Runtime architecture</span><strong>Full Local · Planned</strong></div>
        <div className="settings-row"><span>Backend connection</span><strong className="secondary-value">{runtimeState === "connected" ? "Connected" : runtimeState === "checking" ? "Checking…" : "Not connected"}</strong></div>
        <div className="settings-row"><span>Cloud project storage</span><strong>Disabled by default</strong></div>
      </section>
    </section>
  )
}
