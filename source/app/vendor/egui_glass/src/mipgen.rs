//! Shared backdrop pyramid built with fixed Gaussian9 horizontal/vertical passes.
//! Each direction downsamples only its own axis. sRGB views filter in linear
//! light; the glass shader retains its non-sRGB view over the resulting mips.

use wgpu::util::DeviceExt;

pub(crate) const FORMAT: wgpu::TextureFormat = wgpu::TextureFormat::Rgba8UnormSrgb;

/// A backdrop texture with its per-level render views and the sampling view.
pub(crate) struct Pyramid {
    pub texture: wgpu::Texture,
    pub size: [u32; 2],
    /// One view per mip level, for rendering into.
    pub mip_views: Vec<wgpu::TextureView>,
    /// Non-sRGB view over all levels; sampled by the glass shader as gamma bytes.
    pub sample_view: wgpu::TextureView,
    /// One scratch mip per destination level: destination width, source height.
    /// The views retain the scratch texture and are reused on live updates.
    scratch_views: Vec<wgpu::TextureView>,
    /// Horizontal source and vertical scratch bindings for each destination mip.
    bind_groups: Vec<[wgpu::BindGroup; 2]>,
}

impl Pyramid {
    pub fn mip_levels(&self) -> u32 {
        self.mip_views.len() as u32
    }
}

pub(crate) struct MipGen {
    pipeline: wgpu::RenderPipeline,
    layout: wgpu::BindGroupLayout,
    sampler: wgpu::Sampler,
    /// Separate immutable buffers prevent H and V from observing an overwritten
    /// uniform when both passes are encoded before a queue submission.
    axes: [wgpu::Buffer; 2],
}

