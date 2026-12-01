LAYOUT.JSON CALIBRATION NOTES
=============================

Owner: safety-verifier (L2). layout.json is the single source of truth for the
workcell geometry and limits the safety layer adjudicates with. Nothing in this
package hard-codes a coordinate or a limit that lives there. This is rule-based
admission plus ground-truth recheck, not formal verification.

Every number below was read out of a file in this repository or measured from a
mesh in it. No value was guessed and none was inherited from memory. Where two
sources disagree the stricter one is used and the disagreement is recorded in
section 4.

1. GEOMETRY
-----------
frame = world
  gz world 'empty'; the arm is bolted to the origin through the fixed joint
  world_fixed (open_manipulator_x.urdf:8-12).

workspace_box = x [-0.05, 0.45], y [-0.35, 0.35], z [0.005, 0.35]
  Declared acceptance envelope of the evolution task (2026-12-01 brief). It is
  a STRICT SUBSET of the box the skills already enforce, workspace_min
  [-0.45,-0.45,-0.15] / workspace_max [0.45,0.45,0.75] (config/move_to_pose.yaml:40-41),
  so L2 can never be looser than L1. The measured reach of this arm from the
  URDF chain (origins 0.012 + 0.1302 + 0.124 + 0.126 = 0.392 m in x/y;
  open_manipulator_x.urdf:38,68,98,128,219) is shorter than the box's x/y
  maxima: those maxima are permission bounds, not reachability claims. IK
  reachability stays MoveToPose's job (ERR_IK_UNREACHABLE). The z floor of
  0.005 keeps the tool centre above the ground/table plane at z=0
  (flexcell_world.sdf:20-68).

zones.zone_1 = (0.12, -0.15), marker z 0.001, place z 0.0175, radius 0.06
  worlds/flexcell_world.sdf:133-142 (pose '0.120000 -0.150000 0.001', cylinder
  radius 0.06 at line 138); config/week1.yaml:14-17; observe_server.py:90.
zones.zone_2 = (0.25, 0.05), marker z 0.001, place z 0.0175, radius 0.06
  worlds/flexcell_world.sdf:144-153 (pose '0.250000 0.050000 0.001', cylinder
  radius 0.06 at line 149); config/week1.yaml:18-21; observe_server.py:90.

obstacles.ground_plane = x,y +-1, z [-0.5, 0]
  worlds/flexcell_world.sdf:20-68: a static 100x100 plane at z=0. This IS the
  table surface in this workcell. Clipped to +-1 m so the AABB is finite.
obstacles.robot_base = x +-0.02325, y +-0.01425, z [0, 0.0404]
  MEASURED, not estimated: the bounding box of link1.stl (21376 binary-STL
  triangles) scaled by 0.001 as declared in open_manipulator_x.urdf:17,26.
obstacles.target_box_a = [0.2025,-0.0175,0] .. [0.2375,0.0175,0.035]
  flexcell_world.sdf:98 pose 0.22 0 0.0175; line 105 size 0.035 cubed.
obstacles.target_box_b = [0.1825,-0.1975,0] .. [0.2175,-0.1625,0.035]
  flexcell_world.sdf:116 pose 0.20 -0.18 0.0175; line 123 size 0.035 cubed.
zone markers: radius 0.06 plate, collides false
  flexcell_world.sdf:136-141 and 147-152 have a visual but NO collision
  element, so they cannot obstruct the EE. They are listed so the collision
  check can say why it skips them instead of silently ignoring them.

1.1 WHY THE COLLISION TARGET IS THE HOVER POSE
  The tool centre for pick is object position + (0,0,approach_hover_m=0.22)
  and for place it is zone place_z + (0,0,release_hover_m=0.10)
  (config/week1.yaml:33,56). Those are the poses the skills actually hand to
  MoveToPose. Using the box centre (z=0.0175) would put a 0.02 m tool sphere
  inside the table plane and reject every legal grasp; using the hover pose
  keeps the check honest about what the arm is told to do while still catching
  a request that dives through the table or sweeps across the other box.

