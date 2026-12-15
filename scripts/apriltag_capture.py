#!/usr/bin/env python3
"""Capture the first N image frames and their upstream tag estimates, read-only.

Gazebo object poses and Observe are deliberately not inputs. This records
availability, not positioning accuracy; compare truth separately at rest.
"""
import argparse
import json
import math
from pathlib import Path
import sys
import time


def stamp(msg):
    sec, nsec = msg.header.stamp.sec, msg.header.stamp.nanosec
    if (type(sec) is not int or type(nsec) is not int or not 0 <= sec < 2**31
            or not 0 <= nsec < 1_000_000_000):
        return 0
    return sec * 1_000_000_000 + nsec


def header(msg):
    return {'stamp_ns': stamp(msg), 'frame_id': msg.header.frame_id}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--calibration', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--frames', type=int, default=5)
    parser.add_argument('--timeout', type=float, default=20.)
    parser.add_argument('--grace', type=float, default=2.)
    args, ros_args = parser.parse_known_args(argv)
    if (not 1 <= args.frames <= 20 or not 0 < args.grace < args.timeout
            or not all(math.isfinite(v) for v in (args.grace, args.timeout))):
        parser.error('require 1..20 frames and 0 < grace < timeout')

    from flexcell_skills.vision_capture import CaptureWindow, load_vision_json
    try:
        window = CaptureWindow(load_vision_json(args.calibration.read_bytes()), args.frames)
    except (OSError, TypeError, ValueError, OverflowError) as exc:
        parser.error('invalid calibration: ' + str(exc))

    import cv2
    from cv_bridge import CvBridge
    import rclpy
    from rclpy.node import Node
    from rclpy.parameter import Parameter
    from sensor_msgs.msg import CameraInfo, Image
    from apriltag_msgs.msg import AprilTagDetectionArray
    from tf2_msgs.msg import TFMessage

    args.out.mkdir(parents=True, exist_ok=False)
    rclpy.init(args=ros_args)

    class Capture(Node):
        def __init__(self):
            super().__init__('apriltag_capture', parameter_overrides=[
                Parameter('use_sim_time', value=True)])
            self.last_image_received = None
            self.image_input = None
            self.inputs = [
                self.create_subscription(CameraInfo, '/flexcell/camera/rgb/camera_info',
                                         self.info, 10),
                self.create_subscription(AprilTagDetectionArray, '/flexcell_vision/detections',
                                         self.detections, 10),
                self.create_subscription(TFMessage, '/tf', self.tf, 10),
            ]

        def image(self, msg):
            view = {**header(msg), 'width': msg.width, 'height': msg.height}
            if window.image(view, self.get_clock().now().nanoseconds, msg):
                self.last_image_received = time.monotonic()

        def info(self, msg):
            window.info({**header(msg), 'width': msg.width, 'height': msg.height,
                         'p': list(msg.p), 'd': list(msg.d)})

        def detections(self, msg):
            window.detections({**header(msg), 'tags': [
                {'id': d.id, 'family': d.family, 'hamming': d.hamming,
                 'margin': float(d.decision_margin), 'centre_px': [d.centre.x, d.centre.y],
                 'corners_px': [[p.x, p.y] for p in d.corners]}
                for d in msg.detections]})

        def tf(self, msg):
            for tf in msg.transforms:
                p, q = tf.transform.translation, tf.transform.rotation
                window.transform(tf.child_frame_id, {**header(tf),
                    'pose': [p.x, p.y, p.z, q.x, q.y, q.z, q.w]})

    node = Capture()
    started = time.monotonic()
    try:
        while rclpy.ok() and time.monotonic() - started < args.timeout:
            rclpy.spin_once(node, timeout_sec=.05)
            # Wait for metadata discovery and the first CameraInfo delivery;
            # endpoint discovery can precede the first delivered metadata.
            # it does not wait for detections, valid tags or a successful pose.
            if (node.image_input is None and window.info_seen
                    and all(s.get_publisher_count() for s in node.inputs)):
                node.image_input = node.create_subscription(Image, '/flexcell/camera/rgb', node.image, 5)
            if (window.full and
                    time.monotonic() - node.last_image_received >= args.grace):
                break
        report = window.report(capture_started=node.image_input is not None)
        bridge = CvBridge()
        for msg, row in zip(window.images.values(), report['frames']):
            pixels = bridge.imgmsg_to_cv2(msg, desired_encoding='bgr8')
            if not cv2.imwrite(str(args.out / row['image']), pixels):
                raise RuntimeError('image write failed: ' + row['image'])
        (args.out / 'observations.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
        print(json.dumps({k: v for k, v in report.items() if k != 'frames'}))
        return 0 if report['status'] == 'OBSERVATIONS_AVAILABLE' else 1
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    sys.exit(main())
