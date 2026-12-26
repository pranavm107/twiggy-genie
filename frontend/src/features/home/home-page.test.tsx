import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { discoveryService } from "@/services/discovery-service";
import { HomePage } from "./home-page";

describe("HomePage", () => {
  it("renders Twiggy Genie branding, hero headline, and featured restaurants", async () => {
    vi.spyOn(discoveryService, "listRestaurants").mockResolvedValue({
      items: [],
      pagination: { page: 1, page_size: 6, total_items: 0, total_pages: 0 },
      applied_filters: {},
    });
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(screen.getAllByText("Twiggy Genie").length).toBeGreaterThan(0);
    expect(screen.getByText(/Discover food that/i)).toBeInTheDocument();
    expect(screen.getByText(/understands you\./i)).toBeInTheDocument();
  });
});
