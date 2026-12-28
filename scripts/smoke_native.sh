#!/usr/bin/env bash
set -euo pipefail

# A fresh display and session bus for each boot, including the offline boot.
if [[ ${1:-} != --inside-session ]]; then
    exec dbus-run-session -- xvfb-run -a bash "$0" --inside-session
fi

# Sin esto, la primera ejecución espera a que se elija idioma y no construye la app.
mkdir -p "$HOME/.config/melomaniac"
echo '{"onboarding_done": true}' >"$HOME/.config/melomaniac/settings.json"
log=$(mktemp)
/usr/bin/melomaniac >"$log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; cat "$log"; find "$HOME/.flet/client" -name flet -type f -print 2>/dev/null || true' EXIT
for ((second=0; second<120; second++)); do
    kill -0 "$pid" || exit 1
    if xwininfo -name Melomaniac 2>/dev/null | grep -q 'Map State: IsViewable'; then
        for exe in /proc/[0-9]*/exe; do
            client=$(readlink "$exe") || continue
            [[ $client == "$HOME"/.flet/client/* ]] || continue
            lib=$(awk '/\/libstdc\+\+\.so\.6/ {print $NF; exit}' "${exe%/exe}/maps")
            [[ -n $lib ]] || continue
            echo "Flet=$client libstdc++=$lib"
            case "$lib" in /usr/lib/*|/usr/lib64/*|/lib/*|/lib64/*) exit 0 ;; esac
            exit 1
        done
    fi
    sleep 1
done
echo "Sin ventana visible con cliente Flet en caché"
exit 1
