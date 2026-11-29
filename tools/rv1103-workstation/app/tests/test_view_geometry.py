import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from view_geometry import native_to_view, view_to_native, rotated_shape, rotate_image, rgb_size
from PIL import Image


class ViewGeometryTests(unittest.TestCase):
    def test_mirrored_all_zones_round_trip_and_keep_original_indices(self):
        for rows,cols in ((8,8),(16,16),(32,32),(32,48)):
            for angle in (0,90,180,270):
                positions = set()
                for row in range(rows):
                    for col in range(cols):
                        view = native_to_view(row,col,rows,cols,angle,True)
                        self.assertEqual(view_to_native(*view,rows,cols,angle,True),(row,col))
                        positions.add(view)
                self.assertEqual(len(positions),rows*cols)

    def test_mirrored_tof_matches_rgb_at_every_shared_rotation(self):
        rgb = Image.new("RGB",(3,2))
        rgb.putdata([(i*30,i*20,10) for i in range(6)])
        tof = rgb.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        original_tof = tof.tobytes()
        for angle in (0,90,180,270):
            self.assertEqual(rotate_image(tof,angle,True).tobytes(),rotate_image(rgb,angle).tobytes())
            for row in range(2):
                for col in range(3):
                    vr,vc = native_to_view(row,col,2,3,angle,True)
                    self.assertEqual(rotate_image(tof,angle,True).getpixel((vc,vr)),tof.getpixel((col,row)))
        self.assertEqual(tof.tobytes(),original_tof)

    def test_horizontal_mirror_fixes_motion_without_changing_up_down(self):
        leftward_native = ((10,20),(10,19))
        before,after = [native_to_view(r,c,32,48,0,True) for r,c in leftward_native]
        self.assertGreater(after[1],before[1])
        self.assertEqual(after[0],before[0])
        up_before = native_to_view(10,20,32,48,0,True)
        up_after = native_to_view(9,20,32,48,0,True)
        self.assertLess(up_after[0],up_before[0])
        self.assertEqual(up_after[1],up_before[1])

    def test_all_zones_round_trip_for_all_modes_and_rotations(self):
        for rows, cols in ((8,8),(16,16),(32,32),(32,48)):
            for angle in (0,90,180,270):
                vr, vc = rotated_shape(rows, cols, angle)
                positions = set()
                for r in range(rows):
                    for c in range(cols):
                        view = native_to_view(r,c,rows,cols,angle)
                        self.assertTrue(0 <= view[0] < vr and 0 <= view[1] < vc)
                        self.assertEqual(view_to_native(*view,rows,cols,angle), (r,c))
                        positions.add(view)
                self.assertEqual(len(positions), rows*cols)

    def test_pixel_rotation_matches_zone_mapping(self):
        image = Image.new("RGB", (3,2))
        image.putdata([(i*30,0,0) for i in range(6)])
        for angle in (0,90,180,270):
            rotated = rotate_image(image,angle)
            for r in range(2):
                for c in range(3):
                    vr,vc = native_to_view(r,c,2,3,angle)
                    self.assertEqual(rotated.getpixel((vc,vr)),image.getpixel((c,r)))

    def test_rgb_scale_and_aspect_ratio(self):
        for angle in (0,90,180,270):
            h,w = rotated_shape(1296,2304,angle)
            for available in ((500,600),(1200,350),(350,1200)):
                target = rgb_size(2304,1296,angle,"适应窗口",available)
                self.assertLessEqual(target[0],available[0])
                self.assertLessEqual(target[1],available[1])
                self.assertAlmostEqual(target[0]/target[1],w/h,delta=0.01)
            self.assertEqual(rgb_size(2304,1296,angle,"1:2",(500,600)),(w//2,h//2))
            self.assertEqual(rgb_size(2304,1296,angle,"1:1",(500,600)),(w,h))


if __name__ == "__main__": unittest.main()
