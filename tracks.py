"""Track policy shared by ingest and final rendering."""
from sequence import Unsupported


# Opt out of both container and stream metadata inheritance. Never mux a timecode track.
STRIP = ("-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1", "-dn", "-sn")
MOV_FLAGS = (*STRIP, "-write_tmcd", "0")


def select_tracks(streams):
    video, audio = [], []
    for stream in streams:
        kind = stream.get("codec_type")
        disposition = stream.get("disposition", {})
        if disposition.get("attached_pic") or disposition.get("timed_thumbnails"):
            raise Unsupported("添付画像・サムネイルトラックには対応していません。",
                              english="Remove cover art and thumbnail tracks before importing.")
        if kind == "video":
            video.append(stream)
        elif kind == "audio":
            audio.append(stream)
        elif kind != "data":
            raise Unsupported("映像・音声・付随データ以外のトラックは使用できません。",
                              english="Use only video, audio and camera data tracks.")
    if len(video) != 1:
        raise Unsupported("映像トラックが1つの素材を使用してください。",
                          english="Use a clip with a single video track.")
    if len(audio) > 1:
        raise Unsupported("複数音声には対応していません。",
                          english="Multiple audio tracks are unsupported.")
    if audio and audio[0].get("channels") not in (1, 2):
        raise Unsupported("モノラル・ステレオのみ対応しています。",
                          english="Use mono or stereo audio.")
    return video[0], audio[0] if audio else None
