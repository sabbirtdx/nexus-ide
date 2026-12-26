import { FormEvent, useCallback, useEffect, useState } from 'react'
import { api, clearAccessToken, errorText, setAccessToken } from '../../services/api'
import { ErrorNotice, LoadingBlock, Section } from '../../components/ui'

type Role = 'admin' | 'editor' | 'viewer'

type UserRecord = {
  id: string
  username: string
  display_name: string
  role: Role
  disabled: boolean
  created_at: string
  updated_at: string
}

type AuthStatus = {
  accounts_enabled: boolean
  user_count: number
  roles: Role[]
  session_ttl_hours: number
}

type Me = {
  kind: string
  role: Role
  user_id: string | null
  username: string | null
  can_write: boolean
}

type SessionResponse = {
  token: string
  token_type: string
  expires_at: string
  user: UserRecord
}

export default function AccountsSection() {
  const [status, setStatus] = useState<AuthStatus | null>(null)
  const [me, setMe] = useState<Me | null>(null)
  const [users, setUsers] = useState<UserRecord[]>([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  const [loginUsername, setLoginUsername] = useState('')
  const [loginPassword, setLoginPassword] = useState('')
  const [newUsername, setNewUsername] = useState('')
  const [newDisplayName, setNewDisplayName] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [newRole, setNewRole] = useState<Role>('editor')

  const load = useCallback(async () => {
    try {
      const [statusData, meData] = await Promise.all([
        api.get<AuthStatus>('/auth/status'),
        api.get<Me>('/auth/me'),
      ])
      setStatus(statusData)
      setMe(meData)
      if (meData.role === 'admin' && meData.can_write) {
        setUsers(await api.get<UserRecord[]>('/auth/users'))
      } else {
        setUsers([])
      }
      setError('')
    } catch (err) {
      setError(errorText(err, 'Could not load accounts.'))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  async function runAction(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await action()
      await load()
    } catch (err) {
      setError(errorText(err, 'The account action failed.'))
    } finally {
      setBusy(false)
    }
  }

  function signIn(event: FormEvent) {
    event.preventDefault()
    void runAction(async () => {
      const session = await api.post<SessionResponse>('/auth/login', {
        username: loginUsername.trim(),
        password: loginPassword,
      })
      setAccessToken(session.token)
      setLoginUsername('')
      setLoginPassword('')
      setNotice(`Signed in as ${session.user.username} (${session.user.role}). This browser now sends the session token.`)
    })
  }

  function signOut() {
    void runAction(async () => {
      await api.post('/auth/logout')
      clearAccessToken()
      setNotice('Signed out. The session token was revoked and removed from this browser.')
    })
  }

  function createUser(event: FormEvent) {
    event.preventDefault()
    void runAction(async () => {
      const created = await api.post<UserRecord>('/auth/users', {
        username: newUsername.trim(),
        display_name: newDisplayName.trim(),
        password: newPassword,
        role: newRole,
      })
      setNewUsername('')
      setNewDisplayName('')
      setNewPassword('')
      setNotice(`Created ${created.username} (${created.role}).`)
    })
  }

  function changeRole(user: UserRecord, role: Role) {
    void runAction(async () => {
      const updated = await api.patch<UserRecord>(`/auth/users/${user.id}`, { role })
      setNotice(`Role for ${updated.username} is now ${updated.role}.`)
    })
  }

  function toggleDisabled(user: UserRecord) {
    void runAction(async () => {
      const updated = await api.patch<UserRecord>(`/auth/users/${user.id}`, { disabled: !user.disabled })
      setNotice(`${updated.username} is now ${updated.disabled ? 'disabled (sessions revoked)' : 'enabled'}.`)
    })
  }

  function removeUser(user: UserRecord) {
    void runAction(async () => {
      await api.delete(`/auth/users/${user.id}`)
      setNotice(`Deleted ${user.username}.`)
    })
  }

  return (
    <Section
      title="Accounts & roles"
      description="Local user accounts for remote and LAN access (admin, editor, viewer). Loopback stays the trusted operator; signed-in users get role-based permissions and only see projects they own."
    >
      <ErrorNotice message={error} onRetry={() => void load()} />
      {notice && <p className="field-hint" role="status">{notice}</p>}
      {!status || !me ? (
        <LoadingBlock label="Loading accounts…" />
      ) : (
        <>
          <p className="field-hint">
            Accounts: {status.accounts_enabled ? `${status.user_count} configured` : 'none yet'} · sessions expire after {status.session_ttl_hours}h · current
            session: <strong>{me.username ?? me.kind}</strong> ({me.kind}, role {me.role})
          </p>
          {me.kind === 'user' ? (
            <div className="button-row">
              <button className="secondary-button" type="button" onClick={signOut} disabled={busy}>
                Sign out
              </button>
            </div>
          ) : (
            <form className="form-grid" onSubmit={signIn}>
              <label className="form-field">
                <span>Account username</span>
                <input
                  className="input"
                  autoComplete="username"
                  spellCheck={false}
                  value={loginUsername}
                  onChange={event => setLoginUsername(event.target.value)}
                />
              </label>
              <label className="form-field">
                <span>Account password</span>
                <input
                  className="input"
                  type="password"
                  autoComplete="current-password"
                  value={loginPassword}
                  onChange={event => setLoginPassword(event.target.value)}
                />
              </label>
              <div className="button-row">
                <button className="button" type="submit" disabled={busy || !loginUsername.trim() || !loginPassword}>
                  Sign in
                </button>
              </div>
            </form>
          )}
          {me.role === 'admin' && (
            <>
              <h3>User management</h3>
              {users.length === 0 ? (
                <p className="field-hint">No accounts yet. Create the first one below.</p>
              ) : (
                users.map(user => (
                  <div className="provider-status-row" key={user.id}>
                    <div>
                      <strong>{user.username}</strong>
                      <p className="field-hint">
                        {user.display_name || 'No display name'} · {user.role}
                        {user.disabled ? ' · disabled' : ''}
                      </p>
                    </div>
                    <div className="button-row">
                      <select
                        className="select"
                        aria-label={`Role for ${user.username}`}
                        value={user.role}
                        disabled={busy}
                        onChange={event => changeRole(user, event.target.value as Role)}
                      >
                        {status.roles.map(role => (
                          <option key={role} value={role}>
                            {role}
                          </option>
                        ))}
                      </select>
                      <button
                        className="secondary-button small-button"
                        type="button"
                        aria-label={`${user.disabled ? 'Enable' : 'Disable'} ${user.username}`}
                        disabled={busy}
                        onClick={() => toggleDisabled(user)}
                      >
                        {user.disabled ? 'Enable' : 'Disable'}
                      </button>
                      <button
                        className="secondary-button small-button"
                        type="button"
                        aria-label={`Delete ${user.username}`}
                        disabled={busy}
                        onClick={() => removeUser(user)}
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                ))
              )}
              <form className="form-grid" onSubmit={createUser}>
                <label className="form-field">
                  <span>New username</span>
                  <input
                    className="input"
                    autoComplete="off"
                    spellCheck={false}
                    value={newUsername}
                    onChange={event => setNewUsername(event.target.value)}
                  />
                </label>
                <label className="form-field">
                  <span>Display name</span>
                  <input
                    className="input"
                    autoComplete="off"
                    value={newDisplayName}
                    onChange={event => setNewDisplayName(event.target.value)}
                  />
                </label>
                <label className="form-field">
                  <span>New password</span>
                  <input
                    className="input"
                    type="password"
                    autoComplete="new-password"
                    value={newPassword}
                    onChange={event => setNewPassword(event.target.value)}
                  />
                </label>
                <label className="form-field">
                  <span>New role</span>
                  <select
                    className="select"
                    value={newRole}
                    onChange={event => setNewRole(event.target.value as Role)}
                  >
                    {status.roles.map(role => (
                      <option key={role} value={role}>
                        {role}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="button-row">
                  <button className="button" type="submit" disabled={busy || newUsername.trim().length < 3 || newPassword.length < 10}>
                    Create user
                  </button>
                </div>
              </form>
            </>
          )}
        </>
      )}
    </Section>
  )
}
