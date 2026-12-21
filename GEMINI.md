# Video joiner

Joins every video file (`.mp4`, `.avi`, `.mov`) of a folder, in alphabetical order, into one file written inside that same folder (`output.mp4` by default, overwritten if it exists and never read as an input).

## Usage

```
python src/main.py --folder <folder> [--output output.mp4] [--transition crossfade|none] [--fade-duration 1.0] [--no-audio] [--drop-first-frame]
```

- `--transition crossfade` (default): the clips overlap with a crossfade of `--fade-duration` seconds, audio included. Re-encodes with moviepy (h264, CRF 16).
- `--transition none`: plain cut. If every clip has the same resolution and frame rate, the streams are copied with the ffmpeg concat demuxer (instant, lossless). Otherwise the clips are re-encoded to the first clip's resolution and frame rate.
- `--drop-first-frame` (only with `--transition none`): drops the first frame of every clip after the first one. Use it when each clip was generated from the previous clip's last frame, so that frame isn't shown twice. Always re-encodes.
- `--no-audio`: drops the audio track. Audio is also dropped, with a warning, when a plain cut has a clip without audio.

Only the clips to join should be in the folder: any other video file in it is joined too.

## Development

- Use the Python of the `.venv` folder (a Windows venv).
- Keep `requirements.txt` up to date. ffmpeg comes from `imageio-ffmpeg`, no system install is needed.
- Run `ruff check src` and `ruff format src` after every change.
- Test every mode after a change and check the output with ffmpeg/ffprobe (frame count, audio stream, duration).
