# blindDL as a Nix package, for Sona Linux (sonalinux.com) and other NixOS systems.
# Try it with: nix-build -E 'with import <nixpkgs> { config.allowUnfree = true; }; callPackage ./package.nix { }'
# nix/modules.nix holds the Python modules that nixpkgs does not have.
{ lib, callPackage, stdenvNoCC, python3, makeWrapper, wrapGAppsHook3, gtk3, gst_all_1, ffmpeg, deno
, nodejs, vlc, xdg-utils }:

let
  python = python3.withPackages (p: (with p; [
    wxpython dbus-next yt-dlp yt-dlp-ejs click json-repair prettytable pycryptodomex orjson cryptography
    fake-useragent pathvalidate rich emoji bleach beautifulsoup4 aigpy av tabulate mutagen
    ytmusicapi m3u8 pywidevine tinytag curl-cffi platformdirs lxml prompt-toolkit brotli
    filetype puremagic websocket-client websockets typing-extensions httpx pydantic
    pydantic-settings questionary requests defusedxml libtorrent-rasterbar pycryptodome
    tzdata python-vlc chardet pycparser certifi
  ]) ++ callPackage ./nix/modules.nix { });
in
stdenvNoCC.mkDerivation {
  pname = "blinddl";
  version = lib.head (builtins.match ".*__version__ = \"([0-9.]+)\".*" (builtins.readFile ./blinddl/__init__.py));
  src = lib.cleanSource ./.;

  nativeBuildInputs = [ makeWrapper wrapGAppsHook3 ];
  buildInputs = [ gtk3 ] ++ (with gst_all_1; [ gstreamer gst-plugins-base gst-plugins-good gst-libav ]);
  dontBuild = true;
  dontWrapGApps = true;

  installPhase = ''
    runHook preInstall
    mkdir -p $out/share/blinddl
    cp -r blinddl musicdl sideb $out/share/blinddl/
    install -Dm644 packaging/linux/blinddl.desktop $out/share/applications/blinddl.desktop
    install -Dm644 LICENSE $out/share/licenses/blinddl/LICENSE
    install -Dm644 THIRD_PARTY_NOTICES.md $out/share/licenses/blinddl/THIRD_PARTY_NOTICES.md
    install -Dm644 musicdl/LICENSE $out/share/licenses/blinddl/musicdl-LICENSE
    runHook postInstall
  '';

  postFixup = ''
    makeWrapper ${python}/bin/python3 $out/bin/blinddl \
      "''${gappsWrapperArgs[@]}" \
      --add-flags "-m blinddl" \
      --prefix PYTHONPATH : $out/share/blinddl \
      --set-default PYTHON_VLC_LIB_PATH ${vlc}/lib/libvlc.so.5 \
      --set-default PYTHON_VLC_MODULE_PATH ${vlc}/lib/vlc/plugins \
      --suffix PATH : ${lib.makeBinPath [ ffmpeg deno nodejs vlc xdg-utils ]}
  '';

  meta = {
    description = "Accessible downloader for video, music, books and torrents";
    homepage = "https://github.com/serrebidev/blindDL";
    # The bundled musicdl may only be used noncommercially, so the whole is not free
    # software in the sense of nixpkgs (or the FSF and OSI).
    license = [ lib.licenses.mit (lib.licenses.polyformNoncommercial or {
      shortName = "polyform-noncommercial";
      spdxId = "PolyForm-Noncommercial-1.0.0";
      fullName = "PolyForm Noncommercial License 1.0.0";
      url = "https://polyformproject.org/licenses/noncommercial/1.0.0/";
      free = false;
      redistributable = true;
    }) ];
    mainProgram = "blinddl";
    platforms = lib.platforms.linux;
  };
}
