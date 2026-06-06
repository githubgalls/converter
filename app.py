# -*- coding: utf-8 -*-
"""
Social Media Downloader - Flask Application
===========================================
Download videos from Instagram, TikTok, YouTube as MP4 or MP3
Author: Gall
"""

import os
import sys
import io

# Force UTF-8 encoding for Windows console
import re as _re

def strip_ansi(text):
    """Remove ANSI escape sequences from text."""
    ansi_escape = _re.compile(r'(\x9B|\x1B\[)[0-?]*[ -/]*[@-~]|\x1B[^\\x80-\\xBF]|[\\x80-\\xFF]')
    return ansi_escape.sub('', str(text))

if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# Override print to strip ANSI codes
_original_print = print
def print_clean(*args, **kwargs):
    clean_args = [strip_ansi(arg) for arg in args]
    _original_print(*clean_args, **kwargs)

print = print_clean
import threading
import uuid
from flask import Flask, render_template, request, jsonify, send_file
from pathlib import Path

from downloader import SocialDownloader

app = Flask(__name__)

# Configuration
BASE_DIR = Path(__file__).parent.resolve()
DOWNLOAD_DIR = BASE_DIR / "downloads"
MAX_CONTENT_LENGTH = 500 * 1024 * 1024  # 500MB max

# Ensure download directory exists
DOWNLOAD_DIR.mkdir(exist_ok=True)
app.config['MAX_CONTENT_LENGTH'] = MAX_CONTENT_LENGTH

# Store download progress
download_progress = {}


def get_downloader():
    """Get YouTube downloader instance with proper configuration."""
    return SocialDownloader(download_dir=str(DOWNLOAD_DIR))


@app.route('/')
def index():
    """Render main page."""
    return render_template('index.html')


@app.route('/api/info', methods=['POST'])
def get_video_info():
    """
    Get video information from YouTube URL.
    Returns: title, thumbnail, duration, formats available
    """
    url = request.json.get('url', '').strip()

    if not url:
        return jsonify({'error': 'URL is required'}), 400

    try:
        downloader = get_downloader()
        info = downloader.get_video_info(url)

        if info.get('error'):
            return jsonify({'error': info['error']}), 400

        return jsonify({
            'success': True,
            'data': {
                'title': info.get('title', 'Unknown'),
                'thumbnail': info.get('thumbnail', ''),
                'duration': info.get('duration', 0),
                'formats': info.get('formats', [])
            }
        })

    except Exception as e:
        return jsonify({'error': f'Failed to fetch video info: {str(e)}'}), 500


@app.route('/api/download', methods=['POST'])
def download_video():
    """
    Start video download process.
    Accepts: { url, format: 'mp4'|'mp3', quality: '720p'|'480p'|'360p'|'audio_only' }
    Returns: { task_id } for tracking progress
    """
    url = request.json.get('url', '').strip()
    video_format = request.json.get('format', 'mp4').lower()
    quality = request.json.get('quality', '720p')

    if not url:
        return jsonify({'error': 'URL is required'}), 400

    if video_format not in ['mp4', 'mp3']:
        return jsonify({'error': 'Invalid format. Use mp4 or mp3'}), 400

    # Generate unique task ID
    task_id = str(uuid.uuid4())

    # Initialize progress tracking
    download_progress[task_id] = {
        'status': 'starting',
        'progress': 0,
        'message': 'Initializing download...'
    }

    # Start download in background thread
    thread = threading.Thread(
        target=background_download,
        args=(task_id, url, video_format, quality)
    )
    thread.daemon = True
    thread.start()

    return jsonify({
        'success': True,
        'task_id': task_id
    })


def background_download(task_id: str, url: str, video_format: str, quality: str):
    """
    Background download process.
    Updates progress in download_progress dict.
    """
    try:
        downloader = get_downloader()

        # Define callback for progress updates
        def progress_hook(d):
            if d['status'] == 'downloading':
                raw_percent = d.get('_percent_str', '0%')
                clean_percent = strip_ansi(raw_percent)
                download_progress[task_id]['progress'] = clean_percent
                download_progress[task_id]['message'] = f"Downloading... {clean_percent}"
            elif d['status'] == 'processing':
                download_progress[task_id]['progress'] = 100
                download_progress[task_id]['message'] = 'Processing... Converting format'

        download_progress[task_id]['status'] = 'downloading'
        download_progress[task_id]['message'] = 'Starting download...'

        # Execute download
        result = downloader.download(
            url=url,
            format=video_format,
            quality=quality,
            progress_hook=progress_hook
        )

        if result.get('error'):
            download_progress[task_id]['status'] = 'error'
            download_progress[task_id]['message'] = result['error']
            print(f"[ERROR] Download error: {result['error']}")
        else:
            download_progress[task_id]['status'] = 'completed'
            download_progress[task_id]['message'] = 'Download complete!'
            download_progress[task_id]['file_path'] = result.get('file_path')
            download_progress[task_id]['filename'] = result.get('filename')
            print(f"[SUCCESS] File saved: {result.get('file_path')}, filename: {result.get('filename')}")

    except Exception as e:
        download_progress[task_id]['status'] = 'error'
        download_progress[task_id]['message'] = f'Download failed: {str(e)}'
        print(f"[EXCEPTION] Background download failed: {str(e)}")


@app.route('/api/progress/<task_id>', methods=['GET'])
def get_progress(task_id: str):
    """Get download progress for a task."""
    if task_id not in download_progress:
        return jsonify({'error': 'Task not found'}), 404

    return jsonify(download_progress[task_id])


@app.route('/api/download/<task_id>', methods=['GET'])
def get_download_file(task_id: str):
    """Download the completed file."""
    print(f"[DEBUG] Download request for task_id: {task_id}")
    if task_id not in download_progress:
        print(f"[DEBUG] Task not found in progress dict")
        return jsonify({'error': 'Task not found'}), 404

    task = download_progress[task_id]
    print(f"[DEBUG] Task status: {task.get('status')}")
    if task['status'] != 'completed':
        print(f"[DEBUG] Task not completed yet")
        return jsonify({'error': 'Download not ready'}), 400

    file_path = task.get('file_path')
    filename = task.get('filename')
    print(f"[DEBUG] file_path: {file_path}, filename: {filename}")
    print(f"[DEBUG] File exists: {os.path.exists(file_path) if file_path else False}")

    if not file_path or not os.path.exists(file_path):
        print(f"[DEBUG] File not found on disk")
        return jsonify({'error': 'File not found'}), 404

    return send_file(
        file_path,
        as_attachment=True,
        download_name=filename
    )


@app.route('/api/download-file', methods=['POST'])
def download_file_direct():
    """Direct download via filename."""
    filename = request.json.get('filename', '').strip()
    if not filename:
        return jsonify({'error': 'Filename required'}), 400

    file_path = DOWNLOAD_DIR / filename
    if not file_path.exists():
        return jsonify({'error': 'File not found'}), 404

    return send_file(file_path, as_attachment=True)


@app.teardown_appcontext
def cleanup_old_tasks(error=None):
    """Clean up completed/error tasks older than 1 hour."""
    # Implementation for periodic cleanup could go here
    pass


if __name__ == '__main__':
    print("=" * 60)
    print("  Social Media Downloader - Starting Server")
    print("  Supports: Instagram, TikTok, YouTube")
    print("  URL: http://localhost:5000")
    print("=" * 60)

    # Run Flask app
    app.run(
        host='0.0.0.0',
        port=5000,
        debug=False,
        threaded=True
    )