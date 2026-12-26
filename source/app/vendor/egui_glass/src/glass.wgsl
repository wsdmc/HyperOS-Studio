// Liquid Glass fragment shader. One instance = one rounded rect drawn as a
// full-viewport triangle; egui-wgpu sets the viewport to the callback rect.
// Fragment builtin(position) remains in full-framebuffer physical pixels,
// including the callback viewport origin. Rects, light and backdrop use that
// same space; neither a viewport offset nor a wallpaper UV belongs in p.
//
// The circular rounded-box SDF is adapted from sdfRRect in
// sdegenaar/liquid_glass_widgets, commit e98c0fd6bfcd0fb7f63f341b7af1f4df3a26286c.
// Copyright 2025, Tim Lehmann for whynotmake.it
// Copyright 2026, Sebastian Degenaar for pixel-innovations.com
// GGX correlated visibility and orthographic view convention are adapted from
// mrdoob/three.js, commit 43c5cf54f5c04d2e8a4aeb8d90c0e30f2da85462.
// Copyright (c) 2010-2026 three.js authors
// SPDX-License-Identifier: MIT
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

struct Uniforms {
    rect_min: vec2<f32>,
    rect_max: vec2<f32>,
    bd_min: vec2<f32>,     // where the full backdrop image is mapped on screen
    bd_max: vec2<f32>,
    tint: vec4<f32>,       // straight alpha
    radius: f32,
    blur: f32,             // blur radius in px
    refraction: f32,       // max edge displacement in px
    edge_width: f32,       // width of the lens zone in px
    chroma: f32,
    brightness: f32,
    saturation: f32,
    specular: f32,
    border: f32,
    shadow: f32,
    shadow_radius: f32,
    srgb_out: f32,
    light_surface: vec2<f32>, // scattering gain, half-intensity radius in pixels
    max_lod: f32,
    backdrop_scale: f32,
    corner_a: vec4<f32>,   // p, a, b, c   (smoothed corner, px, see renderer::corner_params)
    corner_b: vec4<f32>,   // d, r, theta3
    fill: vec4<f32>,       // colour shown where a sample falls outside the backdrop rect
    shadow_geo: vec4<f32>, // offset (down), spread, painter opacity
    point_light: vec4<f32>, // screen x/y, height above plane, neutral radiance
    viewer: vec4<f32>,      // screen x/y, height (0 = orthographic), GGX roughness
};

@group(0) @binding(0) var<uniform> u: Uniforms;
@group(0) @binding(1) var bd_tex: texture_2d<f32>;
@group(0) @binding(2) var bd_samp: sampler;

@vertex
fn vs_main(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    // Full-viewport triangle.
    let x = f32(i32(i & 1u) * 4 - 1);
    let y = f32(i32(i >> 1u) * 4 - 1);
    return vec4<f32>(x, y, 0.0, 1.0);
}

const CORNER_SEGMENTS: i32 = 18;

fn bezier(p0: vec2<f32>, p1: vec2<f32>, p2: vec2<f32>, p3: vec2<f32>, t: f32) -> vec2<f32> {
    let u = 1.0 - t;
    return u * u * u * p0 + 3.0 * u * u * t * p1 + 3.0 * u * t * t * p2 + t * t * t * p3;
}

// Point `i` (0..=18) of the smoothed corner polyline in the corner's local
// frame: x along the edge away from the corner, y inward from the edge.
fn corner_point(i: i32) -> vec2<f32> {
    let p = u.corner_a.x;
    let a = u.corner_a.y;
    let b = u.corner_a.z;
    let c = u.corner_a.w;
    let d = u.corner_b.x;
    let r = u.corner_b.y;
    let theta3 = u.corner_b.z;
    let p3 = vec2<f32>(p - a - b - c, d);
    if (i <= 6) {
        return bezier(vec2<f32>(p, 0.0), vec2<f32>(p - a, 0.0), vec2<f32>(p - a - b, 0.0), p3, f32(i) / 6.0);
    } else if (i <= 12) {
        // Arc around (r, r) from theta3 to its mirror across the diagonal, clockwise.
        let theta = theta3 - (4.71238898 + 2.0 * theta3) * f32(i - 6) / 6.0;
        return vec2<f32>(r, r) + r * vec2<f32>(cos(theta), sin(theta));
    }
    return bezier(p3.yx, vec2<f32>(0.0, p - a - b), vec2<f32>(0.0, p - a), vec2<f32>(0.0, p), f32(i - 12) / 6.0);
}

fn seg_dist(q: vec2<f32>, a: vec2<f32>, b: vec2<f32>) -> f32 {
    let pa = q - a;
    let ba = b - a;
    let h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-6), 0.0, 1.0);
    return length(pa - ba * h);
}