2. LIMITS
---------
joint1  +-3.141592653589793 rad, 4.8 rad/s   open_manipulator_x.urdf:40
joint2  [-1.5, 1.5] rad, 4.8 rad/s           open_manipulator_x.urdf:70
joint3  [-1.5, 1.4] rad, 4.8 rad/s           open_manipulator_x.urdf:100
joint4  [-1.7, 1.97] rad, 4.8 rad/s          open_manipulator_x.urdf:130
gripper_left_joint  [-0.011, 0.02] m, 4.8     open_manipulator_x.urdf:160
gripper_right_joint [-0.011, 0.02] m, 4.8     open_manipulator_x.urdf:190,192 (mimic)
  The .urdf.xacro arm file carries identical values at
  open_manipulator_x_arm.urdf.xacro:43,79,115,151,187,223.

max_velocity_rad_s = 4.8
  URDF limit velocity=4.8 on every joint (lines 40,70,100,130,160,190).
max_acceleration_rad_s2 = 5.0
  The URDF declares NO acceleration, so the only declared source is
  open_manipulator_moveit_config/config/open_manipulator_x/joint_limits.yaml:11-40
  (max_acceleration: 5.0). See section 4.4.
motion_profiles: demo_veryslow 0.05, demo_slow 0.2, demo_default 0.5
  config/move_to_pose.yaml:45-51. These are MoveIt scaling factors in [0,1],
  not rad/s: effective joint limit = scaling * 4.8 rad/s (velocity) and
  scaling * 5.0 rad/s^2 (acceleration).
default_motion_profile = demo_slow
  config/move_to_pose.yaml:51.

3. TIME, RATE AND TOLERANCE BUDGETS
-----------------------------------
max_world_age_s = 1.0 s
  config/move_to_pose.yaml:29 joint_state_max_age_s: 1.0 (the age at which the
  skills already refuse a robot state) and flexcell_skills/common.py:243
  sample_gz_pose default max_age_s=1.0.
tight_world_age_s = 0.5 s
  The tighter age pick/place already insist on for object poses
  (pick_server.py:188, place_server.py:143,273,331). max_world_age_s stays the
  contract bound from section 3.2 check 5.
max_calls_per_10s = 10
  docs/evolution/ARCHITECTURE.md:178 RunLimits max_motion_calls=12 per
  wall_s=120 for one program. A 10-per-10 s burst guard can never be the
  binding constraint for such a program; it only stops a runaway loop
  (max_loop_iters=200) from issuing motion at loop speed.
deadline_bounds_ms.max = 60000
  config/move_to_pose.yaml:20 max_deadline_ms: 60000, the hard upper clamp
  already implemented at move_to_pose_server.py:1022-1025.
deadline_bounds_ms.min = 500
  POLICY of this layer. 0 already means 'use the server default'
  (PickObject.action:5, MoveToPose.action:30), and the servers clamp only the
  upper bound, so anything in (0,500) is a malformed request and is rejected
  rather than clamped.
deadline_bounds_ms.default = pick/place 30000, move_ee 20000, observe/verify_at 0
  config/week1.yaml:44,64; config/move_to_pose.yaml:19. Observe and Verify
  take no deadline (Observe.action:3, VerifyObject.action:4-5).
verification.object_carried.min_follow_m = 0.03
  pick_server.py:83 box_follow_min_m: 0.03 and its guard at 649-662
  ('box did not follow the lift').
verification.object_released.min_gap_growth_m = 0.06
  place retreats 0.10 m after release (config/week1.yaml:61) and a released
  box must end up left behind by at least the place tolerance 0.06.
verification.object_at_zone.tolerance_m = 0.06
  place_tolerance_m (config/week1.yaml:59; task_fsm_server.py:97), equal to
  the zone radius. The horizontal test uses the radius (observe_server.py:246
  uses dist3 <= radius); the vertical band uses the tolerance.
verification.pose_reached.tolerance_m = 0.02
  config/move_to_pose.yaml:32 position_tolerance_m: 0.02, MoveToPose's own
  measured tolerance.
