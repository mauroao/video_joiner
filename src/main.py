import argparse
import os
import re
import subprocess
import sys
import tempfile

import imageio_ffmpeg
from moviepy.audio.fx.all import audio_fadein, audio_fadeout
from moviepy.editor import CompositeVideoClip, VideoFileClip

VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov")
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
REENCODE_AUDIO_ARGS = ["-c:a", "aac", "-b:a", "192k"]


def parse_args():
    parser = argparse.ArgumentParser(
        description="Join the video files of a folder, in alphabetical order."
    )
    parser.add_argument(
        "--folder", type=str, required=True, help="Folder containing the video files."
    )
    parser.add_argument(
        "--output",
        type=str,
        default="output.mp4",
        help="Output file name, written inside --folder.",
    )
    parser.add_argument(
        "--transition",
        choices=["crossfade", "none"],
        default="crossfade",
        help="crossfade: overlap the clips with a fade (re-encodes). none: plain cut.",
    )
    parser.add_argument(
        "--fade-duration", type=float, default=1.0, help="Crossfade length in seconds."
    )
    parser.add_argument("--no-audio", action="store_true", help="Drop the audio track.")
    parser.add_argument(
        "--drop-first-frame",
        action="store_true",
        help="Drop the first frame of every clip after the first one, for clips chained from the previous "
        "clip's last frame. Only with --transition none; re-encodes.",
    )
    return parser.parse_args()


def list_video_files(folder, output_name):
    return sorted(
        name
        for name in os.listdir(folder)
        if name.lower().endswith(VIDEO_EXTENSIONS)
        and name.lower() != output_name.lower()
    )


def run_ffmpeg(arguments):
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        *arguments,
    ]
    result = subprocess.run(command, check=False)
    if result.returncode != 0:
        sys.exit(f"ffmpeg failed with exit code {result.returncode}")


def read_color_args(path):
    result = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", path],
        capture_output=True,
        text=True,
        check=False,
    )
    match = re.search(
        r"Video: .*?yuv\w*\((tv|pc), ([\w-]+)/([\w-]+)/([\w-]+)", result.stderr
    )
    if not match:
        return []
    color_range, color_space, color_primaries, color_transfer = match.groups()
    return [
        "-color_range",
        color_range,
        "-colorspace",
        color_space,
        "-color_primaries",
        color_primaries,
        "-color_trc",
        color_transfer,
    ]


def read_clip_properties(paths):
    clips = [VideoFileClip(path) for path in paths]
    try:
        return [
            {
                "size": tuple(clip.size),
                "fps": round(clip.fps, 3),
                "has_audio": clip.audio is not None,
            }
            for clip in clips
        ]
    finally:
        for clip in clips:
            clip.close()


def join_with_stream_copy(paths, output_path, keep_audio):
    with tempfile.TemporaryDirectory() as temp_dir:
        list_path = os.path.join(temp_dir, "videos.txt")
        with open(list_path, "w", encoding="utf-8") as list_file:
            for path in paths:
                escaped_path = path.replace("'", "'\\''")
                list_file.write(f"file '{escaped_path}'\n")
        audio_args = ["-c:a", "copy"] if keep_audio else ["-an"]
        run_ffmpeg(
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_path,
                "-c:v",
                "copy",
                *audio_args,
                output_path,
            ]
        )


