import { Component, type ReactNode } from "react";
import { AlertTriangle, Home, RotateCw } from "lucide-react";

interface State { error: Error | null }

/** If a page crashes, show a way out instead of a blank screen. The rest of the app keeps working,
 *  and moving to another page (the boundary is keyed by the address) clears it. */
export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error) {
    console.error("Page crashed:", error);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="center" role="alert">
        <div className="card crash">
          <AlertTriangle />
          <h2>This page hit a problem</h2>
          <p className="muted">Nothing was lost: anything you saved before this is safe. Reload to try again,
            or go back to the dashboard. If it keeps happening, tell your administrator what you were doing.</p>
          <div className="crash-actions">
            <button className="btn primary" onClick={() => window.location.reload()}><RotateCw />Reload</button>
            <a className="btn" href="/"><Home />Dashboard</a>
          </div>
          <details><summary>Details for your administrator</summary><code>{error.message}</code></details>
        </div>
      </div>
    );
  }
}
