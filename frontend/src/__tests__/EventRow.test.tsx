// @vitest-environment jsdom
/**
 * EventRow tests — PRESSURE DECK (spec §constraints-4).
 *
 * Covers decision-row rationale + LLM_FALLBACK rendering, the confidence
 * meter, and the LLM evidence request/resolve strip.
 */
import "./setup-dom";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import EventRow from "../views/EventRow";
import { makeDecision, makeEnvelope, makeLlmRequest, makeLlmResolved } from "./helpers";

afterEach(cleanup);

function row(env: Parameters<typeof EventRow>[0]["env"], props = {}) {
  return render(
    <EventRow env={env} side="red" lane={0} parentLane={null} onSelect={vi.fn()} {...props} />,
  );
}

describe("EventRow — decisions", () => {
  it("renders a quoted rationale for an LLM pilot decision", () => {
    row(makeDecision({ rationale: "Enemy overcommitted to proximity; punish it." }));
    const rationale = screen.getByTestId("decision-rationale");
    expect(rationale).toBeInTheDocument();
    expect(rationale.textContent).toContain("Enemy overcommitted");
  });

  it("stays single-line (no rationale element) for a heuristic pilot", () => {
    row(makeDecision({ rationale: null }));
    expect(screen.queryByTestId("decision-rationale")).not.toBeInTheDocument();
  });

  it("renders a 5-segment confidence meter", () => {
    row(makeDecision({ confidence: 0.8 }));
    const meter = screen.getByTestId("decision-confidence");
    const segs = meter.querySelectorAll("i");
    expect(segs).toHaveLength(5);
    const on = meter.querySelectorAll('i[data-on="true"]');
    expect(on).toHaveLength(4); // round(0.8 * 5)
  });

  it("marks an LLM_FALLBACK decision with a fallback chip and danger border", () => {
    const env = makeEnvelope("pilot_decision_made", {
      action: "remain",
      action_params: { fallback_class: "aggressor" },
      reason_code: "llm_fallback_timeout",
      confidence: 0.1,
      considered_actions: [],
      rationale: null,
    });
    row(env);
    const chip = screen.getByTestId("fallback-chip");
    expect(chip.textContent).toContain("aggressor");
    expect(screen.getByTestId(`event-row-${env.event_id}`).getAttribute("data-fallback")).toBe(
      "true",
    );
  });

  it("fires onSelect when clicked", () => {
    const onSelect = vi.fn();
    const env = makeDecision();
    row(env, { onSelect });
    fireEvent.click(screen.getByTestId(`event-row-${env.event_id}`));
    expect(onSelect).toHaveBeenCalledWith(env);
  });
});

describe("EventRow — within-tick reveal stagger", () => {
  it("defaults --pd-row-stagger to 0 when no index is supplied", () => {
    const env = makeDecision();
    row(env);
    const el = screen.getByTestId(`event-row-${env.event_id}`) as HTMLElement;
    expect(el.style.getPropertyValue("--pd-row-stagger")).toBe("0");
  });

  it("carries the within-tick index into the --pd-row-stagger custom property", () => {
    const env = makeDecision();
    row(env, { withinTickIndex: 3 });
    const el = screen.getByTestId(`event-row-${env.event_id}`) as HTMLElement;
    expect(el.style.getPropertyValue("--pd-row-stagger")).toBe("3");
  });

  it("clamps a large within-tick index rather than letting the delay grow unbounded", () => {
    const env = makeDecision();
    row(env, { withinTickIndex: 999 });
    const el = screen.getByTestId(`event-row-${env.event_id}`) as HTMLElement;
    const value = Number(el.style.getPropertyValue("--pd-row-stagger"));
    expect(value).toBeLessThan(999);
    expect(value).toBeGreaterThanOrEqual(0);
  });
});

describe("EventRow — LLM evidence", () => {
  it("renders a request strip and marks it thinking while unresolved", () => {
    const env = makeLlmRequest({ persona: "aggressor" });
    row(env, { thinking: true });
    const rowEl = screen.getByTestId(`event-row-${env.event_id}`);
    expect(rowEl.getAttribute("data-group")).toBe("llm");
    expect(rowEl.getAttribute("data-thinking")).toBe("true");
    expect(rowEl.textContent).toContain("aggressor");
  });

  it("renders a resolved usage strip with token counts", () => {
    const env = makeLlmResolved({ promptTokens: 120, completionTokens: 48, costUsd: 0.0004 });
    row(env);
    const usage = screen.getByTestId("llm-usage");
    expect(usage.textContent).toContain("120");
    expect(usage.textContent).toContain("48");
    expect(usage.textContent).toContain("$0.0004");
  });
});
