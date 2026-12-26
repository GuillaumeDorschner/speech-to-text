{
  lib,
  stdenvNoCC,
  makeWrapper,
  python3,
  pipewire,
  wl-clipboard,
  libnotify,
  sox,
}:
let
  inherit (stdenvNoCC.hostPlatform) isDarwin;
  # On macOS, pbcopy, afplay and osascript come with the system.
  runtimeDeps =
    if isDarwin then
      [ sox ]
    else
      [
        pipewire
        wl-clipboard
        libnotify
      ];
in
stdenvNoCC.mkDerivation {
  pname = "dictee";
  version = "0.1.0";

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./dictee.py
      ./test_dictee.py
    ];
  };

  nativeBuildInputs = [ makeWrapper ];
  buildInputs = [ python3 ];

  doCheck = true;
  nativeCheckInputs = [ python3 ];
  checkPhase = ''
    runHook preCheck
    python3 test_dictee.py
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 dictee.py $out/bin/dictee
    wrapProgram $out/bin/dictee --prefix PATH : ${lib.makeBinPath runtimeDeps}
    runHook postInstall
  '';

  meta = {
    description = "Tiny push-to-toggle dictation tool";
    mainProgram = "dictee";
    platforms = lib.platforms.linux ++ lib.platforms.darwin;
  };
}
