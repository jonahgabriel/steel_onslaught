"""Captain views rebuilt from committed facts and the sealed observation settings."""

import arena
import draft


def projected_menus(state, manifest, previous):
    """Rebuild fog and menu order from the sealed inputs, even if league defaults change."""
    vision = manifest.request.visibility
    if vision is None:
        raise ValueError("The match has no captain view configuration")
    teams = {
        side: {
            "units": {
                k: {"role": manifest.roles[k], "cloak": vision.cloak[k]}
                for k in state.tank_ids
                if arena.rules.team_of(k) == side
            }
        }
        for side in draft.SIDES
    }
    return arena.prepare(
        state,
        {"seed": vision.seed, "teams": teams},
        manifest.kits,
        previous,
        visibility={
            "sight": vision.sight,
            "scoutExtra": vision.scout_extra,
            "breakRange": vision.break_range,
            "radarRadius": vision.radar_radius,
        },
    )
