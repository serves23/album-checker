#!/usr/bin/env python3
"""
Scan a folder of audio files, flag items missing album art, optionally fetch album covers,
and embed them into the tracks. Provides a simple Tk UI for picking a folder and running
the check/fix flow.

Notes:
- Cover download uses iTunes Search API. Network must be available; otherwise it skips.
- Embedded tagging requires mutagen (installed via requirements.txt).
"""

from __future__ import annotations

import argparse
import base64
import io
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

try:
    # Tagging / embedding support
    import mutagen
    from mutagen.flac import FLAC, Picture
    from mutagen.id3 import APIC, ID3, error as ID3Error
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4, MP4Cover
    from mutagen.oggvorbis import OggVorbis
    MUTAGEN_AVAILABLE = True
except Exception:
    MUTAGEN_AVAILABLE = False

try:
    # Used for iTunes Search API calls
    import requests
except Exception:
    requests = None

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:
    tk = None
    filedialog = None
    messagebox = None
    ttk = None


# Treat common audio extensions as valid (skip AppleDouble/hidden files separately).
AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".aac", ".alac", ".ogg", ".oga", ".opus", ".wav", ".aif", ".aiff"}
# These filenames count as a valid per-folder cover
COVER_FILES = {"cover.jpg", "cover.jpeg", "cover.png", "folder.jpg", "folder.png", "front.jpg", "front.png"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png"}


def pick_folder_with_dialog() -> Path | None:
    if tk is None or filedialog is None:
        return None
    root = tk.Tk()
    root.withdraw()
    folder = filedialog.askdirectory(title="Choose a folder to scan for missing covers")
    root.destroy()
    return Path(folder) if folder else None


def notify(message: str, title: str = "Cover checker"):
    if messagebox is None:
        print(message)
        return
    try:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(title, message)
        root.destroy()
    except Exception:
        print(message)


def folder_has_cover_file(folder: Path) -> bool:
    return any((folder / name).exists() for name in COVER_FILES)


def find_folder_image(folder: Path) -> Optional[Path]:
    """Return a usable folder image (preferred names first, else any jpg/png)."""
    for name in COVER_FILES:
        candidate = folder / name
        if candidate.exists():
            return candidate
    for entry in folder.iterdir():
        if entry.is_file() and entry.suffix.lower() in IMAGE_EXTS:
            return entry
    return None


def read_tags(path: Path) -> Tuple[Optional[str], Optional[str]]:
    """Return (artist, album) if available (used for cover search)."""
    if not MUTAGEN_AVAILABLE:
        return None, None
    ext = path.suffix.lower()
    try:
        if ext == ".mp3":
            audio = MP3(path)
            artist = (audio.tags.get("TPE1") or [None])[0] if audio.tags else None
            album = (audio.tags.get("TALB") or [None])[0] if audio.tags else None
            return str(artist) if artist else None, str(album) if album else None
        if ext == ".flac":
            audio = FLAC(path)
            artist = audio.get("artist", [None])[0]
            album = audio.get("album", [None])[0]
            return artist, album
        if ext in {".m4a", ".aac", ".alac"}:
            audio = MP4(path)
            artist = audio.tags.get("\u00a9ART", [None])[0] if audio.tags else None
            album = audio.tags.get("\u00a9alb", [None])[0] if audio.tags else None
            return artist, album
        if ext in {".ogg", ".oga", ".opus"}:
            audio = OggVorbis(path)
            artist = audio.get("artist", [None])[0] if audio.tags else None
            album = audio.get("album", [None])[0] if audio.tags else None
            return artist, album
    except Exception:
        return None, None
    return None, None


def parse_artist_album_from_folder(folder: Path) -> Tuple[Optional[str], Optional[str]]:
    """Best-effort parse from folder name like 'Artist - Album - 1999'."""
    name = folder.name.replace("_", " ").strip()
    if " - " in name:
        parts = [p.strip() for p in name.split(" - ") if p.strip()]
        if len(parts) >= 2:
            return parts[0], parts[1]
    return None, None


def has_embedded_cover(path: Path) -> bool:
    if not MUTAGEN_AVAILABLE:
        return False
    ext = path.suffix.lower()
    try:
        if ext == ".mp3":
            audio = MP3(path)
            return any(key.startswith("APIC") for key in audio.tags or {})
        if ext == ".flac":
            audio = FLAC(path)
            return bool(audio.pictures)
        if ext in {".m4a", ".aac", ".alac"}:
            audio = MP4(path)
            covr = audio.tags.get("covr") if audio.tags else None
            return bool(covr)
        if ext in {".ogg", ".oga", ".opus"}:
            audio = OggVorbis(path)
            pics = audio.tags.get("metadata_block_picture") if audio.tags else None
            return bool(pics)
    except Exception:
        return False
    return False


def fetch_cover_options(artist: Optional[str], album: Optional[str]) -> list[dict]:
    """Query iTunes Search API for candidate album covers."""
    if requests is None or not artist or not album:
        return []
    try:
        term = f"{artist} {album}"
        resp = requests.get(
            "https://itunes.apple.com/search",
            params={"term": term, "entity": "album", "limit": 5},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("results") or []
    except Exception:
        return []


def fetch_cover_bytes_from_url(url: str) -> Optional[bytes]:
    if requests is None or not url:
        return None
    try:
        img_resp = requests.get(url, timeout=10)
        img_resp.raise_for_status()
        return img_resp.content
    except Exception:
        return None


def choose_cover_ui(artist: str, album: str, options: list[dict]) -> Optional[dict]:
    if tk is None or ttk is None:
        return options[0] if options else None

    window = tk.Toplevel()
    window.title("Select album cover")
    window.geometry("520x360")
    window.configure(bg="#ffffff")

    title = tk.Label(
        window,
        text=f"Select cover for {artist} — {album}",
        bg="#ffffff",
        fg="#0f172a",
        font=("Helvetica", 11, "bold"),
        wraplength=480,
        justify="left",
    )
    title.pack(padx=16, pady=(16, 8), anchor="w")

    listbox = tk.Listbox(window, height=10, font=("Helvetica", 10))
    listbox.pack(fill="both", expand=True, padx=16, pady=8)

    for item in options:
        name = item.get("collectionName") or "Unknown album"
        artist_name = item.get("artistName") or "Unknown artist"
        release = item.get("releaseDate", "")
        year = release[:4] if release else ""
        listbox.insert("end", f"{artist_name} — {name} {f'({year})' if year else ''}")

    selection: dict | None = None

    def use_selected():
        nonlocal selection
        idx = listbox.curselection()
        if idx:
            selection = options[idx[0]]
        window.destroy()

    def skip():
        window.destroy()

    btn_row = tk.Frame(window, bg="#ffffff")
    btn_row.pack(fill="x", padx=16, pady=(0, 16))
    tk.Button(btn_row, text="Use selected", command=use_selected).pack(side="left")
    tk.Button(btn_row, text="Skip", command=skip).pack(side="left", padx=8)

    window.transient()
    window.grab_set()
    window.wait_window()

    return selection


def embed_cover(path: Path, cover_bytes: bytes, mime: str = "image/jpeg") -> tuple[bool, Optional[str]]:
    """Embed cover art into supported formats, returning (success, error)."""
    if not MUTAGEN_AVAILABLE:
        return False, "mutagen not available"
    ext = path.suffix.lower()
    try:
        if ext == ".mp3":
            audio = MP3(path)
            try:
                audio.add_tags()
            except ID3Error:
                pass
            audio.tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover_bytes))
            audio.save()
            return True, None
        if ext == ".flac":
            audio = FLAC(path)
            audio.clear_pictures()
            pic = Picture()
            pic.data = cover_bytes
            pic.type = 3
            pic.mime = mime
            audio.add_picture(pic)
            audio.save()
            return True, None
        if ext in {".m4a", ".aac", ".alac"}:
            audio = MP4(path)
            img_format = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
            audio["covr"] = [MP4Cover(cover_bytes, imageformat=img_format)]
            audio.save()
            return True, None
        if ext in {".ogg", ".oga", ".opus"}:
            audio = OggVorbis(path)
            pic = Picture()
            pic.data = cover_bytes
            pic.type = 3
            pic.mime = mime
            encoded = base64.b64encode(pic.write()).decode("ascii")
            audio["metadata_block_picture"] = [encoded]
            audio.save()
            return True, None
        return False, f"unsupported format {ext}"
    except Exception as exc:
        return False, str(exc)