// Signed distance to a box with smoothed (continuous) corners, negative inside.
// Folded into one quadrant; the boundary there is: top edge, corner curve,
// right edge, walked clockwise so the inside is on the right of each segment.
// Segments of (almost) zero length are skipped: their cross product is pure
// float noise, and a neighbouring segment's endpoint yields the same distance.
struct Nearest { dist: f32, cross: f32 }

fn consider(q: vec2<f32>, a: vec2<f32>, b: vec2<f32>, n: Nearest) -> Nearest {
    let ba = b - a;
    if (dot(ba, ba) < 1e-4) {
        return n;
    }
    let d = seg_dist(q, a, b);
    if (d < n.dist) {
        return Nearest(d, ba.x * (q - a).y - ba.y * (q - a).x);
    }
    return n;
}

// Exact circular rounded-box distance, including straight edges, deep interior
// and corner exterior. Lighting and coverage share this geometry when smoothing
// is zero; a six-chord approximation of a circle must not define its mask.
fn sd_round_box(pos: vec2<f32>, half: vec2<f32>, radius: f32) -> f32 {
    let r = clamp(radius, 0.0, min(half.x, half.y));
    let q = abs(pos) - half + vec2<f32>(r);
    return length(max(q, vec2<f32>(0.0))) + min(max(q.x, q.y), 0.0) - r;
}

fn sd_smooth_box(pos: vec2<f32>, half: vec2<f32>) -> f32 {
    // corner_b.w is uniform over the draw: the circular path avoids the entire
    // Bezier/polyline walk for ordinary panes, buttons and capsules.
    if (u.corner_b.w < 0.5) {
        return sd_round_box(pos, half, u.corner_b.y);
    }
    let q = abs(pos);
    let p = u.corner_a.x;
    var n = Nearest(1e9, 0.0);
    var a = vec2<f32>(0.0, half.y);
    var b = vec2<f32>(half.x - p, half.y);
    n = consider(q, a, b, n);
    a = b;
    for (var i = 1; i <= CORNER_SEGMENTS; i++) {
        let l = corner_point(i);
        b = vec2<f32>(half.x - l.x, half.y - l.y);
        n = consider(q, a, b, n);
        a = b;
    }
    n = consider(q, a, vec2<f32>(half.x, 0.0), n);
    return select(n.dist, -n.dist, n.cross < 0.0);
}

// Exact outward gradient for sd_round_box. For a continuous corner the caller
// retains the analytic span-based normal, avoiding polyline-refraction spokes.
// The medial axis is not differentiable; its direction is harmless in the flat
// interior because the bevel slope and lens displacement there are both zero.
fn rounded_normal(pos: vec2<f32>, half: vec2<f32>, r: f32) -> vec2<f32> {
    let q = abs(pos) - (half - vec2<f32>(r));
    let outside = max(q, vec2<f32>(0.0));
    let outside_squared = dot(outside, outside);
    var n: vec2<f32>;
    if (outside_squared > 1e-12) {
        n = outside * inverseSqrt(outside_squared);
    } else if (q.x > q.y) {
        n = vec2<f32>(1.0, 0.0);
    } else {
        n = vec2<f32>(0.0, 1.0);
    }
    let sgn = select(vec2<f32>(-1.0), vec2<f32>(1.0), pos >= vec2<f32>(0.0));
    return n * sgn;
}

// One backdrop tap at a screen position (px). Beyond the image it fades to the
// fill colour over the blur radius, so a blurred image edge stays smooth. A
// transparent fill means "nothing is outside" (the backdrop is the whole
// screen): clamp to the edge instead of fading.
fn tap(p: vec2<f32>, lod: f32) -> vec3<f32> {
    let uv = (p - u.bd_min) / (u.bd_max - u.bd_min);
    let edge = min(min(p.x - u.bd_min.x, u.bd_max.x - p.x), min(p.y - u.bd_min.y, u.bd_max.y - p.y));
    let r = max(u.blur * 0.5, 0.5);
    let inside = select(smoothstep(-r, r, edge), 1.0, u.fill.a < 0.001);
    return mix(u.fill.rgb, textureSampleLevel(bd_tex, bd_samp, uv, lod).rgb, inside);
}

fn sample_backdrop(p: vec2<f32>, lod: f32) -> vec3<f32> {
    // Centre tap plus an 8-tap ring at half the blur radius on top of the
    // (already smooth) pyramid level: reads as a Gaussian without banding.
    let s = max(u.blur, 0.0) * 0.5;
    var sum = tap(p, lod) * 2.0;
    for (var i = 0; i < 8; i++) {
        let a = f32(i) * 0.7853982 + 0.3927;
        sum += tap(p + s * vec2<f32>(cos(a), sin(a)), lod);
    }
    return sum / 10.0;
}

