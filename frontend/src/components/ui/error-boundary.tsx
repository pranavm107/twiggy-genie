import { Component, type ErrorInfo, type ReactNode } from "react";
import { Button } from "@/components/ui/button";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo) {
    // Error captured by React boundary
  }

  render() {
    if (this.state.hasError) {
      return (
        <main className="flex min-h-screen flex-col items-center justify-center bg-porcelain px-6 text-center text-espresso">
          <h1 className="font-display text-4xl">Something went wrong</h1>
          <p className="mt-3 max-w-md text-sm text-espresso/70">
            An unexpected rendering error occurred. Reload the page to continue.
          </p>
          <Button
            className="mt-6"
            onClick={() => window.location.assign("/")}
          >
            Return home
          </Button>
        </main>
      );
    }
    return this.props.children;
  }
}

