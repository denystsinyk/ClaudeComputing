import { useState, type FormEvent } from 'react'
import { setFirstPassword, signIn, type CognitoConfig, type CognitoSession, type NewPasswordChallenge } from './cognito'

interface Props {
  config: CognitoConfig
  onSignIn: (session: CognitoSession) => Promise<void>
  connectionError: string
}

export default function CognitoSignIn({ config, onSignIn, connectionError }: Props) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [challenge, setChallenge] = useState<NewPasswordChallenge>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      if (challenge) {
        const session = await setFirstPassword(config, challenge, password)
        setChallenge(undefined)
        setPassword('')
        await onSignIn(session)
      } else {
        const result = await signIn(config, email.trim(), password)
        setPassword('')
        if (result.challenge) setChallenge(result.challenge)
        else await onSignIn(result.tokens)
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Sign-in failed. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const message = error || connectionError
  return (
    <main className="connect-panel">
      <h2>{challenge ? 'Set your password' : 'Sign in'}</h2>
      <p>{challenge
        ? 'Choose a password with at least 12 characters, including uppercase, lowercase, and a number.'
        : 'Use the email and password from your SudoSolver invitation.'}</p>
      <form onSubmit={submit} className="connect-form">
        {!challenge && <>
          <label htmlFor="email">Email</label>
          <input id="email" type="email" autoComplete="username" required disabled={busy}
            value={email} onChange={(event) => setEmail(event.target.value)} />
        </>}
        <label htmlFor="password">{challenge ? 'New password' : 'Password'}</label>
        <input id="password" type="password" autoComplete={challenge ? 'new-password' : 'current-password'}
          required minLength={challenge ? 12 : undefined} disabled={busy}
          value={password} onChange={(event) => setPassword(event.target.value)} />
        <button type="submit" disabled={busy}>{challenge ? 'Set password' : 'Sign in'}</button>
        {challenge && <button type="button" className="text-button" disabled={busy} onClick={() => {
          setChallenge(undefined)
          setPassword('')
          setError('')
        }}>Back to sign in</button>}
      </form>
      {message && <p role="alert" className="error">{message}</p>}
    </main>
  )
}
