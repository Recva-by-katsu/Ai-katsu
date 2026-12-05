"""Pure, conservative editing-plan → native Abekyo project compiler."""
from __future__ import annotations

import math

from ..models import VideoAsset
from ..video_schemas import AssetMetadata, EditingPlanIn, VideoTemplateIn
from .editor import EditorError

SUPPORTED_RATIOS = ("16:9", "9:16", "1:1")
LIMITATIONS = [
    "Abekyo renders at 30 FPS; other reference FPS requires explicit approval.",
    "Video trim-in is not supported upstream: upload pre-trimmed segments, select start=0.",
    "Source video is muted upstream; separate audio preparation is not implemented here.",
    "Different input ratios use cover-crop only with approval; no subject tracking yet.",
    "Upstream media components reject non-loopback absolute media URLs; use a loopback render origin on the editor host and verify a live render.",
    "Native JSON export is supported; automatic reopening in the upstream UI is not verified.",
    "Reference/source understanding, trend discovery and distributed workers are not implemented in this release.",
]


def compile_plan(plan: EditingPlanIn, template: VideoTemplateIn,
                 assets: dict[str, VideoAsset]) -> tuple[dict, list[str]]:
    first = AssetMetadata.model_validate(assets[plan.clips[0].asset_id].media_metadata)
    frame = template.reference_frame or first.frame
    ratio = frame.aspect_ratio
    if ratio not in SUPPORTED_RATIOS:
        raise EditorError(f"Abekyo cannot render reference ratio {ratio}; no automatic substitution", 409)
    if frame.fps != 30 and not plan.accept_30fps:
        raise EditorError("Reference is not 30 FPS; accept_30fps is required for this editor", 409)
    warnings = list(LIMITATIONS[:-1])
    if not template.reference_frame:
        warnings.append("No reference frame: using original first source ratio, not a game-category default.")
    if template.observations or template.hook or template.closing or template.subject_focus or template.overlay_area:
        warnings.append("Observations, hook, closing, subject focus and overlay area are stored, not automatically applied.")
    warnings.append("Safe area is advisory metadata; review subtitle placement before rendering.")
    warnings.append("Asset dimensions/FPS/duration are caller-supplied metadata, not AI analysis or a verified media probe.")
    clips = []
    for i, selection in enumerate(plan.clips):
        asset = assets[selection.asset_id]
        if asset.kind not in ("video", "image"):
            raise EditorError("Visual timeline clips require image or video assets", 422)
        meta = AssetMetadata.model_validate(asset.media_metadata)
        if selection.end > meta.duration_seconds:
            raise EditorError(f"Clip {i} exceeds declared asset duration", 422)
        if selection.start != 0:
            raise EditorError(f"Clip {i}: trim-in unsupported; upload a pre-trimmed segment and use start=0", 409)
        if meta.frame.aspect_ratio != ratio and not plan.accept_cover_crop:
            raise EditorError(f"Clip {i}: ratio mismatch requires accept_cover_crop; automatic focus preservation is unavailable", 409)
        if asset.kind == "video" and not plan.accept_silent_source:
            raise EditorError("Abekyo mutes source video; accept_silent_source or prepare a separate audio workflow", 409)
        if asset.kind == "video" and template.image_effect != "none":
            raise EditorError("Upstream ignores motion effects on video; choose image_effect=none", 409)
        # Match upstream Math.round(seconds * 30), not Python's banker's rounding.
        duration = math.floor((selection.end - selection.start) * 30 + 0.5) / 30
        if duration > 300:
            raise EditorError("Clip exceeds upstream default 300 second limit", 422)
        clips.append({"plotName": f"Clip {i + 1}", "text": "", "imageUrl": asset.path,
                      "audioUrl": "", "duration": duration, "index": i,
                      "totalClips": len(plan.clips), "imageEffect": template.image_effect,
                      "transitionType": template.transition, "transitionDuration": template.transition_seconds,
                      "scale": 1, "position": {"x": 0, "y": 0}})
    total = sum(c["duration"] for c in clips)
    if total > 1800:
        raise EditorError("Project exceeds upstream default 1800 second limit", 422)
    subtitles = []
    style = template.subtitle
    for i, caption in enumerate(plan.captions):
        if caption.end > total:
            raise EditorError("Caption extends beyond output timeline", 422)
        subtitles.append({"id": f"s{i}", "text": caption.text, "startTime": caption.start,
                          "endTime": caption.end, "position": "bottom", "align": "center",
                          "fontSizePercent": style.font_size_percent, "color": style.color,
                          "fontFamily": style.font_family, "positionXPercent": style.x_percent,
                          "positionYPercent": style.y_percent})
    project = {"clips": clips, "subtitles": subtitles, "resolution": template.resolution,
               "aspectRatio": ratio, "productName": plan.title, "audioEnabled": False}
    if plan.bgm_asset_id:
        bgm = assets[plan.bgm_asset_id]
        if bgm.kind != "audio":
            raise EditorError("Background music must be an uploaded audio asset", 422)
        project.update(bgmUrl=bgm.path, bgmVolume=plan.bgm_volume)
    return project, warnings