def scan(folder: Path, check_embedded: bool = True, check_folder: bool = True) -> tuple[list[Path], list[Path]]:
    """Walk a folder tree, collect audio files, and flag missing covers."""
    audio_files: list[Path] = []
    missing: list[Path] = []
    for root, _, files in os.walk(folder):
        root_path = Path(root)
        # Folder-level cover files count as "covered" when enabled
        cover_in_folder = folder_has_cover_file(root_path) if check_folder else False
        for name in files:
            path = root_path / name
            if name.startswith("._"):
                # Skip AppleDouble files which aren't real audio content
                continue
            if path.suffix.lower() not in AUDIO_EXTS:
                continue
            audio_files.append(path)
            # Embedded art check can be toggled off
            embedded = has_embedded_cover(path) if check_embedded else False
            if not (embedded or cover_in_folder):
                missing.append(path)
    return audio_files, missing


def write_report(folder: Path, missing: list[Path]) -> Path:
    """Write a simple report file listing missing covers."""
    report_path = folder / "missing_covers_report.txt"
    with report_path.open("w", encoding="utf-8") as f:
        if not missing:
            f.write("All scanned audio files have cover art or a folder cover file.\n")
            return report_path
        f.write("Missing cover art:\n")
        for path in missing:
            f.write(str(path) + "\n")
    return report_path


