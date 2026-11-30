import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { PageHead } from "../components/ui";
import { fmtDateTime } from "../format";

export function AccountPage() {
  const { user, logout } = useAuth();
  const toast = useToast();
  const everywhere = useMutation({
    mutationFn: () => post("/api/auth/logout-everywhere"),
    onSuccess: () => logout(),
    onError: (e: Error) => toast("critical", "Couldn't sign out everywhere", e.message),
  });
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => post("/api/auth/password", { current_password: cur, new_password: next }),
    onSuccess: () => { toast("good", "Password changed", "You've been signed out on your other devices."); setCur(""); setNext(""); setAgain(""); setErr(""); },
    onError: (e: Error) => setErr(e.message),
  });
  const mismatch = again.length > 0 && next !== again;
  return (
    <>
      <PageHead title="Account" />
      <div className="cols" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <div className="card">
          <div className="card-head"><h2>Profile</h2></div>
          <dl className="kv"><dt>Name</dt><dd>{user?.name}</dd><dt>Email</dt><dd>{user?.email}</dd>
            <dt>Role</dt><dd style={{ textTransform: "capitalize" }}>{user?.role}</dd><dt>Member since</dt><dd>{fmtDateTime(user?.created_at)}</dd>
            <dt>Last sign-in</dt><dd>{fmtDateTime(user?.last_login_at)}</dd></dl>
          <div className="card-head" style={{ marginTop: 18 }}><h2>Sessions</h2></div>
          <p className="secondary" style={{ fontSize: 13, marginTop: 0 }}>Lost a phone or used a shared computer? End every session of this account, including this one.</p>
          <button className="btn" disabled={everywhere.isPending} onClick={() => everywhere.mutate()}>Sign out everywhere</button>
        </div>
        <form className="card" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <div className="card-head"><h2>Change password</h2></div>
          <div className="field"><label htmlFor="cp">Current password</label><input id="cp" className="input" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></div>
          <div className="field"><label htmlFor="np">New password</label><input id="np" className="input" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
            <span className="hint">At least 10 characters.</span></div>
          <div className="field"><label htmlFor="np2">Repeat new password</label><input id="np2" className="input" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></div>
          <div className="form-err" role="alert">{mismatch ? "The new passwords don't match." : err}</div>
          <button className="btn primary" disabled={save.isPending || !cur || next.length < 10 || next !== again}>Change password</button>
        </form>
      </div>
    </>
  );
}
