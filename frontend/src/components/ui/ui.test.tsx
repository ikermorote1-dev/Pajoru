import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatusBadge, Stat, ErrorState } from "./index";
import { ApiError } from "@/lib/api";

describe("design system", () => {
  it("renders every epistemic status with a text label, not colour alone", () => {
    for (const s of ["observed", "calculated", "estimated", "hypothesis", "simulated", "unknown"] as const) {
      const { unmount } = render(<StatusBadge status={s} />);
      expect(screen.getByText(new RegExp(s, "i"))).toBeTruthy();
      unmount();
    }
  });
  it("stat tiles show their value and status", () => {
    render(<Stat label="P(pass)" value="41.2%" status="simulated" />);
    expect(screen.getByText("41.2%")).toBeTruthy();
    expect(screen.getByText(/simulated/i)).toBeTruthy();
  });
  it("error states explain authentication problems", () => {
    render(<ErrorState error={new ApiError(401, "authentication_required", "authentication required")} />);
    expect(screen.getByText("Sign in required")).toBeTruthy();
  });
});