def run_scan(
    folder: Path,
    download_and_embed: bool = False,
    ui_log: Optional[callable] = None,
    ignore_folder_images: bool = False,
    ignore_embedded_images: bool = False,
) -> str:
    """Scan (and optionally fix) missing covers, with optional UI logger."""
    log = ui_log or (lambda msg: print(msg))
    audio_files, missing = scan(
        folder,
        check_embedded=not ignore_embedded_images,
        check_folder=not ignore_folder_images,
    )
    fixed = 0
    if not MUTAGEN_AVAILABLE:
        log("[warn] mutagen not available; embedding will be skipped")
    if download_and_embed:
        # Cache per-album selection so multi-track albums use the same art
        selection_cache: dict[str, dict] = {}
        for path in list(missing):
            if not os.access(path, os.W_OK):
                log(f"[skip] {path.name}: file not writable")
                continue

            # Optional: use any folder image as a fast local fallback
            folder_image = None if ignore_folder_images else find_folder_image(path.parent)
            if folder_image:
                mime = "image/png" if folder_image.suffix.lower() == ".png" else "image/jpeg"
                try:
                    cover_bytes = folder_image.read_bytes()
                except Exception:
                    cover_bytes = None
                if cover_bytes:
                    ok, err = embed_cover(path, cover_bytes, mime=mime)
                    if ok:
                        log(f"[ok]   {path.name}: embedded cover from folder image")
                        fixed += 1
                        continue
                    log(f"[fail] {path.name}: failed to embed folder image ({err})")
                else:
                    log(f"[fail] {path.name}: could not read folder image")

            artist, album = read_tags(path)
            if not (artist and album):
                fallback_artist, fallback_album = parse_artist_album_from_folder(path.parent)
                if fallback_artist and fallback_album:
                    artist, album = fallback_artist, fallback_album
            if not (artist and album):
                log(f"[skip] {path.name}: missing artist/album tags and no folder image")
                continue
            key = f"{artist}::{album}"
            if key not in selection_cache:
                options = fetch_cover_options(artist, album)
                if not options:
                    log(f"[miss] {path.name}: no cover found online")
                    continue
                # UI flow lets you pick the correct album cover
                selected = choose_cover_ui(artist, album, options) if ui_log else options[0]
                if not selected:
                    log(f"[skip] {path.name}: no cover selected")
                    continue
                selection_cache[key] = selected

            selected = selection_cache[key]
            artwork_url = selected.get("artworkUrl100")
            if not artwork_url:
                log(f"[miss] {path.name}: selected result missing artwork")
                continue
            artwork_url = artwork_url.replace("100x100bb", "1000x1000bb")
            cover_bytes = fetch_cover_bytes_from_url(artwork_url)
            if not cover_bytes:
                log(f"[miss] {path.name}: failed to download selected cover")
                continue

            ok, err = embed_cover(path, cover_bytes)
            if ok:
                log(f"[ok]   {path.name}: cover embedded from online")
                fixed += 1
            else:
                log(f"[fail] {path.name}: failed to embed online cover ({err})")
    report_path = write_report(folder, missing)
    summary = (
        f"Scanned {len(audio_files)} audio files\n"
        f"Missing cover art (no embedded + no folder image): {len(missing)}\n"
        f"Embedded covers: {fixed}\n"
        f"Report: {report_path}"
    )
    log(summary)
    return summary