def join_with_reencode(paths, output_path, keep_audio, drop_first_frame, properties):
    input_args = []
    filters = []
    concat_inputs = ""
    target_width, target_height = properties[0]["size"]
    target_fps = properties[0]["fps"]
    for index, path in enumerate(paths):
        input_args += ["-i", path]
        skipped_frames = 1 if drop_first_frame and index > 0 else 0
        video_filter = (
            f"[{index}:v]trim=start_frame={skipped_frames},setpts=PTS-STARTPTS"
        )
        if properties[index]["size"] != properties[0]["size"]:
            video_filter += f",scale={target_width}:{target_height},setsar=1"
        if properties[index]["fps"] != target_fps:
            video_filter += f",fps={target_fps}:eof_action=pass"
        filters.append(f"{video_filter}[v{index}]")
        concat_inputs += f"[v{index}]"
        if keep_audio:
            audio_start = skipped_frames / properties[index]["fps"]
            filters.append(
                f"[{index}:a]atrim=start={audio_start},asetpts=PTS-STARTPTS[a{index}]"
            )
            concat_inputs += f"[a{index}]"
    audio_streams = 1 if keep_audio else 0
    output_labels = "[vout][aout]" if keep_audio else "[vout]"
    filters.append(
        f"{concat_inputs}concat=n={len(paths)}:v=1:a={audio_streams}{output_labels}"
    )

    map_args = ["-map", "[vout]"]
    if keep_audio:
        map_args += ["-map", "[aout]", *REENCODE_AUDIO_ARGS]
    run_ffmpeg(
        [
            *input_args,
            "-filter_complex",
            ";".join(filters),
            *map_args,
            *REENCODE_VIDEO_ARGS,
            "-r",
            str(target_fps),
            *read_color_args(paths[0]),
            output_path,
        ]
    )


def join_with_plain_cut(paths, output_path, keep_audio, drop_first_frame):
    properties = read_clip_properties(paths)
    if keep_audio and not all(clip["has_audio"] for clip in properties):
        print(
            "Warning: at least one clip has no audio track, the output will have no audio."
        )
        keep_audio = False
    compatible = len({(clip["size"], clip["fps"]) for clip in properties}) == 1
    if not compatible:
        print(
            "Clips differ in resolution or frame rate: re-encoding to match the first clip."
        )
    if drop_first_frame or not compatible:
        join_with_reencode(paths, output_path, keep_audio, drop_first_frame, properties)
    else:
        join_with_stream_copy(paths, output_path, keep_audio)


def join_with_crossfade(paths, output_path, keep_audio, fade_duration):
    clips = [VideoFileClip(path) for path in paths]
    try:
        last_index = len(clips) - 1
        if keep_audio:
            clips = [
                clip.fx(audio_fadein, fade_duration if index > 0 else 0).fx(
                    audio_fadeout, fade_duration if index < last_index else 0
                )
                if clip.audio is not None
                else clip
                for index, clip in enumerate(clips)
            ]
        timeline = [clips[0]]
        for clip in clips[1:]:
            timeline.append(
                clip.set_start(timeline[-1].end - fade_duration).crossfadein(
                    fade_duration
                )
            )
        final_clip = CompositeVideoClip(timeline)
        has_audio = keep_audio and final_clip.audio is not None
        final_clip.write_videofile(
            output_path,
            codec="libx264",
            audio=has_audio,
            audio_codec="aac",
            ffmpeg_params=["-crf", "16", "-pix_fmt", "yuv420p"],
        )
    finally:
        for clip in clips:
            clip.close()


def main():
    args = parse_args()
    folder = args.folder
    if not os.path.isdir(folder):
        sys.exit(f"Error: folder not found at '{folder}'")
    if args.drop_first_frame and args.transition != "none":
        sys.exit("Error: --drop-first-frame only works with --transition none")

    video_files = list_video_files(folder, args.output)
    if len(video_files) < 2:
        sys.exit(f"Need at least 2 video files in '{folder}', found {len(video_files)}")

    paths = [os.path.abspath(os.path.join(folder, name)) for name in video_files]
    output_path = os.path.abspath(os.path.join(folder, args.output))
    if os.path.exists(output_path):
        os.remove(output_path)

    print("Joining, in this order:")
    for name in video_files:
        print(f"  {name}")

    keep_audio = not args.no_audio
    if args.transition == "crossfade":
        join_with_crossfade(paths, output_path, keep_audio, args.fade_duration)
    else:
        join_with_plain_cut(paths, output_path, keep_audio, args.drop_first_frame)

    print(f"Written: {output_path}")


if __name__ == "__main__":
    main()
