"""Save Image / Video directly to ComfyUI's output + asset library + Waxa Studio project."""

from __future__ import annotations

import json
import os
from typing import Any

import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo

import folder_paths
from comfy.cli_args import args
from comfy_api.latest import Input, Types, io, ui


def _studio_db():
    try:
        from .. import studio_db
    except ImportError:
        import studio_db  # type: ignore

    return studio_db


def _common():
    try:
        from .. import waxa_common
    except ImportError:
        import waxa_common  # type: ignore

    return waxa_common


def _register_and_attach(
    file_path: str,
    filename: str,
    mime: str,
    *,
    project: str,
    target_kind: str,
    episode_code: str,
    target_name: str,
) -> str:
    """Register the saved file in ComfyUI's asset DB and attach it to the project."""
    asset_id = ""
    try:
        from app.assets.services.ingest import register_file_in_place

        result = register_file_in_place(file_path, filename, ["output"], mime)
        raw_id = getattr(getattr(result, "asset", None), "id", None)
        if raw_id:
            asset_id = str(raw_id)
            _common().strip_upload_tag(asset_id)
    except Exception as error:  # noqa: BLE001
        print(f"[waxa-tools] asset registration skipped: {error}")

    if asset_id and project and project != "<none>":
        try:
            _studio_db().attach_asset_from_node(
                project,
                asset_id,
                target_kind=target_kind,
                episode_code=episode_code,
                target_name=target_name,
            )
        except Exception as error:  # noqa: BLE001
            print(f"[waxa-tools] attach to project failed: {error}")
    return asset_id


def _project_options() -> list[str]:
    try:
        return _studio_db().list_project_choices()
    except Exception:  # noqa: BLE001
        return ["<none>"]


TARGET_KINDS = ["shot", "character", "scene", "prop", "style"]


