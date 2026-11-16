#!/bin/sh
# Regenerates Webkit2GtkSharp-api.xml from the installed GObject-Introspection data.
# Requires the webkit2gtk-4.1 GIR files (e.g. webkit2gtk4.1-devel / libwebkit2gtk-4.1-dev).
set -e
GIRDIR=${GIRDIR:-/usr/share/gir-1.0}
HERE=$(dirname "$0")
python3 "$HERE/../../Tools/Gir2Gapi/gir2gapi.py" \
    --girdir "$GIRDIR" \
    -o "$HERE/Webkit2GtkSharp-api.xml" \
    --gir "$GIRDIR/WebKit2-4.1.gir:WebKit2:Library.Webkit2" \
    --gir "$GIRDIR/JavaScriptCore-4.1.gir:JavaScriptCore:Library.JavaScriptCore"
