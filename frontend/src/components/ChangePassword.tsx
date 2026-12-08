import { useState } from "react";
import { api, type Me } from "../api";
import { useAuth } from "../auth";
import { Field, useToast } from "./ui";

const RULES = "At least 12 characters, using 3 of: lowercase, uppercase, digits, symbols. Don't include your username.";

/** Change your own local-account password. `forced` = first sign-in with a temporary password. */
export function ChangePassword({ forced, onDone }: { forced?: boolean; onDone?: () => void }) {
  const { setMe, logout } = useAuth();
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (next !== confirm) { setError("The new passwords don't match"); return; }
    setBusy(true);
    try {
      const me = await api.post<Me>("/api/auth/change-password", { current_password: current, new_password: next });
      setMe(me);
      toast("ok", "Password changed");
      onDone?.();
    } catch (err: any) {
      setError(err.message);
    }
    setBusy(false);
  };

  return (
    <form className="stack" onSubmit={submit}>
      {forced && (
        <div className="alert alert-warn">
          Your admin gave you a temporary password. Choose your own to continue.
        </div>
      )}
      <Field label={forced ? "Temporary password" : "Current password"}>
        <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required autoFocus />
      </Field>
      <Field label="New password" hint={RULES}>
        <input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required />
      </Field>
      <Field label="Confirm new password">
        <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
      </Field>
      {error && <div className="alert alert-error small">{error}</div>}
      <div className="row gap-s">
        <button className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "Change password"}</button>
        {forced && <button type="button" className="btn btn-ghost" onClick={logout}>Sign out</button>}
      </div>
    </form>
  );
}
