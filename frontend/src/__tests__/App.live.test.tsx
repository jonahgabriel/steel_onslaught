// @vitest-environment jsdom
/**
 * App — person-vs-AI live wiring (W-F2).
 *
 * With `?seat=a` the App follows the live match and, when the engine opens the
 * human's plan phase (a hand dealt but not yet committed), renders the writable
 * register strip and thin-publishes the committed plan back over the stream. A
 * mocked transport supplies a controllable released feed + a `send` spy; the
 * real live-plan-phase fold and RegisterProgrammer are exercised.
 */
import "./setup-dom";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EnvelopeHandler } from "../lib/event_stream";
import { PLAN_COMMAND_KIND } from "../lib/plan_command";
import type { SOEventEnvelope } from "../types";

// A controllable released-envelope feed + a send spy, shared with the mock.
const handlers = new Set<EnvelopeHandler>();
const sendSpy = vi.fn();
const goLiveSpy = vi.fn();

function emit(env: SOEventEnvelope): void {
  act(() => {
    for (const handler of [...handlers]) handler(env);
  });
}

vi.mock("../lib/useTransport", () => ({
  useTransport: () => ({
    subscribe: (handler: EnvelopeHandler) => {
      handlers.add(handler);
      return () => handlers.delete(handler);
    },
    snapshot: {},
    controls: { goLive: goLiveSpy },
    send: sendSpy,
  }),
}));

// PressureDeck is not under test here — stub it to a marker.
vi.mock("../views/PressureDeck", () => ({
  default: () => <div data-testid="deck" />,
}));

import App from "../App";

const HAND = [
  "card.attack.fire_primary",
  "card.movement.advance",
  "card.vent.emergency_vent",
  "card.attack.fire_secondary",
  "card.special.mode_recon",
];

function handDealt(mech: string, seat: string): SOEventEnvelope {
  return {
    event_type: "hand_dealt",
    subject: { mech_id: mech },
    payload: { seat, card_ids: HAND, hand_size: HAND.length },
  } as unknown as SOEventEnvelope;
}

function planCommitted(mech: string, seat: string): SOEventEnvelope {
  return {
    event_type: "plan_committed",
    subject: { mech_id: mech },
    payload: { seat, registers: [], confidence: 1 },
  } as unknown as SOEventEnvelope;
}

beforeEach(() => {
  handlers.clear();
  sendSpy.mockClear();
  goLiveSpy.mockClear();
});
afterEach(cleanup);

describe("App — person-vs-AI live wiring", () => {
  it("spectator (no seat) never shows the register strip", () => {
    window.history.replaceState({}, "", "/");
    render(<App />);
    emit(handDealt("mech.a.01", "a"));
    expect(screen.queryByRole("button", { name: /commit plan/i })).toBeNull();
  });

  it("seat=a renders the strip on the open plan phase and follows live", () => {
    window.history.replaceState({}, "", "/?seat=a");
    render(<App />);
    expect(goLiveSpy).toHaveBeenCalled();
    // No hand yet → no strip.
    expect(screen.queryByRole("button", { name: /commit plan/i })).toBeNull();
    emit(handDealt("mech.a.01", "a"));
    expect(screen.getAllByRole("combobox")).toHaveLength(5);
  });

  it("commits the plan back over the stream, then closes the strip", () => {
    window.history.replaceState({}, "", "/?seat=a");
    render(<App />);
    emit(handDealt("mech.a.01", "a"));
    fireEvent.click(screen.getByRole("button", { name: /commit plan/i }));

    expect(sendSpy).toHaveBeenCalledTimes(1);
    const command = sendSpy.mock.calls[0][0];
    expect(command.kind).toBe(PLAN_COMMAND_KIND);
    expect(command.seat).toBe("a");
    expect(command.registers).toHaveLength(5);

    // The backend echoes PLAN_COMMITTED for the seat → the phase closes.
    emit(planCommitted("mech.a.01", "a"));
    expect(screen.queryByRole("button", { name: /commit plan/i })).toBeNull();
  });
});
