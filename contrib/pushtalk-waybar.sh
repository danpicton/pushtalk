#!/bin/bash
# pushtalk state indicator. sttd writes one word to the state file on every
# transition and then signals waybar (SIGRTMIN+8), so this only runs on change.
state_file="${PUSHTALK_STATE:-${XDG_RUNTIME_DIR:-/run/user/$UID}/sttd.state}"
state=$(cat "$state_file" 2>/dev/null)

case "$state" in
    recording)
        echo '{"text": "󰍬 REC", "tooltip": "pushtalk: recording — release F9 to transcribe", "class": "recording"}'
        ;;
    transcribing)
        echo '{"text": "󰍬 …", "tooltip": "pushtalk: transcribing", "class": "transcribing"}'
        ;;
    idle)
        # empty text hides the module, so the bar is unchanged when unused
        echo '{"text": "", "tooltip": "pushtalk: idle", "class": "idle"}'
        ;;
    *)
        # missing file or "off" — daemon not running
        echo '{"text": "", "tooltip": "pushtalk: not running", "class": "off"}'
        ;;
esac
