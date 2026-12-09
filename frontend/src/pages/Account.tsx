import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { patch, post } from "../api";
import { useRoleLabels } from "../roles";
import type { User } from "../types";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { PageHead } from "../components/ui";
import { useInstall } from "../pwa";
import { fmtDateTime } from "../format";

export function AccountPage() {
  const { user, logout, adopt } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const { roleName } = useRoleLabels();
  const [name, setName] = useState(user?.name ?? "");
  const rename = useMutation({
    mutationFn: () => patch<{ user: User }>("/api/auth/me", { name: name.trim() }),
    onSuccess: (r) => { adopt(r.user); qc.invalidateQueries(); toast("good", "Name changed"); },
    onError: (e: Error) => toast("critical", "Couldn't change your name", e.message),
  });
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
          <form className="field" onSubmit={(e) => { e.preventDefault(); rename.mutate(); }}>
            <label htmlFor="pn">Your name</label>
            <div className="link-box"><input id="pn" className="input" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} style={{ fontFamily: "inherit", fontSize: 14 }} />
              <button className="btn" disabled={!name.trim() || name.trim() === user?.name || rename.isPending}>Save</button></div>
          </form>
          <dl className="kv"><dt>Email</dt><dd>{user?.email}</dd>
            <dt>Role</dt><dd>{roleName(user?.role)}</dd><dt>Member since</dt><dd>{fmtDateTime(user?.created_at)}</dd>
            <dt>Last sign-in</dt><dd>{fmtDateTime(user?.last_login_at)}</dd></dl>
          <div className="card-head" style={{ marginTop: 18 }}><h2>Sessions</h2></div>
          <p className="secondary" style={{ fontSize: 13, marginTop: 0 }}>Lost a phone or used a shared computer? End every session of this account, including this one.</p>
          <button className="btn" disabled={everywhere.isPending} onClick={() => everywhere.mutate()}>Sign out everywhere</button>
          <InstallCard />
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

/** How to put the app on a phone's home screen: a button where the browser supports it, steps on iPhone. */
function InstallCard() {
  const { canInstall, installed, ios, install } = useInstall();
  return <>
    <div className="card-head" style={{ marginTop: 18 }}><h2>Use it as an app</h2></div>
    {installed ? <p className="secondary" style={{ fontSize: 13, margin: 0 }}>You're using the installed app. It opens full screen from your home screen.</p>
      : canInstall ? <>
        <p className="secondary" style={{ fontSize: 13, marginTop: 0 }}>Install Warehouse Control to open it from your home screen or dock, full screen, like any other app.</p>
        <button className="btn" onClick={() => install()}>Install app</button></>
      : ios ? <p className="secondary" style={{ fontSize: 13, margin: 0 }}>On iPhone or iPad, open this site in <b>Safari</b>, tap <b>Share</b>, then <b>Add to Home Screen</b>.
        It then opens full screen from its own icon.</p>
      : <p className="secondary" style={{ fontSize: 13, margin: 0 }}>On a phone, open this site in Chrome (Android) or Safari (iPhone) and choose
        <b> Install app</b> or <b>Add to Home Screen</b> from the browser menu.</p>}
  </>;
}
