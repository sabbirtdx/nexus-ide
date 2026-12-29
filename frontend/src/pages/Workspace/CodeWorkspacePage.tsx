import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  Code2,
  File,
  FileCode2,
  FileDiff,
  Eye,
  FilePlus2,
  Folder,
  FolderPlus,
  GitCompareArrows,
  Loader2,
  RefreshCw,
  Search,
  ShieldCheck,
  Undo2,
  X,
} from 'lucide-react'
import { api, API_BASE, ApiError, authHeaders, createApproval, decideApproval, errorText, withQuery } from '../../services/api'
import type { ApprovalRecord } from '../../services/api'
import { useProjects } from '../../hooks/useProjects'
import { EmptyState, ErrorNotice, JsonView, LoadingBlock, Modal, PageHeader, ProjectSelect, Section, StatusBadge } from '../../components/ui'
import { formatBytes, formatDate, shortId } from '../../lib/format'
import CodeEditor from './CodeEditor'

type Entry = {
  name: string
  path: string
  kind: 'directory' | 'file'
  size_bytes: number | null
  modified_at: string
}

type Listing = {
  project_id: string
  current_path: string
  parent_path: string | null
  entries: Entry[]
  truncated: boolean
}

type FileContent = {
  project_id: string
  path: string
  size_bytes: number
  content: string
  sha256: string
  encoding: string
}

type WriteResult = {
  project_id: string
  path: string
  size_bytes: number
  sha256: string
  created: boolean
}

type SearchMatch = { path: string; line: number; kind: 'path' | 'content'; text: string }

type OpenTab = {
  path: string
  content: string
  draft: string
  sha: string
  size: number
  error: string
}

type SearchResult = {
  project_id: string
  query: string
  matches: SearchMatch[]
  scanned_files: number
  truncated: boolean
}

type ProposalSummary = {
  id: string
  project_id: string
  run_id: string | null
  task_id: string | null
  title: string
  summary: string
  status: string
  created_at: string
  updated_at: string
  reviewed_at: string | null
  change_count: number
  applied_count: number
}

type ProposalChange = {
  id: string
  proposal_id: string
  path: string
  action: 'write' | 'delete'
  base_sha256: string | null
  rationale: string
  status: string
  applied_sha256: string | null
  content?: string
  size_bytes?: number
}

type ProposalDetail = {
  id: string
  project_id: string
  run_id: string | null
  task_id: string | null
  title: string
  summary: string
  status: string
  created_at: string
  updated_at: string
  reviewed_at: string | null
  changes: ProposalChange[]
  apply_error?: string
  conflicts?: Record<string, string>
  failed?: Record<string, string>
}

type PreviewFile = {
  path: string
  action: 'write' | 'delete'
  rationale: string
  status: string
  exists_now: boolean
  current_sha256: string | null
  base_sha256: string | null
  conflicts: string[]
  lines_added: number
  lines_removed: number
  unified_diff: string
}

type ProposalPreview = {
  proposal: Partial<ProposalSummary>
  files: PreviewFile[]
  has_conflicts: boolean
}

type PendingFileAction = {
  approval: ApprovalRecord
  kind: 'file_delete' | 'file_rename'
  fromPath: string
  toPath?: string
  sha: string
}

const PROPOSAL_STATUSES = ['', 'pending', 'applied', 'partially_applied', 'rejected', 'conflict', 'failed']

function normalizePath(value: string): string {
  return value.trim().replace(/\\/g, '/').replace(/^\/+/, '').replace(/\/{2,}/g, '/').replace(/\/+$/, '')
}

const PREVIEW_BLOB_CSP = "default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; font-src data:; navigate-to 'none'"

function buildStaticPreviewDocument(source: string): string {
  const doc = new DOMParser().parseFromString(source, 'text/html')
  // The preview is intentionally static. Strip navigation and active embedding
  // surfaces even though the iframe sandbox and CSP already block script/forms.
  doc.querySelectorAll('script, link, base, form, iframe, frame, object, embed, portal').forEach(node => node.remove())
  doc.querySelectorAll('meta[http-equiv="refresh" i]').forEach(node => node.remove())
  doc.querySelectorAll('a[href], area[href]').forEach(node => node.removeAttribute('href'))
  // Defense in depth: remove inline event handlers and document capabilities even
  // though the sandboxed iframe and restrictive CSP already prevent script execution.
  doc.querySelectorAll('*').forEach(node => {
    for (const attribute of Array.from(node.attributes)) {
      const name = attribute.name.toLowerCase()
      if (name.startsWith('on') || name === 'srcdoc' || name === 'ping' || name === 'formaction') {
        node.removeAttribute(attribute.name)
      }
    }
  })
  const meta = doc.createElement('meta')
  meta.setAttribute('http-equiv', 'Content-Security-Policy')
  meta.setAttribute('content', PREVIEW_BLOB_CSP)
  doc.head.prepend(meta)
  return `<!doctype html>\n${doc.documentElement.outerHTML}`
}

function parentOf(path: string): string {
  const index = path.lastIndexOf('/')
  return index === -1 ? '' : path.slice(0, index)
}

function baseName(path: string): string {
  const index = path.lastIndexOf('/')
  return index === -1 ? path : path.slice(index + 1)
}

