import unittest
from alignment import DEFAULTS
from installation import validate_profile

class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.current=dict(sensor_id='test',rows=32,cols=48,rgb_size=[2304,1296],
                          tof_rotation='0°',rgb_rotation='0°',tof_mirror=False)
        self.data=dict(schema=2,name='current',context=dict(self.current,tof_rotation='180°',
                       rgb_rotation='90°',tof_mirror=True),parameters=dict(DEFAULTS))

    def test_v2_restores_independent_installation_angles(self):
        context, parameters, name=validate_profile(self.data,self.current)
        self.assertEqual(context['tof_rotation'],'180°')
        self.assertEqual(context['rgb_rotation'],'90°')
        self.assertTrue(context['tof_mirror'])
        self.assertEqual(parameters,DEFAULTS)
        self.assertEqual(self.current['tof_rotation'],'0°')

    def test_wrong_sensor_resolution_angle_and_mirror_rejected(self):
        for key,value in [('sensor_id','other'),('rows',16),('rgb_rotation','45°'),('tof_mirror','true')]:
            candidate=dict(self.data,context=dict(self.data['context'],**{key:value}))
            with self.assertRaises(ValueError): validate_profile(candidate,self.current)

    def test_legacy_requires_matching_orientation(self):
        candidate=dict(self.data,schema=1)
        with self.assertRaises(ValueError): validate_profile(candidate,self.current)
        candidate['context']=dict(self.current)
        validate_profile(candidate,self.current)