def run_cli():
    """CLI entrypoint: optional folder arg, optional --fix."""
    parser = argparse.ArgumentParser(description="Find and optionally fix missing cover art.")
    parser.add_argument("folder", nargs="?", help="Folder to scan (optional, opens dialog if omitted).")
    parser.add_argument("--fix", action="store_true", help="Download and embed covers when possible.")
    args = parser.parse_args()

    target_folder = Path(args.folder).expanduser() if args.folder else pick_folder_with_dialog()
    if not target_folder or not target_folder.exists():
        print("No folder selected or folder does not exist.")
        sys.exit(1)

    summary = run_scan(target_folder, download_and_embed=args.fix)
    notify(summary, "Cover check complete")


def run_ui():
    """Tkinter UI wrapper with folder picker and scan/fix buttons."""
    if tk is None or ttk is None:
        print("Tkinter not available; falling back to CLI.")
        run_cli()
        return

    root = tk.Tk()
    root.title("Cover Checker")
    root.geometry("560x420")
    root.configure(bg="#ffffff")

    # Simple styling for a clean green/white look
    accent = "#59b356"
    text_color = "#0f172a"
    font_base = ("Helvetica", 11)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        "TButton",
        font=font_base,
        foreground="#ffffff",
        background=accent,
        padding=8,
        borderwidth=0,
        relief="flat",
    )
    style.configure(
        "Accent.TButton",
        background=accent,
        foreground="#ffffff",
        padding=8,
        borderwidth=0,
        relief="flat",
        focusthickness=3,
        focuscolor=accent,
        bordercolor=accent,
    )
    style.map(
        "Accent.TButton",
        background=[("active", "#4fa149")],
        foreground=[("active", "#ffffff")],
    )
    style.configure("TLabel", font=font_base, foreground=text_color, background="#ffffff")

    selected_folder: Path | None = None

    log_box = tk.Text(
        root,
        height=12,
        bg="#f7fff5",
        fg=text_color,
        insertbackground=text_color,
        font=("Helvetica", 10),
        relief="solid",
        bd=1,
    )
    log_box.pack(fill="both", expand=True, padx=16, pady=(16, 6))

    def log(msg: str):
        log_box.insert("end", msg + "\n")
        log_box.see("end")
        root.update_idletasks()

    def choose_folder():
        nonlocal selected_folder
        folder = pick_folder_with_dialog()
        if folder:
            selected_folder = folder
            folder_var.set(str(folder))
            log(f"Selected: {folder}")

    def run_action(fix: bool):
        if not selected_folder:
            notify("Choose a folder first.", "Cover checker")
            return
        summary = run_scan(
            selected_folder,
            download_and_embed=fix,
            ui_log=log,
            ignore_folder_images=ignore_folder_images_var.get(),
            ignore_embedded_images=ignore_embedded_images_var.get(),
        )
        notify(summary, "Cover checker")

    controls = tk.Frame(root, bg="#ffffff")
    controls.pack(fill="x", padx=16, pady=10)

    folder_var = tk.StringVar(value="No folder selected")
    folder_label = tk.Label(
        controls, textvariable=folder_var, fg=text_color, bg="#ffffff", font=("Helvetica", 10, "italic")
    )
    folder_label.pack(anchor="w")

    btn_row = tk.Frame(controls, bg="#ffffff")
    btn_row.pack(fill="x", pady=8)

    ignore_folder_images_var = tk.BooleanVar(value=False)
    toggle = ttk.Checkbutton(
        controls,
        text="Ignore folder images (force online lookup)",
        variable=ignore_folder_images_var,
    )
    toggle.pack(anchor="w", pady=(0, 6))

    ignore_embedded_images_var = tk.BooleanVar(value=False)
    toggle_embedded = ttk.Checkbutton(
        controls,
        text="Ignore embedded art (force online lookup)",
        variable=ignore_embedded_images_var,
    )
    toggle_embedded.pack(anchor="w", pady=(0, 6))

    pick_btn = ttk.Button(btn_row, text="Choose folder", command=choose_folder, style="Accent.TButton")
    pick_btn.pack(side="left", padx=(0, 8))

    scan_btn = ttk.Button(btn_row, text="Scan only", command=lambda: run_action(False), style="Accent.TButton")
    scan_btn.pack(side="left", padx=8)

    fix_btn = ttk.Button(
        btn_row,
        text="Scan + download covers",
        command=lambda: run_action(True),
        style="Accent.TButton",
    )
    fix_btn.pack(side="left", padx=8)

    root.mainloop()


if __name__ == "__main__":
    run_ui()
