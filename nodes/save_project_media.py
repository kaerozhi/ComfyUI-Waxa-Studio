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

try:
    from comfy_extras.nodes_video import _save_video_codec_input
except Exception:  # noqa: BLE001

    def _save_video_codec_input(
        supported_codecs: list[str], optional: bool = False, hidden: bool = False
    ) -> io.DynamicCombo.Input:
        opts = [io.DynamicCombo.Option(c, []) for c in supported_codecs]
        return io.DynamicCombo.Input(
            "codec",
            options=opts,
            optional=optional,
            extra_dict={"hidden": True} if hidden else None,
        )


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


def _project_options() -> list[str]:
    try:
        return _studio_db().list_node_project_choices()
    except Exception:  # noqa: BLE001
        return ["+ 新项目"]


def _unique_filename(folder: str, stem: str, ext: str) -> str:
    os.makedirs(folder, exist_ok=True)
    candidate = f"{stem}.{ext}"
    if not os.path.exists(os.path.join(folder, candidate)):
        return candidate
    idx = 1
    while True:
        candidate = f"{stem}_{idx}.{ext}"
        if not os.path.exists(os.path.join(folder, candidate)):
            return candidate
        idx += 1


def _parse_tags(raw: str) -> list[str]:
    parts = [p.strip() for p in str(raw or "").replace("，", ",").split(",")]
    return list(dict.fromkeys(p for p in parts if p))


def _register_asset(file_path: str, filename: str, mime: str, extra_tags: list[str] | None = None) -> str:
    """Register the saved file in ComfyUI's asset DB and return its asset_id."""
    try:
        from app.assets.services.ingest import register_file_in_place

        tags = ["output", *(extra_tags or [])]
        result = register_file_in_place(file_path, filename, tags, mime)
        raw_id = getattr(getattr(result, "ref", None), "id", None) or getattr(
            getattr(result, "asset", None), "id", None
        )
        if raw_id:
            asset_id = str(raw_id)
            _common().strip_upload_tag(asset_id)
            return asset_id
    except Exception as error:  # noqa: BLE001
        print(f"[waxa-tools] asset registration skipped: {error}")
    return ""


def _system_default_inputs(default_prefix: str) -> list[Any]:
    return [
        io.String.Input(
            "filename_prefix",
            default=default_prefix,
            multiline=False,
            tooltip="Output filename prefix under ComfyUI output/ (disabled when saving directly to project path).",
        ),
        io.Boolean.Input(
            "embed_workflow",
            default=True,
            tooltip="Embed ComfyUI workflow metadata into the saved file.",
        ),
    ]


def _project_group_inputs() -> list[Any]:
    options = _project_options()
    db = _studio_db()
    return [
        io.Boolean.Input(
            "link_to_project",
            default=False,
            tooltip="Enable to link saved assets directly into a Waxa Studio project timeline.",
        ),
        io.Combo.Input(
            "project",
            options=options,
            default=options[0],
            optional=True,
            tooltip="Target Waxa Studio project, or choose '+ 新项目' to create one.",
        ),
        io.Combo.Input(
            "episode",
            options=[db.AUTO_EPISODE_CHOICE, db.NEW_EPISODE_CHOICE],
            default=db.AUTO_EPISODE_CHOICE,
            optional=True,
            tooltip="Target episode. Leave automatic to append to the most recently edited episode.",
        ),
        io.String.Input(
            "act",
            default="",
            multiline=False,
            optional=True,
            tooltip="Act number (e.g. 1, 2). Leave blank to append automatically.",
        ),
        io.String.Input(
            "scene",
            default="",
            multiline=False,
            optional=True,
            tooltip="Scene number (e.g. 1, 2). Leave blank to append automatically.",
        ),
        io.String.Input(
            "clip",
            default="",
            multiline=False,
            optional=True,
            tooltip="Clip number (e.g. 1, 2). Leave blank to append automatically.",
        ),
        io.Combo.Input(
            "clip_mode",
            options=["update", "insert"],
            default="update",
            optional=True,
            tooltip="When clip number matches an existing clip: update adds a new version; insert shifts existing clips.",
        ),
        io.Boolean.Input(
            "save_to_project_dir",
            default=False,
            optional=True,
            tooltip="Save to Output/Projects/<Project>/<Episode>/ActXX_ScnXX_ClipXXX_<Title>_vX and disable filename_prefix.",
        ),
        io.String.Input(
            "title",
            default="",
            multiline=False,
            optional=True,
            tooltip="Optional clip title (also appended to filename when saving to project path).",
        ),
        io.String.Input(
            "description",
            default="",
            multiline=False,
            optional=True,
            tooltip="Optional asset description saved to Waxa asset metadata.",
        ),
        io.String.Input(
            "tags",
            default="",
            multiline=False,
            optional=True,
            tooltip="Optional comma-separated tags saved to ComfyUI asset library.",
        ),
    ]


