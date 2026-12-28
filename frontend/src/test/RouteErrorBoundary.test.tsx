import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RouteErrorBoundary } from "@/components/RouteErrorBoundary";

function BrokenRoute() {
  throw new Error("Synthetic route chunk failure");
}

describe("RouteErrorBoundary", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows an accessible recovery action when a route fails to render", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);

    render(
      <RouteErrorBoundary>
        <BrokenRoute />
      </RouteErrorBoundary>,
    );

    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /this page could not be loaded/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/temporary connection problem may have interrupted the page download/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /refresh page/i })).toBeInTheDocument();
  });

  it("renders healthy route content without showing the recovery UI", () => {
    render(
      <RouteErrorBoundary>
        <h1>Workspace content</h1>
      </RouteErrorBoundary>,
    );

    expect(screen.getByRole("heading", { name: "Workspace content" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
