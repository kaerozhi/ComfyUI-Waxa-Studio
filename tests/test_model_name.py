# -*- coding: utf-8 -*-
"""Assert the pack turns every real model on this box into the intended save prefix.

Run with plain CPython from the pack folder: ``python test_model_name.py``.
``comfy_api`` is stubbed so the module imports outside ComfyUI.
"""
import importlib.util
import sys
import types
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]

# ---- stub comfy_api so the node module imports without ComfyUI -----------------
class _Any:
    def __init__(self, *args, **kwargs):
        pass


_io = types.SimpleNamespace(
    ComfyNode=object,
    Schema=_Any,
    String=types.SimpleNamespace(Input=_Any, Output=_Any),
    Combo=types.SimpleNamespace(Input=_Any),
)
_comfy_api = types.ModuleType("comfy_api")
_latest = types.ModuleType("comfy_api.latest")
_latest.io = _io
_comfy_api.latest = _latest
sys.modules["comfy_api"] = _comfy_api
sys.modules["comfy_api.latest"] = _latest

_spec = importlib.util.spec_from_file_location(
    "waxa_model_name", HERE / "nodes" / "model_name.py"
)
mne = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mne)

#: A pinned clock, so the expected strings never depend on the day the test runs.
NOW = datetime(2026, 10, 17, 14, 30, 0)


# (model path, expected name with shorten="yes", expected name with shorten="no")
CASES = [
    # -- Krea2: a name that is not the family name, so nothing is dropped --------
    ("Krea2\\pornmasterv2_Krea2_Turbo_Int8.safetensors",
     "pornmasterv2", "pornmasterv2_krea2_turbo"),
    ("Krea2\\pornmasterv31_Krea2_Turbo.safetensors",
     "pornmasterv31", "pornmasterv31_krea2_turbo"),
    ("Krea2\\krea2_raw_bf16.safetensors", "raw", "raw"),
    ("Krea2\\krea2_raw_int8_convrot.safetensors", "raw", "raw"),
    ("Krea2\\krea2_raw_int8_convrot_clean.safetensors", "raw", "raw"),
    ("Krea2\\krea2_turbo_bf16.safetensors", "turbo", "turbo"),
    ("Krea2\\kreamania_variant6.safetensors", "kreamania", "kreamania_variant6"),
    ("Krea2\\Moody-Krea-Mix-v5_convrot_int8.safetensors", "moody", "moody_krea_mix_v5"),
    ("Krea2\\Moody-Mix-premium_int8_convrot.safetensors", "moody", "moody_mix_premium"),
    ("Krea2\\Kreamania-v4.0-INT8-Convrot.safetensors", "kreamania", "kreamania_v4.0"),
    ("Krea2\\darkBeast30_BF16_INT8.safetensors", "dark", "dark_beast30"),
    ("Krea2\\Moody-Krea-Mix-v6_convrot_int8.safetensors.safetensors",
     "moody", "moody_krea_mix_v6"),
    # -- MinimaxH3: the family prefix repeats, so it is dropped ------------------
    ("MinimaxH3\\minimax_h3_fl2va_int8_convrot.safetensors", "fl2va", "fl2va"),
    ("MinimaxH3\\minimax_h3_fl2va_pruned_int8_convrot.safetensors",
     "fl2va", "fl2va_pruned"),
    ("MinimaxH3\\minimax_h3_ref2va_int8_convrot.safetensors", "ref2va", "ref2va"),
    ("MinimaxH3\\minimax_h3_ref2va_pruned_int8_convrot.safetensors",
     "ref2va", "ref2va_pruned"),
    ("MinimaxH3\\minimax_h3_hybrid_fl2va_ref2va_b25-49-bf16.safetensors",
     "hybrid", "hybrid_fl2va_ref2va_b25_49"),
    ("MinimaxH3\\Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors",
     "singularity", "singularity_ref2va_pruned_v1.3"),
    ("MinimaxH3\\minimax_music3_dit_int8_convrot.safetensors", "music3", "music3_dit"),
    ("MinimaxH3\\minimax_h3_fastvideo_vsa_datafree_1300step_4step_int8_convrot.safetensors",
     "fastvideo", "fastvideo_vsa_datafree_1300step_4step"),
    # -- QwenImage21: the dotted version in the folder name must still match -----
    # Only the two plain quantizations are the same model, so only they collapse to
    # "base"; turbo and viggle are genuinely different weights and keep their word.
    ("QwenImage21\\qwen_image_2.1_bf16.safetensors", "base", "base"),
    ("QwenImage21\\qwen_image_2.1_int8_convrot.safetensors", "base", "base"),
    ("QwenImage21\\qwen_image_2.1_turbo_int8_convrot.safetensors", "turbo", "turbo"),
    ("QwenImage21\\Qwen-Image-2.1-viggle-turbo-v0.3-6step-int8_convrot.safetensors",
     "viggle", "viggle_turbo_v0.3_6step"),
    # -- QwenImage: edit / branch numbers survive -------------------------------
    ("QwenImage\\qwen-image-2512-int8-ConvRot.safetensors", "2512", "2512"),
    ("QwenImage\\qwen_image_edit_2511_int8_convrot.safetensors", "edit", "edit_2511"),
    # -- SeedVR2: the size tag is the only differentiator -----------------------
    ("SeedVR2\\seedvr2_3b_int8_convrot.safetensors", "3b", "3b"),
    ("SeedVR2\\seedvr2_7b_int8_convrot.safetensors", "7b", "7b"),
    # -- assorted other folders --------------------------------------------------
    ("MelBand\\MelBandRoformer_fp16.safetensors", "roformer", "roformer"),
    ("PixelDiT\\pid_1.5_qwenimage_1024_to_4096_int8_convrot.safetensors",
     "pid", "pid_1.5_qwenimage_1024_to_4096"),
    ("acestep\\acestep_v1.5_xl_turbo_bf16.safetensors", "v1.5", "v1.5_xl_turbo"),
    # -- degenerate inputs -------------------------------------------------------
    ("", "base", "base"),
    ("bare.safetensors", "bare", "bare"),
]