def _validate_project_inputs(**kwargs: Any) -> bool | str:
    if kwargs.get("link_to_project"):
        proj = str(kwargs.get("project") or "").strip()
        if not proj or proj in ("<none>", "+ 新项目", "新项目"):
            return "请选择一个 Waxa 项目（或先选择 '+ 新项目' 创建项目）"
    return True


class WaxaSaveImageToProject(io.ComfyNode):
    """Save images to output, index into ComfyUI assets, and optionally attach to a Waxa project."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="WaxaSaveImageToProject",
            display_name="Save Image to Waxa Project",
            category="Waxa Tools",
            description=(
                "Save images to ComfyUI output, register them in the asset library, "
                "and optionally attach them to a Waxa Studio project timeline."
            ),
            search_aliases=["Save Image Waxa", "save to project", "waxa save image"],
            inputs=[
                io.Image.Input("images", tooltip="Images to save."),
                *_system_default_inputs("ComfyUI"),
                *_project_group_inputs(),
            ],
            hidden=[io.Hidden.prompt, io.Hidden.extra_pnginfo],
            is_output_node=True,
            outputs=[
                io.Image.Output("images", tooltip="The input images, unchanged."),
                io.String.Output(
                    "project_name",
                    display_name="project_name",
                    tooltip="Linked project name (empty when not linked).",
                ),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool | str:
        return _validate_project_inputs(**kwargs)

    @classmethod
    def execute(
        cls,
        images: Any,
        filename_prefix: str = "ComfyUI",
        embed_workflow: bool = True,
        link_to_project: bool = False,
        project: str = "",
        episode: str = "",
        act: str = "",
        scene: str = "",
        clip: str = "",
        clip_mode: str = "update",
        save_to_project_dir: bool = False,
        title: str = "",
        description: str = "",
        tags: str = "",
    ) -> io.NodeOutput:
        prefix = (filename_prefix or "ComfyUI").strip()
        output_dir = folder_paths.get_output_directory()
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, images[0].shape[1], images[0].shape[0]
        )

        db = _studio_db()
        extra_tags = _parse_tags(tags)
        project_name = ""
        saved: list[ui.SavedResult] = []

        for batch_idx, image in enumerate(images):
            target: dict[str, Any] | None = None
            if link_to_project:
                target = db.resolve_node_save_target(
                    project,
                    episode_choice=episode,
                    act=act,
                    scene=scene,
                    clip=clip,
                    clip_mode=clip_mode,
                    title=title,
                    description=description,
                )
                if target.get("linked"):
                    project_name = str(target.get("project_title") or "")

            if link_to_project and save_to_project_dir and target and target.get("linked"):
                rel_dir = str(target["rel_dir"])
                save_folder = os.path.join(output_dir, rel_dir)
                save_subfolder = rel_dir.replace("\\", "/")
                file_name = _unique_filename(save_folder, str(target["filename_stem"]), "png")
            else:
                save_folder = full_output_folder
                save_subfolder = subfolder
                os.makedirs(save_folder, exist_ok=True)
                fname_base = filename.replace("%batch_num%", str(batch_idx))
                file_name = f"{fname_base}_{counter:05}_.png"
                counter += 1

            arr = 255.0 * image.cpu().numpy()
            pil_img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
            metadata = None
            if embed_workflow and not args.disable_metadata:
                metadata = PngInfo()
                if cls.hidden.prompt is not None:
                    metadata.add_text("prompt", json.dumps(cls.hidden.prompt))
                if cls.hidden.extra_pnginfo is not None:
                    for key, value in cls.hidden.extra_pnginfo.items():
                        metadata.add_text(key, json.dumps(value))

            file_path = os.path.join(save_folder, file_name)
            pil_img.save(file_path, pnginfo=metadata, compress_level=4)

            asset_id = _register_asset(file_path, file_name, "image/png", extra_tags=extra_tags)
            if asset_id and (title.strip() or description.strip() or extra_tags):
                db.sync_asset_attrs(
                    asset_id,
                    title=title.strip() or None,
                    description=description.strip() or None,
                    tags=extra_tags or None,
                    merge_tags=True,
                )
            if link_to_project and target and target.get("linked") and asset_id:
                try:
                    refs = db.extract_project_asset_refs_from_prompt(
                        cls.hidden.prompt, str(target.get("project_id") or "")
                    )
                    db.attach_node_saved_asset(target, asset_id, asset_refs=refs)
                except Exception as error:  # noqa: BLE001
                    print(f"[waxa-tools] attach to project failed: {error}")

            saved.append(ui.SavedResult(file_name, save_subfolder, io.FolderType.output))

        return io.NodeOutput(images, project_name, ui=ui.SavedImages(saved))


class WaxaSaveVideoToProject(io.ComfyNode):
    """Save a video to output, index into ComfyUI assets, and optionally attach to a Waxa project."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="WaxaSaveVideoToProject",
            display_name="Save Video to Waxa Project",
            category="Waxa Tools",
            description=(
                "Save a video to ComfyUI output, register it in the asset library, "
                "and optionally attach it to a Waxa Studio project timeline."
            ),
            search_aliases=["Save Video Waxa", "save video to project", "waxa save video"],
            inputs=[
                io.Video.Input("video", tooltip="Video to save."),
                *_system_default_inputs("video/ComfyUI"),
                io.DynamicCombo.Input(
                    "format",
                    options=[
                        io.DynamicCombo.Option("auto", [_save_video_codec_input(["auto", "h264", "av1", "prores"])]),
                        io.DynamicCombo.Option("mp4", [_save_video_codec_input(["auto", "h264", "av1"])]),
                        io.DynamicCombo.Option("mkv", [_save_video_codec_input(["auto", "h264", "av1", "prores"])]),
                        io.DynamicCombo.Option("webm", [_save_video_codec_input(["auto", "av1"])]),
                        io.DynamicCombo.Option("mov", [_save_video_codec_input(["prores"])]),
                    ],
                    tooltip="Auto uses MOV for ProRes, WebM for AV1, and MP4 otherwise.",
                ),
                _save_video_codec_input(["auto", "h264", "av1", "prores"], optional=True, hidden=True),
                *_project_group_inputs(),
            ],
            hidden=[io.Hidden.prompt, io.Hidden.extra_pnginfo],
            is_output_node=True,
            outputs=[
                io.Video.Output("video", tooltip="The input video, unchanged."),
                io.String.Output(
                    "project_name",
                    display_name="project_name",
                    tooltip="Linked project name (empty when not linked).",
                ),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool | str:
        return _validate_project_inputs(**kwargs)

    @classmethod
    def execute(
        cls,
        video: Input.Video,
        filename_prefix: str = "video/ComfyUI",
        embed_workflow: bool = True,
        link_to_project: bool = False,
        project: str = "",
        episode: str = "",
        act: str = "",
        scene: str = "",
        clip: str = "",
        clip_mode: str = "update",
        save_to_project_dir: bool = False,
        title: str = "",
        description: str = "",
        tags: str = "",
        format: io.DynamicCombo.Type | str = "auto",
        codec: io.DynamicCombo.Type | None = None,
    ) -> io.NodeOutput:
        if isinstance(format, dict):
            format_name = format["format"]
            codec = format.get("codec") or codec
        else:
            format_name = format or "auto"
        if codec is None:
            codec = {"codec": "prores" if format_name == "mov" else "auto"}
        codec_name = codec["codec"]
        if format_name == "auto":
            format_name = {"av1": "webm", "prores": "mov"}.get(codec_name, "mp4")
        encoding = codec.get("encoding") or {}

        width, height = video.get_dimensions()
        output_dir = folder_paths.get_output_directory()
        prefix = (filename_prefix or "video/ComfyUI").strip()
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, width, height
        )

        db = _studio_db()
        target: dict[str, Any] | None = None
        project_name = ""
        if link_to_project:
            target = db.resolve_node_save_target(
                project,
                episode_choice=episode,
                act=act,
                scene=scene,
                clip=clip,
                clip_mode=clip_mode,
                title=title,
                description=description,
            )
            if target.get("linked"):
                project_name = str(target.get("project_title") or "")

        ext = Types.VideoContainer.get_extension(format_name)
        if link_to_project and save_to_project_dir and target and target.get("linked"):
            rel_dir = str(target["rel_dir"])
            save_folder = os.path.join(output_dir, rel_dir)
            save_subfolder = rel_dir.replace("\\", "/")
            file_name = _unique_filename(save_folder, str(target["filename_stem"]), ext)
        else:
            save_folder = full_output_folder
            save_subfolder = subfolder
            os.makedirs(save_folder, exist_ok=True)
            file_name = f"{filename}_{counter:05}_.{ext}"

        saved_metadata = None
        if embed_workflow and not args.disable_metadata:
            metadata: dict[str, Any] = {}
            if cls.hidden.extra_pnginfo is not None:
                metadata.update(cls.hidden.extra_pnginfo)
            if cls.hidden.prompt is not None:
                metadata["prompt"] = cls.hidden.prompt
            if metadata:
                saved_metadata = metadata

        file_path = os.path.join(save_folder, file_name)
        video.save_to(
            file_path,
            format=Types.VideoContainer(format_name),
            codec=Types.VideoCodec(codec_name),
            metadata=saved_metadata,
            crf=encoding.get("crf"),
        )

        mime = f"video/{ext}" if ext != "mov" else "video/quicktime"
        extra_tags = _parse_tags(tags)
        asset_id = _register_asset(file_path, file_name, mime, extra_tags=extra_tags)
        if asset_id and (title.strip() or description.strip() or extra_tags):
            db.sync_asset_attrs(
                asset_id,
                title=title.strip() or None,
                description=description.strip() or None,
                tags=extra_tags or None,
                merge_tags=True,
            )
        if link_to_project and target and target.get("linked") and asset_id:
            try:
                refs = db.extract_project_asset_refs_from_prompt(
                    cls.hidden.prompt, str(target.get("project_id") or "")
                )
                db.attach_node_saved_asset(target, asset_id, asset_refs=refs)
            except Exception as error:  # noqa: BLE001
                print(f"[waxa-tools] attach to project failed: {error}")

        return io.NodeOutput(
            video,
            project_name,
            ui=ui.PreviewVideo([ui.SavedResult(file_name, save_subfolder, io.FolderType.output)]),
        )


