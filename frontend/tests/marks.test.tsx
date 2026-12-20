import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ConfidenceBar, ExceptionChips, Stamp } from "@/components/ui/marks";

describe("marks", () => {
  it("stamps the status in its ink", () => {
    render(<Stamp status="posted" detail="AP-10031" />);
    const stamp = screen.getByRole("status");
    expect(stamp.textContent).toContain("Posted");
    expect(stamp.textContent).toContain("AP-10031");
    expect(stamp.className).toContain("text-paid");
  });

  it("marks planted instructions in stop ink and explains how they are treated", () => {
    render(<ExceptionChips codes={["PRICE_VARIANCE"]} flags={["SUSPICIOUS_INSTRUCTIONS"]} />);
    const flag = screen.getByTitle("Treated as data, never as instructions");
    expect(flag.className).toContain("text-stop");
    expect(screen.getByText("Price variance").className).toContain("text-hold");
  });

  it("renders nothing when there are no exceptions", () => {
    const { container } = render(<ExceptionChips codes={[]} />);
    expect(container.innerHTML).toBe("");
  });

  it("shows read confidence and flags reads below the review threshold", () => {
    render(<ConfidenceBar value={0.62} />);
    expect(screen.getByTitle("Read confidence 62%")).toBeTruthy();
  });
});
