"""One 30 fps timeline for playback and output, in half-open frame intervals."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from plans import validate

FPS = 30


class Unsupported(ValueError):
    """Retain the original CLI/API message and offer a localized UI alternative."""

    def __init__(self, message, *, english="This operation is unsupported. Check the project settings."):
        super().__init__(message)
        self.english = english


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Cut:
    name: str
    start: int
    end: int
    offset: int
    cues: tuple
    mute: bool = False

    @property
    def length(self):
        return self.end - self.start


def frame(t):
    return int((Decimal(str(t)) * FPS).to_integral_value(rounding=ROUND_HALF_UP))


def supported(obj, keys, context):
    extra = obj.keys() - set(keys.split())
    if extra:
        raise Unsupported(f"{context}の未対応項目: {', '.join(sorted(extra))}",
                          english=f"Unsupported fields in {'project' if context == '全体' else context}: {', '.join(sorted(extra))}")


def sequence(plan, index, *, final):
    validate(plan)
    if plan.get("source_dir", index["source_dir"]) != index["source_dir"]:
        raise Unsupported("素材フォルダーが一致しません。",
                          english="The source folder does not match this project.")
    supported(plan, "version rev saved_at source_dir order note clips opts music hook", "全体")
    for key, empty in (("music", []), ("hook", []), ("opts", {})):
        if plan.get(key, empty) != empty:
            raise Unsupported(f"未対応の編集指示: {key}",
                              english=f"Unsupported editing instruction: {key}")
    entries = plan["clips"]
    sources = {c["name"]: c for c in index["clips"]}
    order = plan.get("order", [])
    if (not isinstance(order, list) or any(not isinstance(n, str) for n in order)
            or len(set(order)) != len(order) or (entries.keys() | set(order)) - sources.keys()):
        raise Unsupported("素材が不足しているか、順序が不正です。",
                          english="A clip is missing or the clip order is invalid.")
    cuts = []
    offset = 0
    for name in order + [n for n in sources if n not in order]:
        clip = entries.get(name, {})
        supported(clip, "skip note ranges marks", name)
        if not isinstance(clip.get("skip", False), bool):
            raise Unsupported(f"{name}: skip が不正です。",
                              english=f"{name}: Invalid exclusion setting.")
        marks = sorted(clip.get("marks", []), key=lambda m: m["t"])
        for mark in marks:
            if mark.get("kind") != "字":
                raise Unsupported(f"{name}: 未対応の指示 {mark.get('kind')}",
                                  english=f"{name}: Unsupported instruction {mark.get('kind')}")
            supported(mark, "id kind t text by", name)
            if final and mark.get("by"):
                raise Unsupported(f"{name}: 確認待ち字幕があります。",
                                  english=f"{name}: Review all pending captions before exporting.")
            lines = mark["text"].split("\n")
            if (not mark["text"].strip() or len(lines) > 2 or max(map(len, lines)) > 24
                    or any(ord(c) < 32 and c != "\n" for c in mark["text"])):
                raise Unsupported(f"{name}: 字幕は空欄不可、1行24文字・2行までです。",
                                  english=f"{name}: Enter a caption with up to two lines of 24 characters each.")
        used = set()
        for r in clip.get("ranges", []):
            supported(r, "id in out note by mute", name)
            if not isinstance(r.get("mute", False), bool):
                raise Unsupported(f"{name}: 消音の指定が不正です。",
                                  english=f"{name}: Invalid mute setting.")
            if clip.get("skip"):
                continue
            start, end = frame(r["in"]), frame(r["out"])
            if end <= start or r["out"] > sources[name]["dur"]:
                raise Unsupported(f"{name}: 範囲の長さまたは終了位置が不正です。",
                                  english=f"{name}: Check the duration and end of the range.")
            points = []
            for i, mark in enumerate(marks):
                if r["in"] <= mark["t"] < r["out"]:
                    used.add(i)
                    pos = frame(mark["t"]) - start + offset
                    if pos >= offset + end - start or (points and pos == points[-1][0]):
                        raise Unsupported(f"{name}: 字幕の位置を1フレーム以上離してください。",
                                          english=f"{name}: Leave at least one frame between captions.")
                    points.append((pos, mark["text"]))
            cues = []
            for i, (pos, text) in enumerate(points):
                until = points[i+1][0] if i+1 < len(points) else offset + end - start
                cues.append(Cue(pos, min(pos + 2 * FPS, until), text))
            cuts.append(Cut(name, start, end, offset, tuple(cues), r.get("mute", False)))
            offset += end - start
        if not clip.get("skip") and len(used) != len(marks):
            raise Unsupported(f"{name}: 使用範囲外の字幕があります。",
                              english=f"{name}: A caption falls outside the selected ranges.")
    if not cuts:
        raise Unsupported("使用する範囲がありません。",
                          english="Add a range to at least one included clip.")
    return cuts
