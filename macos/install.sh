#!/bin/sh
# Build a local, user-owned menu bar app and start it on GUI login.
set -eu
cd "$(dirname "$0")/.."
label=local.jarvis.mini
app="$HOME/Applications/Jarvis.app"
agent="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"
./setup.sh
state=$(.venv/bin/python -c "from jarvis_app.settings import STATE; print(STATE)")
mkdir -p "$HOME/Applications" "$HOME/Library/LaunchAgents"
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
mkdir -p "$build/Jarvis.app/Contents/MacOS" "$build/Jarvis.app/Contents/Resources"
sips -s format icns assets/jarvis-icon.png --out "$build/Jarvis.app/Contents/Resources/Jarvis.icns" >/dev/null
swiftc macos/*.swift -o "$build/Jarvis.app/Contents/MacOS/Jarvis"
.venv/bin/python - "$build" "$app" "$label" "$state" <<'PY'
import plistlib, sys
from pathlib import Path
build,app,label,state = sys.argv[1:]
info = dict(CFBundleIdentifier=label, CFBundleName="Jarvis", CFBundleDisplayName="Jarvis",
            CFBundleExecutable="Jarvis", CFBundleIconFile="Jarvis", CFBundlePackageType="APPL", CFBundleVersion="1",
            CFBundleShortVersionString="1.0", LSUIElement=True, JarvisRoot=str(Path.cwd()),
            NSMicrophoneUsageDescription="Recognize Hey Jarvis and transcribe your requests locally on this Mac.",
            NSLocalNetworkUsageDescription="Show what Jarvis is doing on a screen on your network.",
            NSAppleEventsUsageDescription="Control apps you ask Jarvis to use.")
Path(build,"Jarvis.app/Contents/Info.plist").write_bytes(plistlib.dumps(info))
agent = dict(Label=label, ProgramArguments=[app+"/Contents/MacOS/Jarvis"],
             RunAtLoad=True, KeepAlive={"SuccessfulExit":False}, ThrottleInterval=12,
             LimitLoadToSessionType="Aqua", StandardOutPath=state+"/menu.log", StandardErrorPath=state+"/menu-errors.log")
Path(build,"agent.plist").write_bytes(plistlib.dumps(agent))
PY
codesign --force --sign - "$build/Jarvis.app"
codesign --verify --strict "$build/Jarvis.app"
if [ -e "$app" ] && [ "$(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist")" != "$label" ]; then
    echo "Another application is installed at $app" >&2
    exit 1
fi
launchctl bootout "$domain/$label" 2>/dev/null || true
if [ -e "$app" ]; then mv "$app" "$build/previous.app"; fi
mv "$build/Jarvis.app" "$app"
install -m 600 "$build/agent.plist" "$agent"
launchctl bootstrap "$domain" "$agent"
echo "Installed $app"
