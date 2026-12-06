import { Component, type ErrorInfo, type ReactNode } from "react";

/** A rendering bug in one page must not leave a blank screen: show the error and a way back. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error("UI error", error, info.componentStack); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="min-h-full grid place-items-center p-8">
        <div className="card max-w-lg w-full p-6">
          <h2 className="text-[16px] text-neg">Something broke in this page</h2>
          <p className="text-mute text-[13px] mt-2 break-words">{this.state.error.message}</p>
          <p className="text-faint text-[12px] mt-2">Your data and settings are safe. Reload the page; if it keeps happening, send me this message.</p>
          <div className="mt-4 flex gap-2">
            <button className="focus-ring h-9 px-4 rounded-lg bg-ai text-white font-medium" onClick={() => location.reload()}>Reload</button>
            <button className="focus-ring h-9 px-4 rounded-lg bg-raised border" onClick={() => { this.setState({ error: null }); location.assign("/"); }}>Go to Dashboard</button>
          </div>
        </div>
      </div>
    );
  }
}
