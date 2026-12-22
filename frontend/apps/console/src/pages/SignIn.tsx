import mark from "@support/brand/assets/he-mark.png";
import { useState } from "react";
import { AdminApi } from "../api";
import { errorMessage } from "../components/ui";

export type Session = { token: string; actor: string };

export function SignIn({ apiBase, onSignedIn }: { apiBase: string; onSignedIn: (session: Session) => void }) {
  const [token, setToken] = useState("");
  const [actor, setActor] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await new AdminApi(apiBase, token.trim(), actor.trim()).mode(); // proves the token works
      onSignedIn({ token: token.trim(), actor: actor.trim() });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="signin">
      <form
        className="signin-card"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <img className="signin-mark" src={mark} alt="HackerEarth" width={40} height={40} />
        <p className="eyebrow">Support assistant ops</p>
        <h1>Sign in to the console</h1>
        <p className="signin-help">
          Use the admin token from the secrets manager. Your email is recorded with every change you make.
        </p>
        <label htmlFor="actor">Work email</label>
        <input id="actor" type="email" autoComplete="email" required value={actor} onChange={(e) => setActor(e.target.value)} />
        <label htmlFor="token">Admin token</label>
        <input
          id="token"
          type="password"
          autoComplete="off"
          required
          value={token}
          onChange={(e) => setToken(e.target.value)}
        />
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="btn-primary" disabled={busy}>
          {busy ? "Checking" : "Sign in"}
        </button>
        <p className="signin-note">The token stays in this tab only and is cleared when you close it.</p>
      </form>
    </main>
  );
}
