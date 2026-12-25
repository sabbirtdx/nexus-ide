import { useEffect, useState } from 'react'
import { NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { Activity, Bot, Brain, Cable, ChevronDown, CircleHelp, Code2, Command, Database, FolderKanban, GitBranch, History, Menu, MessageSquare, Moon, Plus, Search, Settings, ShieldCheck, SlidersHorizontal, Sparkles, Sun, Terminal, Workflow, X, Zap } from 'lucide-react'

type Theme = 'light' | 'dark' | 'system'
type Accent = 'violet' | 'blue' | 'emerald' | 'rose' | 'amber'

const groups = [
 {label:'Workspace',items:[['/','New Chat',MessageSquare],['/search','Search Chats',Search],['/history','Chat History',History]]},
 {label:'Development',items:[['/projects','Projects',FolderKanban],['/agents','AI Agents',Bot],['/workflows','Workflows',Workflow],['/workspace','Code Workspace',Code2],['/terminal','Terminal',Terminal]]},
 {label:'AI Ecosystem',items:[['/models','AI APIs & Models',Zap],['/connections','Connections',Cable],['/tools','Tools & MCP Servers',Command],['/router','Model Router',SlidersHorizontal]]},
 {label:'Management',items:[['/tasks','Task History',Activity],['/usage','Usage & Budget',Database],['/memory','Memory & Knowledge',Brain],['/security','Security Center',ShieldCheck]]},
 {label:'Preferences',items:[['/settings','Settings',Settings],['/help','Help & Documentation',CircleHelp]]},
] as const
const pages:Record<string,{title:string;description:string;icon:any}> = {
 '/search':{title:'Search Chats',description:'Find conversations stored in your local workspace.',icon:Search},
 '/history':{title:'Chat History',description:'Your recent development conversations will appear here.',icon:History},
 '/projects':{title:'Projects',description:'Create, open, and manage local development projects.',icon:FolderKanban},
 '/agents':{title:'AI Agents',description:'Inspect specialist roles, scopes, and agent activity.',icon:Bot},
 '/workflows':{title:'Workflows',description:'Build repeatable development workflows with approval gates.',icon:Workflow},
 '/workspace':{title:'Code Workspace',description:'Browse files, inspect diffs, and work with project code.',icon:Code2},
 '/terminal':{title:'Terminal',description:'A local terminal will connect after runtime and sandbox implementation.',icon:Terminal},
 '/models':{title:'AI APIs & Models',description:'Manage local models and optional hosted providers.',icon:Zap},
 '/connections':{title:'Connections',description:'Connect developer platforms with least-privilege permissions.',icon:Cable},
 '/tools':{title:'Tools & MCP Servers',description:'Review tools, permissions, and MCP configuration.',icon:Command},
 '/router':{title:'Model Router',description:'Configure policy-aware model selection and provider priorities.',icon:SlidersHorizontal},
 '/tasks':{title:'Task History',description:'Review task states, logs, diffs, and validation evidence.',icon:Activity},
 '/usage':{title:'Usage & Budget',description:'Track local inference resources and external provider usage.',icon:Database},
 '/memory':{title:'Memory & Knowledge',description:'Manage local project context, decisions, and indexed knowledge.',icon:Brain},
 '/security':{title:'Security Center',description:'Control permissions, secrets, approvals, and audit events.',icon:ShieldCheck},
 '/help':{title:'Help & Documentation',description:'Learn how NEXUS is designed and what is currently available.',icon:CircleHelp},
}
function App(){
 const [drawer,setDrawer]=useState(false)
 const [theme,setTheme]=useState<Theme>(()=>(localStorage.getItem('nexus-theme') as Theme)||'dark')
 const [accent,setAccent]=useState<Accent>(()=>(localStorage.getItem('nexus-accent') as Accent)||'violet')
 const location=useLocation()
 useEffect(()=>{document.documentElement.dataset.theme=theme;document.documentElement.dataset.accent=accent;localStorage.setItem('nexus-theme',theme);localStorage.setItem('nexus-accent',accent)},[theme,accent])
 useEffect(()=>setDrawer(false),[location.pathname])
 return <div className="shell">
  {drawer&&<button className="scrim" aria-label="Close navigation" onClick={()=>setDrawer(false)}/>}
  <aside className={'sidebar '+(drawer?'open':'')}>
   <div className="brand"><div className="mark"><Command size={19}/></div><div><b>NEXUS <i>IDE</i></b><small>AI DEVELOPMENT TEAM</small></div><button className="icon close" onClick={()=>setDrawer(false)} aria-label="Close menu"><X size={18}/></button></div>
   <NavLink to="/" className="newchat"><Plus size={16}/> New Chat <kbd>⌘ K</kbd></NavLink>
   <nav>{groups.map(g=><section className="navgroup" key={g.label}><label>{g.label}</label>{g.items.map(([to,name,Icon])=><NavLink end={to==='/'} to={to} key={to} className={({isActive})=>'navlink '+(isActive?'active':'')}><Icon size={16}/><span>{name}</span></NavLink>)}</section>)}</nav>
   <div className="sidebottom"><div className="local"><span/> Local-first mode <b>LOCAL</b></div><div className="profile"><div className="avatar">S</div><div><strong>Sabbir</strong><small>Founder workspace</small></div><ChevronDown size={15}/></div></div>
  </aside>
  <main>
   <header><div className="crumb"><button className="icon menu" onClick={()=>setDrawer(true)} aria-label="Open menu"><Menu size={19}/></button>NEXUS IDE <span>/</span> {location.pathname==='/'?'New Chat':location.pathname==='/settings'?'Settings':pages[location.pathname]?.title||'Workspace'}</div><div className="headright"><div className="runtime"><i/> Local runtime <b>Not connected</b></div><div className="themequick"><button className={theme==='light'?'chosen':''} onClick={()=>setTheme('light')} aria-label="Light theme"><Sun size={15}/></button><button className={theme==='dark'?'chosen':''} onClick={()=>setTheme('dark')} aria-label="Dark theme"><Moon size={15}/></button><button className={theme==='system'?'chosen':''} onClick={()=>setTheme('system')} aria-label="System theme"><Settings size={15}/></button></div></div></header>
   <Routes><Route path="/" element={<Home/>}/><Route path="/settings" element={<SettingsPage theme={theme} setTheme={setTheme} accent={accent} setAccent={setAccent}/>}/>{Object.entries(pages).map(([path,info])=><Route key={path} path={path} element={<Placeholder info={info}/>}/>) }<Route path="*" element={<Placeholder info={{title:'Page not found',description:'This route is not part of the current workspace.',icon:CircleHelp}}/>}/></Routes>
   <footer><b>◈ NEXUS IDE</b><span>Blueprint UI · Local-first by design</span><span>Made with ♥ by Sabbir</span></footer>
  </main>
 </div>
}
function Home(){
 const [prompt,setPrompt]=useState('');const [notice,setNotice]=useState('')
 return <div className="home"><div className="orb"><div><Sparkles size={25}/></div></div><div className="eyebrow"><i/> YOUR LOCAL AI DEVELOPMENT WORKSPACE</div><h1>Build something<br/><em>extraordinary.</em></h1><p className="sub">One prompt. A whole AI team.<br/>Your code stays in your control.</p>
  <div className="composer"><textarea rows={3} value={prompt} onChange={e=>{setPrompt(e.target.value);setNotice('')}} placeholder="Describe what you want to build..." aria-label="Describe your development task"/><div className="composefoot"><span>＋ Add context　　▱ Select project</span><button onClick={()=>prompt.trim()&&setNotice('Frontend preview only — no local runtime is connected. This prompt has not been executed.')}>Plan task <Zap size={14}/></button></div></div>
  {notice&&<div className="notice" role="status">{notice}</div>}
  <div className="suggestions"><article><Code2/><b>Build a feature</b><small>Plan and implement a scoped change</small></article><article><GitBranch/><b>Review code</b><small>Inspect code quality and risks</small></article><article><ShieldCheck/><b>Fix an issue</b><small>Diagnose with evidence, not guesses</small></article></div>
  <div className="privacy"><ShieldCheck size={14}/> Local-first workspace · Hosted AI requests remain optional</div>
 </div>
}
function Placeholder({info}:{info:{title:string;description:string;icon:any}}){const Icon=info.icon;return <div className="page"><div className="pagehead"><div className="pageicon"><Icon size={21}/></div><div><label>NEXUS WORKSPACE</label><h1>{info.title}</h1><p>{info.description}</p></div></div><section className="empty"><Sparkles size={23}/><h2>Workspace foundation</h2><p>This route and its responsive layout are present. Its functional backend is not connected yet.</p><small>NOT IMPLEMENTED</small></section></div>}
function SettingsPage({theme,setTheme,accent,setAccent}:{theme:Theme;setTheme:(v:Theme)=>void;accent:Accent;setAccent:(v:Accent)=>void}){
 return <div className="page"><div className="pagehead"><div className="pageicon"><Settings size={21}/></div><div><label>PREFERENCES</label><h1>Settings</h1><p>Personalize the NEXUS IDE interface on this device.</p></div></div>
 <section className="settings"><div className="settingtitle"><div><h2>Appearance</h2><p>Choose how NEXUS looks across your workspace.</p></div><Sun/></div><label className="field">Theme mode</label><div className="choices">{(['light','dark','system'] as Theme[]).map(v=><button className={theme===v?'selected':''} key={v} onClick={()=>setTheme(v)}>{v[0].toUpperCase()+v.slice(1)} {theme===v?'✓':''}</button>)}</div><label className="field">Accent color</label><div className="swatches">{(['violet','blue','emerald','rose','amber'] as Accent[]).map(v=><button key={v} aria-label={v+' accent'} title={v} className={'swatch '+v+(accent===v?' selected':'')} onClick={()=>setAccent(v)}/>)}</div><p className="hint">Preferences are saved locally in this browser. System mode follows your operating system appearance.</p></section>
 <section className="settings"><div className="settingtitle"><div><h2>Privacy & runtime</h2><p>Current frontend foundation configuration.</p></div><ShieldCheck/></div><div className="settingrow"><span>Runtime mode</span><b>Full Local (planned)</b></div><div className="settingrow"><span>Backend connection</span><b className="muted">Not connected</b></div><div className="settingrow"><span>Cloud project storage</span><b>Disabled by default</b></div></section></div>
}
export default App
