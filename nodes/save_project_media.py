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


try:
    from ._prefix import sanitize_save_prefix, unresolved_prefix_error
except ImportError:  # noqa: F401 - standalone/top-level load fallback
    from _prefix import sanitize_save_prefix, unresolved_prefix_error  # type: ignore


def _prepared_prefix(raw_prefix: str) -> str:
    """Sanitize the prefix and reject unresolved browser tokens with a clear message."""
    prefix = sanitize_save_prefix(raw_prefix)
    problem = unresolved_prefix_error(prefix)
    if problem:
        raise ValueError(problem)
    return prefix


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
        prefix = _prepared_prefix(filename_prefix or "ComfyUI")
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
        prefix = _prepared_prefix(filename_prefix or "video/ComfyUI")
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


class WaxaSaveAudioToProject(io.ComfyNode):
    """Save audio to output, index into ComfyUI assets, and optionally attach to a Waxa project."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="WaxaSaveAudioToProject",
            display_name="Save Audio to Waxa Project",
            category="Waxa Tools",
            description=(
                "Save audio to ComfyUI output, register it in the asset library, "
                "and optionally attach it to a Waxa Studio project timeline."
            ),
            search_aliases=["Save Audio Waxa", "save audio to project", "waxa save audio"],
            inputs=[
                io.Audio.Input("audio", tooltip="Audio to save."),
                *_system_default_inputs("audio/ComfyUI"),
                io.Combo.Input(
                    "format",
                    options=["mp3", "flac", "opus"],
                    default="mp3",
                    tooltip="Audio output format.",
                ),
                io.Combo.Input(
                    "quality",
                    options=["128k", "192k", "320k"],
                    default="192k",
                    tooltip="Bitrate for compressed formats (mp3 / opus).",
                ),
                *_project_group_inputs(),
            ],
            hidden=[io.Hidden.prompt, io.Hidden.extra_pnginfo],
            is_output_node=True,
            outputs=[
                io.Audio.Output("audio", tooltip="The input audio, unchanged."),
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
        audio: dict[str, Any],
        filename_prefix: str = "audio/ComfyUI",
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
        format: str = "mp3",
        quality: str = "192k",
    ) -> io.NodeOutput:
        if audio is None:
            raise ValueError("WaxaSaveAudioToProject: input audio is None.")

        output_dir = folder_paths.get_output_directory()
        prefix = _prepared_prefix(filename_prefix or "audio/ComfyUI")
        fmt = str(format or "mp3").strip().lower()
        if fmt not in ("mp3", "flac", "opus"):
            fmt = "mp3"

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

        if link_to_project and save_to_project_dir and target and target.get("linked"):
            rel_dir = str(target["rel_dir"])
            save_prefix = f"{rel_dir}/{target['filename_stem']}".replace("\\", "/")
        else:
            save_prefix = prefix

        saved_results = ui.AudioSaveHelper.save_audio(
            audio,
            filename_prefix=save_prefix,
            folder_type=io.FolderType.output,
            cls=cls if embed_workflow else None,
            format=fmt,
            quality=str(quality or "192k"),
        )

        mime_map = {"mp3": "audio/mpeg", "flac": "audio/flac", "opus": "audio/ogg"}
        mime = mime_map.get(fmt, "audio/mpeg")
        extra_tags = _parse_tags(tags)
        final_results: list[ui.SavedResult] = []
        for idx_r, sr in enumerate(saved_results):
            sub_dir = str(getattr(sr, "subfolder", "") or "")
            fname = str(getattr(sr, "filename", "") or "")
            cur_path = os.path.join(output_dir, sub_dir, fname) if sub_dir else os.path.join(output_dir, fname)
            if link_to_project and save_to_project_dir and target and target.get("linked") and idx_r == 0 and os.path.isfile(cur_path):
                target_dir = os.path.join(output_dir, str(target["rel_dir"]))
                os.makedirs(target_dir, exist_ok=True)
                clean_name = _unique_filename(target_dir, str(target["filename_stem"]), fmt)
                clean_path = os.path.join(target_dir, clean_name)
                if os.path.abspath(cur_path) != os.path.abspath(clean_path):
                    os.replace(cur_path, clean_path)
                    cur_path = clean_path
                    fname = clean_name
                    sub_dir = str(target["rel_dir"]).replace("\\", "/")
            final_results.append(ui.SavedResult(fname, sub_dir, io.FolderType.output))

            asset_id = _register_asset(cur_path, fname, mime, extra_tags=extra_tags)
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
                    print(f"[waxa-tools] attach audio to project failed: {error}")

        audio_ui = ui.SavedAudios(final_results) if hasattr(ui, "SavedAudios") else {"audio": final_results}
        return io.NodeOutput(
            audio,
            project_name,
            ui=audio_ui,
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


_MEGAPIXEL_CHOICES = ["0 (原图)", "0.5M", "1M", "1.5M", "2M"]
_MEGAPIXEL_VALUES = {
    "0 (原图)": 0,
    "0": 0,
    "0.5M": 500_000,
    "1M": 1_000_000,
    "1.5M": 1_500_000,
    "2M": 2_000_000,
}
_IMAGE_CATEGORY_ORDER = ("character", "scene", "prop", "poster", "storyboard_ref", "style_ref")


def _parse_megapixels(label: str) -> int:
    return _MEGAPIXEL_VALUES.get(str(label or "").strip(), 0)


def _resize_to_megapixels(img: Image.Image, target_px: int) -> Image.Image:
    if target_px <= 0:
        return img
    w, h = img.size
    if w <= 0 or h <= 0 or (w * h) <= target_px:
        return img
    import math
    scale = math.sqrt(target_px / float(w * h))
    nw = max(2, int(round(w * scale / 2.0)) * 2)
    nh = max(2, int(round(h * scale / 2.0)) * 2)
    return img.resize((nw, nh), Image.Resampling.LANCZOS)


def _stitch_pil_images(imgs: list[Image.Image], target_px: int) -> Image.Image:
    """Stitch multiple PIL images into one balanced grid canvas and optionally resize to target_px."""
    import math

    if not imgs:
        return Image.new("RGB", (64, 64), (20, 20, 24))
    if len(imgs) == 1:
        return _resize_to_megapixels(imgs[0].convert("RGB"), target_px)

    n = len(imgs)
    cols = n if n <= 3 else math.ceil(math.sqrt(n))
    rows = math.ceil(n / cols)
    gap = 8
    cell_h = max(256, min(768, max(im.height for im in imgs)))

    row_canvases: list[Image.Image] = []
    for r in range(rows):
        chunk = imgs[r * cols : (r + 1) * cols]
        scaled: list[Image.Image] = []
        for im in chunk:
            rgb = im.convert("RGB")
            sw = max(2, int(round(rgb.width * (cell_h / max(1, rgb.height)))))
            scaled.append(rgb.resize((sw, cell_h), Image.Resampling.LANCZOS))
        rw = sum(im.width for im in scaled) + gap * max(0, len(scaled) - 1)
        rcanvas = Image.new("RGB", (rw, cell_h), (20, 20, 24))
        cx = 0
        for im in scaled:
            rcanvas.paste(im, (cx, 0))
            cx += im.width + gap
        row_canvases.append(rcanvas)

    total_w = max(rc.width for rc in row_canvases)
    total_h = sum(rc.height for rc in row_canvases) + gap * max(0, len(row_canvases) - 1)
    canvas = Image.new("RGB", (total_w, total_h), (20, 20, 24))
    cy = 0
    for rc in row_canvases:
        ox = (total_w - rc.width) // 2
        canvas.paste(rc, (ox, cy))
        cy += rc.height + gap
    return _resize_to_megapixels(canvas, target_px)


def _pil_to_tensor(img: Image.Image) -> Any:
    import torch

    rgb = img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.float32) / 255.0
    return torch.from_numpy(arr)[None, ...]


def _parse_selection_payload(selection_json: str, legacy_asset: str = "") -> tuple[list[dict[str, str]], dict[str, bool]]:
    selected: list[dict[str, str]] = []
    merge_cats: dict[str, bool] = {}
    raw = str(selection_json or "").strip()
    if raw and raw not in ("{}", "[]"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                raw_items = obj.get("selected") or []
                raw_merge = obj.get("merge_categories") or {}
                if isinstance(raw_merge, dict):
                    merge_cats = {str(k): bool(v) for k, v in raw_merge.items()}
                    if merge_cats.get("style") and not merge_cats.get("style_ref"):
                        merge_cats["style_ref"] = True
                    merge_cats.pop("style", None)
            elif isinstance(obj, list):
                raw_items = obj
            else:
                raw_items = []
            for it in raw_items:
                if isinstance(it, dict):
                    sid = str(it.get("id") or "").strip()
                    if sid:
                        it_type = str(it.get("type") or "style_ref").strip()
                        if it_type == "style":
                            it_type = "style_ref"
                        selected.append({
                            "id": sid,
                            "type": it_type,
                            "name": str(it.get("name") or "").strip(),
                        })
                elif isinstance(it, str) and it.strip():
                    selected.append({"id": it.strip(), "type": "style_ref", "name": ""})
        except Exception:  # noqa: BLE001
            selected = []
    if not selected and legacy_asset and legacy_asset != "<none>":
        selected.append({"id": legacy_asset, "type": "style_ref", "name": ""})
    return selected, merge_cats


ALL_ASSETS_PROJECT_CHOICE = "无项目（全部资产）"


def _load_project_options() -> list[str]:
    opts = [p for p in _project_options() if p != _studio_db().NEW_PROJECT_CHOICE]
    if ALL_ASSETS_PROJECT_CHOICE not in opts:
        opts.append(ALL_ASSETS_PROJECT_CHOICE)
    return opts or [ALL_ASSETS_PROJECT_CHOICE]


def _resolve_effective_project_name(db: Any, project_choice: str, project_override: str = "") -> tuple[str, str]:
    eff = str(project_override or "").strip() or str(project_choice or "").strip()
    if eff in {ALL_ASSETS_PROJECT_CHOICE, "__none__", "__all__"}:
        return eff, ""
    pid = db.parse_project_choice(eff)
    if pid:
        proj = db.get_project_full(pid)
        if proj and proj.get("title"):
            return eff, str(proj["title"])
    return eff, eff if eff and eff != "<none>" else ""


_MAX_REF_IMAGES = 9
_MAX_REF_AUDIOS = 4
_MAX_REF_VIDEOS = 2


class WaxaLoadProjectAsset(io.ComfyNode):
    """Load categorized project reference images (character/scene/prop/poster/storyboard_ref/style_ref) into fixed schema slots."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        proj_opts = _load_project_options()
        return io.Schema(
            node_id="WaxaLoadProjectAsset",
            display_name="Load Waxa Project Asset",
            category="Waxa Tools",
            description=(
                "Load categorized project reference images (character/scene/prop/poster/storyboard_ref/style_ref), "
                "with 9 ref_image slots, category stitching, megapixel resize, and drag-and-drop upload."
            ),
            search_aliases=["Load Project Asset", "Waxa Ref", "waxa load project asset"],
            inputs=[
                io.Combo.Input("project", options=proj_opts, default=proj_opts[0]),
                io.Combo.Input("max_megapixels", options=_MEGAPIXEL_CHOICES, default=_MEGAPIXEL_CHOICES[0]),
                io.String.Input("selection_json", default="{}"),
                io.String.Input("project_override", optional=True, force_input=True),
            ],
            outputs=[
                *[io.Image.Output(display_name=f"ref_image_{i}") for i in range(_MAX_REF_IMAGES)],
                io.String.Output(display_name="project_name"),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True

    @classmethod
    def execute(
        cls,
        project: str,
        max_megapixels: str = "0 (原图)",
        selection_json: str = "{}",
        project_override: str = "",
        asset: str = "",
    ) -> io.NodeOutput:
        from PIL import ImageOps

        db = _studio_db()
        eff_project, project_title = _resolve_effective_project_name(db, project, project_override)
        selected, merge_cats = _parse_selection_payload(selection_json, legacy_asset=asset)
        target_px = _parse_megapixels(max_megapixels)

        grouped: dict[str, list[dict[str, str]]] = {c: [] for c in _IMAGE_CATEGORY_ORDER}
        for item in selected:
            cat = item["type"] if item["type"] in grouped else "style_ref"
            grouped[cat].append(item)

        out_tensors: list[Any] = []
        for cat in _IMAGE_CATEGORY_ORDER:
            items = grouped[cat]
            if not items:
                continue
            loaded_pils: list[Image.Image] = []
            for item in items:
                info = db.resolve_studio_asset_media(eff_project, item["id"])
                media = info.get("media") or {}
                path = str(media.get("path") or "")
                if path and os.path.isfile(path) and media.get("kind", "image") == "image":
                    with Image.open(path) as img:
                        loaded_pils.append(ImageOps.exif_transpose(img).convert("RGB"))
            if merge_cats.get(cat) and loaded_pils:
                stitched = _stitch_pil_images(loaded_pils, target_px)
                out_tensors.append(_pil_to_tensor(stitched))
            else:
                for pil_img in loaded_pils:
                    out_tensors.append(_pil_to_tensor(_resize_to_megapixels(pil_img, target_px)))

        padded = (out_tensors[:_MAX_REF_IMAGES] + [None] * _MAX_REF_IMAGES)[:_MAX_REF_IMAGES]
        return io.NodeOutput(*padded, project_title)


class WaxaLoadProjectAudio(io.ComfyNode):
    """Load categorized project audio assets (voice_ref/dialogue/bgm/sfx) into fixed schema slots."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        proj_opts = _load_project_options()
        return io.Schema(
            node_id="WaxaLoadProjectAudio",
            display_name="Load Waxa Project Audio",
            category="Waxa Tools",
            description=(
                "Load categorized audio assets (voice_ref, dialogue, BGM, SFX) from a Waxa Studio project "
                "with 4 ref_audio slots and drag-and-drop upload."
            ),
            search_aliases=["Load Project Audio", "Waxa Audio", "Waxa Voice Ref", "waxa load project audio"],
            inputs=[
                io.Combo.Input("project", options=proj_opts, default=proj_opts[0]),
                io.String.Input("selection_json", default="{}"),
                io.String.Input("project_override", optional=True, force_input=True),
            ],
            outputs=[
                *[io.Audio.Output(display_name=f"ref_audio_{i}") for i in range(_MAX_REF_AUDIOS)],
                io.String.Output(display_name="project_name"),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True

    @classmethod
    def execute(
        cls,
        project: str,
        selection_json: str = "{}",
        project_override: str = "",
        asset: str = "",
    ) -> io.NodeOutput:
        import torch

        db = _studio_db()
        eff_project, project_title = _resolve_effective_project_name(db, project, project_override)
        selected, _ = _parse_selection_payload(selection_json, legacy_asset=asset)
        out_audios: list[Any] = []
        for item in selected:
            info = db.resolve_studio_asset_media(eff_project, item["id"])
            media = info.get("media") or {}
            path = str(media.get("path") or "")
            loaded = _load_audio_tensor(path) if path and os.path.isfile(path) else None
            if loaded is not None:
                out_audios.append(loaded)
            else:
                out_audios.append({"waveform": torch.zeros((1, 2, 44100), dtype=torch.float32), "sample_rate": 44100})
        padded = (out_audios[:_MAX_REF_AUDIOS] + [None] * _MAX_REF_AUDIOS)[:_MAX_REF_AUDIOS]
        return io.NodeOutput(*padded, project_title)


class WaxaLoadProjectVideo(io.ComfyNode):
    """Load project video reference assets into fixed schema slots (IMAGE frames + AUDIO + VIDEO)."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        proj_opts = _load_project_options()
        return io.Schema(
            node_id="WaxaLoadProjectVideo",
            display_name="Load Waxa Project Video",
            category="Waxa Tools",
            description=(
                "Load video reference assets from a Waxa Studio project: "
                "ref_video_0/1 (IMAGE frames at target_fps for MiniMax H3 ref_videos), "
                "ref_video_audio_0/1 (AUDIO soundtrack), and video_0/1 (VIDEO object)."
            ),
            search_aliases=["Load Project Video", "Waxa Video Ref", "waxa load project video"],
            inputs=[
                io.Combo.Input("project", options=proj_opts, default=proj_opts[0]),
                io.Int.Input(
                    "target_fps",
                    default=24,
                    min=0,
                    max=120,
                    step=1,
                    tooltip="Target FPS for ref_video_N IMAGE frames (24 for MiniMax H3; 0 = keep source FPS).",
                ),
                io.String.Input("selection_json", default="{}"),
                io.String.Input("project_override", optional=True, force_input=True),
            ],
            outputs=[
                *[io.Image.Output(display_name=f"ref_video_{i}") for i in range(_MAX_REF_VIDEOS)],
                *[io.Audio.Output(display_name=f"ref_video_audio_{i}") for i in range(_MAX_REF_VIDEOS)],
                *[io.Video.Output(display_name=f"video_{i}") for i in range(_MAX_REF_VIDEOS)],
                io.String.Output(display_name="project_name"),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs: Any) -> bool:
        return True

    @classmethod
    def execute(
        cls,
        project: str,
        target_fps: int = 24,
        selection_json: str = "{}",
        project_override: str = "",
    ) -> io.NodeOutput:
        import torch
        from comfy_api.latest import InputImpl

        db = _studio_db()
        eff_project, project_title = _resolve_effective_project_name(db, project, project_override)
        selected, _ = _parse_selection_payload(selection_json)
        out_frames: list[Any] = []
        out_audios: list[Any] = []
        out_videos: list[Any] = []
        for item in selected[:_MAX_REF_VIDEOS]:
            info = db.resolve_studio_asset_media(eff_project, item["id"])
            media = info.get("media") or {}
            path = str(media.get("path") or "")
            if path and os.path.isfile(path):
                vid_obj = InputImpl.VideoFromFile(path)
                out_videos.append(vid_obj)
                try:
                    comp = vid_obj.get_components()
                    frames = comp.images
                    src_fps = float(comp.frame_rate or 0)
                    if (
                        frames is not None
                        and target_fps > 0
                        and src_fps > 0
                        and abs(src_fps - float(target_fps)) > 0.5
                        and frames.shape[0] > 1
                    ):
                        duration = float(frames.shape[0]) / src_fps
                        new_count = max(1, int(round(duration * float(target_fps))))
                        idx = (
                            torch.linspace(0, frames.shape[0] - 1, steps=new_count)
                            .round()
                            .long()
                            .clamp(0, frames.shape[0] - 1)
                        )
                        frames = frames.index_select(0, idx)
                    out_frames.append(frames)
                    out_audios.append(comp.audio)
                except Exception:  # noqa: BLE001
                    out_frames.append(None)
                    out_audios.append(None)
        pad_frames = (out_frames + [None] * _MAX_REF_VIDEOS)[:_MAX_REF_VIDEOS]
        pad_audios = (out_audios + [None] * _MAX_REF_VIDEOS)[:_MAX_REF_VIDEOS]
        pad_videos = (out_videos + [None] * _MAX_REF_VIDEOS)[:_MAX_REF_VIDEOS]
        return io.NodeOutput(*pad_frames, *pad_audios, *pad_videos, project_title)


NODES = {
    "WaxaSaveImageToProject": WaxaSaveImageToProject,
    "WaxaSaveVideoToProject": WaxaSaveVideoToProject,
    "WaxaSaveAudioToProject": WaxaSaveAudioToProject,
    "WaxaLoadProjectAsset": WaxaLoadProjectAsset,
    "WaxaLoadProjectAudio": WaxaLoadProjectAudio,
    "WaxaLoadProjectVideo": WaxaLoadProjectVideo,
}

DISPLAY_NAMES = {
    "WaxaSaveImageToProject": "Save Image to Waxa Project",
    "WaxaSaveVideoToProject": "Save Video to Waxa Project",
    "WaxaSaveAudioToProject": "Save Audio to Waxa Project",
    "WaxaLoadProjectAsset": "Load Waxa Project Asset",
    "WaxaLoadProjectAudio": "Load Waxa Project Audio",
    "WaxaLoadProjectVideo": "Load Waxa Project Video",
}
