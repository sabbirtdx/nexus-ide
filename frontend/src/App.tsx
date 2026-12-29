import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import {
  Activity, Bot, Brain, Cable, ChevronDown, CircleHelp, Code2, Command,
  Database, FolderKanban, History, Menu, MessageSquare, Moon,
  FileDiff, PanelLeftClose, PanelLeftOpen, Plus, Search, Settings, ShieldCheck,
  SlidersHorizontal, Star, Sun, Terminal, Workflow, X, Zap,
} from 'lucide-react'
import { useRuntimeHealth } from './hooks/useRuntimeHealth'
import { LoadingBlock } from './components/ui'

const ProjectsPage = lazy(() => import('./pages/Projects/ProjectsPage'))
const ProjectWorkspacePage = lazy(() => import('./pages/Projects/ProjectWorkspacePage'))
const NewChatPage = lazy(() => import('./pages/Chat/NewChatPage'))
const SearchChatsPage = lazy(() => import('./pages/Chat/SearchChatsPage'))
const ChatHistoryPage = lazy(() => import('./pages/Chat/ChatHistoryPage'))
const AgentsPage = lazy(() => import('./pages/Agents/AgentsPage'))
const WorkflowsPage = lazy(() => import('./pages/Workflows/WorkflowsPage'))
const CodeWorkspacePage = lazy(() => import('./pages/Workspace/CodeWorkspacePage'))
const DiffPage = lazy(() => import('./pages/Diff/DiffPage'))
const TerminalPage = lazy(() => import('./pages/Terminal/TerminalPage'))
const ModelsPage = lazy(() => import('./pages/Models/ModelsPage'))
const ConnectionsPage = lazy(() => import('./pages/Connections/ConnectionsPage'))
const ToolsPage = lazy(() => import('./pages/Tools/ToolsPage'))
const MarketplacePage = lazy(() => import('./pages/Marketplace/MarketplacePage'))
const RouterPage = lazy(() => import('./pages/Router/RouterPage'))
const TasksPage = lazy(() => import('./pages/Tasks/TasksPage'))
const UsagePage = lazy(() => import('./pages/Usage/UsagePage'))
const MemoryPage = lazy(() => import('./pages/Memory/MemoryPage'))
const SecurityPage = lazy(() => import('./pages/Security/SecurityPage'))
const SettingsPage = lazy(() => import('./pages/Settings/SettingsPage'))
const HelpPage = lazy(() => import('./pages/Help/HelpPage'))

type Theme = 'light' | 'dark' | 'system'
type PageInfo = { title: string; description: string; icon: typeof Search }

const groups = [
  { label: 'Workspace', items: [
    ['/', 'New Chat', MessageSquare], ['/search', 'Search Chats', Search], ['/history', 'Chat History', History],
  ]},
  { label: 'Development', items: [
    ['/projects', 'Projects', FolderKanban], ['/agents', 'AI Agents', Bot], ['/workflows', 'Workflows', Workflow],
    ['/workspace', 'Code Workspace', Code2], ['/diff', 'Diff Files', FileDiff], ['/terminal', 'Terminal', Terminal],
  ]},
  { label: 'AI Ecosystem', items: [
    ['/models', 'AI APIs & Models', Zap], ['/connections', 'Connections', Cable],
    ['/tools', 'Tools & MCP Servers', Command], ['/marketplace', 'Marketplace', Star], ['/router', 'Model Router', SlidersHorizontal],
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
  '/diff': { title: 'Diff Files', description: 'Compare two versions of a file or path.', icon: FileDiff },
  '/terminal': { title: 'Terminal', description: 'Run approved commands inside a scoped local workspace.', icon: Terminal },
  '/models': { title: 'AI APIs & Models', description: 'Configure local models and optional hosted providers.', icon: Zap },
  '/connections': { title: 'Connections', description: 'Manage developer integrations and their permissions.', icon: Cable },
  '/tools': { title: 'Tools & MCP Servers', description: 'Review available tools, MCP servers, and access policies.', icon: Command },
  '/marketplace': { title: 'Marketplace', description: 'Browse the local plugin catalog and grant scoped permissions.', icon: Star },
  '/router': { title: 'Model Router', description: 'Configure capability-aware, local-first model selection.', icon: SlidersHorizontal },
  '/tasks': { title: 'Task History', description: 'Inspect task states, execution logs, and validation evidence.', icon: Activity },
  '/usage': { title: 'Usage & Budget', description: 'Monitor measured local resources and external provider usage.', icon: Database },
  '/memory': { title: 'Memory & Knowledge', description: 'Manage project-scoped context and indexed knowledge.', icon: Brain },
  '/security': { title: 'Security Center', description: 'Control credentials, permissions, approvals, and audit events.', icon: ShieldCheck },
  '/settings': { title: 'Settings', description: 'Configure appearance, runtime diagnostics, and local backups.', icon: Settings },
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
  const currentTitle = useMemo(() => location.pathname === '/' ? 'New Chat' : pages[location.pathname]?.title ?? 'Workspace', [location.pathname])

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
          <Suspense fallback={<LoadingBlock label="Loading page…" />}>
            <Routes>
              <Route path="/" element={<NewChatPage />} />
              <Route path="/search" element={<SearchChatsPage />} />
              <Route path="/history" element={<ChatHistoryPage />} />
              <Route path="/projects" element={<ProjectsPage />} />
              <Route path="/projects/:projectId" element={<ProjectWorkspacePage />} />
              <Route path="/agents" element={<AgentsPage />} />
              <Route path="/workflows" element={<WorkflowsPage />} />
              <Route path="/workspace" element={<CodeWorkspacePage />} />
              <Route path="/diff" element={<DiffPage />} />
              <Route path="/terminal" element={<TerminalPage />} />
              <Route path="/models" element={<ModelsPage />} />
              <Route path="/connections" element={<ConnectionsPage />} />
              <Route path="/tools" element={<ToolsPage />} />
              <Route path="/marketplace" element={<MarketplacePage />} />
              <Route path="/router" element={<RouterPage />} />
              <Route path="/tasks" element={<TasksPage />} />
              <Route path="/usage" element={<UsagePage />} />
              <Route path="/memory" element={<MemoryPage />} />
              <Route path="/security" element={<SecurityPage />} />
              <Route path="/settings" element={<SettingsPage theme={theme} setTheme={setTheme} runtimeState={runtimeState} />} />
              <Route path="/help" element={<HelpPage />} />
              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </Suspense>
        </div>

        <footer className="app-footer"><strong>◈ NEXUS IDE</strong><span>Local-first by design</span><span>Made with care by Sabbir</span></footer>
      </main>
    </div>
  )
}

function NotFoundPage() {
  return (
    <section className="page-shell">
      <div className="page-heading">
        <span className="page-icon"><CircleHelp size={21} /></span>
        <div>
          <p className="section-kicker">NEXUS WORKSPACE</p>
          <h1>Page not found</h1>
          <p>This route is not part of the current workspace.</p>
        </div>
      </div>
      <div className="implementation-state">
        <CircleHelp size={22} strokeWidth={1.5} />
        <h2>Nothing here</h2>
        <p>The address does not match a NEXUS IDE page. Use the sidebar to open a workspace module.</p>
        <NavLink className="secondary-button small-button" to="/">Go to New Chat</NavLink>
      </div>
    </section>
  )
}
