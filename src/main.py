import argparse
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass

import imageio_ffmpeg

VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov")
OUTPUT_PREFIX = "output_video_"
OUTPUT_NAME_PATTERN = re.compile(
    rf"^{OUTPUT_PREFIX}\d+\.mp4$|^output\.mp4$", re.IGNORECASE
)
XFADE_TRANSITIONS = {"crossfade": "fade", "flash": "fadewhite"}
DEFAULT_TRANSITION_MS = {"crossfade": 1000, "flash": 500}
REENCODE_VIDEO_ARGS = [
    "-c:v",
    "libx264",
    "-crf",
    "16",
    "-preset",
    "slow",
    "-profile:v",
    "high",
    "-pix_fmt",
    "yuv420p",
    "-movflags",
    "+faststart",
]


@dataclass(frozen=True)
class VideoInfo:
    codec: str
    width: int
    height: int
    fps: str
    time_base: str
    duration: float
    color_args: tuple

    def stream_copy_signature(self):
        return (self.codec, self.width, self.height, self.fps, self.time_base)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Join the video files of a folder, in alphabetical order, "
        "without audio."
    )
    parser.add_argument(
        "--folder", type=str, required=True, help="Folder containing the video files."
    )
    parser.add_argument(
        "--transition",
        choices=["none", "crossfade", "flash"],
        default="none",
        help="none: plain cut (default). crossfade: the clips dissolve into each "
        "other. flash: camera flash, a fade through white.",
    )
    parser.add_argument(
        "--transition-ms",
        type=int,
        default=None,
        help="Transition length in milliseconds. Default: 1000 for crossfade, "
        "500 for flash.",
    )
    parser.add_argument(
        "--pattern",
        type=str,
        default=None,
        help="Regex: only join the files whose name matches it.",
    )
    parser.add_argument(
        "--drop-first-frame",
        action="store_true",
        help="Drop the first frame of every clip after the first one, for clips "
        "chained from the previous clip's last frame. Only with --transition none; "
        "re-encodes.",
    )
    return parser.parse_args()


def is_output_file(name):
    return OUTPUT_NAME_PATTERN.match(name) is not None


def list_video_files(folder, name_pattern):
    name_regex = re.compile(name_pattern) if name_pattern else None
    return sorted(
        name
        for name in os.listdir(folder)
        if name.lower().endswith(VIDEO_EXTENSIONS)
        and not is_output_file(name)
        and (name_regex is None or name_regex.search(name))
    )


def next_output_name(folder):
    index = 1
    while os.path.exists(os.path.join(folder, f"{OUTPUT_PREFIX}{index:02d}.mp4")):
        index += 1
    return f"{OUTPUT_PREFIX}{index:02d}.mp4"


def run_ffmpeg(arguments):
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        *arguments,
    ]
    return subprocess.run(command, check=False).returncode == 0


def read_video_info(path):
    result = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", path],
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stderr
    video_line = re.search(r"Stream #.*?: Video: (.*)", output)
    duration = re.search(r"Duration: (\d+):(\d+):([\d.]+)", output)
    if not video_line or not duration:
        sys.exit(f"Could not read the video stream of '{path}'")
    details = video_line.group(1)
    size = re.search(r", (\d{2,5})x(\d{2,5})", details)
    fps = re.search(r"([\d.]+k?) tbr", details) or re.search(r"([\d.]+k?) fps", details)
    time_base = re.search(r"([\d.]+k?) tbn", details)
    color = re.search(r"\((tv|pc), ([\w-]+)/([\w-]+)/([\w-]+)", details)
    hours, minutes, seconds = duration.groups()
    color_args = ()
    if color:
        color_range, color_space, color_primaries, color_transfer = color.groups()
        color_args = (
            "-color_range",
            color_range,
            "-colorspace",
            color_space,
            "-color_primaries",
            color_primaries,
            "-color_trc",
            color_transfer,
        )
    return VideoInfo(
        codec=details.split()[0],
        width=int(size.group(1)),
        height=int(size.group(2)),
        fps=fps.group(1) if fps else "",
        time_base=time_base.group(1) if time_base else "",
        duration=int(hours) * 3600 + int(minutes) * 60 + float(seconds),
        color_args=color_args,
    )


def encode_args(first_clip):
    return [
        "-an",
        *REENCODE_VIDEO_ARGS,
        "-r",
        first_clip.fps,
        *first_clip.color_args,
    ]


