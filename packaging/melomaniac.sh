#!/bin/sh
# Lanzador para instalaciones gestionadas por el sistema (apt/dnf/pacman).
# El árbol vive en /opt/melomaniac y el updater solo avisa, nunca se auto-aplica.
exec /opt/melomaniac/Melomaniac "$@"
