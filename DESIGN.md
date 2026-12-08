---
name: Melomaniac
description: Melomaniac's Neo-Ukiyo visual system in Flet, with six dark themes, the light Washi theme, and paper, obi, and hanko details.
colors:
  background: "#000000"
  panel: "#080808"
  inset: "#050608"
  surface: "#111118"
  input: "#16161F"
  list: "#161622"
  hover: "#1E1E28"
  sidebar: "#0E0E15"
  chip: "#1A1A22"
  paper: "#E9E2D0"
  hanko: "#D9443B"
  accent: "#4F8BFF"
  accent-hover: "#6BA3FF"
  accent-pressed: "#2D5FCC"
  accent-halo: "#2A3F5C"
  success: "#00D084"
  warning: "#FFA500"
  error: "#FF4444"
  border: "#3D4455"
  border-muted: "#2A3040"
  border-control: "#5A6478"
  border-row: "#252530"
  text-primary: "#F2EDE4"
  text-muted: "#848DA1"
  text-dim: "#3D4455"
typography:
  brand: {fontFamily: Stack Sans Notch}
  headline: {fontFamily: Stack Sans Headline}
  body: {fontFamily: Stack Sans Text}
  mono: {fontFamily: IBM Plex Mono}
  cyrillic: {fontFamily: IBM Plex Sans}
  sizes: {meta: 11px, small: 12px, body: 14px, row: 16px, section: 20px, page: 28px, display: 40px}
rounded:
  none: 0px
  sharp: 3px
  sm: 6px
  pill: 999px
spacing:
  0: 0px
  1: 4px
  2: 8px
  3: 12px
  4: 16px
  5: 24px
  6: 32px
  7: 48px
---

**English** · [Español](DESIGN.es.md)

## Visual direction

The interface combines a dark OLED canvas with warm details inspired by paper, *obi* spines, and *hanko* seals. Spacing, contrast, alignment, and subtle relief establish hierarchy. Dark surfaces provide continuity, paper bands highlight selected or editorial content, and blue identifies actions and focus.

Product decisions should keep long lists and compact windows legible. Cover art complements track information; it must leave room for the actions and metadata people use to organize a library.

## Colors

`ui/theme/tokens.py` is the source of truth for colors. The palette below is **Sala**, the base dark theme; the app also supports other palettes. `apply_theme_tokens` and `reload_theme_live` apply Neo-Ukiyo variants live, including light Washi. Use semantic roles from `tokens.py` rather than copying these values into new controls.

| Code token | Hex | Usage |
|---|---|---|
| `BG_DEEP` | `#000000` | Main background |
| `BG_PANEL` | `#080808` | Deep panels |
| `BG_INSET` | `#050608` | Inset surfaces |
| `BG_SURFACE` | `#111118` | Raised surfaces and skeletons |
| `BG_INPUT` | `#16161F` | Input fields |
| `BG_LIST` | `#161622` | List rows |
| `BG_HOVER` | `#1E1E28` | Hovered rows |
| `SIDEBAR_BG` | `#0E0E15` | Side rail |
| `CHIP_BG` | `#1A1A22` | Chips and labels |
| `PAPER_BG` | `#E9E2D0` | Paper, *obi* bands, and light surfaces |
| `HANKO` | `#D9443B` | Vermilion seal |
| `ACCENT` | `#4F8BFF` | Primary actions and focus |
| `ACCENT_HOVER` | `#6BA3FF` | Hovered primary action |
| `ACCENT_DIM` | `#2D5FCC` | Pressed action |
| `ACCENT_HALO` | `#2A3F5C` | Blue relief for actions |
| `TEXT_PRIMARY` | `#F2EDE4` | Warm primary text |
| `TEXT_MUTED` | `#848DA1` | Secondary text |
| `TEXT_DIM` | `#3D4455` | Decorative marks only |
| `BORDER_LIGHT` | `#3D4455` | Visible border |
| `BORDER_MUTED` | `#2A3040` | Subtle border |
| `BORDER_CONTROL` | `#5A6478` | Interactive control outline |
| `BORDER_ROW` | `#252530` | Row divider |
| `SUCCESS` / `WARNING` / `ERROR_COL` | `#00D084` / `#FFA500` / `#FF4444` | Semantic states |

`ON_ACCENT` (`#06101F`) defines text and icons on blue. `SHADOW_INK` and `SHADOW_INK_2` create the paper relief. White and warning overlays also live in `tokens.py`; use those tokens instead of local values.

## Typography

`ui/theme/fonts.py` selects the family by writing system, independent of the system language:

- **Stack Sans Notch:** branding.
- **Stack Sans Headline:** headings and interface labels.
- **Stack Sans Text:** general Latin-script text.
- **IBM Plex Sans:** Cyrillic text.
- **IBM Plex Mono:** logs and technical data.
- **CJK:** uses a compatible font when available; otherwise the system fallback remains in place.

The standard type scale (`FS_*` in `tokens.py`) is: meta 11 px, small 12 px, body 14 px, row 16 px, section 20 px, page 28 px, and display 40 px. Components can define a specific size when their function calls for it; shared sizes come from this scale.

## Spacing and dimensions

The spacing scale lives in `SPACE_0`–`SPACE_7`: `0`, `4`, `8`, `12`, `16`, `24`, `32`, and `48` px.

| Element | Reference size |
|---|---:|
| Track row (`ITEM_H`) | 64 px |
| Collapsed / expanded rail | 68 / 220 px |
| Player bar | 72 px |
| Side queue panel | 340 px |
| Playlist card | 160 px |

Uniform-height lists use `item_extent=ITEM_H` and a bounded scroll cache. The rail pushes content aside, and the queue panel participates in the layout. On narrow windows, prioritize usable controls and text that stays visible.

## Shape and depth

The standard radii are `RADIUS_NONE` (0 px), `RADIUS_SHARP` (3 px), `RADIUS_SM` (6 px), and `RADIUS_PILL` (999 px, only for discs and circular indicators). Do not document 10 px or 14 px radii as global rules.

Paper relief uses centralized offsets and shadows (`PAPER_LIFT`, `PAPER_LIFT_SM`, `PAPER_CANTO_PX`, `SHADOW_INK*`). Tone, space, and dividers separate dark rows and panels. Reserve shadows for elements that represent raised paper.

## Components and states

- **Primary action:** blue `ACCENT` with `ON_ACCENT` text; hover and press have dedicated tokens.
- **Secondary action:** a subtle surface and secondary text, with a control border where needed.
- **Input:** `BG_INPUT`, primary text, and a visible focus outline.
- **Row:** `BG_LIST`, `ITEM_H` height, and a `BORDER_ROW` divider. Selection and hover have a visible cue besides color.
- **Paper and obi:** `PAPER_BG` with dark text, a fine border or edge, and a paper shadow as appropriate.
- **Seal:** `HANKO` is reserved for branding accents.
- **Keyboard focus:** a blue ring with `FOCUS_RING_WIDTH=2` and `FOCUS_RING_OFFSET=2`.
- **State:** success, warning, and error use text or icons as well as color.

Enhanced focus, text scaling, and interface scaling have separate controls in Accessibility. The rail uses the logo variant appropriate to the theme. Source artwork lives in `assets/logo/`, and runtime assets live in `resources/`.

Shared visual helpers live in `ui/components/widgets.py`. Views use those helpers and the tokens from `ui/theme/tokens.py`.

## Motion

Durations live in `tokens.py` and are reused by purpose. Components define the easing for their transitions.

| Token | Duration | Usage |
|---|---:|---|
| `MOTION_PRESS_MS` | 90 ms | Compression on press |
| `MOTION_HOVER_MS` | 120 ms | Hover and brief feedback |
| `MOTION_EXIT_MS` | 167 ms | Exit or close |
| `MOTION_ENTER_MS` | 200 ms | Entrance and state change |
| `MOTION_PANEL_MS` | 300 ms | Rail, panels, and views |
| `MOTION_REVEAL_MS` | 400 ms | ASCII skeleton reveal |
| `MOTION_SKELETON_MS` | 600 ms | Loading pulse |
| `MOTION_SHIMMER_MS` | 1500 ms | Shimmer |
| `MOTION_AMBIENT_MS` | 24000 ms | Ambient drift in Now Playing |

The player-bar gradient takes its colors from the cover. Its CAVA-style bars display the spectrum when a local track can be analyzed and fall back to an animation when spectrum data is unavailable. Seigaiha belongs to the global background. Animations respect reduced motion. Use tokens instead of ad hoc numeric durations in `ui/`; add a token with its rationale only for a new, reusable purpose.

## Implementation criteria

- Colors, scales, radii, repeated dimensions, and motion have a single source of truth in `ui/theme/tokens.py`.
- Font families and writing-system selection go through `ui/theme/fonts.py`.
- Establish hierarchy with spacing, contrast, and alignment first. Use cards, borders, and shadows when they communicate grouping or elevation.
- Dim text is decorative. Do not use it for information the user must read.
- Focus must be visible, states must not rely on color alone, and accessibility settings must respect reduced motion.
- Do not add a separate surface around every row or use blue as decoration without a purpose.