def _all_studio_asset_options(*, audio_only: bool = False) -> list[str]:
    db = _studio_db()
    opts = ["<none>"]
    try:
        for p in db.list_project_choices():
            if p in ("<none>", db.NEW_PROJECT_CHOICE):
                continue
            for item in db.list_studio_asset_choices(p, audio_only=audio_only):
                if item not in opts:
                    opts.append(item)
    except Exception:  # noqa: BLE001
        pass
    return opts


def _load_audio_tensor(path: str) -> dict[str, Any] | None:
    """Load an audio file into ComfyUI's standard AUDIO dict ``{'waveform': [1, C, T], 'sample_rate': sr}``."""
    import torch

    # 1. Try PyAV (standard in ComfyUI)
    try:
        import av  # type: ignore

        with av.open(path) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is not None:
                sr = int(stream.rate or 44100)
                frames = []
                for frame in container.decode(stream):
                    arr = frame.to_ndarray()
                    if arr.ndim == 1:
                        arr = arr[None, :]
                    elif arr.shape[0] != stream.channels and arr.shape[1] == stream.channels:
                        arr = arr.T
                    if arr.dtype.kind in ("i", "u"):
                        info = np.iinfo(arr.dtype)
                        scale = float(max(abs(info.min), info.max)) or 1.0
                        arr = arr.astype(np.float32) / scale
                    else:
                        arr = arr.astype(np.float32)
                    frames.append(arr)
                if frames:
                    cat = np.concatenate(frames, axis=1)
                    return {"waveform": torch.from_numpy(cat)[None, ...], "sample_rate": sr}
    except Exception:  # noqa: BLE001
        pass

    # 2. Try torchaudio
    try:
        import torchaudio  # type: ignore

        wav, sr = torchaudio.load(path)
        return {"waveform": wav.float()[None, ...], "sample_rate": int(sr)}
    except Exception:  # noqa: BLE001
        pass

    # 3. Fallback stdlib wave (PCM WAV)
    try:
        import wave

        with wave.open(path, "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
            dtype = {1: np.uint8, 2: np.int16, 4: np.int32}.get(sw)
            if dtype is not None:
                arr = np.frombuffer(raw, dtype=dtype).astype(np.float32)
                if sw == 1:
                    arr = (arr - 128.0) / 128.0
                else:
                    arr = arr / float(2 ** (8 * sw - 1))
                arr = arr.reshape(-1, ch).T
                return {"waveform": torch.from_numpy(arr)[None, ...], "sample_rate": int(sr)}
    except Exception:  # noqa: BLE001
        pass

    return None


class WaxaLoadProjectAsset(io.ComfyNode):
    """Load a project reference asset (character/scene/prop) and record its reference in workflows."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        proj_opts = [p for p in _project_options() if p != _studio_db().NEW_PROJECT_CHOICE] or ["<none>"]
        asset_opts = _all_studio_asset_options()
        return io.Schema(
            node_id="WaxaLoadProjectAsset",
            display_name="Load Waxa Project Asset",
            category="Waxa Tools",
            description=(
                "Load an active reference image from a Waxa Studio project asset "
                "(character, scene, prop, style) and automatically link it to saved shots."
            ),
            search_aliases=["Load Project Asset", "Waxa Ref", "waxa load project asset"],
            inputs=[
                io.Combo.Input("project", options=proj_opts, default=proj_opts[0]),
                io.Combo.Input("asset", options=asset_opts, default=asset_opts[0]),
                io.Image.Input("fallback_image", optional=True),
            ],
            outputs=[
                io.Image.Output(display_name="IMAGE"),
                io.Mask.Output(display_name="MASK"),
                io.String.Output(display_name="studio_asset_id"),
                io.String.Output(display_name="asset_name"),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True

    @classmethod
    def execute(
        cls,
        project: str,
        asset: str,
        fallback_image: Any = None,
    ) -> io.NodeOutput:
        import torch
        from PIL import ImageOps

        db = _studio_db()
        info = db.resolve_studio_asset_media(project, asset)
        media = info.get("media") or {}
        path = str(media.get("path") or "")
        sa_id = str(info.get("studio_asset_id") or "")
        sa_name = str(info.get("name") or "")

        if path and os.path.isfile(path) and media.get("kind", "image") == "image":
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img)
                rgba = img.convert("RGBA")
                arr = np.asarray(rgba, dtype=np.float32) / 255.0
                rgb_t = torch.from_numpy(arr[:, :, :3])[None, ...]
                mask_t = torch.from_numpy(1.0 - arr[:, :, 3])[None, ...]
                return io.NodeOutput(rgb_t, mask_t, sa_id, sa_name)

        if fallback_image is not None:
            h, w = int(fallback_image.shape[1]), int(fallback_image.shape[2])
            return io.NodeOutput(fallback_image, torch.zeros((1, h, w), dtype=torch.float32), sa_id, sa_name)

        empty_img = torch.zeros((1, 64, 64, 3), dtype=torch.float32)
        empty_mask = torch.zeros((1, 64, 64), dtype=torch.float32)
        return io.NodeOutput(empty_img, empty_mask, sa_id, sa_name)


class WaxaLoadProjectAudio(io.ComfyNode):
    """Load a project audio asset (BGM/SFX/dialogue/voice ref) and record its reference in workflows."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        proj_opts = [p for p in _project_options() if p != _studio_db().NEW_PROJECT_CHOICE] or ["<none>"]
        audio_opts = _all_studio_asset_options(audio_only=True)
        return io.Schema(
            node_id="WaxaLoadProjectAudio",
            display_name="Load Waxa Project Audio",
            category="Waxa Tools",
            description=(
                "Load an active audio asset (BGM, SFX, dialogue, voice reference) from a Waxa Studio project "
                "and automatically link it to saved shots."
            ),
            search_aliases=["Load Project Audio", "Waxa Audio", "Waxa Voice Ref", "waxa load project audio"],
            inputs=[
                io.Combo.Input("project", options=proj_opts, default=proj_opts[0]),
                io.Combo.Input("asset", options=audio_opts, default=audio_opts[0]),
                io.Audio.Input("fallback_audio", optional=True),
            ],
            outputs=[
                io.Audio.Output(display_name="AUDIO"),
                io.String.Output(display_name="studio_asset_id"),
                io.String.Output(display_name="asset_name"),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True

    @classmethod
    def execute(
        cls,
        project: str,
        asset: str,
        fallback_audio: Any = None,
    ) -> io.NodeOutput:
        import torch

        db = _studio_db()
        info = db.resolve_studio_asset_media(project, asset)
        media = info.get("media") or {}
        path = str(media.get("path") or "")
        sa_id = str(info.get("studio_asset_id") or "")
        sa_name = str(info.get("name") or "")

        if path and os.path.isfile(path):
            loaded = _load_audio_tensor(path)
            if loaded is not None:
                return io.NodeOutput(loaded, sa_id, sa_name)

        if fallback_audio is not None:
            return io.NodeOutput(fallback_audio, sa_id, sa_name)

        silent = {"waveform": torch.zeros((1, 2, 44100), dtype=torch.float32), "sample_rate": 44100}
        return io.NodeOutput(silent, sa_id, sa_name)


NODES = {
    "WaxaSaveImageToProject": WaxaSaveImageToProject,
    "WaxaSaveVideoToProject": WaxaSaveVideoToProject,
    "WaxaLoadProjectAsset": WaxaLoadProjectAsset,
    "WaxaLoadProjectAudio": WaxaLoadProjectAudio,
}

DISPLAY_NAMES = {
    "WaxaSaveImageToProject": "Save Image to Waxa Project",
    "WaxaSaveVideoToProject": "Save Video to Waxa Project",
    "WaxaLoadProjectAsset": "Load Waxa Project Asset",
    "WaxaLoadProjectAudio": "Load Waxa Project Audio",
}
