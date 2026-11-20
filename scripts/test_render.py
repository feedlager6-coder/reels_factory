import sys
import time
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import load_config
from modules.renderer import crop_white_borders_if_needed, ensure_mask, render_reel
from modules.reviewer import review_video


def run_test_render(account_name: str = "acc1"):
    cfg = load_config()
    paths = cfg.get("paths", {})
    acc_cfg = cfg.get("accounts", {}).get(account_name, {})

    # 1. Circle path
    circle_dir = PROJECT_ROOT / paths.get("input_local", "data/input_local")
    circle_files = list(circle_dir.glob("*.mp4")) + list(circle_dir.glob("*.mov"))
    if not circle_files:
        print(f"❌ No circle video found in {circle_dir}")
        print("Please place a video file (e.g. test_circle.mp4) into data/input_local/")
        return None

    circle_path = circle_files[0]
    print(f"🟡 Using circle: {circle_path}")

    # 2. Check and crop white borders if needed
    circle_path = crop_white_borders_if_needed(circle_path)

    # 3. Background path
    bg_dir_rel = acc_cfg.get("bg_dir", f"assets/backgrounds/{account_name}")
    bg_dir = PROJECT_ROOT / bg_dir_rel
    bg_files = list(bg_dir.glob("*.mov")) + list(bg_dir.glob("*.mp4"))
    if not bg_files:
        print(f"❌ No background video found in {bg_dir}")
        return None

    bg_path = bg_files[0]
    print(f"🏖 Using background: {bg_path}")

    # 4. Banner alpha path
    banner_alpha = PROJECT_ROOT / paths.get("banner_alpha", "assets/banner_alpha.mov")
    if not banner_alpha.exists():
        print(f"❌ Banner alpha not found: {banner_alpha}")
        print("Please run scripts/prep_banner.py first!")
        return None

    print(f"🎬 Using alpha banner: {banner_alpha}")

    # 5. Music path
    music_dir = PROJECT_ROOT / paths.get("music_dir", "assets/music")
    music_files = list(music_dir.glob("*.mp3")) + list(music_dir.glob("*.wav"))
    if not music_files:
        print(f"❌ No music found in {music_dir}")
        return None

    music_path = music_files[0]
    print(f"🎵 Using music: {music_path}")

    # 6. Mask
    circle_size = acc_cfg.get("circle_size", 800)
    shape = acc_cfg.get("shape", "circle")
    corner_radius = acc_cfg.get("corner_radius", 120)
    masks_dir = PROJECT_ROOT / paths.get("masks_dir", "assets/masks")
    mask_path = masks_dir / f"mask_{shape}_{circle_size}_{corner_radius}.png"
    ensure_mask(mask_path, shape=shape, size=circle_size, radius=corner_radius)
    print(f"⚪ Mask ready: {mask_path}")

    # 7. Output path
    rendered_dir = PROJECT_ROOT / paths.get("rendered_dir", "data/rendered")
    rendered_dir.mkdir(parents=True, exist_ok=True)
    out_path = rendered_dir / f"test_reel_{int(time.time())}.mp4"

    # Profile parameters
    banner_y = acc_cfg.get("banner_y", 140)
    banner_scale = float(acc_cfg.get("banner_scale", 1.0))
    banner_x_offset = int(acc_cfg.get("banner_x_offset", 0))
    circle_y = acc_cfg.get("circle_y", 680)
    circle_x_offset = int(acc_cfg.get("circle_x_offset", 0))
    circle_border_px = int(acc_cfg.get("circle_border_px", 3))
    circle_shadow = bool(acc_cfg.get("circle_shadow", True))
    bg_dim = float(acc_cfg.get("bg_dim", 0.15))
    bg_blur = int(acc_cfg.get("bg_blur", 0))
    trim_start_silence = bool(acc_cfg.get("trim_start_silence", True))
    music_vol = float(acc_cfg.get("music_volume", 0.25))
    ducking_strength = int(acc_cfg.get("ducking_strength", 4))
    end_fade_video = float(acc_cfg.get("end_fade_video", 0.0))
    end_fade_audio = float(acc_cfg.get("end_fade_audio", 0.4))
    uniquify_enabled = bool(acc_cfg.get("uniquify_enabled", True))

    print(f"\n🚀 Starting FFmpeg Reel Render for profile [{account_name}]...")
    print(f"   Banner: y={banner_y}, scale={banner_scale}")
    print(f"   Circle: size={circle_size}, y={circle_y}, shape={shape}, border={circle_border_px}px, shadow={circle_shadow}")
    print(f"   Background: dim={bg_dim}, blur={bg_blur}")
    print(f"   Audio: music_vol={music_vol}, ducking={ducking_strength}:1, trim_silence={trim_start_silence}")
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
        end_fade_video=end_fade_video,
        end_fade_audio=end_fade_audio,
        uniquify_enabled=uniquify_enabled,
    )
    t_dur = time.time() - t0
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
