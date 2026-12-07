"""Versioned KATSU planning contract; NOT a replacement Abekyo project format."""
from __future__ import annotations

from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class FrameSpec(Contract):
    width: int = Field(ge=16, le=16384)
    height: int = Field(ge=16, le=16384)
    fps: float = Field(gt=0, le=240)

    @computed_field
    @property
    def aspect_ratio(self) -> str:
        ratio = Fraction(self.width, self.height)
        return f"{ratio.numerator}:{ratio.denominator}"

    @computed_field
    @property
    def orientation(self) -> str:
        return "square" if self.width == self.height else "landscape" if self.width > self.height else "portrait"


class Area(Contract):
    """Normalised coordinates, independent of output dimensions."""
    x: float = Field(default=0, ge=0, le=1)
    y: float = Field(default=0, ge=0, le=1)
    width: float = Field(default=1, gt=0, le=1)
    height: float = Field(default=1, gt=0, le=1)

    @model_validator(mode="after")
    def in_frame(self):
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("area must fit inside the frame")
        return self


class SubtitleStyle(Contract):
    font_family: str = Field(default="sans-serif", min_length=1, max_length=120)
    font_size_percent: float = Field(default=5, gt=0, le=30)
    color: str = Field(default="#ffffff", pattern=r"^#[a-fA-F0-9]{6}$")
    x_percent: float = Field(default=50, ge=0, le=100)
    y_percent: float = Field(default=85, ge=0, le=100)


class VideoTemplateIn(Contract):
    schema_version: Literal[1] = 1
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(default="other", min_length=1, max_length=80)
    reference_asset_id: str | None = Field(default=None, max_length=36)
    reference_frame: FrameSpec | None = None
    resolution: Literal["720p", "1080p"] = "1080p"
    safe_area: Area = Field(default_factory=Area)
    subject_focus: Area | None = None
    overlay_area: Area | None = None
    subtitle: SubtitleStyle = Field(default_factory=SubtitleStyle)
    image_effect: Literal["none", "kenBurns", "zoom", "pan", "zoomOut", "pulse"] = "none"
    transition: Literal["none", "fade", "slideLeft", "slideRight", "slideUp", "slideDown", "wipeLeft", "wipeRight", "zoomIn", "zoomOut", "crossfade", "slide", "zoom", "wipe", "blur"] = "none"
    transition_seconds: float = Field(default=0.5, gt=0, le=5)
    hook: str = Field(default="", max_length=2000)
    closing: str = Field(default="", max_length=2000)
    # Preserved observations, not silently advertised as implemented effects.
    observations: str = Field(default="", max_length=8000)


class AssetMetadata(Contract):
    frame: FrameSpec
    duration_seconds: float = Field(gt=0, le=86400)


class ClipSelection(Contract):
    asset_id: str = Field(min_length=1, max_length=36)
    start: float = Field(default=0, ge=0)
    end: float = Field(gt=0, le=86400)
    reason: str = Field(min_length=1, max_length=2000)
    confidence: float = Field(ge=0, le=1)
    hook: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start or self.end - self.start < 1 / 30:
            raise ValueError("clip end must exceed start by at least one output frame")
        return self


class Caption(Contract):
    text: str = Field(min_length=1, max_length=2000)
    start: float = Field(ge=0)
    end: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("caption end must exceed start")
        return self


class EditingPlanIn(Contract):
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=200)
    template_id: str = Field(min_length=1, max_length=36)
    clips: list[ClipSelection] = Field(min_length=1, max_length=200)
    captions: list[Caption] = Field(default_factory=list, max_length=2000)
    bgm_asset_id: str | None = Field(default=None, max_length=36)
    bgm_volume: float = Field(default=0.3, ge=0, le=1)
    accept_30fps: bool = False
    accept_cover_crop: bool = False
    accept_silent_source: bool = False


def contract_data(model: Contract) -> dict:
    """Persist only input fields; computed metadata is regenerated on reads."""
    return model.model_dump(mode="json", round_trip=True)
