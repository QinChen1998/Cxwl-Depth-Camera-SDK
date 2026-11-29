import unittest
from alignment import DEFAULTS, validate, edges, project, nearest_frame

def frame():
    return dict(rows=2, cols=2, distance_mm=[100,1000,100,1000], valid=[True]*4,
                snr=[20]*4, flags=1, warning_flags=0, config=dict(threshold=6), monotonic_ns=1000000000)

class AlignmentTests(unittest.TestCase):
    def test_edges_and_mirror_rotation(self):
        f=frame()
        self.assertEqual(edges(f),[(.5,0,.5,.5),(.5,.5,.5,1)])
        self.assertEqual(len(edges(f,90,True)),2)
        self.assertEqual(f['distance_mm'],[100,1000,100,1000])

    def test_invalid_and_warning_excluded(self):
        f=frame(); f['warning_flags']=8
        self.assertEqual(edges(f),[])
        f['warning_flags']=0; f['valid']=[False]*4
        self.assertEqual(edges(f),[])

    def test_projection_zoom_and_offsets(self):
        p=dict(DEFAULTS, offset_x=10, offset_y=-10)
        self.assertEqual(project((.5,.5,.5,.5),(1000,500),p),[600,200,600,200])
        self.assertEqual(project((.5,.5,.5,.5),(500,250),p),[300,100,300,100])
        p=dict(DEFAULTS,angle=90)
        xy=project((1,.5,1,.5),(100,100),p)
        self.assertAlmostEqual(xy[0],50); self.assertAlmostEqual(xy[1],100)

    def test_validation_and_time_gate(self):
        for key,value in [('scale_x',0),('angle',float('nan')),('opacity',2)]:
            with self.assertRaises(ValueError): validate(dict(DEFAULTS,**{key:value}))
        f=frame()
        self.assertIs(nearest_frame([f],1100000000),f)
        self.assertIsNone(nearest_frame([f],1300000000))
        self.assertIsNone(nearest_frame([],1000000000))

if __name__=='__main__': unittest.main()
