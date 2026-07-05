/**
 * Plan-commit command — the browser's half of the W-F2 person-vs-AI ingress.
 *
 * The mirror of `steel_onslaught.pilots.browser_human`: at each plan phase the
 * browser assigns one in-hand card to every FREE register and thin-publishes
 * this command over the WebSocket. The backend ingress validates it against the
 * open plan phase (seat, exactly the free registers, cards in hand) and unblocks
 * the match. The wire shape is fixed by the Python `PLAN_COMMAND_KIND` contract.
 */

/** The command kind the backend ingress routes (`BrowserHumanPilot`). */
export const PLAN_COMMAND_KIND = "steel_onslaught.plan_command";

/** One register assignment: a card programmed into a register slot. */
export interface PlanRegister {
  register_index: number;
  card_id: string;
}

/** A full plan-commit command for one seat's open plan phase. */
export interface PlanCommand {
  kind: typeof PLAN_COMMAND_KIND;
  seat: string;
  registers: PlanRegister[];
}

export interface BuildPlanCommandInput {
  seat: string;
  /** The register indices that are FREE this round (heat-lock may narrow them). */
  freeIndices: readonly number[];
  /** The card id assigned to each free register, in the SAME order as freeIndices. */
  cardIds: readonly string[];
}

/**
 * Zip `freeIndices` with `cardIds` into a well-formed plan command.
 *
 * The two must be the same length — exactly one card per free register (REMAIN
 * is never a card and cannot be programmed). Throws otherwise, mirroring the
 * backend `build_plan` invariant, so a malformed strip never ships a partial
 * round to the wire.
 */
export function buildPlanCommand({
  seat,
  freeIndices,
  cardIds,
}: BuildPlanCommandInput): PlanCommand {
  if (freeIndices.length !== cardIds.length) {
    throw new Error(
      `plan command has ${cardIds.length} cards for ${freeIndices.length} free registers ` +
        `[${freeIndices.join(", ")}] — need exactly one each`,
    );
  }
  return {
    kind: PLAN_COMMAND_KIND,
    seat,
    registers: freeIndices.map((register_index, i) => ({
      register_index,
      card_id: cardIds[i] as string,
    })),
  };
}
