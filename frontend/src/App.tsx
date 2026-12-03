import { useEffect, useState, type FormEvent } from 'react'
import CodeEditor from './CodeEditor'
import ReactMarkdown from 'react-markdown'
import { api, ApiError, type Files, type GenerationJob, type GenerationOptions, type Job, type Problem, type ProblemSummary, type Submission } from './api'

const topics = [
  ['random', 'Random'], ['collections', 'Collections & data processing'], ['strings', 'Strings & parsing'],
  ['files', 'Files & serialization'], ['application_logic', 'Application logic'], ['algorithms', 'Algorithms'],
  ['concurrency', 'Concurrency'], ['systems_concepts', 'Systems concepts (caches, WAL, rate limits)'],
]
const styles = [
  ['random', 'Random'], ['implementation', 'Implementation'], ['debugging', 'Debugging'],
  ['codebase_extension', 'Extend a small codebase'],
]
const generationErrors: Record<string, string> = {
  openai_key_required: 'Connect your OpenAI key to generate a problem.',
  openai_invalid_key: 'OpenAI rejected your key. Replace it and try again.',
  openai_model_unavailable: 'This key cannot use the configured OpenAI model.',
  openai_rate_limited: 'OpenAI rate-limited this key. Try again later.',
  openai_unavailable: 'OpenAI is unavailable. Try again later.',
  openai_invalid_response: 'OpenAI returned an incomplete response. Try again.',
  gemini_key_required: 'Connect your Gemini API key to generate a problem.',
  gemini_request_rejected: 'Gemini rejected the request format. Check the configured model and API version.',
  gemini_invalid_key: 'Gemini rejected your key. Replace it and try again.',
  gemini_project_unavailable: 'Google denied inference for this project. Check its verification, free-tier eligibility, and key status in AI Studio.',
  gemini_model_unavailable: 'The configured Gemini model is not available to this project through the API. Check your project and model access in Google AI Studio.',
  gemini_payment_required: 'Google returned HTTP 402 (payment required). Check which AI Studio project owns this key and whether it is Free tier or a paid/prepay project with no credits. You do not need to enable billing in SudoSolver.',
  gemini_rate_limited: 'Gemini free-tier limit reached. Check AI Studio limits and try again later.',
  gemini_service_unavailable: 'Gemini returned a temporary server error. Try again later.',
  gemini_tls_error: 'The local API could not verify Gemini’s TLS certificate. Check this Python installation’s certificates.',
  gemini_dns_error: 'The local API could not resolve Gemini’s hostname. Check DNS connectivity.',
  gemini_connection_timeout: 'The connection to Gemini timed out. Try again later.',
  gemini_connection_closed: 'The connection to Gemini was closed before a response. Try again later.',
  gemini_connection_error: 'The API server could not connect to Gemini. Check its network and TLS configuration.',
  gemini_unavailable: 'Gemini is unavailable. Try again later.',
  gemini_invalid_response: 'Gemini returned an incomplete response. Try again.',
  groq_key_required: 'Connect your Groq API key to generate a problem.',
  groq_invalid_key: 'Groq rejected your key. Replace it and try again.',
  groq_request_rejected: 'Groq rejected the generation request. Check the configured model and limits.',
  groq_model_unavailable: 'The configured Groq model is unavailable. Try again later.',
  groq_rate_limited: 'Groq free-tier token or request limit reached. Check your Groq limits and try again later.',
  groq_unavailable: 'Groq is unavailable or the API server could not connect. Try again later.',
  groq_invalid_response: 'Groq returned an incomplete response. Try again.',
  nemotron_key_required: 'Connect your Nemotron API key to generate a problem.',
  nemotron_invalid_key: 'Nemotron rejected your key. Replace it and try again.',
  nemotron_model_end_of_life: 'The configured Nemotron model is no longer available. Check NVIDIA NIM for a current model ID or set SUDOSOLVER_NEMOTRON_MODEL.',
  nemotron_request_rejected: 'Nemotron rejected the generation request. Check the configured model and limits.',
  nemotron_model_unavailable: 'The configured Nemotron model is unavailable. Try again later.',
  nemotron_rate_limited: 'Nemotron free-tier limit reached. Check your NVIDIA limits and try again later.',
  nemotron_unavailable: 'Nemotron is unavailable or the API server could not connect. Try again later.',
  nemotron_output_truncated: 'Nemotron output was cut off before finishing. Try again with a smaller scope.',
  nemotron_incomplete: 'Nemotron returned an incomplete response. Try again.',
  nemotron_invalid_response: 'Nemotron returned invalid JSON. Try again.',
  openrouter_key_required: 'Connect your OpenRouter API key to generate a problem.',
  openrouter_invalid_key: 'OpenRouter rejected your key. Replace it and try again.',
  openrouter_request_rejected: 'OpenRouter rejected the generation request. Check the configured model and limits.',
  openrouter_model_unavailable: 'The configured OpenRouter model is unavailable. Try again later.',
  openrouter_rate_limited: 'OpenRouter free-tier limit reached. Check your OpenRouter limits and try again later.',
  openrouter_unavailable: 'OpenRouter is unavailable or the API server could not connect. Try again later.',
  openrouter_output_truncated: 'OpenRouter output was cut off before finishing. Try again with a smaller scope.',
  openrouter_incomplete: 'OpenRouter returned an incomplete response. Try again.',
  openrouter_invalid_response: 'OpenRouter returned invalid JSON. Try again.',
  package_validation_failed: 'The problem failed validation after one repair attempt. Try again.',
  validation_unavailable: 'The isolated validation runner is unavailable. Try again later.',
  generation_capacity_reached: 'Generation capacity is full. Try again shortly.',
  generation_internal_error: 'Generation failed unexpectedly. Try again.',
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code === 'workspace_conflict') {
    return 'Workspace changed elsewhere. Reload it before saving again.'
  }
  if (error instanceof ApiError && error.status === 401) {
    return 'Invalid or expired token. Check the token printed by the local API.'
  }
  if (error instanceof ApiError && generationErrors[error.code]) return generationErrors[error.code]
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

