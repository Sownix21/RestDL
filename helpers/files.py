# helpers/files.py
import os
import re
import tempfile
import math
from pathlib import Path
from datetime import datetime
from logger import get_logger
from config import Config

logger = get_logger(__name__)


def sanitize_filename(filename: str, fallback: str = "download.bin") -> str:
    """Make Telegram-provided filenames safe for the local filesystem."""
    def clean(value):
        leaf = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", leaf).strip(" .")

    name = clean(filename) or clean(fallback) or "download.bin"
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", name.split(".", 1)[0].rstrip(), re.I):
        name = "_" + name
    stem, suffix = os.path.splitext(name)
    if len(name.encode("utf-8")) > 180:
        suffix = suffix.encode("utf-8")[:32].decode("utf-8", "ignore")
        stem = stem.encode("utf-8")[:180 - len(suffix.encode("utf-8"))].decode("utf-8", "ignore")
        name = (stem + suffix).rstrip(" .")
    return name

def get_download_path(message_id, filename: str) -> str:
    """Reserve a private directory so repeated names never overwrite pending deliveries."""
    downloads_dir = Path(Config.DOWNLOAD_DIR)
    
    date_dir = downloads_dir / datetime.now().strftime("%Y-%m-%d")
    date_dir.mkdir(parents=True, exist_ok=True)
    
    message_dir = Path(tempfile.mkdtemp(prefix=f"{sanitize_filename(str(message_id))}-", dir=date_dir))
    
    return str(message_dir / sanitize_filename(filename))

async def check_file_size(file_size: int, max_size: int = None) -> tuple:
    """Check if file size is within limits"""
    if not max_size:
        from config import Config
        max_size = Config.MAX_FILE_SIZE
    
    if file_size > max_size:
        return False, f"File too large: {get_readable_file_size(file_size)} (max: {get_readable_file_size(max_size)})"
    return True, "OK"

def get_readable_file_size(size_in_bytes: float) -> str:
    """Convert bytes to human readable format"""
    if not size_in_bytes:
        return "0 B"
    try:
        size = max(0.0, float(size_in_bytes))
    except (TypeError, ValueError):
        return "0 B"

    size_name = ("B", "KB", "MB", "GB", "TB", "PB")
    i = int(min(len(size_name) - 1, math.floor(math.log(size, 1024)))) if size >= 1 else 0
    p = 1024 ** i
    return f"{size / p:.2f} {size_name[i]}"

def get_readable_time(seconds: float) -> str:
    """Convert seconds to human readable time format"""
    if seconds < 60:
        return f"{seconds:.1f}s"
    elif seconds < 3600:
        minutes = seconds / 60
        return f"{minutes:.1f}m"
    elif seconds < 86400:
        hours = seconds / 3600
        return f"{hours:.1f}h"
    else:
        days = seconds / 86400
        return f"{days:.1f}d"

def cleanup_download(file_path: str) -> bool:
    """Clean up a single downloaded file"""
    try:
        if os.path.exists(file_path):
            os.remove(file_path)
            logger.debug(f"Cleaned up: {file_path}")
            return True
    except Exception as e:
        logger.error(f"Failed to cleanup {file_path}: {e}")
    return False

def cleanup_old_downloads(days: int = 7, exclude_paths=None) -> tuple:
    """Clean up downloads older than specified days"""
    downloads_dir = Path(Config.DOWNLOAD_DIR)
    if not downloads_dir.exists():
        return 0, 0
    
    files_removed = 0
    bytes_freed = 0
    cutoff = datetime.now().timestamp() - (days * 24 * 60 * 60)
    excluded = {
        os.path.normcase(os.path.abspath(str(path)))
        for path in (exclude_paths or ()) if path
    }
    
    try:
        for root, _, files in os.walk(downloads_dir, topdown=False):
            folder = Path(root)
            try:
                prune = folder != downloads_dir and folder.lstat().st_mtime < cutoff
            except FileNotFoundError:
                continue
            for file in files:
                file_path = Path(root) / file
                if os.path.normcase(os.path.abspath(str(file_path))) in excluded:
                    continue
                try:
                    metadata = file_path.lstat()
                    if metadata.st_mtime < cutoff:
                        file_path.unlink()
                        bytes_freed += metadata.st_size
                        files_removed += 1
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    logger.warning("Cannot clean up %s: %s", file_path, exc)
        
            if prune:
                try:
                    folder.rmdir()  # Atomic; fails harmlessly if a file remains.
                except OSError:
                    pass
    except Exception as e:
        logger.error(f"Cleanup error: {e}")
    
    return files_removed, bytes_freed

def cleanup_downloads_root() -> tuple:
    """Clean up all downloaded files in downloads directory"""
    return cleanup_old_downloads(0)

__all__ = [
    'get_download_path',
    'sanitize_filename',
    'check_file_size',
    'get_readable_file_size',
    'get_readable_time',
    'cleanup_download',
    'cleanup_old_downloads',
    'cleanup_downloads_root',
]
