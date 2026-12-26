"""Resource selection and geometry guard regressions for the optional ring patch."""
import io
import unittest

from PIL import Image

from patch_ring import encode_bitmap, resource_entries, thin_image, validate_current


class Selection(unittest.TestCase):
    def test_obfuscated_zip_paths(self):
        dump = """    resource 0x7f081234 drawable/finger_circle_image_normal
      () (file) res/a/x.png type=PNG
      (440dpi) (file) res/b/y.png type=PNG
    resource 0x7f085678 drawable/other
      () (file) res/a/z.png type=PNG
"""
        self.assertEqual(resource_entries(dump, "finger_circle_image_normal", 440),
                         ["res/a/x.png", "res/b/y.png"])

    def test_shared_image_rejected(self):
        dump = """    resource 0x7f081234 drawable/finger_circle_image_normal
      () (file) res/a/x.png type=PNG
      (440dpi) (file) res/b/y.png type=PNG
    resource 0x7f085678 drawable/other
      () (file) res/a/x.png type=PNG
"""
        with self.assertRaisesRegex(ValueError, "shared"):
            resource_entries(dump, "finger_circle_image_normal", 440)

    def test_new_density_requires_review(self):
        dump = """    resource 0x7f081234 drawable/finger_circle_image_normal
      () (file) res/a/x.png type=PNG
      (480dpi) (file) res/b/y.png type=PNG
"""
        with self.assertRaisesRegex(ValueError, "DPI"):
            resource_entries(dump, "finger_circle_image_normal", 440)

    def test_ambiguous_resource_rejected(self):
        dump = """    resource 0x7f081234 drawable/finger_circle_image_normal
      () (file) res/a/x.png type=PNG
      (440dpi) (file) res/b/y.png type=PNG
"""
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            resource_entries(dump + dump, "finger_circle_image_normal", 440)

    def test_wrong_canvas_rejected(self):
        spec = {"width": 158, "height": 158}
        with self.assertRaisesRegex(ValueError, "canvas"):
            thin_image(Image.new("RGBA", (150, 150)), spec)

    def test_source_target_configuration_order(self):
        dump = """    resource 0x7f081234 drawable/finger_circle_image_normal
      (440dpi) (file) res/a/dense.webp
      () (file) res/z/default.webp
"""
        self.assertEqual(resource_entries(dump, "finger_circle_image_normal", 440),
                         ["res/z/default.webp", "res/a/dense.webp"])

    def test_source_target_renaming_cannot_swap_density_pair(self):
        source = """    resource 0x7f081234 drawable/finger_circle_image_normal
      (440dpi) (file) res/a/official.png
      () (file) res/z/official.png
"""
        target = """    resource 0x7f089876 drawable/finger_circle_image_normal
      () (file) res/a/current.png
      (440dpi) (file) res/z/current.png
"""
        pairs = list(zip(resource_entries(target, "finger_circle_image_normal", 440),
                         resource_entries(source, "finger_circle_image_normal", 440)))
        self.assertEqual(pairs, [("res/a/current.png", "res/z/official.png"),
                                 ("res/z/current.png", "res/a/official.png")])

    def test_lossless_webp_keeps_transparent_rgb(self):
        image = Image.new("RGBA", (3, 2), (119, 44, 210, 0))
        image.putpixel((1, 1), (179, 180, 182, 128))
        encoded = encode_bitmap(image, "WEBP")
        with Image.open(io.BytesIO(encoded)) as result:
            self.assertEqual(result.convert("RGBA").tobytes(), image.tobytes())

    def test_current_outer_edge_change_is_rejected(self):
        source = Image.new("RGBA", (8, 8))
        source.putpixel((0, 4), (255, 255, 255, 128))
        current = source.copy()
        current.putpixel((0, 4), (255, 255, 255, 64))
        with self.assertRaisesRegex(ValueError, "outer-edge"):
            validate_current(source, current, {"outer_diameter": 8})

    def test_prior_inner_alpha_removal_is_accepted(self):
        source = Image.new("RGBA", (8, 8))
        source.putpixel((0, 4), (255, 255, 255, 128))
        source.putpixel((7, 4), (255, 255, 255, 128))
        source.putpixel((2, 4), (255, 255, 255, 128))
        current = source.copy()
        current.putpixel((2, 4), (255, 255, 255, 0))
        validate_current(source, current, {"outer_diameter": 8})


if __name__ == "__main__":
    unittest.main()
