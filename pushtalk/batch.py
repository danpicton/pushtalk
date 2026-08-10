"""stt — batch transcription CLI using a bigger, better model.

Examples:
    stt recording.mp3                 # plain text to stdout
    stt --srt talk.mp3 > talk.srt     # SubRip subtitles
    stt --timestamps meeting.ogg      # [mm:ss] prefixed segments
"""

import argparse
import sys
import time


def fmt_ts(seconds, srt=False):
    h = int(seconds // 3600)
    m = int(seconds % 3600 // 60)
    s = seconds % 60
    if srt:
        return f"{h:02d}:{m:02d}:{int(s):02d},{int(s * 1000 % 1000):03d}"
    return f"{h:02d}:{m:02d}:{int(s):02d}" if h else f"{m:02d}:{int(s):02d}"


def main():
    p = argparse.ArgumentParser(description="Transcribe audio files (CPU, int8)")
    p.add_argument("files", nargs="+")
    p.add_argument("--model", default="large-v3-turbo",
                   help="faster-whisper model (default: large-v3-turbo)")
    p.add_argument("--compute-type", default="int8")
    p.add_argument("--language", default=None,
                   help="language code (default: auto-detect)")
    p.add_argument("--timestamps", action="store_true",
                   help="prefix each segment with [mm:ss]")
    p.add_argument("--srt", action="store_true",
                   help="emit SubRip subtitles instead of plain text")
    args = p.parse_args()
    if args.srt and len(args.files) > 1:
        # indices and timestamps restart per file, so a concatenated stream
        # would be an invalid SRT — make the user transcribe one at a time
        p.error("--srt takes a single file (indices and timestamps restart "
                "for each input)")

    from faster_whisper import WhisperModel

    print(f"loading {args.model}…", file=sys.stderr)
    model = WhisperModel(args.model, device="cpu", compute_type=args.compute_type)

    failures = 0
    for path in args.files:
        if len(args.files) > 1 and not args.srt:
            print(f"\n==> {path} <==")
        t0 = time.monotonic()
        # one bad input must not abandon the files queued behind it
        try:
            segments, info = model.transcribe(
                path, language=args.language, vad_filter=True)
            n = 0
            for seg in segments:
                n += 1
                text = seg.text.strip()
                if args.srt:
                    print(f"{n}\n{fmt_ts(seg.start, srt=True)} --> "
                          f"{fmt_ts(seg.end, srt=True)}\n{text}\n")
                elif args.timestamps:
                    print(f"[{fmt_ts(seg.start)}] {text}")
                else:
                    print(text)
        except Exception as e:
            failures += 1
            print(f"{path}: failed ({e})", file=sys.stderr)
            continue
        print(f"{path}: {info.duration:.0f}s of audio "
              f"({info.language}) in {time.monotonic() - t0:.0f}s",
              file=sys.stderr)

    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
