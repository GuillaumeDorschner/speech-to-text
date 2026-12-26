self:
{
  config,
  lib,
  options,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  inherit (pkgs.stdenv.hostPlatform) isLinux isDarwin system;
  cfg = config.programs.speechToText;

  backends = {
    openrouter = {
      url = "https://openrouter.ai/api";
      model = "mistralai/voxtral-mini-transcribe-3-1";
    };
    ollama = {
      url = "http://localhost:11434";
      model = "gemma4:e2b";
    };
  };

  command = "${lib.getExe cfg.package} toggle";
in
{
  options.programs.speechToText = {
    enable = lib.mkEnableOption "dictee, a push-to-toggle dictation tool";

    package = mkOption {
      type = types.package;
      default = self.packages.${system}.default;
      defaultText = "the package of this flake";
      description = "The dictee package.";
    };

    backend = mkOption {
      type = types.enum (lib.attrNames backends);
      default = "openrouter";
      description = "Sets the default `url` and `model`.";
    };

    url = mkOption {
      type = types.str;
      default = backends.${cfg.backend}.url;
      defaultText = "depends on `backend`";
      description = "Base URL; `/v1/audio/transcriptions` is appended.";
    };

    model = mkOption {
      type = types.str;
      default = backends.${cfg.backend}.model;
      defaultText = "depends on `backend`";
      description = "Transcription model.";
    };

    apiKeyFile = mkOption {
      # A string and not a path: a Nix path would copy the key to the store.
      type = types.nullOr types.str;
      default = null;
      example = "/run/secrets/ai/openrouter_api_key";
      description = "File holding the API key, read at each dictation.";
    };

    language = mkOption {
      type = types.nullOr types.str;
      default = null;
      example = "fr";
      description = "ISO-639-1 code. Null lets the model detect the language.";
    };

    keyterms = mkOption {
      type = types.listOf types.str;
      default = [ ];
      example = [ "kubectl" ];
      description = "Terms to favour. Voxtral uses them, Ollama ignores them, and OpenRouter rejects them for models without support.";
    };

    startSound = mkOption {
      type = types.nullOr types.str;
      default =
        if isDarwin then
          "/System/Library/Sounds/Tink.aiff"
        else
          "${pkgs.sound-theme-freedesktop}/share/sounds/freedesktop/stereo/device-added.oga";
      defaultText = "a system sound";
      description = "Played when recording starts. Null for silence.";
    };

    endSound = mkOption {
      type = types.nullOr types.str;
      default =
        if isDarwin then
          "/System/Library/Sounds/Glass.aiff"
        else
          "${pkgs.sound-theme-freedesktop}/share/sounds/freedesktop/stereo/complete.oga";
      defaultText = "a system sound";
      description = "Played when the text is in the clipboard. Null for silence.";
    };

    shortcut = mkOption {
      type = types.nullOr types.str;
      default = if isDarwin then "ctrl + alt - h" else "Meta+H";
      defaultText = "`Meta+H` on Linux, `ctrl + alt - h` on macOS";
      description = "Plasma key on Linux, skhd key on macOS. Null to bind it yourself.";
    };
  };

  config = lib.mkIf cfg.enable (
    lib.mkMerge [
      {
        assertions = [
          {
            assertion = cfg.backend != "openrouter" || cfg.apiKeyFile != null;
            message = "programs.speechToText.apiKeyFile is required by the openrouter backend.";
          }
        ];

        home.packages = [ cfg.package ];

        xdg.configFile."dictee/config.toml".source = (pkgs.formats.toml { }).generate "dictee.toml" (
          lib.filterAttrs (_: value: value != null) {
            inherit (cfg)
              url
              model
              language
              keyterms
              ;
            api_key_file = cfg.apiKeyFile;
            start_sound = cfg.startSound;
            end_sound = cfg.endSound;
          }
        );
      }

      (lib.mkIf (isDarwin && cfg.shortcut != null) {
        services.skhd = {
          enable = true;
          config = "${cfg.shortcut} : ${command}\n";
        };
      })

      # plasma-manager is optional: only touch its options where it is imported.
      (lib.optionalAttrs (options.programs ? plasma) {
        programs.plasma.hotkeys.commands = lib.mkIf (isLinux && cfg.shortcut != null) {
          dictee = {
            name = "Dictée";
            key = cfg.shortcut;
            inherit command;
          };
        };
      })
    ]
  );
}