def main() -> int:
    failures = 0
    print(f"{'MODEL':<58} | {'yes':<18} | {'no':<34} | verdict")
    print("-" * 130)
    for path, want_yes, want_no in CASES:
        # NodeOutput is opaque outside ComfyUI, so exercise the pure function.
        folder, name = mne.extract(path, "base")
        got_no = name
        got_yes = name
        if "_" in name and name != "base":
            got_yes = name.split("_", 1)[0]

        ok = got_yes == want_yes and got_no == want_no
        failures += 0 if ok else 1
        print(f"{path:<58} | {got_yes:<18} | {got_no:<34} | {'OK' if ok else 'FAIL'}")
        if not ok:
            print(f"{'':<58} | want {want_yes!r:<18} | want {want_no!r}")

    # ---- the prefix the node actually returns, with the clock pinned -----------
    print(f"\n{'PREFIX':<58} | expected")
    print("-" * 100)
    PREFIX_CASES = [
        ("Krea2\\pornmasterv31_Krea2_Turbo.safetensors", "yes", "",
         "Krea2/2026-10-17/pornmasterv31"),
        ("MinimaxH3\\minimax_h3_fl2va_pruned_int8_convrot.safetensors", "no", "",
         "MinimaxH3/2026-10-17/fl2va_pruned"),
        ("QwenImage21\\qwen_image_2.1_bf16.safetensors", "yes", "",
         "QwenImage21/2026-10-17/base"),
        ("SeedVR2\\seedvr2_3b_int8_convrot.safetensors", "yes", "",
         "SeedVR2/2026-10-17/3b"),
        # a strftime pattern
        ("Krea2\\pornmasterv31_Krea2_Turbo.safetensors", "yes", "%Y-%m",
         "Krea2/2026-10/pornmasterv31"),
        ("Krea2\\pornmasterv31_Krea2_Turbo.safetensors", "yes", "%Y-%m-%d_%H%M",
         "Krea2/2026-10-17_1430/pornmasterv31"),
        # a literal folder name, unchanged
        ("Krea2\\pornmasterv31_Krea2_Turbo.safetensors", "yes", "batch1",
         "Krea2/batch1/pornmasterv31"),
    ]
    for path, shorten, date_pattern, want in PREFIX_CASES:
        got = mne.build_prefix(path, shorten, "base", date_pattern, NOW)
        ok = got == want
        failures += 0 if ok else 1
        print(f"{got:<58} | {want}  {'OK' if ok else 'FAIL'}")

    # ---- invariants -----------------------------------------------------------
    prefix = mne.build_prefix("Krea2/pornmasterv31_Krea2_Turbo.safetensors", "yes", "base", "", NOW)
    # No trailing separator: SaveImage appends "_00001_" itself, so a separator here
    # would produce "pornmasterv31-_00001_.png".
    assert not prefix.endswith(("/", "_", "-")), prefix
    # Three components, so SaveImage creates two subfolders.
    assert prefix.count("/") == 2, prefix
    # The date defaults to YYYY-MM-DD.
    assert prefix.split("/")[1] == "2026-10-17", prefix
    # A malformed pattern must not raise.
    assert mne.render_date("%Q", NOW).startswith("2026"), mne.render_date("%Q", NOW)
    # The node id the schema declares has to match the one the pack registers.
    assert "WaxaModelNameExtractor" in mne.NODES

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