def normalize_filter(index, clip, first_clip, skipped_frames=0, for_xfade=False):
    video_filter = f"[{index}:v]trim=start_frame={skipped_frames},setpts=PTS-STARTPTS"
    if (clip.width, clip.height) != (first_clip.width, first_clip.height):
        video_filter += f",scale={first_clip.width}:{first_clip.height},setsar=1"
    if for_xfade or clip.fps != first_clip.fps:
        video_filter += f",fps={first_clip.fps}:eof_action=pass"
    if for_xfade:
        video_filter += ",settb=AVTB"
    return video_filter


def join_with_stream_copy(paths, output_path):
    with tempfile.TemporaryDirectory() as temp_dir:
        list_path = os.path.join(temp_dir, "videos.txt")
        with open(list_path, "w", encoding="utf-8") as list_file:
            for path in paths:
                escaped_path = path.replace("'", "'\\''")
                list_file.write(f"file '{escaped_path}'\n")
        return run_ffmpeg(
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_path,
                "-map",
                "0:v:0",
                "-c:v",
                "copy",
                "-an",
                output_path,
            ]
        )


def join_with_concat_filter(paths, clips, output_path, drop_first_frame):
    input_args = []
    filters = []
    for index, path in enumerate(paths):
        input_args += ["-i", path]
        skipped_frames = 1 if drop_first_frame and index > 0 else 0
        filters.append(
            f"{normalize_filter(index, clips[index], clips[0], skipped_frames)}[v{index}]"
        )
    concat_inputs = "".join(f"[v{index}]" for index in range(len(paths)))
    filters.append(f"{concat_inputs}concat=n={len(paths)}:v=1:a=0[vout]")
    return run_ffmpeg(
        [
            *input_args,
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[vout]",
            *encode_args(clips[0]),
            output_path,
        ]
    )


def join_with_xfade(paths, clips, output_path, transition, transition_ms):
    transition_seconds = transition_ms / 1000
    shortest = min(clip.duration for clip in clips)
    if transition_seconds >= shortest:
        sys.exit(
            f"The transition ({transition_seconds:.3f}s) must be shorter than the "
            f"shortest clip ({shortest:.3f}s)"
        )
    input_args = []
    filters = []
    for index, path in enumerate(paths):
        input_args += ["-i", path]
        filters.append(
            f"{normalize_filter(index, clips[index], clips[0], for_xfade=True)}"
            f"[n{index}]"
        )
    previous_label = "n0"
    offset = clips[0].duration - transition_seconds
    for index in range(1, len(paths)):
        next_label = "vout" if index == len(paths) - 1 else f"x{index}"
        filters.append(
            f"[{previous_label}][n{index}]xfade=transition={XFADE_TRANSITIONS[transition]}"
            f":duration={transition_seconds:.3f}:offset={offset:.3f}[{next_label}]"
        )
        previous_label = next_label
        offset += clips[index].duration - transition_seconds
    return run_ffmpeg(
        [
            *input_args,
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[vout]",
            *encode_args(clips[0]),
            output_path,
        ]
    )


def join_videos(paths, output_path, transition, transition_ms, drop_first_frame):
    clips = [read_video_info(path) for path in paths]
    if transition != "none":
        return join_with_xfade(paths, clips, output_path, transition, transition_ms)
    compatible = len({clip.stream_copy_signature() for clip in clips}) == 1
    if drop_first_frame:
        return join_with_concat_filter(paths, clips, output_path, drop_first_frame)
    if compatible:
        return join_with_stream_copy(paths, output_path)
    print(
        "Clips differ in codec, resolution, frame rate or time base: "
        "re-encoding to match the first clip."
    )
    return join_with_concat_filter(paths, clips, output_path, drop_first_frame)


def main():
    args = parse_args()
    folder = args.folder
    if not os.path.isdir(folder):
        sys.exit(f"Error: folder not found at '{folder}'")
    if args.drop_first_frame and args.transition != "none":
        sys.exit("Error: --drop-first-frame only works with --transition none")
    transition_ms = args.transition_ms or DEFAULT_TRANSITION_MS.get(args.transition, 0)

    output_name = next_output_name(folder)
    video_files = list_video_files(folder, args.pattern)
    if len(video_files) < 2:
        sys.exit(f"Need at least 2 video files in '{folder}', found {len(video_files)}")

    paths = [os.path.abspath(os.path.join(folder, name)) for name in video_files]
    output_path = os.path.abspath(os.path.join(folder, output_name))

    print("Joining, in this order:")
    for name in video_files:
        print(f"  {name}")

    if not join_videos(
        paths, output_path, args.transition, transition_ms, args.drop_first_frame
    ):
        if os.path.exists(output_path):
            os.remove(output_path)
        sys.exit(f"ffmpeg failed, {output_path} was not created")

    print(f"Written: {output_path}")


if __name__ == "__main__":
    main()
