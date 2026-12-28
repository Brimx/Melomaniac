"""ui/player/scene_metrics.py — Medidas y límites compartidos por la escena «Reproduciendo»."""

from __future__ import annotations

from ui.theme.tokens import SPACE_3

_COVER_SIZE = 340
_COVER_FRAME_PAD = SPACE_3
_COVER_ART_SIZE = _COVER_SIZE - 2 * _COVER_FRAME_PAD
_DISC_SIZE = 300
_DISC_PEEK = 72
_LEFT_COL_W = 540
_RIGHT_COL_W = 680
_BODY_PAD_X = 56
_MINI_COVER_SIZE = 40
# Móvil girado: alto máximo para usar portada y controles en dos columnas.
_LANDSCAPE_MAX_H = 520
_LANDSCAPE_TOP = 24
_LANDSCAPE_CHROME_H = 64  # tirador superior + aire vertical (el dock va a la derecha)