export default function App() {
  const [tokenInput, setTokenInput] = useState('')
  const [token, setToken] = useState('')
  const [problems, setProblems] = useState<ProblemSummary[]>([])
  const [problem, setProblem] = useState<Problem | null>(null)
  const [files, setFiles] = useState<Files>({})
  const [savedFiles, setSavedFiles] = useState<Files>({})
  const [revision, setRevision] = useState(0)
  const [activeFile, setActiveFile] = useState('')
  const [submissions, setSubmissions] = useState<Submission[]>([])
  const [job, setJob] = useState<Job | null>(null)
  const [pollingJobId, setPollingJobId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [keyConnected, setKeyConnected] = useState(false)
  const [keyInput, setKeyInput] = useState('')
  const [options, setOptions] = useState<GenerationOptions>({ provider: 'openai', topic: 'random', style: 'random', difficulty: 'medium', duration: 30, notes: '' })
  const [generationJob, setGenerationJob] = useState<GenerationJob | null>(null)
  const [pollingGenerationId, setPollingGenerationId] = useState<string | null>(null)

  const dirty = Object.keys(files).some((name) => files[name] !== savedFiles[name])
  const providerLabel = { openai: 'OpenAI', gemini: 'Gemini', groq: 'Groq', nemotron: 'Nemotron', openrouter: 'OpenRouter' }[options.provider]

  useEffect(() => {
    if (!token) return
    let cancelled = false
    setKeyConnected(false)
    setKeyInput('')
    api.keyStatus(token, options.provider).then((status) => {
      if (!cancelled) setKeyConnected(status.connected)
    }).catch((cause) => { if (!cancelled) setError(errorMessage(cause)) })
    return () => { cancelled = true }
  }, [token, options.provider])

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

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const currentToken = tokenInput.trim()
    if (!currentToken) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const [catalog, keyStatus] = await Promise.all([api.problems(currentToken), api.keyStatus(currentToken)])
      setToken(currentToken)
      setProblems(catalog.problems)
      setKeyConnected(keyStatus.connected)
      if (catalog.problems.length) {
        await loadProblem(currentToken, catalog.problems[0].id)
      }
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function refreshCatalog() {
    try {
      setProblems((await api.problems(token)).problems)
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }

  async function saveKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const response = await api.saveKey(token, keyInput, options.provider)
      setKeyConnected(response.connected)
      setKeyInput('')
      setNotice(`${providerLabel} key connected for this API session.`)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function deleteKey() {
    setBusy(true)
    setError('')
    try {
      await api.deleteKey(token, options.provider)
      setKeyConnected(false)
      setKeyInput('')
      setNotice(`${providerLabel} key deleted.`)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const accepted = await api.generate(token, options)
      setGenerationJob({ jobId: accepted.jobId, provider: options.provider, mode: 'generate', status: accepted.status, stage: 'queued' })
      setPollingGenerationId(accepted.jobId)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (!pollingGenerationId) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      try {
        const latest = await api.generationJob(token, pollingGenerationId!)
        if (cancelled) return
        setGenerationJob(latest)
        if (latest.status === 'COMPLETED' || latest.status === 'FAILED') {
          setPollingGenerationId(null)
          if (latest.status === 'COMPLETED') {
            const catalog = await api.problems(token)
            if (!cancelled) setProblems(catalog.problems)
          }
          return
        }
      } catch (cause) {
        if (!cancelled) setError(`Could not refresh generation: ${errorMessage(cause)}`)
      }
      timer = setTimeout(poll, 1000)
    }
    timer = setTimeout(poll, 1000)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [pollingGenerationId, token])

  async function save() {
    if (!problem) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const saved = await api.save(token, problem.id, files, revision)
      setSavedFiles({ ...saved.files })
      setRevision(saved.revision)
      setNotice(`Saved revision ${saved.revision}.`)
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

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
      const accepted = await api.start(token, problem.id, mode, { ...files })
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
        {token && <button type="button" className="text-button" onClick={() => window.location.reload()}>Disconnect</button>}
      </header>

      {!token ? (
        <main className="connect-panel">
          <h2>Connect to the local API</h2>
          <p>Start <code>make api-local</code>, then paste the bearer token printed in its terminal.</p>
          <form onSubmit={connect} className="connect-form">
            <label htmlFor="token">Local bearer token</label>
            <input id="token" type="password" autoComplete="off" value={tokenInput} onChange={(event) => setTokenInput(event.target.value)} />
            <button type="submit" disabled={busy || !tokenInput.trim()}>{busy ? 'Connecting…' : 'Connect'}</button>
          </form>
          {error && <p role="alert" className="error">{error}</p>}
        </main>
      ) : (
        <main className="workspace">
          <aside className="problem-panel">
            <details className="generation-panel">
              <summary>Generate a problem</summary>
              <p className="muted">Uses your saved provider key. The key stays in this API server's memory until deleted or restart. Generation and one repair may use two provider calls. Free tiers have provider-specific limits; OpenRouter free models rotate, so problem quality can vary more than with a fixed model.</p>
              <label htmlFor="generation-provider">Provider</label>
              <select id="generation-provider" value={options.provider} onChange={(event) => setOptions({ ...options, provider: event.target.value as GenerationOptions['provider'] })}>
                <option value="openai">OpenAI (billed API)</option><option value="gemini">Gemini (free tier available)</option><option value="groq">Groq (free tier available)</option><option value="nemotron">Nemotron (free trial available)</option><option value="openrouter">OpenRouter (free tier available)</option>
              </select>
              <form onSubmit={saveKey} className="generation-form">
                <label htmlFor="provider-key">{providerLabel} API key · {keyConnected ? 'connected' : 'not connected'}</label>
                <input id="provider-key" type="password" autoComplete="off" value={keyInput} onChange={(event) => setKeyInput(event.target.value)} />
                <div className="generation-actions">
                  <button type="submit" disabled={busy || !keyInput.trim()}>{keyConnected ? 'Replace key' : 'Connect key'}</button>
                  {keyConnected && <button type="button" className="secondary" disabled={busy} onClick={deleteKey}>Delete key</button>}
                </div>
              </form>
              <form onSubmit={generate} className="generation-form">
                <label htmlFor="generation-topic">Topic</label>
                <select id="generation-topic" value={options.topic} onChange={(event) => setOptions({ ...options, topic: event.target.value })}>
                  {topics.map(([value, label]) => <option value={value} key={value}>{label}</option>)}
                </select>
                <label htmlFor="generation-style">Style</label>
                <select id="generation-style" value={options.style} onChange={(event) => setOptions({ ...options, style: event.target.value })}>
                  {styles.map(([value, label]) => <option value={value} key={value}>{label}</option>)}
                </select>
                <label htmlFor="generation-difficulty">Difficulty</label>
                <select id="generation-difficulty" value={options.difficulty} onChange={(event) => setOptions({ ...options, difficulty: event.target.value as GenerationOptions['difficulty'] })}>
                  <option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option>
                </select>
                <label htmlFor="generation-duration">Target duration</label>
                <select id="generation-duration" value={options.duration} onChange={(event) => setOptions({ ...options, duration: Number(event.target.value) as GenerationOptions['duration'] })}>
                  <option value={15}>15 minutes</option><option value={30}>30 minutes</option><option value={60}>60 minutes</option>
                </select>
                <label htmlFor="generation-notes">Optional notes</label>
                <textarea id="generation-notes" maxLength={2000} rows={3} value={options.notes} onChange={(event) => setOptions({ ...options, notes: event.target.value })} />
                <button type="submit" disabled={busy || !keyConnected}>Generate</button>
              </form>
              {generationJob && <div role="status" className="generation-status">
                <p>Generation: {generationJob.stage}</p>
                {generationJob.result?.error && <p className="error">{generationErrors[generationJob.result.error.code] ?? 'Generation failed. Try again.'}</p>}
                {generationJob.result?.problemId && <button type="button" onClick={() => loadProblem(token, generationJob.result!.problemId!)}>Start solving</button>}
              </div>}
            </details>
            <button type="button" className="text-button" onClick={refreshCatalog}>Refresh problems</button>
            <label htmlFor="problem-select">Problem</label>
            <select id="problem-select" value={problem?.id ?? ''} disabled={busy || !!pollingJobId} onChange={(event) => loadProblem(token, event.target.value)}>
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
                </div>
                <CodeEditor
                  path={activeFile}
                  value={files[activeFile]}
                  onChange={(value) => setFiles((current) => ({ ...current, [activeFile]: value }))}
                />
                <div className="toolbar">
                  <span className="save-state" data-testid="save-state">{dirty ? 'Unsaved changes' : `Saved · revision ${revision}`}</span>
                  <button type="button" className="secondary" onClick={reloadWorkspace} disabled={busy}>Reload workspace</button>
                  <button type="button" className="secondary" onClick={save} disabled={busy || !dirty}>Save</button>
                  <button type="button" onClick={() => start('run')} disabled={busy || !!pollingJobId}>Run Tests</button>
                  <button type="button" onClick={() => start('submit')} disabled={busy || !!pollingJobId}>Submit</button>
                </div>
              </>
            ) : <p className="empty-state">Choose a problem to begin.</p>}
            {error && <p role="alert" className="error">{error}</p>}
            {notice && <p role="status" className="notice">{notice}</p>}
            <div className="output-panel">
              <section aria-label="Latest job result" className={`result-section result-section--${resultTone(job)}`}>
                <h2>Latest result</h2>
                {job ? (
                  <div data-testid="job-result">
                    <p><strong>{job.mode === 'run' ? 'Run' : 'Submit'}</strong> · <span className={job.status === 'FAILED' ? 'status-fail' : ''}>{job.status}</span>{job.result?.verdict && <> · <span className={job.result.verdict === 'PASS' ? 'status-pass' : 'status-fail'}>{job.result.verdict}</span></>}</p>
                    {countSummary(job) && <p>{countSummary(job)}</p>}
                    {job.result?.error && <p className="error">{job.result.error.code}</p>}
                    {job.mode === 'run' && job.result?.tests?.map((test, index) => (
                      <div className="test-result" key={`${test.name}-${index}`}>
                        <strong className={test.status === 'PASSED' ? 'status-pass' : test.status === 'FAILED' || test.status === 'ERROR' ? 'status-fail' : ''}>{test.status}</strong> {test.name}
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
