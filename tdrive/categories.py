from typing import Optional

CATEGORIES: list[tuple[str, str, str, frozenset]] = [
    ("photos", "Photos", "photo", frozenset({
        "jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "heif", "tif", "tiff", "svg", "raw", "cr2", "nef",
        "arw", "dng", "avif", "ico"})),
    ("videos", "Videos", "video", frozenset({
        "mp4", "mkv", "mov", "avi", "webm", "m4v", "wmv", "flv", "ts", "3gp", "mpg", "mpeg"})),
    ("music", "Music", "music", frozenset({
        "mp3", "flac", "wav", "aac", "ogg", "m4a", "opus", "wma", "aiff", "alac"})),
    ("documents", "Documents", "doc", frozenset({
        "pdf", "doc", "docx", "odt", "rtf", "pages", "xls", "xlsx", "ods", "csv", "numbers", "ppt", "pptx", "odp",
        "key", "txt", "md", "epub"})),
    ("archives", "Archives and apps", "archive", frozenset({
        "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "dmg", "exe", "msi", "apk", "xapk", "deb", "rpm",
        "appimage"})),
]

LABELS = {key: label for key, label, _, _ in CATEGORIES}


def extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def category_of(name: str) -> Optional[str]:
    ext = extension(name)
    for key, _, _, exts in CATEGORIES:
        if ext in exts:
            return key
    return None


def extensions(key: str) -> frozenset:
    for k, _, _, exts in CATEGORIES:
        if k == key:
            return exts
    return frozenset()