fn srgb_to_linear(c: vec3<f32>) -> vec3<f32> {
    let lo = c / 12.92;
    let hi = pow((c + 0.055) / 1.055, vec3<f32>(2.4));
    return select(hi, lo, c <= vec3<f32>(0.04045));
}

fn linear_to_srgb(c: vec3<f32>) -> vec3<f32> {
    let safe = max(c, vec3<f32>(0.0));
    return select(1.055 * pow(safe, vec3<f32>(1.0 / 2.4)) - 0.055, safe * 12.92, safe <= vec3<f32>(0.0031308));
}

// Point-source radiance and irradiance in the same framebuffer space as p.
// On the plane, inverse-square attenuation times the projected cosine is
// h^3 / (h^2 + rho^2)^(3/2): h / distance^3, referenced to the value below
// the light. It remains smooth across the whole plate, with no bevel gate.
struct PointLight { direction: vec3<f32>, radiance: f32, irradiance: f32 }

fn point_light_at(p: vec2<f32>) -> PointLight {
    let to_light = vec3<f32>(u.point_light.xy - p, u.point_light.z);
    let distance_squared = max(dot(to_light, to_light), 1.0);
    let light = to_light * inverseSqrt(distance_squared);
    let attenuation = u.point_light.z * u.point_light.z / distance_squared;
    var radiance = attenuation * u.point_light.w;
    var irradiance = radiance * light.z;
    if (u.light_surface.y > 0.0) {
        // Independently tune the frosted plate's optical spread, without
        // changing the incident direction used by the bevel. This normalized
        // point-source profile is exactly half its peak at rho = radius.
        // It has an infinite smooth tail, so no circular or rectangular gate
        // is introduced. The one rounded SDF still defines all coverage.
        let lateral = to_light.xy;
        let radius_squared = max(u.light_surface.y * u.light_surface.y, 1.0);
        let profile = 1.0 / (1.0 + 0.587401052 * dot(lateral, lateral) / radius_squared);
        irradiance = u.point_light.w * profile * sqrt(profile);
        // The user-facing range controls the reflected rim as well as the
        // frosted surface. Incident direction still uses the actual height.
        radiance = irradiance;
    }
    return PointLight(light, radiance, irradiance);
}

// Quintic interpolation has zero first and second derivatives at both ends.
// The bevel therefore joins the flat interior without an inset rectangular
// change in slope. The rounded SDF alone defines the plate's outer coverage.
fn bevel_profile(t: f32) -> f32 {
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0);
}

// Dielectric Cook-Torrance response: GGX, height-correlated Smith visibility
// and Schlick Fresnel (glass F0 = 0.04). The small bevel reflection is separate
// from light scattered by the frosted plate; this is not traced-ray optics.
fn glass_reflection(p: vec2<f32>, outward: vec2<f32>, bevel: f32, source: PointLight) -> f32 {
    // Rounded-section normal with a finite maximum slope of four. Unlike a
    // clamped slope, this remains smooth throughout the bevel transition.
    let normal = normalize(vec3<f32>(outward * bevel, sqrt(max(1.0 - bevel * bevel, 0.0) + 0.0625)));
    let light = source.direction;
    // A screen surface has an orthographic viewer. A finite off-centre viewer
    // pulls the flat specular peak toward viewer.xy by height/(height+view_z),
    // which is a real reflection effect but contradicts a cursor-centred light.
    var view = vec3<f32>(0.0, 0.0, 1.0);
    if (u.viewer.z > 0.0) {
        view = normalize(vec3<f32>(u.viewer.xy - p, u.viewer.z));
    }
    let halfway = normalize(light + view);
    let nl = max(dot(normal, light), 0.0);
    let nv = max(dot(normal, view), 0.0);
    let nh = max(dot(normal, halfway), 0.0);
    let vh = max(dot(view, halfway), 0.0);
    let alpha = u.viewer.w * u.viewer.w;
    let alpha2 = alpha * alpha;
    // ||N x H||^2 = 1 - (N.H)^2 avoids cancellation at a sharp highlight.
    // alpha >= 0.08^2 makes the denominator strictly positive in f32. A fixed
    // 1e-5 floor on pi*denominator^2 inverted peaks below roughness ~0.2055.
    let normal_cross_half = cross(normal, halfway);
    let denominator = dot(normal_cross_half, normal_cross_half) + alpha2 * nh * nh;
    let ggx = alpha / denominator;
    let distribution = ggx * ggx / 3.14159265;
    let lambda_v = nl * sqrt(alpha2 + (1.0 - alpha2) * nv * nv);
    let lambda_l = nv * sqrt(alpha2 + (1.0 - alpha2) * nl * nl);
    let visibility = 0.5 / max(lambda_v + lambda_l, 1e-7);
    let fresnel = 0.04 + 0.96 * pow(1.0 - vh, 5.0);
    // visibility already contains G/(4*N.L*N.V).
    let specular_brdf = distribution * visibility * fresnel;
    // Smooth exposure bounds the narrow low-roughness lobe without a hard
    // saturated patch. Apply source radiance afterwards so a fading light
    // fades the reflection at every roughness, including the aligned peak.
    let exposed_brdf = 0.04 * specular_brdf / (0.04 + specular_brdf);
    return exposed_brdf * nl * source.radiance * u.specular * bevel;
}

