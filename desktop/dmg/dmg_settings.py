# dmgbuild settings for the CanonGraph installer disk image (desktop/build.sh --dmg).
#
#   python -m dmgbuild -s desktop/dmg/dmg_settings.py -D app=<CanonGraph.app> \
#       -D background=<background.tiff> -D icon=<icon.icns> "CanonGraph" <out.dmg>
#
# dmgbuild writes the Finder window layout (.DS_Store: background, icon positions, window size)
# DIRECTLY — no AppleScript driving Finder, so it works headless, over SSH and in CI, which the
# bundler's `bundle_dmg.sh` (osascript → Finder) does not. The positions match
# desktop/dmg/background.html: the app sits on the left plate, the Applications link on the right.
import os.path

app = defines["app"]                      # noqa: F821 — injected by dmgbuild
background = defines["background"]        # noqa: F821
icon = defines.get("icon")                # noqa: F821

format = "UDZO"                           # zlib-compressed, read-only: what a download should be
compression_level = 9
filesystem = "HFS+"
size = None                               # computed from the contents

files = [app]
symlinks = {"Applications": "/Applications"}
if icon and os.path.exists(icon):
    badge_icon = None
    icon = icon                           # the volume icon (shown on the desktop when mounted)

show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
default_view = "icon-view"
window_rect = ((200, 160), (660, 420))
icon_size = 112
text_size = 13
arrange_by = None
label_pos = "bottom"
icon_locations = {
    os.path.basename(app): (170, 200),
    "Applications": (490, 200),
}
