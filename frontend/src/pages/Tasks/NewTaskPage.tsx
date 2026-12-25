import { FormEvent, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowRight, ShieldCheck, Sparkles, Zap } from 'lucide-react'
import { createTask } from '../../services/tasks'

export default function NewTaskPage() {
  const [title, setTitle] = useState('')
  const [prompt, setPrompt] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const navigate = useNavigate()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !title.trim() || !prompt.trim()) return
    setBusy(true)
    setError('')
    try {
      await createTask(title.trim(), prompt.trim())
      navigate('/tasks', { state: { notice: 'Task saved locally. Review and approve it in Task History before execution.' } })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save this task.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="home-page">
      <div className="hero-mark"><span><Sparkles size={24} strokeWidth={1.5} /></span></div>
      <p className="eyebrow"><span /> YOUR LOCAL AI DEVELOPMENT WORKSPACE</p>
      <h1>Build something<br /><em>extraordinary.</em></h1>
      <p className="hero-description">One prompt. A whole AI team.<br />Your code stays in your control.</p>
      <form className="prompt-composer task-composer" onSubmit={submit}>
        <label className="field-label" htmlFor="task-title">Task title</label>
        <input id="task-title" value={title} onChange={event => setTitle(event.target.value)} maxLength={120} placeholder="e.g. Build a responsive landing page" required />
        <label className="field-label" htmlFor="task-prompt">What do you want to build?</label>
        <textarea id="task-prompt" value={prompt} onChange={event => setPrompt(event.target.value)} rows={4} maxLength={20000} placeholder="Describe the development task..." required />
        <div className="composer-footer">
          <span>Saved locally first · Approval required · No AI execution yet</span>
          <button type="submit" disabled={busy || !title.trim() || !prompt.trim()}>{busy ? 'Saving…' : 'Create task'} <ArrowRight size={14} /></button>
        </div>
      </form>
      {error && <p className="inline-notice" role="alert">{error}</p>}
      <div className="quick-actions">
        <article><Zap size={17} /><strong>Approval-gated tasks</strong><span>Review before work can be queued</span></article>
        <article><ShieldCheck size={17} /><strong>Local persistence</strong><span>Task records stay in your local database</span></article>
        <article><ArrowRight size={17} /><strong>Task history</strong><span><Link to="/tasks">View saved tasks</Link></span></article>
      </div>
      <p className="privacy-note"><ShieldCheck size={14} /> Tasks are stored by the local runtime. Creating a task does not execute code.</p>
    </section>
  )
}
