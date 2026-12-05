#!/bin/sh
# Starts as root only to fix permissions, then drops to the unprivileged 'droplight' user (uid 1000).
#  - /config mounted from the host is often owned by root: make it writable for droplight.
#  - /dev/snd devices may belong to a host 'audio' group with a different GID: join that GID too.
set -e
if [ "$(id -u)" = "0" ]; then
    mkdir -p /config
    if [ "$(stat -c %u /config)" != "1000" ]; then
        chown -R 1000:1000 /config 2>/dev/null || echo "!! cannot chown /config - run: sudo chown -R 1000:1000 <your config folder>"
    fi
    groups="$(getent group audio | cut -d: -f3)"
    for dev in /dev/snd/*; do
        [ -e "$dev" ] || continue
        g="$(stat -c %g "$dev")"
        case ",$groups," in *",$g,"*) ;; *) groups="$groups,$g" ;; esac
    done
    exec setpriv --reuid=1000 --regid=1000 --groups="${groups#,}" -- "$@"
fi
exec "$@"
