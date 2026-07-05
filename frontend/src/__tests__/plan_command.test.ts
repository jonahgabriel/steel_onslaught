/**
 * plan_command + EventStream.send — the browser half of the W-F2 ingress.
 *
 * Proves the wire shape the backend `BrowserHumanPilot` validates: the command
 * kind, the free-index→card mapping, the one-card-per-free-register invariant,
 * and that EventStream thin-publishes a serialised command over the socket (and
 * fails fast against a receive-only socket).
 */
import { describe, expect, it, vi } from "vitest";
import { EventStream, type WebSocketLike } from "../lib/event_stream";
import { buildPlanCommand, PLAN_COMMAND_KIND } from "../lib/plan_command";

describe("buildPlanCommand", () => {
  it("zips free indices with cards into the wire shape", () => {
    const command = buildPlanCommand({
      seat: "a",
      freeIndices: [0, 1, 2],
      cardIds: ["card.attack.fire_primary", "card.movement.advance", "card.vent.emergency_vent"],
    });
    expect(command).toEqual({
      kind: PLAN_COMMAND_KIND,
      seat: "a",
      registers: [
        { register_index: 0, card_id: "card.attack.fire_primary" },
        { register_index: 1, card_id: "card.movement.advance" },
        { register_index: 2, card_id: "card.vent.emergency_vent" },
      ],
    });
  });

  it("maps non-contiguous free indices (heat-lock leaves only the last free)", () => {
    const command = buildPlanCommand({
      seat: "b",
      freeIndices: [3, 4],
      cardIds: ["card.movement.advance", "card.attack.fire_primary"],
    });
    expect(command.registers).toEqual([
      { register_index: 3, card_id: "card.movement.advance" },
      { register_index: 4, card_id: "card.attack.fire_primary" },
    ]);
  });

  it("rejects a card/register count mismatch (one card per free register)", () => {
    expect(() =>
      buildPlanCommand({ seat: "a", freeIndices: [0, 1], cardIds: ["card.attack.fire_primary"] }),
    ).toThrow(/exactly one each/);
  });
});

describe("EventStream.send", () => {
  function fakeSocket(): WebSocketLike & { sent: string[] } {
    const sent: string[] = [];
    return {
      sent,
      addEventListener: () => {},
      send: (data: string) => sent.push(data),
      close: () => {},
    };
  }

  it("serialises and thin-publishes a command over the socket", () => {
    const socket = fakeSocket();
    const stream = new EventStream({ socket });
    const command = buildPlanCommand({
      seat: "a",
      freeIndices: [0],
      cardIds: ["card.attack.fire_primary"],
    });
    stream.send(command);
    expect(socket.sent).toHaveLength(1);
    expect(JSON.parse(socket.sent[0] as string)).toEqual(command);
  });

  it("throws against a receive-only socket (a wiring bug, surfaced immediately)", () => {
    const socket: WebSocketLike = { addEventListener: () => {}, close: () => {} };
    const stream = new EventStream({ socket });
    expect(() => stream.send({ kind: PLAN_COMMAND_KIND, seat: "a", registers: [] })).toThrow(
      /receive-only/,
    );
  });

  it("does not send anything on construction (pure projection until commanded)", () => {
    const socket = fakeSocket();
    const spy = vi.spyOn(socket, "send");
    new EventStream({ socket });
    expect(spy).not.toHaveBeenCalled();
  });
});
