"""Validate local theme packs independently of the match and the browser."""

import json
import re
import subprocess
from copy import deepcopy

import presentation
import pytest

pytestmark = pytest.mark.unit
CATALOG = json.loads((presentation.ROOT / "themes.json").read_bytes())


def luminance(color: str) -> float:
    def linear(n: float) -> float:
        return n / 12.92 if n <= 0.04045 else float(((n + 0.055) / 1.055) ** 2.4)

    r, g, b = (linear(int(color[i : i + 2], 16) / 255) for i in (1, 3, 5))
    return r * 0.2126 + g * 0.7152 + b * 0.0722


@pytest.mark.parametrize("key", CATALOG["themes"])
def test_roles_and_marker_text_meet_contrast(key: str) -> None:
    theme = CATALOG["themes"][key]
    item, css = presentation.compile_theme(key, theme, CATALOG["base"])
    assert f"--onex-theme-digest:{item['digest']}" in css
    assert "--onex-theme-schema-version:1.0.0" in css
    colors = theme["tokens"]
    assert colors["color_status_error"] != colors["color_status_info"]
    backgrounds = [v for k, v in colors.items() if k.startswith("color_background_")]
    backgrounds += [theme["board"][k] for k in ("field", "field-alt", "base")]
    for role, ink in colors.items():
        if role.startswith(("color_text_", "color_status_", "color_accent_")):
            for surface in backgrounds:
                lo, hi = sorted([luminance(ink), luminance(surface)])
                assert (hi + 0.05) / (lo + 0.05) >= 4.5, (role, surface)


@pytest.mark.parametrize("name", ["human.in", "maps.in", "page.in"])
def test_three_surfaces_use_one_appearance_contract(name: str) -> None:
    path = presentation.ROOT / name
    page = presentation.client(path)
    assert page.count('id="steel-theme"') == 1 and "/*THEMES*/" not in page
    assert page.count("/*REPORT*/") == int(name != "human.in")
    assert not re.search(r"#[0-9a-fA-F]{6}\b", path.read_text())
    for key in CATALOG["themes"]:
        assert f'data-onex-theme="steel.theme.{key}"' in page


def test_identity_tracks_resolved_tokens_and_rejects_invalid_packs() -> None:
    base = CATALOG["base"]
    theme = deepcopy(CATALOG["themes"]["field"])
    first, _ = presentation.compile_theme("field", theme, base)
    theme["board"]["cover"] = "#111111"
    second, _ = presentation.compile_theme("field", theme, base)
    assert first["digest"] != second["digest"]
    for group, key, value in [
        ("board", "cover", "url(https://invalid.example)"),
        ("board", "display", "</style><script>"),
        ("tokens", "color_status_info", "#abc"),
        ("tokens", "extra", "#111111"),
    ]:
        invalid = deepcopy(theme)
        invalid[group][key] = value
        with pytest.raises(ValueError):
            presentation.compile_theme("field", invalid, base)
    del theme["board"]["cover"]
    with pytest.raises(ValueError):
        presentation.compile_theme("field", theme, base)


def test_procedural_palette_contrast_and_theme_inheritance() -> None:
    # Node is already used by the project's browser test lane. No packages to install.
    subprocess.run(
        ["node", "--test", "forge.test.js", "theme_ratings.test.js"],
        cwd=presentation.ROOT,
        check=True,
    )


def test_generated_round_compiles_against_the_pinned_core_model() -> None:
    script = """
    const seeds = SteelRatings.start(117440879);
    console.log(JSON.stringify(seeds.map(n => SteelForge.generate(n))));
    """
    source = "\n".join(
        (presentation.ROOT / p).read_text() for p in ("forge.js", "theme_ratings.js")
    )
    items = json.loads(subprocess.check_output(["node"], input=(source + script).encode()))
    digests = set()
    for item in items:
        item["revision"] = "1.0.0"
        identity, _ = presentation.compile_theme("trial", item, {})
        digests.add(identity["digest"])
    assert len(digests) == 100
