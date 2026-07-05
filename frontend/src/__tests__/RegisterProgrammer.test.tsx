// @vitest-environment jsdom
/**
 * RegisterProgrammer — the writable register strip (W-F2 person-vs-AI).
 *
 * Renders one select per free register and commits a well-formed PlanCommand.
 * Proves the default assignment, changing a register, the non-contiguous
 * (heat-locked) free set, and the commit payload the App thin-publishes.
 */
import "./setup-dom";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PLAN_COMMAND_KIND } from "../lib/plan_command";
import RegisterProgrammer from "../views/RegisterProgrammer";

afterEach(cleanup);

const HAND = [
  "card.attack.fire_primary",
  "card.movement.advance",
  "card.vent.emergency_vent",
  "card.attack.fire_secondary",
  "card.special.mode_recon",
];

describe("RegisterProgrammer", () => {
  it("renders one select per free register", () => {
    render(
      <RegisterProgrammer seat="a" hand={HAND} freeIndices={[0, 1, 2, 3, 4]} onCommit={() => {}} />,
    );
    expect(screen.getAllByRole("combobox")).toHaveLength(5);
    expect(screen.getByText("Register 0")).toBeTruthy();
    expect(screen.getByText("Register 4")).toBeTruthy();
  });

  it("commits the default assignment (first cards in dealt order)", () => {
    const onCommit = vi.fn();
    render(
      <RegisterProgrammer seat="a" hand={HAND} freeIndices={[0, 1, 2, 3, 4]} onCommit={onCommit} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /commit plan/i }));
    expect(onCommit).toHaveBeenCalledTimes(1);
    expect(onCommit.mock.calls[0][0]).toEqual({
      kind: PLAN_COMMAND_KIND,
      seat: "a",
      registers: HAND.map((cardId, i) => ({ register_index: i, card_id: cardId })),
    });
  });

  it("commits a changed register assignment", () => {
    const onCommit = vi.fn();
    render(<RegisterProgrammer seat="a" hand={HAND} freeIndices={[0, 1]} onCommit={onCommit} />);
    // Reassign register 0 to the vent card.
    fireEvent.change(screen.getAllByRole("combobox")[0] as HTMLElement, {
      target: { value: "card.vent.emergency_vent" },
    });
    fireEvent.click(screen.getByRole("button", { name: /commit plan/i }));
    expect(onCommit.mock.calls[0][0].registers).toEqual([
      { register_index: 0, card_id: "card.vent.emergency_vent" },
      { register_index: 1, card_id: "card.movement.advance" },
    ]);
  });

  it("programs exactly the free indices (heat-lock leaves only the last two)", () => {
    const onCommit = vi.fn();
    render(<RegisterProgrammer seat="b" hand={HAND} freeIndices={[3, 4]} onCommit={onCommit} />);
    expect(screen.getAllByRole("combobox")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: /commit plan/i }));
    expect(
      onCommit.mock.calls[0][0].registers.map((r: { register_index: number }) => r.register_index),
    ).toEqual([3, 4]);
    expect(onCommit.mock.calls[0][0].seat).toBe("b");
  });

  it("disables commit while disabled (already committed this round)", () => {
    render(
      <RegisterProgrammer seat="a" hand={HAND} freeIndices={[0, 1]} onCommit={() => {}} disabled />,
    );
    expect(
      (screen.getByRole("button", { name: /commit plan/i }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });
});
