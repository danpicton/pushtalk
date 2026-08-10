# waybar status indicator

An alternative to the notify-send popups: show recording state on the bar.

`sttd` writes one word (`idle` / `recording` / `transcribing` / `off`) to
`$XDG_RUNTIME_DIR/sttd.state` on every transition, then runs `--state-cmd`.
Pointing that at `pkill -RTMIN+8 waybar` makes the bar update on change
rather than on a timer — no polling, no lag.

1. Run the daemon with the hook (see `sttd.service`):

   ```
   sttd --no-notify --state-cmd 'pkill -RTMIN+8 waybar'
   ```

2. Install the script:

   ```sh
   cp contrib/pushtalk-waybar.sh ~/.config/waybar/scripts/pushtalk.sh
   chmod +x ~/.config/waybar/scripts/pushtalk.sh
   ```

3. Add `"custom/pushtalk"` to `modules-left`/`-right`, and the module:

   ```json
   "custom/pushtalk": {
       "exec": "~/.config/waybar/scripts/pushtalk.sh",
       "return-type": "json",
       "interval": "once",
       "signal": 8,
       "tooltip": true,
       "on-click": "sttctl toggle",
       "on-click-right": "sttctl cancel"
   }
   ```

   `interval: "once"` plus `signal: 8` means the script only runs when the
   daemon pokes it. The signal number must match the `RTMIN+N` in
   `--state-cmd`.

4. Style it (`style.css`):

   ```css
   #custom-pushtalk { padding: 0 8px; font-size: 16px; }
   #custom-pushtalk.recording    { background-color: #b02a2a; color: #ffffff; }
   #custom-pushtalk.transcribing { color: #d9a441; }
   ```

The `idle` and `off` cases emit empty text, which hides the module — the bar
looks untouched until you actually hold the key.