export default function CodeWorkspacePage() {
  const { projects } = useProjects()
  const [params, setParams] = useSearchParams()
  const queryProject = params.get('project') ?? ''
  const rawTab = params.get('tab')
  const queryTab = rawTab === 'proposals' || rawTab === 'preview' ? rawTab : 'files'
  const queryProposal = params.get('proposal') ?? ''
  const queryFile = params.get('file') ?? ''

  const [projectId, setProjectId] = useState(queryProject)
  const [tab, setTab] = useState<'files' | 'proposals' | 'preview'>(queryTab)

  const [listing, setListing] = useState<Listing | null>(null)
  const [currentPath, setCurrentPath] = useState('')
  const [loadingListing, setLoadingListing] = useState(false)
  const [listingError, setListingError] = useState('')

  const [openTabs, setOpenTabs] = useState<OpenTab[]>([])
  const [activePath, setActivePath] = useState('')
  const [loadingFile, setLoadingFile] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [saveNotice, setSaveNotice] = useState('')

  const [searchInput, setSearchInput] = useState('')
  const [searchBusy, setSearchBusy] = useState(false)
  const [searchResult, setSearchResult] = useState<SearchResult | null>(null)
  const [searchError, setSearchError] = useState('')

  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  const [newFileOpen, setNewFileOpen] = useState(false)
  const [newFilePath, setNewFilePath] = useState('')
  const [newFileContent, setNewFileContent] = useState('')
  const [newFileBusy, setNewFileBusy] = useState(false)
  const [newFileError, setNewFileError] = useState('')

  const [newFolderOpen, setNewFolderOpen] = useState(false)
  const [newFolderPath, setNewFolderPath] = useState('')
  const [newFolderBusy, setNewFolderBusy] = useState(false)
  const [newFolderError, setNewFolderError] = useState('')

  const [renameOpen, setRenameOpen] = useState(false)
  const [renameTarget, setRenameTarget] = useState('')
  const [renameBusy, setRenameBusy] = useState(false)
  const [renameError, setRenameError] = useState('')

  const [deleteOpen, setDeleteOpen] = useState(false)

  const [pendingAction, setPendingAction] = useState<PendingFileAction | null>(null)
  const [pendingBusy, setPendingBusy] = useState('')

  const [proposals, setProposals] = useState<ProposalSummary[]>([])
  const [proposalFilter, setProposalFilter] = useState('')
  const [proposalsLoading, setProposalsLoading] = useState(false)
  const [proposalsError, setProposalsError] = useState('')

  const [detail, setDetail] = useState<ProposalDetail | null>(null)
  const [preview, setPreview] = useState<ProposalPreview | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [applyPending, setApplyPending] = useState<ApprovalRecord | null>(null)
  const [applyBusy, setApplyBusy] = useState('')
  const [applyResult, setApplyResult] = useState<ProposalDetail | null>(null)
  const [rejectBusy, setRejectBusy] = useState(false)

  const activeTab = openTabs.find(item => item.path === activePath) ?? null
  const canPreview = /\.(html?|svg)$/i.test(activePath)
  const [previewSourceUrl, setPreviewSourceUrl] = useState('')
  const [previewKind, setPreviewKind] = useState<'html' | 'svg' | ''>('')
  const [previewError, setPreviewError] = useState('')
  const projectRef = useRef(projectId)
  const listingRequestRef = useRef(0)
  const fileRequestRef = useRef(0)
  const searchRequestRef = useRef(0)
  const proposalListRequestRef = useRef(0)
  const proposalDetailRequestRef = useRef(0)
  const initialFileRequestRef = useRef('')

  useEffect(() => {
    setPreviewSourceUrl('')
    setPreviewKind('')
    setPreviewError('')
    if (tab !== 'preview' || !canPreview || !projectId || !activePath) return
    const controller = new AbortController()
    let createdUrl = ''
    const encodedPath = activePath.split('/').map(encodeURIComponent).join('/')
    const isSvg = /\.svg$/i.test(activePath)
    const load = async () => {
      const response = await fetch(`${API_BASE}/projects/${projectId}/files/preview/${encodedPath}`, {
        headers: authHeaders(),
        signal: controller.signal,
      })
      if (!response.ok) throw new Error(`Preview request failed (${response.status}).`)
      if (isSvg) {
        const svgText = await response.text()
        if (controller.signal.aborted) return
        createdUrl = URL.createObjectURL(new Blob([svgText], { type: 'image/svg+xml' }))
        setPreviewKind('svg')
      } else {
        const source = await response.text()
        if (controller.signal.aborted) return
        const sanitized = buildStaticPreviewDocument(source)
        createdUrl = URL.createObjectURL(new Blob([sanitized], { type: 'text/html' }))
        setPreviewKind('html')
      }
      setPreviewSourceUrl(createdUrl)
    }
    load().catch(caught => {
      if ((caught as { name?: string } | null)?.name === 'AbortError') return
      setPreviewError(errorText(caught))
    })
    return () => {
      controller.abort()
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [tab, canPreview, projectId, activePath])
  const selectedFile = activePath
  const draft = activeTab?.draft ?? ''
  const fileContent = activeTab?.content ?? ''
  const fileSha = activeTab?.sha ?? ''
  const fileSize = activeTab?.size ?? 0
  const fileError = activeTab?.error ?? ''
  const activeDirty = activeTab !== null && draft !== fileContent
  const hasUnsaved = openTabs.some(item => item.draft !== item.content)
  const breadcrumbs = useMemo(() => (currentPath ? currentPath.split('/').filter(Boolean) : []), [currentPath])
  const projectName = projects.find(project => project.id === projectId)?.name

  const setQuery = useCallback(
    (next: { project?: string; tab?: 'files' | 'proposals' | 'preview'; proposal?: string }) => {
      const values: Record<string, string> = {}
      const projectValue = next.project !== undefined ? next.project : projectId
      const tabValue = next.tab !== undefined ? next.tab : tab
      const proposalValue = next.proposal !== undefined ? next.proposal : queryProposal
      if (projectValue) values.project = projectValue
      if (tabValue === 'proposals') values.tab = 'proposals'
      if (tabValue === 'preview') values.tab = 'preview'
      if (proposalValue && tabValue === 'proposals') values.proposal = proposalValue
      setParams(values, { replace: true })
    },
    [projectId, tab, queryProposal, setParams],
  )

  const upsertTab = useCallback((path: string, patch: Partial<OpenTab>) => {
    setOpenTabs(tabsNow => {
      if (tabsNow.some(item => item.path === path)) {
        return tabsNow.map(item => (item.path === path ? { ...item, ...patch } : item))
      }
      return [...tabsNow, { path, content: '', draft: '', sha: '', size: 0, error: '', ...patch }]
    })
  }, [])

  function setDraft(next: string) {
    if (!activePath) return
    upsertTab(activePath, { draft: next })
    setSaveError('')
    setSaveNotice('')
  }

  function activateTab(path: string) {
    setActivePath(path)
    setSaveError('')
    setSaveNotice('')
  }

  function openFile(path: string) {
    if (openTabs.some(item => item.path === path)) {
      activateTab(path)
      return
    }
    void loadFile(path)
  }

  function closeTab(path: string) {
    const target = openTabs.find(item => item.path === path)
    if (target && target.draft !== target.content && !window.confirm(`Discard unsaved changes in ${path}?`)) return
    const index = openTabs.findIndex(item => item.path === path)
    const remaining = openTabs.filter(item => item.path !== path)
    setOpenTabs(remaining)
    if (activePath === path) {
      const next = remaining[Math.min(index, remaining.length - 1)]
      setActivePath(next ? next.path : '')
      setSaveError('')
      setSaveNotice('')
    }
  }

  const resetWorkspace = useCallback(() => {
    listingRequestRef.current += 1
    fileRequestRef.current += 1
    searchRequestRef.current += 1
    proposalListRequestRef.current += 1
    proposalDetailRequestRef.current += 1
    setLoadingListing(false)
    setLoadingFile(false)
    setSaving(false)
    setSearchBusy(false)
    setProposalsLoading(false)
    setDetailLoading(false)
    setNewFileOpen(false)
    setNewFileBusy(false)
    setNewFileError('')
    setNewFolderOpen(false)
    setNewFolderBusy(false)
    setNewFolderError('')
    setRenameOpen(false)
    setRenameBusy(false)
    setRenameError('')
    setDeleteOpen(false)
    setPendingBusy('')
    setApplyBusy('')
    setRejectBusy(false)
    setListing(null)
    setCurrentPath('')
    setOpenTabs([])
    setActivePath('')
    setSaveError('')
    setSaveNotice('')
    setSearchInput('')
    setSearchResult(null)
    setSearchError('')
    setPendingAction(null)
    setProposals([])
    setDetail(null)
    setPreview(null)
    setDetailError('')
    setApplyPending(null)
    setApplyResult(null)
    setApplyBusy('')
    setRejectBusy(false)
  }, [])

  useEffect(() => {
    if (queryProject !== projectId) {
      projectRef.current = queryProject
      setProjectId(queryProject)
      resetWorkspace()
      setListingError('')
      setError('')
      setNotice('')
      setProposalsError('')
    }
  }, [queryProject, projectId, resetWorkspace])

  useEffect(() => {
    if (queryTab !== tab) setTab(queryTab)
  }, [queryTab, tab])

  const loadListing = useCallback(
    async (project: string, path: string) => {
      if (!project || projectRef.current !== project) return
      const requestId = ++listingRequestRef.current
      setLoadingListing(true)
      setListingError('')
      try {
        const data = await api.get<Listing>(withQuery(`/projects/${encodeURIComponent(project)}/files`, { path }))
        if (requestId !== listingRequestRef.current || projectRef.current !== project) return
        setListing(data)
      } catch (reason) {
        if (requestId === listingRequestRef.current && projectRef.current === project) {
          setListingError(errorText(reason, 'Could not read the project workspace.'))
        }
      } finally {
        if (requestId === listingRequestRef.current) setLoadingListing(false)
      }
    },
    [],
  )

  useEffect(() => {
    if (!projectId) return
    void loadListing(projectId, currentPath)
  }, [projectId, currentPath, loadListing])

  const loadProposals = useCallback(async (silent = false) => {
    const targetProject = projectId
    if (!targetProject || projectRef.current !== targetProject) return
    const requestId = ++proposalListRequestRef.current
    if (!silent) setProposalsLoading(true)
    setProposalsError('')
    try {
      const data = await api.get<ProposalSummary[]>(
        withQuery('/proposals', { project_id: targetProject, status: proposalFilter || undefined, limit: 100 }),
      )
      if (requestId !== proposalListRequestRef.current || projectRef.current !== targetProject) return
      setProposals(data)
    } catch (reason) {
      if (requestId === proposalListRequestRef.current && projectRef.current === targetProject) {
        setProposalsError(errorText(reason, 'Could not load proposals.'))
      }
    } finally {
      if (requestId === proposalListRequestRef.current && !silent) setProposalsLoading(false)
    }
  }, [projectId, proposalFilter])

  useEffect(() => {
    if (!projectId || tab !== 'proposals') return
    void loadProposals()
  }, [projectId, tab, loadProposals])

  const loadProposalDetail = useCallback(async (proposalId: string) => {
    const targetProject = projectRef.current
    const requestId = ++proposalDetailRequestRef.current
    setDetailLoading(true)
    setDetailError('')
    setApplyPending(null)
    setApplyResult(null)
    try {
      const [record, previewData] = await Promise.all([
        api.get<ProposalDetail>(`/proposals/${encodeURIComponent(proposalId)}`),
        api.get<ProposalPreview>(`/proposals/${encodeURIComponent(proposalId)}/preview`),
      ])
      if (requestId !== proposalDetailRequestRef.current || projectRef.current !== targetProject) return
      setDetail(record)
      setPreview(previewData)
    } catch (reason) {
      if (requestId === proposalDetailRequestRef.current && projectRef.current === targetProject) {
        setDetail(null)
        setPreview(null)
        setDetailError(errorText(reason, 'Could not load the proposal.'))
      }
    } finally {
      if (requestId === proposalDetailRequestRef.current) setDetailLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!queryProposal || queryTab !== 'proposals') return
    if (detail?.id === queryProposal && !detailError) return
    void loadProposalDetail(queryProposal)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryProposal, queryTab])

  function changeProject(nextProject: string) {
    if (hasUnsaved && !window.confirm('Discard unsaved file changes and switch projects?')) return
    projectRef.current = nextProject
    setProjectId(nextProject)
    resetWorkspace()
    setListingError('')
    setError('')
    setNotice('')
    setProposalsError('')
    const values: Record<string, string> = { tab }
    if (nextProject) values.project = nextProject
    setParams(values, { replace: true })
  }

  function changeTab(nextTab: 'files' | 'proposals' | 'preview') {
    setTab(nextTab)
    setQuery({ tab: nextTab, proposal: '' })
    setDetail(null)
    setPreview(null)
    setDetailError('')
  }

  async function loadFile(path: string) {
    const targetProject = projectRef.current
    if (!targetProject || !path) return
    const requestId = ++fileRequestRef.current
    setLoadingFile(true)
    setSaveError('')
    setSaveNotice('')
    setPendingAction(null)
    try {
      const data = await api.get<FileContent>(withQuery(`/projects/${encodeURIComponent(targetProject)}/files/content`, { path }))
      if (requestId !== fileRequestRef.current || projectRef.current !== targetProject) return
      setActivePath(data.path)
      upsertTab(data.path, {
        content: data.content,
        draft: data.content,
        sha: data.sha256,
        size: data.size_bytes,
        error: '',
      })
    } catch (reason) {
      if (requestId !== fileRequestRef.current || projectRef.current !== targetProject) return
      setActivePath(path)
      const message = errorText(reason, 'Could not open this file as UTF-8 text.')
      setOpenTabs(tabsNow =>
        tabsNow.some(item => item.path === path)
          ? tabsNow.map(item => (item.path === path ? { ...item, error: message } : item))
          : [...tabsNow, { path, content: '', draft: '', sha: '', size: 0, error: message }],
      )
    } finally {
      if (requestId === fileRequestRef.current) setLoadingFile(false)
    }
  }

  useEffect(() => {
    if (!queryFile || !projectId || projectRef.current !== projectId) return
    const requestKey = `${projectId}:${queryFile}`
    if (initialFileRequestRef.current === requestKey) return
    initialFileRequestRef.current = requestKey
    void loadFile(queryFile)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryFile, projectId])

  function openEntry(entry: Entry) {
    if (entry.kind === 'directory') {
      setCurrentPath(entry.path)
      return
    }
    openFile(entry.path)
  }

  function navigateFolder(path: string) {
    setCurrentPath(path)
  }

  async function runSearch(event: FormEvent) {
    event.preventDefault()
    const targetProject = projectRef.current
    if (!targetProject || searchBusy) return
    const query = searchInput.trim()
    if (query.length < 2) {
      setSearchError('Enter at least 2 characters to search.')
      return
    }
    const requestId = ++searchRequestRef.current
    setSearchBusy(true)
    setSearchError('')
    try {
      const data = await api.get<SearchResult>(
        withQuery(`/projects/${encodeURIComponent(targetProject)}/files/search`, { q: query }),
      )
      if (requestId !== searchRequestRef.current || projectRef.current !== targetProject) return
      setSearchResult(data)
    } catch (reason) {
      if (requestId === searchRequestRef.current && projectRef.current === targetProject) {
        setSearchError(errorText(reason, 'Search failed.'))
      }
    } finally {
      if (requestId === searchRequestRef.current) setSearchBusy(false)
    }
  }

  function openSearchMatch(match: SearchMatch) {
    const path = match.path
    const dir = parentOf(path)
    if (dir !== currentPath && !searchResult) setCurrentPath(dir)
    openFile(path)
  }

  async function saveFile(event?: FormEvent) {
    event?.preventDefault()
    const targetProject = projectRef.current
    const path = activePath
    if (!targetProject || !path || !activeTab || activeTab.draft === activeTab.content || saving) return
    const snapshot = activeTab.draft
    setSaving(true)
    setSaveError('')
    setSaveNotice('')
    try {
      const result = await api.put<WriteResult>(`/projects/${encodeURIComponent(targetProject)}/files/content`, {
        path,
        content: snapshot,
        expected_sha256: activeTab.sha,
      })
      if (projectRef.current !== targetProject) return
      upsertTab(path, { content: snapshot, sha: result.sha256, size: result.size_bytes })
      setSaveNotice('Saved locally. The file hash was checked before writing.')
      setNotice('')
      void loadListing(targetProject, currentPath)
    } catch (reason) {
      if (projectRef.current === targetProject) setSaveError(errorText(reason, 'Save failed.'))
    } finally {
      if (projectRef.current === targetProject) setSaving(false)
    }
  }

  function openNewFile() {
    if (!projectId) return
    setNewFilePath('')
    setNewFileContent('')
    setNewFileError('')
    setNewFileOpen(true)
  }

  async function createFile(event: FormEvent) {
    event.preventDefault()
    if (!projectId || newFileBusy) return
    const fullPath = normalizePath(newFilePath)
    if (!fullPath) {
      setNewFileError('Enter a relative file path.')
      return
    }
    setNewFileBusy(true)
    setNewFileError('')
    try {
      const parent = parentOf(fullPath)
      if (parent) {
        try {
          await api.post(`/projects/${encodeURIComponent(projectId)}/files/directory`, { path: parent })
        } catch (reason) {
          if (!(reason instanceof ApiError && reason.status === 409)) throw reason
        }
      }
      const result = await api.put<WriteResult>(`/projects/${encodeURIComponent(projectId)}/files/content`, {
        path: fullPath,
        content: newFileContent,
      })
      setNewFileOpen(false)
      setNotice(`Created ${result.path} (${formatBytes(result.size_bytes)}).`)
      setSearchResult(null)
      setCurrentPath(parent)
      void loadListing(projectId, parent)
      upsertTab(result.path, {
        content: newFileContent,
        draft: newFileContent,
        sha: result.sha256,
        size: result.size_bytes,
        error: '',
      })
      setActivePath(result.path)
      setSaveError('')
      setSaveNotice('')
    } catch (reason) {
      setNewFileError(errorText(reason, 'Could not create the file.'))
    } finally {
      setNewFileBusy(false)
    }
  }

  function openNewFolder() {
    if (!projectId) return
    setNewFolderPath('')
    setNewFolderError('')
    setNewFolderOpen(true)
  }

  async function createFolder(event: FormEvent) {
    event.preventDefault()
    if (!projectId || newFolderBusy) return
    const fullPath = normalizePath(newFolderPath)
    if (!fullPath) {
      setNewFolderError('Enter a relative folder path.')
      return
    }
    setNewFolderBusy(true)
    setNewFolderError('')
    try {
      const result = await api.post<{ path: string }>(`/projects/${encodeURIComponent(projectId)}/files/directory`, {
        path: fullPath,
      })
      setNewFolderOpen(false)
      setNotice(`Created folder ${result.path}.`)
      void loadListing(projectId, currentPath)
    } catch (reason) {
      setNewFolderError(errorText(reason, 'Could not create the folder.'))
    } finally {
      setNewFolderBusy(false)
    }
  }

  function openRename() {
    if (!selectedFile || !fileSha) return
    setRenameTarget(selectedFile)
    setRenameError('')
    setRenameOpen(true)
  }

  async function requestRenameApproval(event: FormEvent) {
    event.preventDefault()
    if (!projectId || !selectedFile || !fileSha || renameBusy) return
    const toPath = normalizePath(renameTarget)
    if (!toPath || toPath === selectedFile) {
      setRenameError('Enter a different destination path.')
      return
    }
    setRenameBusy(true)
    setRenameError('')
    try {
      const approval = await createApproval(
        'file_rename',
        projectId,
        { from_path: selectedFile, to_path: toPath, expected_sha256: fileSha },
        `Rename ${selectedFile} to ${toPath}.`,
      )
      setRenameOpen(false)
      setPendingAction({ approval, kind: 'file_rename', fromPath: selectedFile, toPath, sha: fileSha })
      setNotice(`Approval ${approval.id} created (kind file_rename). Approve it here or in Security Center, then complete the rename.`)
    } catch (reason) {
      setRenameError(errorText(reason, 'Could not create the rename approval.'))
    } finally {
      setRenameBusy(false)
    }
  }

  async function requestDeleteApproval() {
    if (!projectId || !selectedFile || !fileSha) return
    setPendingBusy('request-delete')
    setError('')
    try {
      const approval = await createApproval(
        'file_delete',
        projectId,
        { path: selectedFile, expected_sha256: fileSha },
        `Delete ${selectedFile} from the project workspace.`,
      )
      setDeleteOpen(false)
      setPendingAction({ approval, kind: 'file_delete', fromPath: selectedFile, sha: fileSha })
      setNotice(`Approval ${approval.id} created (kind file_delete). Approve it here or in Security Center, then complete the delete.`)
    } catch (reason) {
      setError(errorText(reason, 'Could not create the delete approval.'))
    } finally {
      setPendingBusy('')
    }
  }

  async function executeFileAction(approveFirst: boolean) {
    if (!projectId || !pendingAction || pendingBusy) return
    const action = pendingAction
    setPendingBusy('execute')
    setError('')
    try {
      if (approveFirst) {
        await decideApproval(action.approval.id, true, `Approved on Code Workspace page to ${action.kind === 'file_delete' ? 'delete' : 'rename'} a file.`)
      }
      if (action.kind === 'file_delete') {
        await api.post(`/projects/${encodeURIComponent(projectId)}/files/delete`, {
          path: action.fromPath,
          expected_sha256: action.sha,
          approval_id: action.approval.id,
        })
        setPendingAction(null)
        setOpenTabs(tabsNow => tabsNow.filter(item => item.path !== action.fromPath))
        setActivePath(current => (current === action.fromPath ? '' : current))
        setSaveError('')
        setSaveNotice('')
        setNotice(`Deleted ${action.fromPath}. Approval consumed.`)
      } else {
        const result = await api.post<{ path: string; sha256: string }>(
          `/projects/${encodeURIComponent(projectId)}/files/rename`,
          {
            from_path: action.fromPath,
            to_path: action.toPath,
            expected_sha256: action.sha,
            approval_id: action.approval.id,
          },
        )
        setPendingAction(null)
        setOpenTabs(tabsNow =>
          tabsNow.map(item => (item.path === action.fromPath ? { ...item, path: result.path, sha: result.sha256 } : item)),
        )
        setActivePath(result.path)
        setNotice(`Renamed to ${result.path}. Approval consumed.`)
      }
      void loadListing(projectId, currentPath)
      if (searchResult) setSearchResult(null)
    } catch (reason) {
      setError(errorText(reason, 'The approved file operation failed.'))
      setPendingAction(null)
      void loadListing(projectId, currentPath)
      if (action.kind === 'file_rename') {
        void loadFile(action.fromPath)
      }
    } finally {
      setPendingBusy('')
    }
  }

  function openProposal(proposalId: string) {
    setTab('proposals')
    setDetail(null)
    setPreview(null)
    setApplyResult(null)
    setApplyPending(null)
    setDetailError('')
    setQuery({ tab: 'proposals', proposal: proposalId })
    void loadProposalDetail(proposalId)
  }

  function closeProposal() {
    setDetail(null)
    setPreview(null)
    setDetailError('')
    setDetailLoading(false)
    setApplyPending(null)
    setApplyResult(null)
    const values: Record<string, string> = { tab: 'proposals' }
    if (projectId) values.project = projectId
    setParams(values, { replace: true })
  }

  async function requestApplyApproval() {
    if (!detail) return
    setApplyBusy('request')
    setDetailError('')
    try {
      const approval = await createApproval(
        'proposal_apply',
        detail.id,
        {},
        `Apply proposal "${detail.title}" to project workspace after review.`,
      )
      setApplyPending(approval)
      setDetailError('')
    } catch (reason) {
      setDetailError(errorText(reason, 'Could not create the apply approval.'))
    } finally {
      setApplyBusy('')
    }
  }

  async function executeApply(approveFirst: boolean) {
    if (!detail || !applyPending || applyBusy) return
    setApplyBusy('execute')
    setDetailError('')
    try {
      if (approveFirst) {
        await decideApproval(applyPending.id, true, 'Approved on Code Workspace page to apply a reviewed proposal.')
      }
      const result = await api.post<ProposalDetail>(`/proposals/${encodeURIComponent(detail.id)}/apply`, {
        approval_id: applyPending.id,
      })
      setDetail(result)
      setApplyResult(result)
      setApplyPending(null)
      if (result.status === 'applied' || result.status === 'partially_applied') {
        setNotice(`Proposal ${shortId(detail.id)} ${result.status === 'applied' ? 'applied' : 'partially applied'}.`)
        // Refresh the file tree after writes/deletes, without reloading editor tabs or discarding drafts.
        void loadListing(projectId, currentPath)
      }
      void loadProposals(true)
      if (result.status === 'conflict') {
        try {
          setPreview(await api.get<ProposalPreview>(`/proposals/${encodeURIComponent(detail.id)}/preview`))
        } catch {
          // Keep the previous preview; the conflict message is already shown.
        }
      }
    } catch (reason) {
      setDetailError(errorText(reason, 'Could not apply the proposal.'))
      void loadProposals(true)
    } finally {
      setApplyBusy('')
    }
  }

  async function rejectProposal() {
    if (!detail || rejectBusy) return
    setRejectBusy(true)
    setDetailError('')
    try {
      const result = await api.post<ProposalDetail>(`/proposals/${encodeURIComponent(detail.id)}/reject`)
      setDetail(result)
      setApplyPending(null)
      setNotice(`Proposal ${shortId(detail.id)} rejected. No files were changed.`)
      void loadProposals(true)
    } catch (reason) {
      setDetailError(errorText(reason, 'Could not reject the proposal.'))
    } finally {
      setRejectBusy(false)
    }
  }

  const statusByPath = useMemo(() => {
    const map = new Map<string, string>()
    for (const change of detail?.changes ?? []) map.set(change.path, change.status)
    return map
  }, [detail])

  return (
    <section className="page-shell">
      <PageHeader
        icon={<Code2 size={21} />}
        title="Code Workspace"
        description="Browse and edit project files with hash-guarded saves, review AI proposals with diffs, and apply changes only after explicit approval."
        actions={
          projectId ? (
            <>
              <button className="ghost-button small-button" onClick={() => void loadListing(projectId, currentPath)} disabled={loadingListing}>
                <RefreshCw size={13} /> Refresh
              </button>
              {tab === 'files' ? (
                <>
                  <button className="secondary-button small-button" onClick={openNewFolder}>
                    <FolderPlus size={14} /> New folder
                  </button>
                  <button className="primary-button small-button" onClick={openNewFile}>
                    <FilePlus2 size={14} /> New file
                  </button>
                </>
              ) : (
                <button className="ghost-button small-button" onClick={() => void loadProposals()} disabled={proposalsLoading}>
                  <RefreshCw size={13} /> Refresh proposals
                </button>
              )}
            </>
          ) : undefined
        }
      />

      <div className="panel toolbar-panel">
        <div className="toolbar-row">
          <ProjectSelect projects={projects} value={projectId} onChange={changeProject} label="Project" />
          <div className="form-field">
            <span>View</span>
            <div className="segmented">
              <button type="button" className={tab === 'files' ? 'chosen' : ''} onClick={() => changeTab('files')} disabled={!projectId}>
                <FileCode2 size={13} /> Files
              </button>
              <button type="button" className={tab === 'proposals' ? 'chosen' : ''} onClick={() => changeTab('proposals')} disabled={!projectId}>
                <GitCompareArrows size={13} /> Proposals
              </button>
              <button
                type="button"
                className={tab === 'preview' ? 'chosen' : ''}
                onClick={() => changeTab('preview')}
                disabled={!projectId || !canPreview}
                title={canPreview ? 'Sandboxed preview of the saved file' : 'Open an HTML or SVG file to enable preview'}
              >
                <Eye size={13} /> Preview
              </button>
            </div>
          </div>
          {projectName && <span className="field-hint toolbar-note">Workspace: {projectName}</span>}
        </div>
      </div>

      {!projectId ? (
        <EmptyState icon={<Folder size={20} />} title="Choose a project">
          Select a project above to browse its workspace files and review AI code-change proposals. Project workspaces are isolated directories on this
          device.
        </EmptyState>
      ) : tab === 'files' ? (
        <>
          {error && <ErrorNotice message={error} />}
          {notice && (
            <div className="notice notice-ok" role="status">
              <CheckCircle2 size={15} /> <span>{notice}</span>
            </div>
          )}

          {pendingAction && (
            <div className="approval-inline" role="status">
              <div>
                <ShieldCheck size={15} />
                <div>
                  <strong>
                    Pending approval {pendingAction.approval.id} · {pendingAction.approval.kind}
                  </strong>
                  <p className="field-hint">
                    {pendingAction.kind === 'file_delete'
                      ? `Delete ${pendingAction.fromPath}`
                      : `Rename ${pendingAction.fromPath} → ${pendingAction.toPath}`}
                  </p>
                  <p className="field-hint">
                    Payload: <span className="mono">{JSON.stringify(pendingAction.approval.payload)}</span>
                  </p>
                  <p className="field-hint">
                    The file hash is part of the approval payload. If the file changes before execution, the operation is refused.
                  </p>
                </div>
              </div>
              <div className="approval-actions">
                <button className="primary-button small-button" onClick={() => void executeFileAction(true)} disabled={Boolean(pendingBusy)}>
                  {pendingBusy === 'execute' ? <Loader2 size={13} className="spin" /> : <ShieldCheck size={13} />}
                  {pendingAction.kind === 'file_delete' ? 'Approve & delete' : 'Approve & rename'}
                </button>
                <button className="secondary-button small-button" onClick={() => void executeFileAction(false)} disabled={Boolean(pendingBusy)}>
                  Use already-approved request
                </button>
                <button className="ghost-button small-button" onClick={() => setPendingAction(null)} disabled={Boolean(pendingBusy)}>
                  Dismiss
                </button>
              </div>
              <p className="field-hint">
                “Use already-approved request” is for approvals you decided in Security Center. Dismissing leaves the request pending there.
              </p>
            </div>
          )}

          <div className="workspace-browser">
            <aside className="file-explorer">
              <form className="explorer-search" onSubmit={runSearch}>
                <input
                  className="input"
                  value={searchInput}
                  onChange={event => setSearchInput(event.target.value)}
                  placeholder="Search file names & text…"
                  aria-label="Search project files"
                />
                <button className="icon-button" type="submit" disabled={searchBusy} aria-label="Search files" title="Search files">
                  {searchBusy ? <Loader2 size={14} className="spin" /> : <Search size={14} />}
                </button>
              </form>
              {searchError && (
                <p className="file-tree-message error-text" role="alert">
                  {searchError}
                </p>
              )}
              {searchResult ? (
                <div className="search-results">
                  <div className="file-explorer-header">
                    <strong>RESULTS · {searchResult.matches.length}</strong>
                    <button className="ghost-button small-button" onClick={() => { setSearchResult(null); setSearchError('') }}>
                      <X size={12} /> Clear
                    </button>
                  </div>
                  <p className="file-tree-message">
                    “{searchResult.query}” across {searchResult.scanned_files} scanned file(s)
                    {searchResult.truncated ? ' · results truncated' : ''}
                  </p>
                  {searchResult.matches.length === 0 ? (
                    <p className="file-tree-message">No matches found. Binary files, ignored folders, and files over 512 KB are skipped.</p>
                  ) : (
                    searchResult.matches.map((match, index) => (
                      <button
                        key={`${match.path}-${match.line}-${index}`}
                        className={`search-hit ${selectedFile === match.path ? 'selected' : ''}`}
                        onClick={() => openSearchMatch(match)}
                      >
                        <span className="search-hit-path">
                          {match.path}
                          {match.line > 0 ? `:${match.line}` : ' · filename'}
                        </span>
                        <span className="search-hit-text">{match.text.slice(0, 160)}</span>
                      </button>
                    ))
                  )}
                </div>
              ) : (
                <>
                  <div className="file-explorer-header">
                    <strong>FILES</strong>
                    <span>{listing?.entries.length ?? 0} items</span>
                  </div>
                  <div className="file-breadcrumbs">
                    <button className={!currentPath ? 'current' : ''} onClick={() => navigateFolder('')}>
                      Root
                    </button>
                    {breadcrumbs.map((part, index) => {
                      const path = breadcrumbs.slice(0, index + 1).join('/')
                      return (
                        <span className="breadcrumb-part" key={path}>
                          <ChevronRight size={12} />
                          <button className={index === breadcrumbs.length - 1 ? 'current' : ''} onClick={() => navigateFolder(path)}>
                            {part}
                          </button>
                        </span>
                      )
                    })}
                  </div>
                  {currentPath !== '' && (
                    <button className="parent-folder" onClick={() => navigateFolder(listing?.parent_path ?? '')}>
                      <Undo2 size={13} /> Parent folder
                    </button>
                  )}
                  {loadingListing ? (
                    <LoadingBlock label="Loading files…" />
                  ) : listingError ? (
                    <p className="file-tree-message error-text" role="alert">
                      {listingError}
                    </p>
                  ) : listing && listing.entries.length > 0 ? (
                    <div className="file-list">
                      {listing.entries.map(entry => (
                        <button
                          key={entry.path}
                          className={`file-entry ${selectedFile === entry.path ? 'selected' : ''} ${
                            openTabs.some(item => item.path === entry.path) ? 'open' : ''
                          } ${entry.kind}`}
                          onClick={() => openEntry(entry)}
                          title={entry.path}
                        >
                          {entry.kind === 'directory' ? <Folder size={15} /> : <File size={15} />}
                          <span>{entry.name}</span>
                          {entry.kind === 'directory' ? <ChevronRight size={13} /> : <small>{formatBytes(entry.size_bytes)}</small>}
                        </button>
                      ))}
                      {listing.truncated && <p className="file-tree-message">Showing the first entries in this folder.</p>}
                    </div>
                  ) : (
                    <div className="file-tree-message">
                      This folder is empty. Create a folder or file to get started.
                    </div>
                  )}
                </>
              )}
            </aside>

            <CodeEditor
              tabs={openTabs.map(item => ({ path: item.path, dirty: item.draft !== item.content }))}
              activePath={activePath}
              value={draft}
              baseline={fileContent}
              sha={fileSha}
              size={fileSize}
              loading={loadingFile}
              saving={saving}
              loadError={fileError}
              saveError={saveError}
              saveNotice={saveNotice}
              onActivate={activateTab}
              onClose={closeTab}
              onChange={setDraft}
              onSave={() => void saveFile()}
              onReload={() => void loadFile(activePath)}
              onRename={openRename}
              onDelete={() => setDeleteOpen(true)}
            />
          </div>

          <p className="workspace-safety-note">
            <ShieldCheck size={12} /> Files are UTF-8 text up to 1 MB; symlinks, ignored folders (like .git, node_modules, .env) and binary files are blocked.
            Rename and delete require an approval whose payload includes the current file hash. Every AI-generated change is stored as a proposal first.
          </p>
        </>
      ) : tab === 'preview' ? (
        canPreview ? (
          <div className="workspace-preview">
            {previewError ? (
              <ErrorNotice message={previewError} />
            ) : previewSourceUrl ? (
              previewKind === 'svg' ? (
                <img className="preview-frame" title="File preview" src={previewSourceUrl} alt={`SVG preview of ${activePath}`} />
              ) : (
                <iframe className="preview-frame" title="File preview" sandbox="" src={previewSourceUrl} />
              )
            ) : (
              <LoadingBlock label="Loading sandboxed preview…" />
            )}
            <p className="field-hint">
              Sandboxed static preview of the last saved version of <code>{activePath}</code>. The runtime serves it with your credentials and this page
              renders it in a script-free blob sandbox with a strict Content-Security-Policy — scripts, forms, network loads, and top navigation are
              blocked. This is not a full browser runtime.
            </p>
          </div>
        ) : (
          <EmptyState icon={<Eye size={20} />} title="Nothing to preview">
            Open an HTML or SVG file in the Files view to preview it here in a script-free sandbox.
          </EmptyState>
        )
      ) : (
        <>
          {error && <ErrorNotice message={error} />}
          {notice && (
            <div className="notice notice-ok" role="status">
              <CheckCircle2 size={15} /> <span>{notice}</span>
            </div>
          )}
          <Section
            title="Code-change proposals"
            description="Proposals are prepared by agents and never write to files automatically. Review the diff, then apply with a fresh explicit approval."
            actions={
              <label className="inline-field">
                <span>Status</span>
                <select className="select" value={proposalFilter} onChange={event => setProposalFilter(event.target.value)}>
                  {PROPOSAL_STATUSES.map(status => (
                    <option key={status} value={status}>
                      {status === '' ? 'All statuses' : status.replace(/_/g, ' ')}
                    </option>
                  ))}
                </select>
              </label>
            }
          >
            {proposalsError && <ErrorNotice message={proposalsError} onRetry={() => void loadProposals()} />}
            {proposalsLoading && proposals.length === 0 ? (
              <LoadingBlock label="Loading proposals…" />
            ) : proposals.length === 0 ? (
              <EmptyState
                icon={<FileDiff size={20} />}
                title="No proposals for this project"
                action={
                  <button className="secondary-button small-button" onClick={() => changeTab('files')}>
                    <FileCode2 size={13} /> Open files
                  </button>
                }
              >
                Run an autonomous task that changes code, and its builder agents will produce proposals here for review. Nothing is written until you
                approve a proposal.
              </EmptyState>
            ) : (
              <div className="list-stack">
                {proposals.map(proposal => (
                  <article className="list-row" key={proposal.id}>
                    <div className="list-row-main">
                      <div className="list-row-title">
                        <strong>{proposal.title}</strong>
                        <StatusBadge status={proposal.status} />
                        <span className="mono field-hint">{shortId(proposal.id)}</span>
                      </div>
                      <p className="list-row-sub">
                        {proposal.change_count} file(s) · {proposal.applied_count} applied · created {formatDate(proposal.created_at)}
                        {proposal.run_id ? ` · run ${shortId(proposal.run_id)}` : ''}
                      </p>
                      {proposal.summary && <p className="list-row-snippet">{proposal.summary}</p>}
                    </div>
                    <div className="row-actions">
                      <button className="secondary-button small-button" onClick={() => openProposal(proposal.id)}>
                        <FileCode2 size={13} /> Review
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </Section>
        </>
      )}

      {newFileOpen && (
        <Modal
          title="New file"
          subtitle="Creates a new UTF-8 text file. Missing parent folders are created automatically."
          onClose={() => setNewFileOpen(false)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setNewFileOpen(false)} disabled={newFileBusy}>
                Cancel
              </button>
              <button className="primary-button" type="submit" form="new-file-form" disabled={newFileBusy}>
                {newFileBusy ? <Loader2 size={14} className="spin" /> : <FilePlus2 size={14} />} Create file
              </button>
            </>
          }
        >
          <form id="new-file-form" className="form-grid" onSubmit={createFile}>
            {newFileError && (
              <div className="notice notice-error" role="alert">
                <span>{newFileError}</span>
              </div>
            )}
            <label className="form-field">
              <span>Relative path</span>
              <input
                className="input"
                value={newFilePath}
                onChange={event => setNewFilePath(event.target.value)}
                placeholder={currentPath ? `${currentPath}/new-file.ts` : 'src/new-file.ts'}
                autoFocus
              />
              <p className="field-hint">Use forward slashes. The file must not already exist.</p>
            </label>
            <label className="form-field">
              <span>Initial content</span>
              <textarea
                className="textarea code-textarea"
                rows={10}
                value={newFileContent}
                onChange={event => setNewFileContent(event.target.value)}
                spellCheck={false}
                placeholder="File content…"
              />
            </label>
          </form>
        </Modal>
      )}

      {newFolderOpen && (
        <Modal
          title="New folder"
          subtitle="Creates a folder inside the current project workspace."
          onClose={() => setNewFolderOpen(false)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setNewFolderOpen(false)} disabled={newFolderBusy}>
                Cancel
              </button>
              <button className="primary-button" type="submit" form="new-folder-form" disabled={newFolderBusy}>
                {newFolderBusy ? <Loader2 size={14} className="spin" /> : <FolderPlus size={14} />} Create folder
              </button>
            </>
          }
        >
          <form id="new-folder-form" className="form-grid" onSubmit={createFolder}>
            {newFolderError && (
              <div className="notice notice-error" role="alert">
                <span>{newFolderError}</span>
              </div>
            )}
            <label className="form-field">
              <span>Relative folder path</span>
              <input
                className="input"
                value={newFolderPath}
                onChange={event => setNewFolderPath(event.target.value)}
                placeholder={currentPath ? `${currentPath}/new-folder` : 'src/components'}
                autoFocus
              />
            </label>
          </form>
        </Modal>
      )}

      {renameOpen && selectedFile && (
        <Modal
          title="Rename file"
          subtitle={`Renaming requires an explicit approval with kind file_rename and the current file hash.`}
          onClose={() => setRenameOpen(false)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setRenameOpen(false)} disabled={renameBusy}>
                Cancel
              </button>
              <button className="primary-button" type="submit" form="rename-form" disabled={renameBusy}>
                {renameBusy ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request rename approval
              </button>
            </>
          }
        >
          <form id="rename-form" className="form-grid" onSubmit={requestRenameApproval}>
            {renameError && (
              <div className="notice notice-error" role="alert">
                <span>{renameError}</span>
              </div>
            )}
            <div className="kv-row">
              <span>Current path</span>
              <strong className="mono">{selectedFile}</strong>
            </div>
            <label className="form-field">
              <span>New path</span>
              <input
                className="input"
                value={renameTarget}
                onChange={event => setRenameTarget(event.target.value)}
                autoFocus
              />
              <p className="field-hint">The destination folder must already exist. Existing destinations are refused.</p>
            </label>
          </form>
        </Modal>
      )}

      {deleteOpen && selectedFile && (
        <Modal
          title="Delete file"
          subtitle="Deleting requires an explicit approval with kind file_delete and the current file hash."
          onClose={() => setDeleteOpen(false)}
          footer={
            <>
              <button className="ghost-button" onClick={() => setDeleteOpen(false)} disabled={pendingBusy === 'request-delete'}>
                Cancel
              </button>
              <button className="primary-button danger-button" onClick={() => void requestDeleteApproval()} disabled={pendingBusy === 'request-delete'}>
                {pendingBusy === 'request-delete' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request delete approval
              </button>
            </>
          }
        >
          <div className="detail-stack">
            <div className="notice notice-warn">
              <AlertTriangle size={15} /> <span>This permanently removes the file from the local workspace after approval. It is not moved to a trash folder.</span>
            </div>
            <div className="kv-row">
              <span>File</span>
              <strong className="mono">{selectedFile}</strong>
            </div>
            <div className="kv-row">
              <span>Size</span>
              <strong>{formatBytes(fileSize)}</strong>
            </div>
            <div className="kv-row">
              <span>Current hash</span>
              <strong className="mono">{fileSha}</strong>
            </div>
            <p className="field-hint">
              If you edited the file externally after it was loaded, deletion will be refused. Requests can be approved here or in Security Center; an
              approved request is single-use.
            </p>
          </div>
        </Modal>
      )}

      {(detail || detailLoading || detailError) && queryTab === 'proposals' && (
        <Modal
          title={detail?.title ?? 'Proposal review'}
          subtitle={
            detail
              ? `${shortId(detail.id)} · ${detail.status} · created ${formatDate(detail.created_at)}${detail.run_id ? ` · run ${shortId(detail.run_id)}` : ''}`
              : 'Loading proposal…'
          }
          onClose={closeProposal}
          wide
          footer={
            <>
              {detail && !['applied', 'partially_applied', 'rejected'].includes(detail.status) && (
                <button className="ghost-button" onClick={() => void rejectProposal()} disabled={rejectBusy || Boolean(applyBusy)}>
                  {rejectBusy ? <Loader2 size={14} className="spin" /> : <X size={14} />} Reject proposal
                </button>
              )}
              {detail && detail.status === 'pending' && !applyPending && (
                <button className="primary-button" onClick={() => void requestApplyApproval()} disabled={Boolean(applyBusy)}>
                  {applyBusy === 'request' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Request apply approval
                </button>
              )}
              {detail && applyPending && (
                <>
                  <button className="primary-button" onClick={() => void executeApply(true)} disabled={Boolean(applyBusy)}>
                    {applyBusy === 'execute' ? <Loader2 size={14} className="spin" /> : <ShieldCheck size={14} />} Approve &amp; apply
                  </button>
                  <button className="secondary-button" onClick={() => void executeApply(false)} disabled={Boolean(applyBusy)}>
                    Use already-approved request
                  </button>
                </>
              )}
              <button className="ghost-button" onClick={closeProposal}>
                Close
              </button>
            </>
          }
        >
          {detailLoading && !detail ? (
            <LoadingBlock label="Loading proposal and diff preview…" />
          ) : detailError && !detail ? (
            <div className="detail-stack">
              <ErrorNotice message={detailError} onRetry={() => void loadProposalDetail(queryProposal)} />
              <p className="field-hint">Check that the proposal still exists for project {projectName ?? shortId(projectId)}.</p>
            </div>
          ) : detail ? (
            <div className="detail-stack">
              {detailError && <ErrorNotice message={detailError} />}
              {applyResult && (
                <div className={`notice ${applyResult.status === 'applied' ? 'notice-ok' : applyResult.status === 'partially_applied' ? 'notice-warn' : 'notice-error'}`}>
                  <span>
                    Apply result: <strong>{applyResult.status}</strong>
                    {applyResult.apply_error ? ` — ${applyResult.apply_error}` : ''}
                    {applyResult.failed && Object.keys(applyResult.failed).length > 0
                      ? ` · ${Object.keys(applyResult.failed).length} file(s) failed`
                      : ''}
                  </span>
                </div>
              )}
              {detail.apply_error && !applyResult && (
                <div className="notice notice-error">
                  <AlertTriangle size={15} /> <span>{detail.apply_error}</span>
                </div>
              )}
              {applyPending && (
                <div className="approval-inline">
                  <div>
                    <ShieldCheck size={15} />
                    <div>
                      <strong>
                        Pending approval {applyPending.id} · proposal_apply
                      </strong>
                      <p className="field-hint">
                        Payload: <span className="mono">{JSON.stringify(applyPending.payload)}</span>
                      </p>
                      <p className="field-hint">
                        Approving consumes this single-use approval and writes the reviewed changes. Conflicting files are never overwritten; if any file
                        changed, nothing is written and the proposal becomes conflicted.
                      </p>
                    </div>
                  </div>
                </div>
              )}
              {detail.summary && <p className="modal-text">{detail.summary}</p>}
              {detail.status === 'conflict' && (
                <div className="notice notice-error">
                  <AlertTriangle size={15} /> <span>This proposal had conflicts and was not applied. Regenerate the change from a new agent run.</span>
                </div>
              )}
              {preview?.has_conflicts && detail.status === 'pending' && (
                <div className="notice notice-warn">
                  <AlertTriangle size={15} /> <span>Preview detected conflicts. Applying will write nothing and mark the proposal conflicted.</span>
                </div>
              )}
              <div className="chip-wrap">
                <span className="chip">files: {detail.changes.length}</span>
                <span className="chip">status: {detail.status}</span>
                {detail.task_id && <span className="chip">task: {shortId(detail.task_id)}</span>}
                {detail.reviewed_at && <span className="chip">reviewed: {formatDate(detail.reviewed_at)}</span>}
              </div>

              {(preview?.files ?? []).map(file => {
                const changeStatus = statusByPath.get(file.path) ?? file.status
                return (
                  <article className="proposal-file" key={file.path}>
                    <div className="proposal-file-head">
                      <div>
                        <strong className="mono">{file.path}</strong>
                        <p className="field-hint">
                          <span className="badge badge-neutral">{file.action.toUpperCase()}</span>{' '}
                          <StatusBadge status={changeStatus} />{' '}
                          <span className="diff-stat">+{file.lines_added}</span> <span className="diff-stat">−{file.lines_removed}</span>
                        </p>
                      </div>
                      <span className="field-hint">
                        {file.exists_now ? 'File exists now' : 'New file'}
                      </span>
                    </div>
                    {file.rationale && <p className="task-desc">{file.rationale}</p>}
                    {file.conflicts.length > 0 && (
                      <div className="notice notice-error">
                        <AlertTriangle size={14} />
                        <span>{file.conflicts.join(' ')}</span>
                      </div>
                    )}
                    <details className="details-block" open={(preview?.files ?? []).length <= 2}>
                      <summary>Unified diff</summary>
                      {file.unified_diff ? (
                        <pre className="code-block diff-block">{file.unified_diff}</pre>
                      ) : (
                        <p className="field-hint">No textual difference produced (binary or empty content).</p>
                      )}
                    </details>
                  </article>
                )
              })}

              {preview && preview.files.length === 0 && (
                <p className="field-hint">The preview returned no files for this proposal.</p>
              )}

              <details className="details-block">
                <summary>Proposal record JSON</summary>
                <JsonView value={detail} maxHeight={240} />
              </details>
              <p className="field-hint">
                Applying writes only after a fresh approval (kind proposal_apply, payload {'{\u00a0}'}) is consumed. Files whose hash differs from the
                reviewed base are refused rather than overwritten.
              </p>
            </div>
          ) : null}
        </Modal>
      )}
    </section>
  )
}
