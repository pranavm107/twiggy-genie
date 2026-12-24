import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { HomePage } from "./home-page";

describe("HomePage", () => {
  it("renders Twiggy Genie branding and hero headline", () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>
    );

    expect(screen.getByText("Twiggy Genie")).toBeInTheDocument();
    expect(screen.getByText(/Good food\./i)).toBeInTheDocument();
    expect(screen.getByText(/Better discoveries\./i)).toBeInTheDocument();
  });
});

