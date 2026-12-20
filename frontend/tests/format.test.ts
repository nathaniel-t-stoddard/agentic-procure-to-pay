import { describe, expect, it } from "vitest";
import { day, humanize, pct, STATUS_INK, STATUS_LABEL, seconds, usd } from "@/lib/format";
import type { Status } from "@/lib/types";

describe("format", () => {
  it("formats money from API decimal strings and shows a dash for missing values", () => {
    expect(usd("4321.5")).toBe("$4,321.50");
    expect(usd(null)).toBe("–");
    expect(usd("")).toBe("–");
    expect(usd("n/a")).toBe("n/a");
  });

  it("reads a date-only value as that calendar day in every time zone", () => {
    expect(day("2026-03-01")).toBe("Mar 1, 2026");
    expect(day(null)).toBe("–");
  });

  it("picks a sensible unit for durations", () => {
    expect(seconds(12.34)).toBe("12.3 s");
    expect(seconds(90)).toBe("1.5 min");
    expect(seconds(7200)).toBe("2.0 h");
    expect(seconds(3 * 86400)).toBe("3.0 days");
  });

  it("formats rates and machine names", () => {
    expect(pct(0.4217)).toBe("42.2%");
    expect(humanize("hold_for_vendor_verification")).toBe("Hold for vendor verification");
  });

  it("labels and inks every status, and only failure states use stop ink", () => {
    const statuses = Object.keys(STATUS_LABEL) as Status[];
    for (const s of statuses) expect(STATUS_INK[s]).toBeDefined();
    expect(statuses.filter((s) => STATUS_INK[s] === "stop").sort()).toEqual(["failed", "rejected"]);
    expect(STATUS_INK.posted).toBe("paid");
  });
});
