// Separable Gaussian9, adapted from Jam3/glsl-fast-gaussian-blur/9.glsl.
// Fixed upstream revision: 5dbb6e97aa43d4be9369bdd88e835f47023c5e2a.
// https://github.com/Jam3/glsl-fast-gaussian-blur/blob/5dbb6e97aa43d4be9369bdd88e835f47023c5e2a/9.glsl
//
// The MIT License (MIT)
// Copyright (c) 2015 Jam3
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
//
// Five LINEAR samples implement the paired nine-tap kernel in each direction.
// Offsets stay in source texels; wider blur comes from the pyramid, never
// arbitrary offset scaling. H downsamples X only; V downsamples Y only.
// sRGB source and attachment views filter in linear light.
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var samp: sampler;

struct Axis { direction: vec2<f32>, _padding: vec2<f32> }
@group(0) @binding(2) var<uniform> axis: Axis;

struct VOut { @builtin(position) pos: vec4<f32>, @location(0) uv: vec2<f32> }

@vertex
fn vs_main(@builtin(vertex_index) i: u32) -> VOut {
    let x = f32(i32(i & 1u) * 4 - 1);
    let y = f32(i32(i >> 1u) * 4 - 1);
    var out: VOut;
    out.pos = vec4<f32>(x, y, 0.0, 1.0);
    out.uv = vec2<f32>(x * 0.5 + 0.5, 0.5 - y * 0.5);
    return out;
}

fn tap(uv: vec2<f32>) -> vec3<f32> {
    // Each binding exposes one mip. Explicit LOD avoids derivative selection
    // when only one output dimension is reduced.
    return textureSampleLevel(src, samp, uv, 0.0).rgb;
}

@fragment
fn fs_main(in: VOut) -> @location(0) vec4<f32> {
    let step = axis.direction / vec2<f32>(textureDimensions(src));
    var rgb = tap(in.uv) * 0.2270270270;
    rgb += (tap(in.uv + step * 1.3846153846)
          + tap(in.uv - step * 1.3846153846)) * 0.3162162162;
    rgb += (tap(in.uv + step * 3.2307692308)
          + tap(in.uv - step * 3.2307692308)) * 0.0702702703;
    // Preserve the original opaque backdrop-mip alpha contract.
    return vec4<f32>(rgb, 1.0);
}
