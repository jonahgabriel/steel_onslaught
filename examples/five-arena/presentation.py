"""Bundle a trusted, local OmniUI-compatible theme catalog into each standalone client."""

import json
import re
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from omnibase_core.models.dashboard.model_renderer_theme_contract import ModelRendererThemeContract
from omnibase_core.models.primitives.model_semver import ModelSemVer

ROOT = Path(__file__).parent
VERSION = ModelSemVer(major=1, minor=0, patch=0)
BOARD = {"field", "field-alt", "base", "grid", "cover", "cover-top", "cover-edge", "display"}


def compile_theme(
    key: str, definition: dict[str, Any], base: dict[str, str]
) -> tuple[dict[str, str], str]:
    """Compile the pinned Core fields and the separate game-specific board tokens."""
    if key == "generated" or not re.fullmatch(r"[a-z][a-z0-9-]*", key):
        raise ValueError("Invalid theme key")
    name, scheme, revision = (definition[k] for k in ("name", "scheme", "revision"))
    if scheme not in ("light", "dark") or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", revision):
        raise ValueError("Invalid scheme or revision")
    if not re.fullmatch(r"[A-Za-z0-9 -]{1,28}", name):
        raise ValueError("Invalid theme name")
    theme = ModelRendererThemeContract(
        theme_id=f"steel.theme.{key}",
        contract_version=VERSION,
        **(base | definition["tokens"]),
    )
    tokens = theme.model_dump(exclude={"theme_id", "contract_version"})
    board = definition["board"]
    if board.keys() != BOARD:
        raise ValueError("Incomplete or unknown board tokens")
    for field, value in (tokens | board).items():
        # Canvas also uses eight-digit colors formed by appending an alpha channel.
        if field.startswith("color_") or (field in BOARD and field != "display"):
            pattern = r"#[0-9a-fA-F]{6}"
        elif field in {"font_family_base", "display"}:
            pattern = r"[a-zA-Z0-9 ,'-]+"
        elif field.startswith("font_weight_"):
            pattern = r"[1-9]00"
        else:
            pattern = r"[0-9]+(\.[0-9]+)?(px|rem)"
        if not re.fullmatch(pattern, value):
            raise ValueError(f"Invalid visual token {field}")
    # Identity covers the resolved theme including game tokens, not the report.
    raw = json.dumps(
        [theme.model_dump(mode="json"), board, scheme, revision],
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    digest = "sha256:" + sha256(raw).hexdigest()
    css = {
        "color-scheme": scheme,
        "--onex-theme-id": theme.theme_id,
        "--onex-theme-revision": revision,
        "--onex-theme-schema-version": str(theme.contract_version),
        "--onex-theme-digest": digest,
        **{"--onex-" + k.replace("_", "-"): v for k, v in sorted(tokens.items())},
        **{"--" + k: v for k, v in sorted(board.items())},
    }
    identity = dict(id=theme.theme_id, name=name, scheme=scheme, revision=revision, digest=digest)
    body = ";".join(f"{k}:{v}" for k, v in css.items())
    return identity, f':root[data-onex-theme="{theme.theme_id}"]{{{body}}}'


@cache
def controls() -> tuple[str, str]:
    catalog = json.loads((ROOT / "themes.json").read_bytes())
    if catalog["schema"] != "steel.presentation/1" or "field" not in catalog["themes"]:
        raise ValueError("Unsupported client themes")
    choices = {}
    styles = []
    for key, definition in catalog["themes"].items():
        choices[key], css = compile_theme(key, definition, catalog["base"])
        styles.append(css)
    # Inline only trusted, bundled sources. Offline replay uses the same generator as play.
    css = "\n".join((ROOT / name).read_text() for name in ("presentation.css", "materials.css"))
    scripts = ("forge.js", "materials.js", "theme_ratings.js", "theme_lab.js")
    components = "\n".join((ROOT / name).read_text() for name in scripts)
    selector = (ROOT / "presentation.in").read_text().replace("/*COMPONENTS*/", components)
    selector = selector.replace("/*THEMES*/", json.dumps(choices, separators=(",", ":")))
    return css.replace("/*THEME_CSS*/", "\n".join(styles)), selector


def client(template: Path) -> str:
    """Insert the selector before the caller embeds any game data."""
    text = template.read_text()
    if text.count("<!--STEEL_THEME-->") != 1 or text.count("</head>") != 1:
        raise ValueError("Expected one presentation slot and one document head")
    css, selector = controls()
    return text.replace("</head>", f"<style>{css}</style></head>").replace(
        "<!--STEEL_THEME-->", selector
    )
