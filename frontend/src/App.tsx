import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import CognitoSignIn from './CognitoSignIn'
import CodeEditor from './CodeEditor'
import ReactMarkdown from 'react-markdown'
import { api, ApiError, type Files, type Job, type Problem, type ProblemSummary, type Submission } from './api'
import { configuredCognito, refreshSession, revokeSession, type CognitoConfig, type CognitoSession } from './cognito'

const AUTOSAVE_DELAY_MS = 750

function errorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code === 'workspace_conflict') {
    return 'Workspace changed elsewhere. Reload it before saving again.'
  }
  if (error instanceof ApiError && error.status === 401) {
    return 'Your credentials are invalid or expired. Sign in again.'
  }
  return error instanceof Error ? error.message : 'Something went wrong.'
}

function countSummary(job: Job): string | null {
  const summary = job.result?.summary
  if (!summary) return null
  return `${summary.passed} passed · ${summary.failed} failed · ${summary.errors} errors · ${summary.skipped} skipped`
}

function resultTone(job: Job | null): 'pass' | 'fail' | 'pending' {
  if (!job) return 'pending'
  const tests = job.result?.tests ?? []
  if (job.status === 'FAILED' || job.result?.verdict === 'FAIL' ||
      (job.result?.summary?.failed ?? 0) > 0 || (job.result?.summary?.errors ?? 0) > 0 ||
      tests.some((test) => test.status === 'FAILED' || test.status === 'ERROR')) return 'fail'
  if (job.status === 'COMPLETED' && job.result?.verdict === 'PASS') return 'pass'
  return 'pending'
}

const USER_TEST_TAB = 'My tests'

export default function App() {
  const [config] = useState(configuredCognito)
  const [connection, setConnection] = useState(0)
  return <EditorSession key={connection} config={config} onSignOut={() => setConnection((current) => current + 1)} />
}

