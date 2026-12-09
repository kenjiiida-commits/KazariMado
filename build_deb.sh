#!/bin/bash
# かざり窓の DEB パッケージを作る:  ./build_deb.sh
set -e
cd "$(dirname "$0")"
VER=$(python3 -c "import re;print(re.search(r'\"(.+?)\"',open('kazari_mado/__init__.py').read()).group(1))")
PKG=kazari-mado
B=build/${PKG}_${VER}_all
rm -rf "$B"
mkdir -p "$B/DEBIAN" "$B/usr/bin" "$B/usr/lib/$PKG" "$B/usr/share/applications" \
         "$B/usr/share/icons/hicolor/scalable/apps" "$B/usr/share/doc/$PKG"
cp -r kazari_mado "$B/usr/lib/$PKG/"
find "$B" -name "__pycache__" -prune -exec rm -rf {} +
install -m 755 kazari-mado "$B/usr/lib/$PKG/kazari-mado"
ln -s "../lib/$PKG/kazari-mado" "$B/usr/bin/kazari-mado"
install -m 644 kazari-mado.desktop "$B/usr/share/applications/"
install -m 644 kazari-mado.svg "$B/usr/share/icons/hicolor/scalable/apps/"
install -m 644 LICENSE README.md "$B/usr/share/doc/$PKG/"
SIZE=$(du -sk "$B/usr" | cut -f1)
cat > "$B/DEBIAN/control" <<CTRL
Package: $PKG
Version: $VER
Section: graphics
Priority: optional
Architecture: all
Installed-Size: $SIZE
Depends: python3, python3-pyside6.qtcore, python3-pyside6.qtgui, python3-pyside6.qtwidgets, python3-pyside6.qtmultimedia, python3-numpy, fonts-noto-cjk
Recommends: python3-scipy, ffmpeg
Maintainer: Kenji Iida <kenjiiida-commits@users.noreply.github.com>
Homepage: https://github.com/kenjiiida-commits/KazariMado
Description: YouTube and Shorts thumbnail maker for Ubuntu
 Kazari-mado is an easy YouTube thumbnail maker (1280x720) for Ubuntu,
 designed for people moving from Windows.
 Bold outlined text with double borders and one-click color presets,
 vertical writing, gradient fill, and accent color for words in { }.
 Character cutout: open an image with several characters on a colored
 background, and each character is cut out one by one with a
 transparent background (title text is skipped automatically).
 Touch up the cutout with erase / restore brushes.
 Layered PSD characters (PSDTool style): pick eyes and mouth to make
 an expression, and change the expression later.
 White outline and drop shadow for characters, flip, resize and rotate.
 Effect parts: speed lines, sweat drop, exclamation mark, arrow and
 circle. Play a video (made with Kirihari-mado or Soramado), step frame
 by frame, mark candidate scenes and use one as the background.
 Supports YouTube Shorts thumbnails (vertical 1080x1920) with a guide
 for the area covered by the title.
 Material shelf to keep and reuse your characters and parts.
 Snap guides, arrow-key nudge, a marker for the video length badge,
 and a parts list to hide, lock and reorder.
 Templates, undo, and a phone preview that shows how the thumbnail
 looks on the YouTube app (home, search and related videos).
CTRL
cat > "$B/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -f /usr/share/icons/hicolor || true
POST
chmod 755 "$B/DEBIAN/postinst"
dpkg-deb --root-owner-group --build "$B" "build/${PKG}_${VER}_all.deb"
echo "できました: build/${PKG}_${VER}_all.deb"
