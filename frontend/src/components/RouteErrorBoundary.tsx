import { Component, type ReactNode } from "react";
import { RefreshCw } from "lucide-react";
import { Button, Card } from "@/components/ui";

type RouteErrorBoundaryProps = {
  children: ReactNode;
};

type RouteErrorBoundaryState = {
  hasError: boolean;
};

export class RouteErrorBoundary extends Component<
  RouteErrorBoundaryProps,
  RouteErrorBoundaryState
> {
  state: RouteErrorBoundaryState = {
    hasError: false,
  };

  static getDerivedStateFromError(): RouteErrorBoundaryState {
    return { hasError: true };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-48 items-center justify-center p-4">
          <Card
            role="alert"
            className="w-full max-w-lg space-y-3 border-destructive/30 p-6 text-center"
          >
            <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-full bg-destructive/10 text-destructive">
              <RefreshCw className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-foreground">
                This page could not be loaded
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">
                A temporary connection problem may have interrupted the page download. Refresh the page to try again.
              </p>
            </div>
            <Button onClick={() => window.location.reload()}>
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              Refresh page
            </Button>
          </Card>
        </div>
      );
    }

    return this.props.children;
  }
}