class WaxaSaveImageToProject(io.ComfyNode):
    """Save images to output, index into ComfyUI assets, and attach to a Waxa project."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        options = _project_options()
        return io.Schema(
            node_id="WaxaSaveImageToProject",
            display_name="Save Image to Waxa Project",
            category="Waxa Tools",
            description=(
                "Save images to ComfyUI output, register them in the asset library, "
                "and automatically attach them to the selected Waxa Studio project."
            ),
            search_aliases=["Save Image Waxa", "save to project", "waxa save image"],
            inputs=[
                io.Image.Input("images", tooltip="Images to save and import into the project."),
                io.Combo.Input(
                    "project",
                    options=options,
                    default=options[0],
                    tooltip="Target Waxa Studio project. Set '<none>' to save without linking.",
                ),
                io.Combo.Input(
                    "target_kind",
                    options=TARGET_KINDS,
                    default="shot",
                    tooltip="Attach as an episode shot or as a character/scene/prop/style asset.",
                ),
                io.String.Input(
                    "episode_code",
                    default="EP01",
                    multiline=False,
                    tooltip="Episode code (used when target_kind is 'shot').",
                ),
                io.String.Input(
                    "target_name",
                    default="",
                    multiline=False,
                    tooltip="Shot or asset name. Matching an existing item adds a new version.",
                ),
                io.String.Input(
                    "filename_prefix",
                    default="waxa_studio/img",
                    multiline=False,
                    tooltip="Output filename prefix under ComfyUI output/.",
                ),
            ],
            hidden=[io.Hidden.prompt, io.Hidden.extra_pnginfo],
            is_output_node=True,
            outputs=[io.Image.Output("images", tooltip="The input images, unchanged.")],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool | str:
        # Projects can be created after ComfyUI boots; allow any non-empty project string.
        return True

    @classmethod
    def execute(
        cls,
        images: Any,
        project: str,
        target_kind: str,
        episode_code: str,
        target_name: str,
        filename_prefix: str,
    ) -> io.NodeOutput:
        prefix = (filename_prefix or "waxa_studio/img").strip()
        output_dir = folder_paths.get_output_directory()
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, images[0].shape[1], images[0].shape[0]
        )
        os.makedirs(full_output_folder, exist_ok=True)

        saved: list[ui.SavedResult] = []
        for batch_idx, image in enumerate(images):
            arr = 255.0 * image.cpu().numpy()
            pil_img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
            metadata = None
            if not args.disable_metadata:
                metadata = PngInfo()
                if cls.hidden.prompt is not None:
                    metadata.add_text("prompt", json.dumps(cls.hidden.prompt))
                if cls.hidden.extra_pnginfo is not None:
                    for key, value in cls.hidden.extra_pnginfo.items():
                        metadata.add_text(key, json.dumps(value))

            fname_base = filename.replace("%batch_num%", str(batch_idx))
            file_name = f"{fname_base}_{counter:05}_.png"
            file_path = os.path.join(full_output_folder, file_name)
            pil_img.save(file_path, pnginfo=metadata, compress_level=4)

            _register_and_attach(
                file_path,
                file_name,
                "image/png",
                project=project,
                target_kind=target_kind,
                episode_code=episode_code,
                target_name=target_name,
            )
            saved.append(ui.SavedResult(file_name, subfolder, io.FolderType.output))
            counter += 1

        return io.NodeOutput(images, ui=ui.PreviewImage(saved, animated=False))


class WaxaSaveVideoToProject(io.ComfyNode):
    """Save a video to output, index into ComfyUI assets, and attach to a Waxa project."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        options = _project_options()
        return io.Schema(
            node_id="WaxaSaveVideoToProject",
            display_name="Save Video to Waxa Project",
            category="Waxa Tools",
            description=(
                "Save a video to ComfyUI output, register it in the asset library, "
                "and automatically attach it to the selected Waxa Studio project."
            ),
            search_aliases=["Save Video Waxa", "save video to project", "waxa save video"],
            inputs=[
                io.Video.Input("video", tooltip="Video to save and import into the project."),
                io.Combo.Input(
                    "project",
                    options=options,
                    default=options[0],
                    tooltip="Target Waxa Studio project. Set '<none>' to save without linking.",
                ),
                io.Combo.Input(
                    "target_kind",
                    options=TARGET_KINDS,
                    default="shot",
                    tooltip="Attach as an episode shot or as a character/scene/prop/style asset.",
                ),
                io.String.Input(
                    "episode_code",
                    default="EP01",
                    multiline=False,
                    tooltip="Episode code (used when target_kind is 'shot').",
                ),
                io.String.Input(
                    "target_name",
                    default="",
                    multiline=False,
                    tooltip="Shot or asset name. Matching an existing item adds a new version.",
                ),
                io.String.Input(
                    "filename_prefix",
                    default="waxa_studio/video",
                    multiline=False,
                    tooltip="Output filename prefix under ComfyUI output/.",
                ),
                io.Combo.Input(
                    "format",
                    options=["auto", "mp4", "mkv", "webm", "mov"],
                    default="auto",
                    tooltip="Container format. 'auto' picks MP4 for h264, WebM for av1, MOV for prores.",
                ),
                io.Combo.Input(
                    "codec",
                    options=["auto", "h264", "av1", "prores"],
                    default="auto",
                    tooltip="Video codec.",
                ),
            ],
            hidden=[io.Hidden.prompt, io.Hidden.extra_pnginfo],
            is_output_node=True,
            outputs=[io.Video.Output("video", tooltip="The input video, unchanged.")],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool | str:
        return True

    @classmethod
    def execute(
        cls,
        video: Input.Video,
        project: str,
        target_kind: str,
        episode_code: str,
        target_name: str,
        filename_prefix: str,
        format: str = "auto",
        codec: str = "auto",
    ) -> io.NodeOutput:
        fmt = format or "auto"
        cdc = codec or "auto"
        if fmt == "auto":
            fmt = {"av1": "webm", "prores": "mov"}.get(cdc, "mp4")

        width, height = video.get_dimensions()
        prefix = (filename_prefix or "waxa_studio/video").strip()
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, folder_paths.get_output_directory(), width, height
        )
        os.makedirs(full_output_folder, exist_ok=True)

        saved_metadata = None
        if not args.disable_metadata:
            metadata: dict[str, Any] = {}
            if cls.hidden.extra_pnginfo is not None:
                metadata.update(cls.hidden.extra_pnginfo)
            if cls.hidden.prompt is not None:
                metadata["prompt"] = cls.hidden.prompt
            if metadata:
                saved_metadata = metadata

        ext = Types.VideoContainer.get_extension(fmt)
        file_name = f"{filename}_{counter:05}_.{ext}"
        file_path = os.path.join(full_output_folder, file_name)
        video.save_to(
            file_path,
            format=Types.VideoContainer(fmt),
            codec=Types.VideoCodec(cdc),
            metadata=saved_metadata,
        )

        mime = f"video/{ext}" if ext != "mov" else "video/quicktime"
        _register_and_attach(
            file_path,
            file_name,
            mime,
            project=project,
            target_kind=target_kind,
            episode_code=episode_code,
            target_name=target_name,
        )
        return io.NodeOutput(
            video,
            ui=ui.PreviewVideo([ui.SavedResult(file_name, subfolder, io.FolderType.output)]),
        )


NODES = {
    "WaxaSaveImageToProject": WaxaSaveImageToProject,
    "WaxaSaveVideoToProject": WaxaSaveVideoToProject,
}

DISPLAY_NAMES = {
    "WaxaSaveImageToProject": "Save Image to Waxa Project",
    "WaxaSaveVideoToProject": "Save Video to Waxa Project",
}
