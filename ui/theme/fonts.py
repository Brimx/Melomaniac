"""Registro y selección tipográfica de Melomaniac.

La aplicación usa familias con responsabilidades claras:

* Stack Sans Notch: identidad y marca.
* Stack Sans Headline: titulares, labels y encabezados.
* Stack Sans Text: texto general en escritura latina.
* IBM Plex Sans: escritura cirílica.
* IBM Plex Mono: consola, logs y datos técnicos.
* CJK: fallback registrado cuando existe una fuente compatible.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape


# Aliases usados por Flet. Cada uno se registra contra un archivo estático.
FONT_NOTCH = "Stack Sans Notch"
FONT_HEADLINE = "Stack Sans Headline"
FONT_TEXT = "Stack Sans Text"
FONT_TEXT_LIGHT = "Stack Sans Text Light"
FONT_TEXT_MEDIUM = "Stack Sans Text Medium"
FONT_TEXT_SEMI = "Stack Sans Text SemiBold"
FONT_TEXT_BOLD = "Stack Sans Text Bold"

FONT_HEADLINE_LIGHT = "Stack Sans Headline Light"
FONT_HEADLINE_MEDIUM = "Stack Sans Headline Medium"
FONT_HEADLINE_SEMI = "Stack Sans Headline SemiBold"
FONT_HEADLINE_BOLD = "Stack Sans Headline Bold"

FONT_IBM = "IBM Plex Sans"
FONT_MONO = "IBM Plex Mono"
FONT_MONO_LIGHT = "IBM Plex Mono Light"

FONT_PHOSPHOR = "Phosphor"
FONT_PHOSPHOR_FILL = "Phosphor Fill"
FONT_PHOSPHOR_DUOTONE = "Phosphor Duotone"

# Compatibilidad con los nombres internos que ya importan algunos widgets.
FONT = FONT_TEXT
FONT_LIGHT = FONT_TEXT_LIGHT
FONT_MEDIUM = FONT_TEXT_MEDIUM
FONT_SEMI = FONT_TEXT_SEMI
FONT_BOLD = FONT_TEXT_BOLD

FONT_CJK = "Melomaniac CJK"

_WEIGHT_LABELS = {
    "light": "Light",
    "regular": "Regular",
    "medium": "Medium",
    "semibold": "SemiBold",
    "bold": "Bold",
}
_SUPPORTED_WEIGHTS = ("light", "regular", "medium", "semibold", "bold")

_CJK_RANGES = ((0x3040, 0x309F), (0x30A0, 0x30FF), (0x4E00, 0x9FFF))
_CYRILLIC_RANGE = (0x0400, 0x04FF)
_CJK_REGISTERED = False


def _contains_range(text: str, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(
        start <= ord(character) <= end
        for character in text
        for start, end in ranges
    )


def classify_script(text: str | None) -> str:
    """Clasifica texto por el alfabeto más restrictivo detectado."""
    value = text or ""
    if _contains_range(value, _CJK_RANGES):
        return "cjk"
    if _contains_range(value, (_CYRILLIC_RANGE,)):
        return "cyrillic"
    return "latin"


def _family_alias(family: str, weight: str) -> str:
    label = _WEIGHT_LABELS.get(weight.lower(), "Regular")
    return family if label == "Regular" else f"{family} {label}"


def font_family_for(text: str | None, weight: str = "regular", bold: bool | None = None) -> str:
    """Selecciona Stack Text, IBM Plex Sans o CJK según la escritura."""
    if bold:
        weight = "bold"
    script = classify_script(text)
    if script == "cjk" and _CJK_REGISTERED:
        return FONT_CJK
    if script == "cyrillic":
        return _family_alias(FONT_IBM, weight)
    return _family_alias(FONT_TEXT, weight)


def headline_family_for(text: str | None, weight: str = "regular") -> str:
    """Selecciona Headline para UI y conserva cobertura no latina."""
    script = classify_script(text)
    if script == "cjk" and _CJK_REGISTERED:
        return FONT_CJK
    if script == "cyrillic":
        return _family_alias(FONT_IBM, weight)
    return _family_alias(FONT_HEADLINE, weight)


def brand_family(weight: str = "regular") -> str:
    """Alias para la tipografía distintiva de Melomaniac."""
    return _family_alias(FONT_NOTCH, weight)


def mono_family(weight: str = "regular") -> str:
    """Alias mono permitido: Light 300 o Regular 400, sin itálicas."""
    return FONT_MONO_LIGHT if weight.lower() == "light" else FONT_MONO


def _find_cjk_font(fonts_dir: Path) -> Path | None:
    """Encuentra una fuente CJK empaquetada o instalada localmente."""
    bundled = sorted(fonts_dir.glob("NotoSansCJK*.ttc"))
    candidates = [
        *bundled,
        Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ]
    windows_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates.extend(
        [
            windows_dir / "NotoSansCJK-Regular.ttc",
            windows_dir / "msgothic.ttc",
            windows_dir / "simsun.ttc",
        ]
    )
    return next((path for path in candidates if path.is_file()), None)


def enable_linux_cjk_fallback(fonts_dir: Path, config_file: Path) -> bool:
    """Respaldo CJK del AppImage y el tar.gz, que no pueden declarar dependencias.

    Si al sistema le falta japonés, coreano o chino, añade a fontconfig la Noto
    CJK que viaja en esos paquetes. Debe llamarse antes de arrancar el cliente Flet.
    """
    # Un valor propio heredado (reinicio de la app) se regenera; uno ajeno se respeta.
    if os.environ.get("FONTCONFIG_FILE", str(config_file)) != str(config_file):
        return False
    if not any(fonts_dir.glob("NotoSansCJK*.ttc")):
        return False
    env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "FONTCONFIG_FILE")}
    try:
        if all(
            subprocess.run(
                ["fc-list", f":lang={lang}", "file"], env=env, capture_output=True, timeout=10
            ).stdout.strip()
            for lang in ("ja", "ko", "zh-cn")
        ):
            os.environ.pop("FONTCONFIG_FILE", None)
            return False
    except (OSError, subprocess.SubprocessError):
        pass  # Sin fc-list no se puede saber; añadir la fuente no estorba.
    try:
        config_file.parent.mkdir(parents=True, exist_ok=True)
        config_file.write_text(
            '<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "fonts.dtd">\n<fontconfig>\n'
            '  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>\n'
            f"  <dir>{escape(str(fonts_dir))}</dir>\n</fontconfig>\n",
            encoding="utf-8",
        )
    except OSError:
        return False
    os.environ["FONTCONFIG_FILE"] = str(config_file)
    return True


def build_font_registry(fonts_dir: Path) -> dict[str, str]:
    """Construye el registro de fuentes estáticas de ``page.fonts``."""
    global _CJK_REGISTERED

    registry: dict[str, str] = {}

    def add_family(family: str, directory: str, prefix: str) -> None:
        family_dir = fonts_dir / directory
        for weight in _SUPPORTED_WEIGHTS:
            alias = _family_alias(family, weight)
            label = _WEIGHT_LABELS[weight]
            registry[alias] = str(family_dir / f"{prefix}-{label}.ttf")

    add_family(FONT_NOTCH, "Stack_Sans_Notch", "StackSansNotch")
    add_family(FONT_HEADLINE, "Stack_Sans_Headline", "StackSansHeadline")
    add_family(FONT_TEXT, "Stack_Sans_Text", "StackSansText")

    ibm_dir = fonts_dir / "IBM_Plex_Sans"
    registry.update(
        {
            FONT_IBM: str(ibm_dir / "IBMPlexSans-Regular.ttf"),
            f"{FONT_IBM} Light": str(ibm_dir / "IBMPlexSans-Light.ttf"),
            f"{FONT_IBM} Medium": str(ibm_dir / "IBMPlexSans-Medium.ttf"),
            f"{FONT_IBM} SemiBold": str(ibm_dir / "IBMPlexSans-SemiBold.ttf"),
            f"{FONT_IBM} Bold": str(ibm_dir / "IBMPlexSans-Bold.ttf"),
        }
    )

    mono_dir = fonts_dir / "IBM_Plex_Mono"
    registry[FONT_MONO] = str(mono_dir / "IBMPlexMono-Regular.ttf")
    registry[FONT_MONO_LIGHT] = str(mono_dir / "IBMPlexMono-Light.ttf")

    phosphor_dir = fonts_dir / "Phosphor"
    if phosphor_dir.is_dir():
        reg_ttf = phosphor_dir / "Phosphor.ttf"
        fill_ttf = phosphor_dir / "Phosphor-Fill.ttf"
        if reg_ttf.is_file():
            registry[FONT_PHOSPHOR] = str(reg_ttf)
        if fill_ttf.is_file():
            registry[FONT_PHOSPHOR_FILL] = str(fill_ttf)

    # No registrar NotoSansCJK (~19 MB) ni Phosphor-Duotone (555 KB, mapeado a Fill
    # en ui/theme/icons.py) en el arranque; font_family_for() cae a Stack Sans Text.
    _CJK_REGISTERED = False
    return registry
