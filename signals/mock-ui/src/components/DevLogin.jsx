import { useState } from 'react';
import { devLogin } from '../api';
import styles from './DevLogin.module.css';

// Local development only (TRIPWIRE_DEV_LOGIN in the backend's .env): stands in for the Cognito login
// page and looks like it, so the setup and Members pages can be tried without AWS. With test users
// (TRIPWIRE_DEV_LOGIN_USERS) the email and password are checked; without, any email logs in.
export default function DevLogin({ anyEmail, onLoggedIn }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await devLogin(email, password);
      onLoggedIn();
    } catch (failure) {
      setError(failure.message);
      setBusy(false);
    }
  };

  return (
    <div className={styles.page}>
      <form className={styles.form} onSubmit={submit}>
        <img className={styles.logo} src="./tripwire-logo.svg" alt="Tripwire" />
        <h1 className={styles.heading}>Sign in</h1>
        {error && <div className={styles.error} role="alert">{error}</div>}
        <label className={styles.field}>
          <span className={styles.label}>Email address</span>
          <input className={styles.input} type="email" name="email" autoComplete="username" placeholder="name@host.com"
            value={email} onChange={(e) => setEmail(e.currentTarget.value)} autoFocus required />
        </label>
        <label className={styles.field}>
          <span className={styles.label}>Password</span>
          <input className={styles.input} type="password" name="password" autoComplete="off" placeholder="Enter password"
            value={password} onChange={(e) => setPassword(e.currentTarget.value)} />
          {anyEmail && <span className={styles.description}>Not checked: no test users are set, so any email works.</span>}
        </label>
        <button className={styles.button} type="submit" disabled={busy || !email.trim()}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
        <a className={styles.link} href="#forgot" onClick={(e) => e.preventDefault()}>Forgot your password?</a>
      </form>
      <p className={styles.note}>
        Local development · {anyEmail ? 'any email signs in' : 'test users from TRIPWIRE_DEV_LOGIN_USERS'}
      </p>
    </div>
  );
}
