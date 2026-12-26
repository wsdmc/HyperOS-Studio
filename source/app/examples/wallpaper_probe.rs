//! Development-only decoder probe; not included in the portable runtime.
#![allow(dead_code)]
#[path = "../src/media.rs"] mod media;
#[path = "../src/mpkg.rs"] mod mpkg;

use std::path::PathBuf;
use std::time::{Duration, Instant};

fn main() -> Result<(), String> {
    let mut args = std::env::args_os().skip(1);
    let path = PathBuf::from(args.next().ok_or("Provide wallpaper file and result directory")?);
    let output = PathBuf::from(args.next().ok_or("Provide result directory")?);
    std::fs::create_dir_all(&output).map_err(|e| e.to_string())?;
    let started = Instant::now();
    let mut video = media::VideoWallpaper::open(&path)?;
    let mut captures = 0;
    let mut first_pixels = None;
    let mut changed = false;
    let mut first_marker = None;
    let mut final_status;
    loop {
        final_status = video.status();
        if let Some(error) = &final_status.error { return Err(error.clone()); }
        if let Some(frame) = video.poll_latest() {
            if let Some(first) = &first_pixels { changed |= first != &frame.pixels; }
            else {
                first_marker = Some(serde_json::json!({
                    "top_left_rgb": frame.pixels[20 * frame.size[0] + 20].to_array(),
                    "bottom_left_rgb": frame.pixels[(frame.size[1] - 20) * frame.size[0] + 20].to_array(),
                }));
                first_pixels = Some(frame.pixels.clone());
            }
            if captures < 3 && (captures == 0 || changed) {
                let mut rgba = Vec::with_capacity(frame.pixels.len() * 4);
                for pixel in &frame.pixels { rgba.extend_from_slice(&pixel.to_array()); }
                image::save_buffer(output.join(format!("frame-{captures}.png")), &rgba, frame.size[0] as u32, frame.size[1] as u32, image::ColorType::Rgba8).map_err(|e| e.to_string())?;
                captures += 1;
            }
        }
        if changed && final_status.loops >= 1 { break; }
        if started.elapsed() > Duration::from_secs(15) { return Err("No changing frames or looping within 15 seconds".into()); }
        std::thread::sleep(Duration::from_millis(20));
    }
    video.set_paused(true);
    std::thread::sleep(Duration::from_millis(200));
    let paused_frames = video.status().frames;
    std::thread::sleep(Duration::from_millis(400));
    let paused = video.status().frames == paused_frames;
    video.set_paused(false);
    let resumed_at = Instant::now();
    while video.status().frames == paused_frames && resumed_at.elapsed() < Duration::from_secs(3) { std::thread::sleep(Duration::from_millis(20)); }
    let resumed = video.status().frames > paused_frames;
    video.close();
    let result = serde_json::json!({"source":path,"status":final_status,"changing_frames":changed,
        "loop_observed":true,"paused_without_frames":paused,"resumed_with_frames":resumed,"markers":first_marker,
        "seconds":started.elapsed().as_secs_f64(),"captures":captures});
    std::fs::write(output.join("result.json"), serde_json::to_vec_pretty(&result).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    println!("{}",serde_json::to_string_pretty(&result).map_err(|e| e.to_string())?);
    if !paused || !resumed { return Err("Pause/resume verification failed".into()); }
    Ok(())
}
