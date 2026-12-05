import sys
import time
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import (
    get_available_backgrounds,
    get_available_music,
    load_config,
)
from modules.renderer import crop_white_borders_if_needed, ensure_mask, render_reel
from modules.reviewer import review_video
from modules.studio_ui import cleanup_old_test_renders, get_test_circle_path


def run_test_render(account_name: str = "acc1"):
    cfg = load_config()
    paths = cfg.get("paths", {})
    acc_cfg = cfg.get("accounts", {}).get(account_name, {})

    # 1. Circle path via get_test_circle_path (supports fallback to assets/samples/test_circle.mp4)
    circle_path = get_test_circle_path()
    sample_file = PROJECT_ROOT / "assets" / "samples" / "test_circle.mp4"
    if not circle_path.exists():
        if sample_file.exists():
            circle_path = sample_file
        else:
            print(f"❌ No circle video found: {circle_path}")
            return None

    print(f"🟡 Using circle: {circle_path}")

    # 2. Check and crop white borders if needed (use studio_cache temp dir and clean up)
    orig_circle_path = circle_path
    cropped_temp_path = None
    cache_temp_dir = PROJECT_ROOT / "data" / "studio_cache"
    cache_temp_dir.mkdir(parents=True, exist_ok=True)
    circle_path = crop_white_borders_if_needed(circle_path, temp_dir=cache_temp_dir)
    if circle_path != orig_circle_path:
        cropped_temp_path = circle_path

    try:
        # 3. Background path via get_available_backgrounds (filters out hidden_assets)
        bg_candidates = get_available_backgrounds(account_name, cfg)
        if not bg_candidates:
            print(f"❌ No background video found for account {account_name}")
            return None

        pref_bg = str(acc_cfg.get("preferred_bg") or "").strip()
        bg_path = next((p for p in bg_candidates if p.name == pref_bg), None) if pref_bg else None
        if bg_path is None:
            bg_path = bg_candidates[0]
        print(f"🏖 Using background: {bg_path}")

        # 4. Banner alpha / custom banner path
        banner_alpha = None
        custom_b_str = str(paths.get("banner_custom") or "").strip()
        if custom_b_str:
            cand_custom = Path(custom_b_str) if Path(custom_b_str).is_absolute() else (PROJECT_ROOT / custom_b_str)
            if cand_custom.exists():
                banner_alpha = cand_custom
        if banner_alpha is None:
            banner_alpha = PROJECT_ROOT / "assets" / "banner_alpha.mov"
            if not banner_alpha.exists():
                cfg_banner = PROJECT_ROOT / paths.get("banner_alpha", "assets/banner_alpha.mov")
                if cfg_banner.exists():
                    banner_alpha = cfg_banner
                elif (PROJECT_ROOT / "data" / "banner_alpha.mov").exists():
                    banner_alpha = PROJECT_ROOT / "data" / "banner_alpha.mov"

        if not banner_alpha.exists():
            print(f"🎬 Banner alpha not found at {banner_alpha}. Preparing on the fly...")
            banner_green = PROJECT_ROOT / paths.get("banner_green", "assets/banner_green.mp4")
            if banner_green.exists():
                try:
                    from scripts.prep_banner import prep_banner
                    prep_banner(input_banner=banner_green, output_alpha=banner_alpha, test_frame=False, duration=14.0)
                except Exception as e:
                    print(f"❌ Failed to prepare banner on the fly: {e}")
                    return None
            else:
                print(f"❌ Source banner_green not found at {banner_green}")
                return None

        print(f"🎬 Using alpha banner: {banner_alpha}")

        # 5. Music path via get_available_music (filters out hidden_assets)
        music_mode = str(acc_cfg.get("music_mode") or "auto").lower()
        music_vol = float(acc_cfg.get("music_volume", 0.25))
        music_path = None

        if music_mode != "off" and music_vol > 0.0:
            music_candidates = get_available_music(cfg)
            if music_candidates:
                pref_mus = str(acc_cfg.get("preferred_music") or "").strip()
                music_path = next((m for m in music_candidates if m.name == pref_mus), None) if pref_mus else None
                if music_path is None:
                    music_path = music_candidates[0]
                print(f"🎵 Using music: {music_path} (volume={music_vol})")
            else:
                print("ℹ️ No music tracks found, rendering without music.")
                print(f"⚠️ No music files found; proceeding with voice audio only.")
        else:
            music_vol = 0.0
            print(f"🔇 Music disabled (mode={music_mode}, volume={music_vol}); rendering voice audio only.")

        # 6. Mask
        circle_size = int(acc_cfg.get("circle_size", 800))
        circle_size_even = circle_size - (circle_size % 2)
        shape = acc_cfg.get("shape", "circle")
        corner_radius = int(acc_cfg.get("corner_radius", 120))
        masks_dir = PROJECT_ROOT / paths.get("masks_dir", "assets/masks")
        mask_path = masks_dir / f"mask_{shape}_{circle_size_even}_{corner_radius}.png"
        ensure_mask(mask_path, shape=shape, size=circle_size_even, radius=corner_radius)
        print(f"⚪ Mask ready: {mask_path}")

        # 7. Output path & Volume protection cleanup
        rendered_dir = PROJECT_ROOT / paths.get("rendered_dir", "data/rendered")
        rendered_dir.mkdir(parents=True, exist_ok=True)
        cleanup_old_test_renders(rendered_dir, keep_count=3)
        out_path = rendered_dir / f"test_reel_{int(time.time())}.mp4"

        # Profile parameters
        banner_y = acc_cfg.get("banner_y", 0)
        banner_scale = float(acc_cfg.get("banner_scale", 1.0))
        banner_x_offset = int(acc_cfg.get("banner_x_offset", 0))
        circle_y = acc_cfg.get("circle_y", 680)
        circle_x_offset = int(acc_cfg.get("circle_x_offset", 0))
        circle_border_px = int(acc_cfg.get("circle_border_px", 3))
        circle_shadow = bool(acc_cfg.get("circle_shadow", True))
        bg_dim = float(acc_cfg.get("bg_dim", 0.15))
        bg_blur = int(acc_cfg.get("bg_blur", 0))
        trim_start_silence = bool(acc_cfg.get("trim_start_silence", False))
        music_start_offset = float(acc_cfg.get("music_start_offset", 0.0))
        auto_music_by_loudness = bool(acc_cfg.get("auto_music_by_loudness", False))
        loudness_threshold_db = float(acc_cfg.get("loudness_threshold_db", -28.0))
        ducking_strength = int(acc_cfg.get("ducking_strength", 4))
        end_fade_video = float(acc_cfg.get("end_fade_video", 0.0))
        end_fade_audio = float(acc_cfg.get("end_fade_audio", 0.4))
        uniquify_enabled = bool(acc_cfg.get("uniquify_enabled", True))
        mirror_circle = bool(acc_cfg.get("mirror_circle", False))

        print(f"\n🚀 Starting FFmpeg Reel Render for profile [{account_name}]...")
        print(f"   Banner: y={banner_y}, scale={banner_scale}, offset_x={banner_x_offset}")
        print(f"   Circle: size={circle_size}, y={circle_y}, offset_x={circle_x_offset}, shape={shape}, border={circle_border_px}px, shadow={circle_shadow}")
        print(f"   Background: dim={bg_dim}, blur={bg_blur}")
        print(f"   Audio: music_vol={music_vol}, offset={music_start_offset}s, auto_music={auto_music_by_loudness} (thresh={loudness_threshold_db}dB), ducking={ducking_strength}:1")
        print(f"   Fades: video_fade={end_fade_video}s, audio_fade={end_fade_audio}s")

        t0 = time.time()
        rendered = render_reel(
            circle_path=circle_path,
            bg_path=bg_path,
            banner_alpha_path=banner_alpha,
            music_path=music_path,
            output_path=out_path,
            mask_path=mask_path,
            banner_y=banner_y,
            banner_scale=banner_scale,
            banner_x_offset=banner_x_offset,
            circle_size=circle_size,
            circle_y=circle_y,
            circle_x_offset=circle_x_offset,
            shape=shape,
            corner_radius=corner_radius,
            circle_border_px=circle_border_px,
            circle_shadow=circle_shadow,
            bg_dim=bg_dim,
            bg_blur=bg_blur,
            trim_start_silence=trim_start_silence,
            music_volume=music_vol,
            ducking_strength=ducking_strength,
            music_start_offset=music_start_offset,
            auto_music_by_loudness=auto_music_by_loudness,
            loudness_threshold_db=loudness_threshold_db,
            end_fade_video=end_fade_video,
            end_fade_audio=end_fade_audio,
            uniquify_enabled=uniquify_enabled,
            mirror_circle=mirror_circle,
        )
    finally:
        if cropped_temp_path and cropped_temp_path != orig_circle_path:
            try:
                cropped_temp_path.unlink(missing_ok=True)
            except Exception:
                pass
    t_dur = time.time() - t0
    cleanup_old_test_renders(rendered_dir, keep_count=3)
    print(f"✅ Render finished in {t_dur:.1f}s: {rendered}")

    # 8. Run Reviewer QA
    print("\n🔍 Running Reviewer QA checks...")
    qa_result = review_video(rendered)
    print("=" * 50)
    print(f"QA Status:  {qa_result['status']}")
    print(f"QA Passed:  {qa_result['passed']}")
    print(f"QA Reason:  {qa_result['reason']}")
    print(f"Caption:    {qa_result.get('caption')}")
    print("=" * 50)

    print(f"\n🎉 Test Reel ready for inspection:\n👉 {rendered.resolve()}")
    return rendered


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else "acc1"
    run_test_render(acc)