verification.move_epsilon_m = 0.002
  config/week1.yaml:7, the distance at which Observe bumps the revision.
collision.ee_radius_m = 0.02
  Finger envelope: the finger joints sit at y=+-0.021
  (open_manipulator_x.urdf:158,188) and the fingers are thin. Deliberately
  smaller than the palm half-width (0.0643 from link5.stl) because a
  palm-sized sphere would reject every grasp above the table.
collision.sample_step_m = 0.005
  The gz physics step (flexcell_world.sdf:4). The implementation uses the
  exact slab intersection of the segment with each inflated AABB, not a
  sampled walk, so this value is recorded as the simulation tick reference;
  the exact test cannot skip an obstacle at all.

4. DISCREPANCIES FOUND BETWEEN DOCUMENTS AND REAL VALUES
--------------------------------------------------------
Reported as findings, not silently reconciled. The layer uses the stricter
number in every case; changing a documented value is the Lead's call.

4.1 THERE IS NO TABLE MODEL ANYWHERE IN THE WORKCELL
  worlds/flexcell_world.sdf contains a 100x100 static ground plane (line 20-68)
  and nothing else that could be a table: two 0.035 m cubes and two zone
  plates. So 'the table' in the docs is the ground plane at z=0. The layout
  names it ground_plane with kind table and clips it to +-1 m.

4.2 ZONE Z IS TWO DIFFERENT NUMBERS IN TWO FILES
  flexcell_world.sdf puts the zone MARKERS at z=0.001 (2 mm plates), while
  config/week1.yaml:16,20 and task_fsm_server.py:135-136 use z=0.0175 as the
  zone height: that is the box CENTRE resting on the surface, not the plate.
  Both numbers are recorded (marker_z, place_z) and
  test/test_layout_matches_world.py asserts the marker height against the SDF
  and the place height against week1.yaml.

4.3 URDF AND MOVEIT DISAGREE ON JOINT VELOCITY
  URDF says 4.8 rad/s; MoveIt joint_limits.yaml:13,18,23,28,33,38 says 5.0.
  Check 3 would be 2 percent looser if it trusted MoveIt, so
  max_velocity_rad_s is the URDF's 4.8 and the MoveIt value is recorded only
  in the source note.

4.4 ACCELERATION HAS EXACTLY ONE SOURCE
  No URDF joint declares acceleration. layout.json therefore takes MoveIt's
  max_acceleration: 5.0 because it is the only declaration in the tree, and
  this note says so. If a servo datasheet is added later, re-derive it.

4.5 move_to_pose_server.py CODE DEFAULTS LAG THE SHIPPED YAML
  The parameter default list in code is ['demo_slow','demo_default']
  (move_to_pose_server.py:145) but the shipped config declares three profiles
  including demo_veryslow (config/move_to_pose.yaml:44). The layout follows
  the yaml, since that is what the launched stack runs with.

4.6 docs/ARCHITECTURE.md VERIFICATION SECTION CLAIMS MORE THAN L2 CAN SEE
  docs/ARCHITECTURE.md:51-55 describes verification as Pick checking 'the
  object follows the lift', Place confirming 'release and checks the drop',
  and Verify 'samples Gazebo ground truth against the target zone' - all of
  it INSIDE the skill processes. That is the G2 gap this package exists to
  close: the same numbers are re-derived here from ground-truth snapshots,
  independently of the skill's own verdict. The tolerances are copied from
  those skills on purpose so L2 is not looser than L1, but the decision is
  L2's.

5. KEEPING LAYOUT.JSON AND THE SDF IN SYNC
  test/test_layout_matches_world.py parses both files and fails if the zone
  centres, zone radius, marker height, object AABBs (derived from the SDF
  poses/sizes) or the workspace z floor drift away from the SDF. The URDF
  limits are asserted the same way against open_manipulator_x.urdf. Any
  future edit to the world must change layout.json in the same commit or the
  suite goes red.