impl MipGen {
    pub fn new(device: &wgpu::Device) -> Self {
        let shader = device.create_shader_module(wgpu::include_wgsl!("mipgen.wgsl"));
        let layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("egui_glass_mip"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Texture {
                        sample_type: wgpu::TextureSampleType::Float { filterable: true },
                        view_dimension: wgpu::TextureViewDimension::D2,
                        multisampled: false,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 1,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 2,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Uniform,
                        has_dynamic_offset: false,
                        min_binding_size: wgpu::BufferSize::new(16),
                    },
                    count: None,
                },
            ],
        });
        let pipeline_layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("egui_glass_mip"),
            bind_group_layouts: &[Some(&layout)],
            immediate_size: 0,
        });
        let pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("egui_glass_mip"),
            layout: Some(&pipeline_layout),
            vertex: wgpu::VertexState { module: &shader, entry_point: Some("vs_main"), buffers: &[], compilation_options: Default::default() },
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some("fs_main"),
                targets: &[Some(wgpu::ColorTargetState { format: FORMAT, blend: None, write_mask: wgpu::ColorWrites::ALL })],
                compilation_options: Default::default(),
            }),
            primitive: wgpu::PrimitiveState::default(),
            depth_stencil: None,
            multisample: wgpu::MultisampleState::default(),
            multiview_mask: None,
            cache: None,
        });
        let sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("egui_glass_mip"),
            address_mode_u: wgpu::AddressMode::ClampToEdge,
            address_mode_v: wgpu::AddressMode::ClampToEdge,
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            ..Default::default()
        });
        let axes = [[1.0_f32, 0.0, 0.0, 0.0], [0.0_f32, 1.0, 0.0, 0.0]].map(|axis| {
            device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: Some("egui_glass_gaussian_axis"),
                contents: bytemuck::cast_slice(&axis),
                usage: wgpu::BufferUsages::UNIFORM,
            })
        });
        Self { pipeline, layout, sampler, axes }
    }

    /// Creates a mip-mapped texture of `w` x `h` with the views and bind groups the blits need.
    pub fn create(&self, device: &wgpu::Device, w: u32, h: u32, extra_usage: wgpu::TextureUsages) -> Pyramid {
        assert!(w > 0 && h > 0, "backdrop pyramid dimensions must be nonzero");
        let mip_level_count = 32 - w.max(h).leading_zeros();
        let texture = device.create_texture(&wgpu::TextureDescriptor {
            label: Some("egui_glass_backdrop"),
            size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },
            mip_level_count,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: FORMAT,
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::TEXTURE_BINDING | extra_usage,
            view_formats: &[wgpu::TextureFormat::Rgba8Unorm],
        });
        let mip_views: Vec<_> = (0..mip_level_count)
            .map(|level| texture.create_view(&wgpu::TextureViewDescriptor { base_mip_level: level, mip_level_count: Some(1), ..Default::default() }))
            .collect();
        let scratch_views: Vec<_> = if mip_level_count > 1 {
            // A mip chain with this base size has precisely the intermediate
            // dimensions [(w >> level).max(1), (h >> (level - 1)).max(1)],
            // including odd sizes and one-pixel-wide/tall backdrops.
            let scratch = device.create_texture(&wgpu::TextureDescriptor {
                label: Some("egui_glass_gaussian_scratch"),
                size: wgpu::Extent3d { width: (w / 2).max(1), height: h, depth_or_array_layers: 1 },
                mip_level_count: mip_level_count - 1,
                sample_count: 1,
                dimension: wgpu::TextureDimension::D2,
                format: FORMAT,
                usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::TEXTURE_BINDING,
                view_formats: &[],
            });
            (0..mip_level_count - 1)
                .map(|level| scratch.create_view(&wgpu::TextureViewDescriptor {
                    base_mip_level: level, mip_level_count: Some(1), ..Default::default()
                }))
                .collect()
        } else {
            Vec::new()
        };
        let bind_group = |view: &wgpu::TextureView, axis: &wgpu::Buffer| {
            device.create_bind_group(&wgpu::BindGroupDescriptor {
                label: Some("egui_glass_gaussian_mip"),
                layout: &self.layout,
                entries: &[
                    wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::TextureView(view) },
                    wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::Sampler(&self.sampler) },
                    wgpu::BindGroupEntry { binding: 2, resource: axis.as_entire_binding() },
                ],
            })
        };
        let bind_groups = scratch_views.iter().enumerate().map(|(level, scratch)| {
            [bind_group(&mip_views[level], &self.axes[0]), bind_group(scratch, &self.axes[1])]
        }).collect();
        let sample_view = texture.create_view(&wgpu::TextureViewDescriptor { format: Some(wgpu::TextureFormat::Rgba8Unorm), ..Default::default() });
        Pyramid { texture, size: [w, h], mip_views, sample_view, scratch_views, bind_groups }
    }

    /// Fills levels 1.. from level 0 using two separable Gaussian passes per mip.
    /// All resources were allocated by `create`; repeated live updates allocate
    /// nothing here. Both the pyramid and scratch are always single-sampled,
    /// independently of the host glass renderer's MSAA setting.
    pub fn generate(&self, encoder: &mut wgpu::CommandEncoder, pyramid: &Pyramid) {
        for level in 1..pyramid.mip_views.len() {
            let targets = [&pyramid.scratch_views[level - 1], &pyramid.mip_views[level]];
            for (axis, view) in targets.into_iter().enumerate() {
                // Separate passes complete H before V samples it. Source and
                // destination never overlap, including 1xN and Nx1 textures.
                let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                    label: Some(if axis == 0 { "egui_glass_gaussian_horizontal" } else { "egui_glass_gaussian_vertical" }),
                    color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                        view,
                        depth_slice: None,
                        resolve_target: None,
                        ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::BLACK), store: wgpu::StoreOp::Store },
                    })],
                    ..Default::default()
                });
                pass.set_pipeline(&self.pipeline);
                pass.set_bind_group(0, &pyramid.bind_groups[level - 1][axis], &[]);
                pass.draw(0..3, 0..1);
            }
        }
    }
}
