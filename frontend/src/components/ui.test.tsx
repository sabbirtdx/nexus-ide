import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { EmptyState, ErrorNotice, LoadingBlock, Notice, PageHeader, StateBadge, StatusBadge } from './ui'

describe('StateBadge', () => {
  it('renders capability states with monochrome badge classes', () => {
    const { container } = render(<StateBadge state="IMPLEMENTED AND VERIFIED" />)
    expect(container.querySelector('.badge-verified')).not.toBeNull()
    expect(screen.getByText('IMPLEMENTED AND VERIFIED')).toBeTruthy()

    render(<StateBadge state="BLOCKED ON THIS HOST" />)
    expect(document.querySelector('.badge-blocked')).not.toBeNull()

    render(<StateBadge state="NOT IMPLEMENTED" />)
    expect(document.querySelector('.badge-missing')).not.toBeNull()

    render(<StateBadge state="IMPLEMENTED BUT UNVERIFIED" />)
    expect(document.querySelector('.badge-unverified')).not.toBeNull()
  })

  it('falls back to a neutral badge for empty input', () => {
    const { container } = render(<StateBadge state="" />)
    expect(container.querySelector('.badge-neutral')).not.toBeNull()
    expect(screen.getByText('UNKNOWN')).toBeTruthy()
  })
})

describe('StatusBadge', () => {
  it('maps lifecycle statuses to monochrome badge classes', () => {
    const { container } = render(<StatusBadge status="completed" />)
    expect(container.querySelector('.badge-verified')).not.toBeNull()

    render(<StatusBadge status="failed" />)
    expect(document.querySelector('.badge-blocked')).not.toBeNull()

    render(<StatusBadge status="awaiting_approval" />)
    expect(document.querySelector('.badge-unverified')).not.toBeNull()

    render(<StatusBadge status="cancelled" />)
    expect(document.querySelector('.badge-neutral')).not.toBeNull()
  })
})

describe('PageHeader', () => {
  it('renders kicker, title, and description', () => {
    render(
      <PageHeader icon={<span />} kicker="SECTION" title="Page title" description="What this page does." />,
    )
    expect(screen.getByText('SECTION')).toBeTruthy()
    expect(screen.getByText('Page title')).toBeTruthy()
    expect(screen.getByText('What this page does.')).toBeTruthy()
  })
})

describe('ErrorNotice', () => {
  it('renders nothing without a message', () => {
    const { container } = render(<ErrorNotice message="" />)
    expect(container.firstChild).toBeNull()
  })

  it('renders the message as an alert and offers retry', () => {
    let clicked = 0
    render(<ErrorNotice message="Runtime unreachable" onRetry={() => (clicked += 1)} />)
    const alert = screen.getByRole('alert')
    expect(alert.textContent).toContain('Runtime unreachable')
    screen.getByText('Retry').click()
    expect(clicked).toBe(1)
  })
})

describe('Notice, LoadingBlock, EmptyState', () => {
  it('uses status semantics for non-error notices', () => {
    render(<Notice>All good</Notice>)
    expect(screen.getByRole('status').textContent).toContain('All good')
  })

  it('renders loading and empty states', () => {
    render(<LoadingBlock label="Loading projects…" />)
    expect(screen.getByText('Loading projects…')).toBeTruthy()

    render(
      <EmptyState title="No projects yet">
        Create a project to begin.
      </EmptyState>,
    )
    expect(screen.getByRole('heading', { name: 'No projects yet' })).toBeTruthy()
    expect(screen.getByText('Create a project to begin.')).toBeTruthy()
  })
})
