# Video joiner

Joins the video files (`.mp4`, `.avi`, `.mov`) of a folder, in alphabetical order, into one video **without audio**. The result is written inside that same folder as the next free `output_video_NN.mp4` (`output_video_01.mp4`, `output_video_02.mp4`, ...). Those output files, and a legacy `output.mp4`, are never read as inputs, so the script can be run again on the same folder.

## Usage

```
python src/main.py --folder <folder> [--transition none|crossfade|flash] [--transition-ms MS] [--pattern REGEX] [--drop-first-frame]
```

- `--transition none` (default): plain cut. When every clip has the same codec, resolution, frame rate and time base, the streams are copied with the ffmpeg concat demuxer (instant, lossless). Otherwise the clips are re-encoded to the first clip's resolution and frame rate.
- `--transition crossfade`: the clips dissolve into each other (default 1000 ms).
- `--transition flash`: camera flash, a fade through white (default 500 ms).
- `--transition-ms`: transition length in milliseconds. Each transition overlaps the clips, so the output gets shorter by that much per joint. It must be shorter than the shortest clip.
- `--pattern`: only join the files whose name matches this regex.
- `--drop-first-frame` (only with `--transition none`): drops the first frame of every clip after the first one. Use it when each clip was generated from the previous clip's last frame, so that frame isn't shown twice. Re-encodes.

Re-encodes use H.264 High, CRF 16, yuv420p, and keep the first clip's frame rate and color tags. If ffmpeg fails, the partial output is deleted.

## Development

- Use the Python of the `.venv` folder (a Windows venv).
- Keep `requirements.txt` up to date. ffmpeg comes from `imageio-ffmpeg`, no system install is needed. There is no ffprobe in it, so video properties are read from `ffmpeg -i`.
- Run `ruff check src` and `ruff format src` after every change.
- Test every mode after a change and check the output with ffmpeg/ffprobe (frame count, no audio stream, duration).