function EditorSession({ config, onSignOut }: { config: CognitoConfig | null; onSignOut: () => void }) {
  const [tokenInput, setTokenInput] = useState('')
  const [token, setToken] = useState('')
  const [session, setSession] = useState<CognitoSession>()
  const [sessionError, setSessionError] = useState('')
  const [problems, setProblems] = useState<ProblemSummary[]>([])
  const [problem, setProblem] = useState<Problem | null>(null)
  const [files, setFiles] = useState<Files>({})
  const [savedFiles, setSavedFiles] = useState<Files>({})
  const [testDrafts, setTestDrafts] = useState<Record<string, string>>({})
  const [revision, setRevision] = useState(0)
  const [activeFile, setActiveFile] = useState('')
  const [submissions, setSubmissions] = useState<Submission[]>([])
  const [job, setJob] = useState<Job | null>(null)
  const [pollingJobId, setPollingJobId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const saveInFlight = useRef(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const problemId = problem?.id
  const dirty = Object.keys(files).some((name) => files[name] !== savedFiles[name])
  const editingTests = activeFile === USER_TEST_TAB

  async function loadProblem(currentToken: string, id: string) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const [detail, workspace, history] = await Promise.all([
        api.problem(currentToken, id),
        api.workspace(currentToken, id),
        api.submissions(currentToken, id),
      ])
      setProblem(detail)
      setFiles({ ...workspace.files })
      setSavedFiles({ ...workspace.files })
      setRevision(workspace.revision)
      setSaveError('')
      setActiveFile(Object.keys(workspace.files)[0] ?? '')
      setSubmissions(history.submissions)
      setJob(null)
      setPollingJobId(null)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function connect(currentToken: string) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const catalog = await api.problems(currentToken)
      setToken(currentToken)
      setProblems(catalog.problems)
      if (catalog.problems.length) {
        await loadProblem(currentToken, catalog.problems[0].id)
      }
      return true
    } catch (cause) {
      setError(errorMessage(cause))
      return false
    } finally {
      setBusy(false)
    }
  }

  async function connectLocal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (tokenInput.trim()) await connect(tokenInput.trim())
  }

  async function connectCognito(nextSession: CognitoSession) {
    if (await connect(nextSession.accessToken)) setSession(nextSession)
  }

  useEffect(() => {
    if (!config || !session) return
    let cancelled = false
    const timer = window.setTimeout(async () => {
      try {
        const refreshed = await refreshSession(config, session.refreshToken)
        if (cancelled) return
        setToken(refreshed.accessToken)
        setSession(refreshed)
      } catch {
        if (!cancelled) setSessionError('Could not refresh your session. Sign out and sign in again.')
      }
    }, Math.max(1000, (session.expiresIn - 60) * 1000))
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [config, session])

  function disconnect() {
    if (!config) {
      window.location.reload()
      return
    }
    if (dirty && !window.confirm('Sign out and discard unsaved edits?')) return
    if (session) void revokeSession(config, session.refreshToken).catch(() => {})
    onSignOut()
  }

  async function refreshCatalog() {
    try {
      setProblems((await api.problems(token)).problems)
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }

  const save = useCallback(async () => {
    if (!problemId || !dirty || busy || saveInFlight.current) return
    saveInFlight.current = true
    setSaving(true)
    setSaveError('')
    try {
      const saved = await api.save(token, problemId, files, revision)
      setSavedFiles({ ...saved.files })
      setRevision(saved.revision)
    } catch (cause) {
      setSaveError(errorMessage(cause))
    } finally {
      saveInFlight.current = false
      setSaving(false)
    }
  }, [busy, dirty, files, problemId, revision, token])

  useEffect(() => {
    if (!dirty || busy || saving || saveError) return
    const timer = window.setTimeout(save, AUTOSAVE_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [busy, dirty, save, saveError, saving])

  useEffect(() => {
    if (!dirty && !saving) return
    function warnBeforeLeaving(event: BeforeUnloadEvent) {
      event.preventDefault()
      event.returnValue = true
    }
    window.addEventListener('beforeunload', warnBeforeLeaving)
    return () => window.removeEventListener('beforeunload', warnBeforeLeaving)
  }, [dirty, saving])

  async function reloadWorkspace() {
    if (!problem) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const workspace = await api.workspace(token, problem.id)
      setFiles({ ...workspace.files })
      setSavedFiles({ ...workspace.files })
      setRevision(workspace.revision)
      setSaveError('')
      setNotice(`Loaded revision ${workspace.revision}.`)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function start(mode: 'run' | 'submit') {
    if (!problem) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const accepted = await api.start(token, problem.id, mode, { ...files }, testDrafts[problem.id])
      setJob({ jobId: accepted.jobId, problemId: problem.id, mode, status: accepted.status, submissionId: accepted.submissionId })
      setPollingJobId(accepted.jobId)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (!pollingJobId || !problem) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    const problemId = problem.id

    async function poll() {
      try {
        const latest = await api.job(token, pollingJobId!)
        if (cancelled) return
        setJob(latest)
        if (latest.status === 'COMPLETED' || latest.status === 'FAILED') {
          setPollingJobId(null)
          if (latest.mode === 'submit') {
            try {
              const history = await api.submissions(token, problemId)
              if (!cancelled) setSubmissions(history.submissions)
            } catch (cause) {
              if (!cancelled) setError(errorMessage(cause))
            }
          }
          return
        }
      } catch (cause) {
        if (cancelled) return
        setError(`Could not refresh job: ${errorMessage(cause)}`)
      }
      timer = setTimeout(poll, 1000)
    }

    timer = setTimeout(poll, 1000)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [pollingJobId, problem, token])

  return (
    <div className="app-shell">
      <header className="topbar">
        <div>
          <h1>SudoSolver</h1>
        </div>
        {token && <button type="button" className="text-button" onClick={disconnect} disabled={!!config && (busy || saving)}>{config ? 'Sign out' : 'Disconnect'}</button>}
      </header>

      {!token ? (
        config ? <CognitoSignIn config={config} onSignIn={connectCognito} connectionError={error} /> : <main className="connect-panel">
          <h2>Connect to the local API</h2>
          <p>Start <code>make api-local</code>, then paste the bearer token printed in its terminal.</p>
          <form onSubmit={connectLocal} className="connect-form">
            <label htmlFor="token">Local bearer token</label>
            <input id="token" type="password" autoComplete="off" value={tokenInput} onChange={(event) => setTokenInput(event.target.value)} />
            <button type="submit" disabled={busy || !tokenInput.trim()}>{busy ? 'Connecting…' : 'Connect'}</button>
          </form>
          {error && <p role="alert" className="error">{error}</p>}
        </main>
      ) : (
        <main className="workspace">
          <aside className="problem-panel">
            <button type="button" className="text-button" onClick={refreshCatalog}>Refresh problems</button>
            <label htmlFor="problem-select">Problem</label>
            <select id="problem-select" value={problem?.id ?? ''} disabled={busy || !!pollingJobId || dirty || saving} onChange={(event) => loadProblem(token, event.target.value)}>
              {problems.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
            </select>
            {problem ? (
              <>
                <p className="metadata">{problem.difficulty} · {problem.estimatedMinutes} min · Python</p>
                <h2>Instructions</h2>
                <div className="instructions"><ReactMarkdown>{problem.instructions}</ReactMarkdown></div>
                <details>
                  <summary>Visible tests</summary>
                  {Object.entries(problem.visibleTests).map(([name, source]) => (
                    <section key={name}>
                      <h3>{name}</h3>
                      <pre>{source}</pre>
                    </section>
                  ))}
                </details>
              </>
            ) : <p>No problems available.</p>}
          </aside>

          <section className="editor-panel" aria-label="Code workspace">
            {problem && activeFile ? (
              <>
                <div className="file-tabs" role="tablist" aria-label="Editable files">
                  {Object.keys(files).map((name) => (
                    <button key={name} type="button" role="tab" aria-selected={activeFile === name} onClick={() => setActiveFile(name)}>{name}</button>
                  ))}
                  <button type="button" role="tab" aria-selected={editingTests} onClick={() => setActiveFile(USER_TEST_TAB)}>{USER_TEST_TAB}</button>
                </div>
                {editingTests && <p className="test-draft-note">Write pytest functions named <code>test_*</code>. Run Tests includes this draft, which is kept until you reload the page.</p>}
                <CodeEditor
                  path={editingTests ? `${problem.id}/My tests.py` : activeFile}
                  value={editingTests ? testDrafts[problem.id] ?? '' : files[activeFile]}
                  onChange={editingTests
                    ? (value) => setTestDrafts((current) => ({ ...current, [problem.id]: value }))
                    : (value) => setFiles((current) => ({ ...current, [activeFile]: value }))}
                />
                <div className="toolbar">
                  <span className="save-state" data-testid="save-state" aria-live="polite">{saving ? 'Saving…' : dirty ? 'Unsaved changes' : `Saved · revision ${revision}`}</span>
                  <button type="button" className="secondary" onClick={reloadWorkspace} disabled={busy || saving}>Reload workspace</button>
                  <button type="button" className="secondary" onClick={save} disabled={busy || saving || !dirty}>Save</button>
                  <button type="button" onClick={() => start('run')} disabled={busy || !!pollingJobId}>Run Tests</button>
                  <button type="button" onClick={() => start('submit')} disabled={busy || !!pollingJobId}>Submit</button>
                </div>
              </>
            ) : <p className="empty-state">Choose a problem to begin.</p>}
            {saveError && <p role="alert" className="error">{saveError}</p>}
            {sessionError && <p role="alert" className="error">{sessionError}</p>}
            {error && <p role="alert" className="error">{error}</p>}
            {notice && <p role="status" className="notice">{notice}</p>}
            <div className="output-panel">
              <section aria-label="Latest job result" className={`result-section result-section--${resultTone(job)}`}>
                <h2>Latest result</h2>
                {job ? (
                  <div data-testid="job-result">
                    <p><strong>{job.mode === 'run' ? 'Run' : 'Submit'}</strong> · <span className={job.status === 'FAILED' ? 'status-fail' : ''}>{job.status}</span>{job.result?.verdict && <> · <span className={job.result.verdict === 'PASS' ? 'status-pass' : 'status-fail'}>{job.result.verdict}</span></>}</p>
                    {countSummary(job) && <p>{countSummary(job)}</p>}
                    {job.mode === 'run' && job.result?.summary?.duration_ms !== undefined && (
                      <p>Execution time: {job.result.summary.duration_ms} ms</p>
                    )}
                    {job.result?.error && <p className="error">{job.result.error.code}</p>}
                    {job.mode === 'run' && job.result?.tests?.map((test, index) => (
                      <div className="test-result" key={`${test.name}-${index}`}>
                         <strong className={test.status === 'PASSED' ? 'status-pass' : test.status === 'FAILED' || test.status === 'ERROR' ? 'status-fail' : ''}>{test.status}</strong> {test.name}
                         {test.duration_ms !== undefined && <> · {test.duration_ms} ms</>}
                         {test.message && <pre>{test.message}</pre>}
                      </div>
                    ))}
                  </div>
                ) : <p className="muted">Run the visible tests or submit your solution.</p>}
              </section>
              <section aria-label="Submission history">
                <h2>Submissions</h2>
                {submissions.length ? (
                  <ul className="history">
                    {submissions.map((item) => (
                      <li key={item.submissionId}>{new Date(item.createdAt).toLocaleString()} · {item.status}{item.verdict ? ` · ${item.verdict}` : ''}</li>
                    ))}
                  </ul>
                ) : <p className="muted">No submissions yet.</p>}
              </section>
            </div>
          </section>
        </main>
      )}
    </div>
  )
}
