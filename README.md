# pushtalk

Push-to-talk speech-to-text for Wayland/sway. Hold a key, talk, release —
the transcript is typed into whatever window has focus, so it works in any
application. A separate `stt` CLI transcribes files with a bigger model.

Everything runs on CPU with int8 quantization (faster-whisper /
CTranslate2) — no GPU needed; an 8-core Zen 3 runs `small.en` several
times faster than real-time.

## Install (Arch)

```sh
sudo pacman -S portaudio wtype libnotify        # native deps
uv tool install /path/to/pushtalk               # or: pipx install .
```

This puts `sttd` (daemon), `sttctl` (client), and `stt` (batch CLI) in
`~/.local/bin`. Models download from Hugging Face to `~/.cache/huggingface`
on first use (`small.en` ≈ 250 MB, `large-v3-turbo` ≈ 1.6 GB).

Then:

```sh
mkdir -p ~/.config/systemd/user
cp contrib/sttd.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable sttd
cat contrib/sway.conf   # merge into ~/.config/sway/config, then reload sway
```

## Use

- **Hold F9** (or your chosen key), speak, release. ~0.5–1.5 s later the
  text appears at your cursor. Notifications (mako etc.) show
  recording/transcribing/done status — or run with `--no-notify` and put
  the state on your bar instead (see `contrib/waybar.md`).
- `sttctl toggle` for hands-free mode, `sttctl cancel` to discard,
  `sttctl status` to check state.
- `stt lecture.mp3` — batch transcription with `large-v3-turbo`
  (`--srt`, `--timestamps`, `--language` available).

The daemon keeps the mic open into a ring buffer, so each recording
includes 0.5 s of pre-roll from before the keypress — your first word
doesn't get clipped. If a key-release event is ever lost, recording
auto-stops at `--max-duration` (120 s) and still transcribes.

## Tuning

Run `sttd --help` for all flags. The interesting ones:

| Flag | Default | Notes |
|---|---|---|
| `--model` | `small.en` | `distil-small.en` is faster; `medium.en` more accurate |
| `--threads` | all cores | try physical cores (8) if the box feels laggy |
| `--beam-size` | 5 | 1 = greedy, noticeably faster, slightly less accurate |
| `--language` | `en` | set `auto` with a multilingual model |
| `--type-cmd` | `wtype -` | use `ydotool type --file -` if an app ignores wtype |
| `--audio-device` | default | name or index from `python -c "import sounddevice as sd; print(sd.query_devices())"` |
| `--socket` | `$XDG_RUNTIME_DIR/sttd.sock` | set `PUSHTALK_SOCKET` instead so `sttctl` follows automatically |
| `--state-file` | `$XDG_RUNTIME_DIR/sttd.state` | one word per transition for status bars; `''` disables |
| `--state-cmd` | none | run after each transition, e.g. `pkill -RTMIN+8 waybar` |

Flags go in the systemd unit's `ExecStart` line. Note that `--socket` has to
match on both sides — prefer the `PUSHTALK_SOCKET` environment variable, which
`sttd` and `sttctl` both honour, over passing `--socket` to only one of them.

## Troubleshooting

- **Nothing types**: wtype needs `WAYLAND_DISPLAY` — make sure the
  `import-environment` line from `contrib/sway.conf` runs, and that the
  service starts *after* it (start it from sway config, not at boot).
- **First word missing**: raise `--preroll`.
- **Code changes don't take effect**: `uv tool install --force` reuses its
  cached build when the version hasn't changed — use
  `uv tool install --force --refresh .` (or bump `version`).
- **Logs**: `journalctl --user -u sttd -f`.