@fragment
fn fs_main(@builtin(position) frag: vec4<f32>) -> @location(0) vec4<f32> {
    let p = frag.xy;
    let center = (u.rect_min + u.rect_max) * 0.5;
    let half = (u.rect_max - u.rect_min) * 0.5;
    let d = sd_smooth_box(p - center, half);
    let mask = 1.0 - smoothstep(-0.5, 0.5, d);

    // Shadow (outside the shape only): the shape pushed down and grown by the spread.
    let sh_off = vec2<f32>(0.0, u.shadow_geo.x);
    let ds = sd_smooth_box(p - center - sh_off, half) - u.shadow_geo.y;
    let sh_t = 1.0 - smoothstep(-u.shadow_radius * 0.25, u.shadow_radius, ds);
    let shadow = u.shadow * sh_t * sh_t * (1.0 - mask); // quadratic tail: soft, mostly near the edge

    if (mask <= 0.0 && shadow <= 0.0) {
        discard;
    }

    // Ordinary panes use the exact SDF radius for both coverage and normal.
    // Continuous corners retain their smooth analytic span normal.
    let normal_radius = select(u.corner_b.y, u.corner_a.x, u.corner_b.w > 0.5);
    let n = rounded_normal(p - center, half, min(normal_radius, min(half.x, half.y)));

    // Lens and reflection share a smooth bevel onset: 0 deep inside, 1 at
    // the edge. Broad illumination does not depend on either profile.
    let t = clamp((d + u.edge_width) / max(u.edge_width, 1.0), 0.0, 1.0);
    let bevel = bevel_profile(t);
    let lens = 1.0 - sqrt(max(1.0 - bevel * bevel, 0.0));
    let disp = n * u.refraction * lens;

    let lod = clamp(log2(max(u.blur * u.backdrop_scale * 0.5, 1.0)), 0.0, u.max_lod);
    var col: vec3<f32>;
    if (u.chroma > 0.001) {
        let k = u.chroma * 0.5;
        col = vec3<f32>(
            sample_backdrop(p + disp * (1.0 + k), lod).r,
            sample_backdrop(p + disp, lod).g,
            sample_backdrop(p + disp * (1.0 - k), lod).b,
        );
    } else {
        col = sample_backdrop(p + disp, lod);
    }

    // Vibrancy: saturation + brightness, then tint.
    let lum = dot(col, vec3<f32>(0.2126, 0.7152, 0.0722));
    col = mix(vec3<f32>(lum), col, u.saturation) * u.brightness;
    col = mix(col, u.tint.rgb, u.tint.a);

    let source = point_light_at(p);
    let ndl = dot(n, source.direction.xy);
    let illumination = source.irradiance * u.light_surface.x;
    let reflection = glass_reflection(p, n, bevel, source);
    col = linear_to_srgb(srgb_to_linear(clamp(col, vec3<f32>(0.0), vec3<f32>(1.0))) + vec3<f32>(illumination + reflection));
    // A faint dark contour at the very edge reads as the plate's thickness and is what
    // separates glass from a white page (iOS shows no drop shadow there); a bit
    // stronger on the unlit side.
    let lit_direction = max(ndl, 0.0) * min(source.radiance, 1.0);
    col *= 1.0 - 0.6 * u.border * pow(bevel, 8.0) * (0.6 + 0.4 * (1.0 - lit_direction));

    // Hairline inner border, a little brighter on the lit side.
    let ring = 1.0 - smoothstep(0.0, 1.2, abs(d + 0.7));
    // The baseline hairline is ambient material; only its lit portion follows
    // the point source, including distance falloff and enter/exit radiance.
    let ring_a = u.border * ring * (0.32 + source.radiance * (0.4 * max(ndl, 0.0) + 0.18 * max(-ndl, 0.0)));
    col = mix(col, vec3<f32>(1.0), ring_a);

    col = clamp(col, vec3<f32>(0.0), vec3<f32>(1.0));
    if (u.srgb_out > 0.5) {
        col = srgb_to_linear(col);
    }

    // All glass colour, including full-plate illumination and bevel reflection,
    // is clipped by the rounded SDF coverage before premultiplied blending.
    // The callback's rectangular viewport/scissor only limits raster work.
    // The outside shadow contributes alpha with zero RGB, never highlight RGB.
    let alpha = mask + shadow;
    return vec4<f32>(col * mask, alpha) * u.shadow_geo.z;
}
