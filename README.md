# speech-to-text

`dictee toggle`: press once to record, press again to stop, transcribe and copy
to the clipboard. The end sound means the text is ready to paste.

No history is kept. The recording lives in a private runtime directory (RAM on
Linux) and is deleted before it is sent. A recording stops by itself after 10 minutes.

## Install (home-manager)

```nix
# flake inputs
speech-to-text = {
  url = "github:GuillaumeDorschner/speech-to-text";
  inputs.nixpkgs.follows = "nixpkgs";
};

# home-manager module
imports = [ inputs.speech-to-text.homeModules.default ];
programs.speechToText = {
  enable = true;
  apiKeyFile = "/run/secrets/ai/openrouter_api_key"; # a string, never a Nix path
  keyterms = [ "kubectl" "Helm" ];
};
```

For Ollama, set `backend = "ollama"`; no key is needed (tested with 0.40.25). Any other server with an
OpenAI-style `/v1/audio/transcriptions` works through `url` and `model`.
All options are in [module.nix](module.nix).

## Shortcut

- Linux: `Meta+H`, through plasma-manager when it is imported.
- macOS: `ctrl + alt - h`, through skhd. Allow skhd under Accessibility and
  Microphone in the privacy settings. To use Shortcuts.app instead, set
  `shortcut = null` and have it run `dictee toggle`.

## Tests

`nix flake check`, or `python3 test_dictee.py`.
