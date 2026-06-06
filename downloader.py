# -*- coding: utf-8 -*-
"""
Social Downloader Module
=========================
Core download logic using yt-dlp and FFmpeg
Supports: YouTube, Instagram, TikTok (best-effort via yt-dlp)
"""

import re
import subprocess
import time
from pathlib import Path
from typing import Callable, Dict, Optional

import yt_dlp


class SocialDownloader:
    """YouTube Video/Audio Downloader using yt-dlp.

    Supported Formats:
    - MP4 (video)
    - MP3 (audio only)
    """

    def __init__(self, download_dir: str = "./downloads"):
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(parents=True, exist_ok=True)

        self._ffmpeg_path = self._find_ffmpeg()
        print(f"[DEBUG] FFmpeg path: {self._ffmpeg_path}")

    def _find_ffmpeg(self) -> str:
        """Find FFmpeg executable path."""
        possible_paths = [
            # Bundled in project
            Path(__file__).parent / "ffmpeg" / "bin" / "ffmpeg.exe",
            Path(__file__).parent / "ffmpeg.exe",
            # WinGet installation (best effort)
            Path.home()
            / "AppData"
            / "Local"
            / "Microsoft"
            / "WinGet"
            / "Packages"
            / "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
            / "ffmpeg-8.1.1-full_build"
            / "bin"
            / "ffmpeg.exe",
        ]

        for p in possible_paths:
            if p.exists():
                return str(p)

        try:
            result = subprocess.run(
                ["where", "ffmpeg"], capture_output=True, text=True
            )
            if result.returncode == 0:
                return result.stdout.strip().split("\n")[0]
        except Exception:
            pass

        return "ffmpeg"

    def get_video_info(self, url: str) -> Dict:
        """Fetch video information from YouTube URL."""
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": False,
        }

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)

            if info is None:
                return {"error": "Could not fetch video information"}

            formats = []
            qualities_set = set()
            for f in info.get("formats", []):
                format_info = {
                    "format_id": f.get("format_id", ""),
                    "ext": f.get("ext", ""),
                    "resolution": f.get("resolution", "N/A"),
                    "filesize": f.get("filesize", 0),
                    "vcodec": f.get("vcodec", "none"),
                    "acodec": f.get("acodec", "none"),
                }

                if f.get("vcodec") != "none" and f.get("ext") == "mp4":
                    format_info["type"] = "video"
                    format_info["quality"] = f.get("format_note", "")
                    formats.append(format_info)
                    if f.get("format_note"):
                        qualities_set.add(f.get("format_note"))
                elif f.get("acodec") != "none" and f.get("vcodec") == "none":
                    format_info["type"] = "audio"
                    formats.append(format_info)

            return {
                "title": info.get("title", "Unknown"),
                "thumbnail": info.get("thumbnail", ""),
                "duration": info.get("duration", 0),
                "view_count": info.get("view_count", 0),
                "uploader": info.get("uploader", ""),
                "formats": formats,
                "available_qualities": sorted(
                    qualities_set,
                    key=lambda x: int(x.replace("p", ""))
                    if x.replace("p", "").isdigit()
                    else 0,
                    reverse=True,
                )
                if qualities_set
                else ["Auto"],
            }

        except yt_dlp.utils.DownloadError as e:
            return {"error": f"Invalid URL or video not available: {str(e)}"}
        except Exception as e:
            return {"error": f"Error fetching video info: {str(e)}"}

    def download(
        self,
        url: str,
        format: str = "mp4",
        quality: str = "720p",
        progress_hook: Optional[Callable] = None,
    ) -> Dict:
        """Download YouTube video/audio."""
        clean_url = re.sub(r"(\?|&)list=.*", "", url)
        safe_filename = self._generate_filename(clean_url)
        output_template = str(self.download_dir / safe_filename)

        if format == "mp3":
            return self._download_audio(clean_url, output_template, progress_hook)
        return self._download_video(clean_url, output_template, quality, progress_hook)

    def _generate_filename(self, url: str) -> str:
        video_id = self._extract_video_id(url)
        return f"video_{video_id}" if video_id else f"video_{hash(url)}"

    def _extract_video_id(self, url: str) -> Optional[str]:
        url = re.sub(r"(\?|&)list=.*", "", url)

        patterns = [
            r"(?:v=|/v/|youtu\.be/)([a-zA-Z0-9_-]{11})",
            r"^([a-zA-Z0-9_-]{11})$",
        ]

        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None

    def _cleanup_locked_files(self, safe_filename_base: str):
        """Best-effort cleanup of locked temp files matching the safe_filename_base."""
        import glob
        base_pattern = str(self.download_dir / safe_filename_base)
        patterns_to_try = [
            f"{base_pattern}.*.temp.mp4",
            f"{base_pattern}.temp.mp4",
            f"{base_pattern}.*.mp4",
            f"{base_pattern}.mp4",
        ]
        for pattern in patterns_to_try:
            for f in glob.glob(pattern):
                try:
                    Path(f).unlink()
                    print(f"[DEBUG] Cleaned up locked file: {f}")
                except Exception:
                    pass

    def _wait_for_any_mp4_recent(self, window_seconds: int = 600):
        candidates = []
        for f in self.download_dir.glob("*.mp4"):
            age = time.time() - f.stat().st_mtime
            if age < window_seconds:
                candidates.append((f.stat().st_mtime, f))
        if not candidates:
            return None
        candidates.sort(reverse=True, key=lambda x: x[0])
        return candidates[0][1]

    def _download_video(
        self,
        url: str,
        output_template: str,
        quality: str,
        progress_hook: Optional[Callable],
    ) -> Dict:
        """Download video as MP4."""

        # Map quality to specific height constraints - force m4a audio (AAC) for MP4 compatibility
        # Format: video (mp4/webm) + audio (m4a preferred over webm/opus)
        # AAC codec universally supported, opus in MP4 may not work on some players
        quality_map = {
            "4k": "bestvideo[height<=2160]+bestaudio[ext=m4a]/bestvideo[height<=2160]+bestaudio/best",
            "1080p": "bestvideo[height<=1080]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best",
            "720p": "bestvideo[height<=720]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best",
            "480p": "bestvideo[height<=480]+bestaudio[ext=m4a]/bestvideo[height<=480]+bestaudio/best",
            "360p": "bestvideo[height<=360]+bestaudio[ext=m4a]/bestvideo[height<=360]+bestaudio/best",
        }

        format_selector = quality_map.get(quality, "bestvideo+bestaudio/best")

        print(f"[DEBUG] Requested quality: '{quality}', format_selector: '{format_selector}'")

        # Silent logger - suppress all yt-dlp console output
        class SilentLogger:
            def debug(self, msg): pass
            def warning(self, msg): pass
            def error(self, msg): pass

        # Redirect FFmpeg stderr to nul (Windows) or /dev/null
        import platform
        if platform.system() == 'Windows':
            ffprobe_nul = 'NUL'
        else:
            ffprobe_nul = '/dev/null'

        # Create a custom subprocess to redirect FFmpeg output
        import subprocess as _subprocess
        import os

        ydl_opts = {
            "format": format_selector,
            "outtmpl": output_template + ".%(ext)s",
            "merge_output_format": "mp4",
            "progress_hooks": [progress_hook] if progress_hook else [],
            "quiet": True,
            "no_warnings": True,
            "logger": SilentLogger(),
            "ffmpeg_location": self._ffmpeg_path,
            # Force FFmpeg to use simple non-interactive output
            "force_keyframes_at_cuts": False,
        }

        # Retry around the whole yt-dlp run to survive WinError 32 (rename temp->final)
        max_total_retries = 3
        last_err: Optional[Exception] = None
        safe_filename_base = Path(output_template).name

        for attempt in range(1, max_total_retries + 1):
            try:
                # Cleanup any locked files from previous attempt at start of each retry
                self._cleanup_locked_files(safe_filename_base)

                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)

                    if info is None:
                        return {"error": "Could not extract video information"}

                    print(f"[DEBUG] YTDLP info keys: {list(info.keys())}")
                    if 'requested_formats' in info:
                        for fmt in info['requested_formats']:
                            print(f"[DEBUG] Selected format: {fmt.get('format_id')} {fmt.get('ext')} {fmt.get('resolution')}")

                    # Get filename - yt-dlp returns the full path from outtmpl, so use basename
                    raw_filename = ydl.prepare_filename(info)
                    filename = Path(raw_filename).name
                    expected_final = self.download_dir / filename
                    print(f"[DEBUG] prepare_filename raw: '{raw_filename}'")
                    print(f"[DEBUG] Using basename: '{filename}'")
                    print(f"[DEBUG] Expected path: {expected_final}")
                    print(f"[DEBUG] Files BEFORE waiting:")
                    for f in sorted(self.download_dir.glob("*")):
                        print(f"       {f.name}")

                # Wait a bit for file handle/rename finishing
                print(f"[DEBUG] Waiting for file to exist: {expected_final}")
                file_found = False
                for _ in range(120):
                    if expected_final.exists():
                        try:
                            with open(expected_final, "rb") as f:
                                f.seek(0, 2)
                            print(f"[DEBUG] File found and readable: {expected_final}")
                            file_found = True
                            break
                        except OSError:
                            time.sleep(0.5)
                    else:
                        time.sleep(0.5)

                if not file_found:
                    print(f"[DEBUG] File NOT found after waiting: {expected_final}")
                    print(f"[DEBUG] Files in download_dir:")
                    for f in self.download_dir.glob("*"):
                        print(f"       {f.name}")

                def probe_has_audio(path: Path) -> tuple:
                    """Use ffprobe to verify stream contains audio. Returns (has_audio, ffprobe_output)."""
                    try:
                        ffprobe_path = Path(self._ffmpeg_path).parent / "ffprobe"
                        if not ffprobe_path.exists():
                            ffprobe_path = "ffprobe"
                        cmd = [
                            str(ffprobe_path),
                            "-v",
                            "error",
                            "-select_streams",
                            "a",
                            "-show_entries",
                            "stream=codec_type",
                            "-of",
                            "default=nw=1:nk=1",
                            str(path),
                        ]
                        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                        has_audio = proc.returncode == 0 and proc.stdout.strip() != ""
                        print(f"[DEBUG] probe_has_audio: has_audio={has_audio}, stdout='{proc.stdout.strip()}', stderr='{proc.stderr.strip()[:100]}'")
                        return (has_audio, proc.stdout.strip())
                    except subprocess.TimeoutExpired:
                        print(f"[DEBUG] probe_has_audio: ffprobe timed out")
                        return (None, "ffprobe timeout")
                    except FileNotFoundError:
                        print(f"[DEBUG] probe_has_audio: ffprobe not found at {ffprobe_path}")
                        return (None, "ffprobe not found")
                    except Exception as e:
                        print(f"[DEBUG] probe_has_audio: error {e}")
                        return (None, str(e))

                # Ensure downloaded MP4 has audio - if not, report error
                has_audio_result = probe_has_audio(expected_final)
                if expected_final.exists() and has_audio_result[0] is True:
                    return {
                        "success": True,
                        "file_path": str(expected_final),
                        "filename": expected_final.name,
                        "title": info.get("title", "Unknown"),
                    }

                # File not found or has no audio
                if not expected_final.exists():
                    print(f"[DEBUG] File does not exist: {expected_final}")
                    return {"error": "File not found after download."}

                if has_audio_result[0] is None:
                    # ffprobe failed, but file exists - trust yt-dlp output
                    print(f"[DEBUG] ffprobe unavailable, trusting yt-dlp output")
                    return {
                        "success": True,
                        "file_path": str(expected_final),
                        "filename": expected_final.name,
                        "title": info.get("title", "Unknown"),
                    }

                # File exists but has no audio stream
                print(f"[DEBUG] Downloaded file has no audio stream")
                return {"error": "Downloaded video has no audio. Try MP3 format instead."}

            except (PermissionError, OSError) as e:
                last_err = e
                msg = str(e)
                if "WinError 32" in msg or "being used by another process" in msg or "cannot access" in msg:
                    print(f"[DEBUG] WinError 32 detected, attempt {attempt}, cleaning up...")
                    time.sleep(2 * attempt)
                    self._cleanup_locked_files(safe_filename_base)
                    continue
                return {"error": f"Download failed (permission): {str(e)}"}
            except Exception as e:
                last_err = e
                err_msg = str(e)
                if "WinError 32" in err_msg or "being used by another process" in err_msg:
                    print(f"[DEBUG] WinError 32 in generic exception, retrying...")
                    time.sleep(2 * attempt)
                    self._cleanup_locked_files(safe_filename_base)
                    continue
                return {"error": f"Unexpected error: {str(e)}"}

        return {
            "error": f"Download failed after retries: {str(last_err) if last_err else 'unknown'}"
        }

    def _download_audio(
        self,
        url: str,
        output_template: str,
        progress_hook: Optional[Callable],
    ) -> Dict:
        """Download audio as MP3."""

        import time as _time

        base_name = output_template.replace(".%(ext)s", "")

        # Cleanup temp files
        for f in self.download_dir.glob(f"{Path(base_name).name}.*"):
            try:
                f.unlink()
            except Exception:
                pass

        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": output_template + ".%(ext)s",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ],
            "progress_hooks": [progress_hook] if progress_hook else [],
            "quiet": False,
            "no_warnings": False,
            "ffmpeg_location": self._ffmpeg_path,
            "keepvideo": False,
            "noplaylist": True,
        }

        try:
            final_file = Path(f"{base_name}.mp3")

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)

            # Wait for mp3 conversion to finish
            for _ in range(180):
                if final_file.exists():
                    try:
                        size = final_file.stat().st_size
                        if size > 1000:
                            _time.sleep(1)
                            return {
                                "success": True,
                                "file_path": str(final_file),
                                "filename": final_file.name,
                                "title": info.get("title", "Unknown"),
                            }
                    except OSError:
                        pass
                _time.sleep(1)

            # Fallback: any recent mp3
            current_time = time.time()
            for f in self.download_dir.glob("*.mp3"):
                if current_time - f.stat().st_mtime < 240:
                    return {
                        "success": True,
                        "file_path": str(f),
                        "filename": f.name,
                        "title": info.get("title", "Unknown"),
                    }

            return {"error": "Conversion timed out - file not found"}

        except yt_dlp.utils.DownloadError as e:
            return {"error": f"Download failed: {str(e)}"}
        except Exception as e:
            return {"error": f"Unexpected error: {str(e)}"}


def format_duration(seconds: int) -> str:
    """Convert seconds to HH:MM:SS format."""
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60

    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}" 

