"""Что добавить к изменениям перед сохранением: пометки подарков и файлы музыки."""

from app.features.watch import snapshot


def apply(old, new: dict, changes: list, since) -> None:
    old = old or {}
    snapshot.mark_gifts(old, new, since)
    for change in changes:
        field = change["field"]
        if field == "music_order":
            files = new.get("music_media", {})
            change["media"] = [files.get(key) for key in new.get("music", {})]
        elif field in ("music_added", "music_removed"):
            now, was = new, old
            if field == "music_removed":
                now, was = old, new
            files = now.get("music_media", {})
            change["media"] = [
                files.get(key)
                for key in now.get("music", {})
                if key not in was.get("music", {})
            ]
