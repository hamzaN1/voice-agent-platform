import { describe, expect, it } from "vitest";
import { defaultSkill, formatDuration, getSkill, sameConfig, setSkill, type EmployeeConfig } from "@/lib/employees";

const base = {
  role: "receptionist",
  persona: { name: "Robin", voice: "aura-2-thalia-en", language: "en-US", tone: "warm", greeting: "Hi" },
  skills: [{ type: "take_message", urgent_keywords: [] }],
  rules: { never: [], always: [], escalate_when: [], max_call_minutes: 10, after_hours: "answer_normally", extra_instructions: "" },
  llm: { provider: "anthropic", model: "" },
} as unknown as EmployeeConfig;

describe("skill helpers", () => {
  it("adds skills in the canonical order and removes them", () => {
    let cfg = setSkill(base, "booking", defaultSkill("booking"));
    cfg = setSkill(cfg, "knowledge", defaultSkill("knowledge"));
    expect(cfg.skills.map((s) => s.type)).toEqual(["knowledge", "booking", "take_message"]);
    expect(getSkill(cfg, "booking")?.allow_cancel).toBe(true);
    cfg = setSkill(cfg, "booking", null);
    expect(getSkill(cfg, "booking")).toBeUndefined();
    expect(base.skills).toHaveLength(1); // never mutates
  });

  it("detects unsaved changes structurally", () => {
    expect(sameConfig(base, structuredClone(base))).toBe(true);
    expect(sameConfig(base, { ...base, persona: { ...base.persona, name: "Sam" } })).toBe(false);
  });

  it("formats call lengths", () => {
    expect(formatDuration("2026-01-01T10:00:00Z", "2026-01-01T10:00:42Z")).toBe("42s");
    expect(formatDuration("2026-01-01T10:00:00Z", "2026-01-01T10:03:05Z")).toBe("3m 05s");
    expect(formatDuration("2026-01-01T10:00:00Z", null)).toBe("—");
  });
});
